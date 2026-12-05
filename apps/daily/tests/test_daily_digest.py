"""Ranking per person, "À la une" (20 at most), AI summaries with the fake model server (once per story for the
household, from the text read, flagged when not read in full), the AI-down fallback, digests at each person's times
with a fake clock (once per window), "Actualiser", retention, "urgent" notifications (once, rate-limited), OPML."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from html import unescape

from daily_kit import APP, T0, dl, fixture, llm  # noqa: F401

PARIS = ZoneInfo("Europe/Paris")


def at(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=PARIS).timestamp()


def many_feed(n, prefix="Sujet", base_ts=None):
    from email.utils import formatdate
    base_ts = base_ts or T0
    items = "".join(f"<item><title>{prefix} {i} {'alpha beta gamma delta'.split()[i % 4]} numero{i}</title>"
                    f"<link>https://many.example.org/{prefix.lower()}/{i}</link><pubDate>{formatdate(base_ts - i * 600)}</pubDate>"
                    f"<description>Texte {i}</description></item>" for i in range(n))
    return f'<rss version="2.0"><channel><title>Many</title>{items}</channel></rss>'.encode()


def test_front_holds_twenty_best_and_excludes_words(dl):
    dl.web.add("https://many.example.org/feed", many_feed(30))
    t = dl.add_topic("Tech", "numero1")
    dl.add_source("https://many.example.org/feed", topic=t)
    with dl.ctx() as ctx:
        m = dl.mod("model")
        m.update_profile(m.db(ctx), dl.user["id"], excluded="numero0")
    dl.collect()
    dl.digest()
    db = dl.conn()
    rows = db.execute("SELECT * FROM selections WHERE owner_id = ? ORDER BY rank", (dl.user["id"],)).fetchall()
    assert len(rows) == 20
    titles = [db.execute("SELECT title FROM items WHERE story_id = ?", (r["story_id"],)).fetchone()[0] for r in rows]
    assert not any(tt.endswith("numero0") for tt in titles)                    # excluded word
    assert titles[0].endswith("numero1")                                       # the keyword lifts it to the top
    assert [r["score"] for r in rows] == sorted((r["score"] for r in rows), reverse=True)
    page = dl.client.get(APP + "/").text
    assert page.count('<article class="dl-row') == 20 and "Tech" in page


def test_summaries_from_read_text_once_for_the_household(dl, llm):
    dl.setup_ai(llm)
    dl.standard_web()
    claire, cc = dl.add_user("claire")
    for u in (None, claire):
        dl.add_source("https://news.example.org/feed.xml", user=u)
    dl.add_source("https://ai.example.net/atom.xml")
    dl.collect()
    dl.digest()
    db = dl.conn()
    pve = db.execute("SELECT story_id FROM items WHERE link LIKE 'https://news.example.org/proxmox-9-2%'").fetchone()[0]
    st = db.execute("SELECT * FROM stories WHERE id = ?", (pve,)).fetchone()
    assert st["summary"].startswith("Résumé de « Proxmox VE 9.2") and st["summary_n"] == 2 and '"Premier point"' in st["points"]
    prompts = [r["messages"][-1]["content"] for r in llm.requests if "SUMMARY:" in r["messages"][-1]["content"]]
    pve_prompts = [p for p in prompts if "Proxmox VE 9.2 sort avec" in p]
    assert len(pve_prompts) == 1                                                # one summary for both people
    assert "déplacer des disques" in pve_prompts[0] and "article lu en entier" in pve_prompts[0]   # from the article read
    assert "seulement l'extrait du flux" in pve_prompts[0]                      # the other angle could not be read
    assert st["summary_full"] == 0
    # The reader shows it, with the flag, the key points, the angles and reader mode.
    page = dl.client.get(APP + f"/s/{pve}").text
    assert "Résumé de « Proxmox VE 9.2" in page and "Premier point" in page and "Article non lu en entier" in page
    assert "Le Quotidien du Homelab" in page and "Blog IA locale" in page and "Mode lecture" in page and "déplacer des disques" in page
    assert "Pour vous" not in page or "sujet" in page
    # The digest: bullets pointing to their stories, written for each person.
    dg = dl.conn().execute("SELECT * FROM digests WHERE owner_id = ?", (dl.user["id"],)).fetchone()
    assert dg["ai"] == 1 and "Point sur" in dg["bullets"]
    front = dl.client.get(APP + "/").text
    assert "Résumé du" in front and "Point sur" in front and 'class="dl-ref"' in front
    # Background priority in the queue.
    assert any(r.get("model") for r in llm.requests)


def test_ai_down_shows_extracts_and_says_so(dl):
    dl.standard_web()
    dl.add_source("https://news.example.org/feed.xml")
    dl.collect()
    dl.digest()
    dg = dl.conn().execute("SELECT * FROM digests").fetchone()
    assert dg["ai"] == 0 and "Proxmox" in dg["bullets"]                        # titles instead of AI bullets
    front = unescape(dl.client.get(APP + "/").text)
    assert "Résumé par l'IA indisponible" in front and "L'IA est indisponible" in front
    sid = dl.conn().execute("SELECT story_id FROM items WHERE link LIKE '%proxmox-9-2%'").fetchone()[0]
    page = unescape(dl.client.get(APP + f"/s/{sid}").text)
    assert "IA indisponible : voici l'extrait." in page and "La nouvelle version de Proxmox" in page


def test_digest_has_five_to_eight_bullets(dl, llm):
    dl.setup_ai(llm)
    dl.web.add("https://many.example.org/feed", many_feed(12))
    dl.add_source("https://many.example.org/feed")
    dl.collect()

    def answer(body):
        prompt = body["messages"][-1]["content"]
        if "puces" in prompt:                                    # three good bullets and one without a reference
            return {"chunks": ["- Premier fait [1]\n- Deuxième fait [2][3]\n- Troisième fait [4]\n- Sans source\n"]}
        return llm.news_answer(prompt)
    llm.script.extend([answer] * 30)
    dl.digest()
    import json
    dg = dl.conn().execute("SELECT * FROM digests").fetchone()
    bullets = json.loads(dg["bullets"])
    assert dg["ai"] == 1 and len(bullets) == 5
    assert [b["text"] for b in bullets[:3]] == ["Premier fait.", "Deuxième fait.", "Troisième fait."] and all(b["stories"] for b in bullets)
    assert not any("Sans source" in b["text"] for b in bullets)
    llm.script.clear()


def test_ai_failure_mid_way_falls_back(dl, llm):
    dl.setup_ai(llm)
    dl.standard_web()
    dl.add_source("https://news.example.org/feed.xml")
    dl.collect()
    llm.script.extend([{"status": 500}] * 6)
    dl.digest()
    assert dl.conn().execute("SELECT COUNT(*) FROM stories WHERE summary != ''").fetchone()[0] == 0
    assert dl.conn().execute("SELECT ai FROM digests").fetchone()[0] == 0
    assert "L'IA est indisponible" in unescape(dl.client.get(APP + "/").text)


def test_digests_at_each_persons_times_once_per_window(dl, llm):
    dl.setup_ai(llm)
    dl.standard_web()
    claire, cc = dl.add_user("claire")
    dl.add_source("https://news.example.org/feed.xml")
    dl.add_source("https://news.example.org/feed.xml", user=claire)
    assert dl.post("/profile", {"morning": "08:00", "evening": "20:30"}, client=cc).json()["ok"]
    assert dl.post("/profile", {"morning": "8h"}).json()["ok"] is False
    dl.set_now(at(2026, 11, 30, 6, 0))
    dl.collect()
    dl.digest()
    keys = lambda uid: [r[0] for r in dl.conn().execute("SELECT window FROM digests WHERE owner_id = ? ORDER BY created_at", (uid,))]
    assert keys(dl.user["id"]) == ["2026-11-29-pm"] and keys(claire["id"]) == ["2026-11-29-pm"]   # first run: the window they are in
    dl.set_now(at(2026, 11, 30, 6, 50))
    dl.digest()
    dl.digest()                                                                     # once per window
    assert keys(dl.user["id"]) == ["2026-11-29-pm", "2026-11-30-am"] and keys(claire["id"]) == ["2026-11-29-pm"]
    dl.set_now(at(2026, 11, 30, 8, 5))
    dl.digest()
    assert keys(claire["id"]) == ["2026-11-29-pm", "2026-11-30-am"] and len(keys(dl.user["id"])) == 2
    dl.set_now(at(2026, 11, 30, 17, 46))
    dl.digest()
    assert keys(dl.user["id"])[-1] == "2026-11-30-pm" and keys(claire["id"])[-1] == "2026-11-30-am"
    dl.set_now(at(2026, 11, 30, 20, 31))
    dl.digest()
    assert keys(claire["id"])[-1] == "2026-11-30-pm"
    # The evening window keeps what the morning did not show.
    am = {r[0] for r in dl.conn().execute("SELECT story_id FROM selections WHERE owner_id = ? AND window = '2026-11-30-am'", (dl.user["id"],))}
    pm = {r[0] for r in dl.conn().execute("SELECT story_id FROM selections WHERE owner_id = ? AND window = '2026-11-30-pm'", (dl.user["id"],))}
    assert am and not (am & pm)


def test_actualiser_collects_then_ranks(dl):
    web = dl.standard_web()
    dl.add_source("https://news.example.org/feed.xml")
    page = dl.client.get(APP + "/").text
    assert 'href="/apps/daily/refresh"' in page                                  # the app bar's primary action
    assert "Pas encore de sélection" in page
    r = dl.post("/refresh")
    assert r.status_code == 200 and r.json()["ok"]
    assert web.asked("news.example.org/feed.xml")
    assert dl.client.get(APP + "/status").json()["pending"] is False
    page = dl.client.get(APP + "/").text
    assert "Proxmox VE 9.2" in page and "Résumé du" in page
    # Without JavaScript: GET shows a form, the form posts and comes back.
    assert 'action="/apps/daily/refresh"' in dl.client.get(APP + "/refresh").text
    token = dl.headers()["X-CSRF-Token"]
    r = dl.client.post(APP + "/refresh", data={"_csrf": token}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == APP + "/"


def test_retention_keeps_saved_and_tagged(dl):
    dl.standard_web()
    dl.add_source("https://news.example.org/feed.xml")
    dl.collect()
    db = dl.conn()
    ids = {r["title"][:6]: r["story_id"] for r in db.execute("SELECT title, story_id FROM items")}
    assert dl.post(f"/s/{ids['Proxmo']}/act", {"act": "save"}).json()["saved"]
    assert dl.post(f"/s/{ids['Docker']}/tags", {"name": "à garder"}).json()["tags"][0]["name"] == "à garder"
    dl.set_now(T0 + 59 * 86400)
    dl.purge()
    assert dl.conn().execute("SELECT COUNT(*) FROM items").fetchone()[0] == 3
    dl.set_now(T0 + 61 * 86400)
    dl.purge()
    left = {r[0] for r in dl.conn().execute("SELECT story_id FROM items")}
    assert left == {ids["Proxmo"], ids["Docker"]}
    assert dl.conn().execute("SELECT COUNT(*) FROM stories").fetchone()[0] == 2
    assert "Proxmox" in dl.client.get(APP + "/saved").text


def test_urgent_notification_once_and_rate_limited(dl):
    web = dl.web
    feed = lambda items: ('<rss version="2.0"><channel><title>CERT</title>' + "".join(
        f"<item><title>{t}</title><link>https://cert.example.fr/{i}</link><pubDate>{d}</pubDate></item>" for i, t, d in items)
        + "</channel></rss>").encode()
    from email.utils import formatdate
    web.add("https://cert.example.fr/feed", feed([("old", "Alerte critique ancienne faille", formatdate(T0 - 3600))]))
    topic = dl.add_topic("Cybersécurité", "alerte critique, faille")
    dl.add_source("https://cert.example.fr/feed", topic=topic)
    assert dl.post("/profile", {"urgent_topic_id": str(topic)}).json()["ok"]
    dl.collect()                                                                    # first read of a feed: no alarm for the backlog
    assert not [n for n in dl.h.notifications() if "Urgent" in n["title"]]
    dl.set_now(T0 + 1800)
    news = [("n%d" % i, f"Alerte critique numéro {i} : faille grave", formatdate(T0 + 1700 - i)) for i in range(6)]
    news.append(("calm", "Bulletin mensuel sans rien de grave", formatdate(T0 + 1700)))
    web.add("https://cert.example.fr/feed", feed(news))
    dl.collect()
    urgent = [n for n in dl.h.notifications() if n["title"].startswith("Urgent")]
    assert len(urgent) == 4                                                         # 4 a day at most
    assert urgent[0]["title"] == "Urgent · Cybersécurité" and "Alerte critique" in urgent[0]["body"]
    assert all("/apps/daily/s/" in n["link"] for n in urgent)
    dl.set_now(T0 + 3600)
    dl.collect()
    assert len([n for n in dl.h.notifications() if n["title"].startswith("Urgent")]) == 4   # never twice
    # Someone without an urgent topic gets nothing.
    claire, cc = dl.add_user("claire")
    from oustal import notify
    assert not notify.inbox(dl.core, claire["id"], limit=50)[0]


def test_strong_match_rules(dl):
    c = dl.mod("collect")
    assert c.strong_match(["Alerte critique : Fortinet"], True, ["alerte critique"])
    assert not c.strong_match(["Bulletin mensuel"], True, ["alerte critique"])
    assert c.strong_match(["Bulletin"], True, [])
    assert c.strong_match(["Faille et alerte critique"], False, ["alerte critique", "faille"])
    assert not c.strong_match(["Une faille"], False, ["alerte critique", "faille"])


def test_opml_import_and_export(dl):
    r = dl.client.post(APP + "/sources/import", files={"file": ("subs.opml", fixture("subs.opml"), "text/xml")},
                       headers=dl.headers())
    assert r.status_code == 200 and r.json()["added"] == 3 and r.json()["skipped"] == 1
    with dl.ctx() as ctx:
        m = dl.mod("model")
        srcs = m.sources(m.db(ctx), dl.user["id"])
        topics = m.topics(m.db(ctx), dl.user["id"])
    assert [t["name"] for t in topics] == ["Tech"]
    assert sorted(s["name"] for s in srcs) == ["Blog IA", "Le Quotidien", "Sans dossier"]
    out = dl.client.get(APP + "/sources/export.opml")
    assert out.status_code == 200 and "attachment" in out.headers["content-disposition"]
    body = out.text
    assert '<outline text="Tech"' in body and 'xmlUrl="https://news.example.org/feed.xml"' in body and 'xmlUrl="https://solo.example.com/rss"' in body
    # Round trip into a second account.
    claire, cc = dl.add_user("claire")
    r = cc.post(APP + "/sources/import", files={"file": ("daily.opml", body.encode(), "text/xml")}, headers=dl.headers(cc))
    assert r.json()["added"] == 3
    assert dl.conn().execute("SELECT COUNT(*) FROM feeds").fetchone()[0] == 3        # the feeds are shared
    bad = dl.client.post(APP + "/sources/import", files={"file": ("x.opml", b"<html>no</html>", "text/xml")}, headers=dl.headers())
    assert bad.status_code == 400


def test_reactions_feed_ranking_and_proposals_never_applied_silently(dl):
    web = dl.web
    web.add("https://many.example.org/feed", many_feed(6, "Bruit"))
    web.add("https://good.example.org/feed", many_feed(6, "Bon"))
    noisy = dl.add_source("https://many.example.org/feed")
    dl.add_source("https://good.example.org/feed")
    dl.collect()
    db = dl.conn()
    noise = [r[0] for r in db.execute("SELECT DISTINCT story_id FROM items WHERE link LIKE '%/bruit/%' ORDER BY story_id")][:3]
    for sid in noise:
        assert dl.post(f"/s/{sid}/act", {"act": "down"}).json()["reaction"] == -1
    with dl.ctx() as ctx:
        m = dl.mod("model")
        assert m.get_source(m.db(ctx), dl.user["id"], noisy)["weight"] == 1.0          # nothing changed by itself
        props = m.proposals(m.db(ctx), dl.user["id"])
    assert len(props) == 1 and props[0]["kind"] == "source_down" and props[0]["value"] == 0.6
    page = dl.client.get(APP + "/profile").text
    assert "Baisser le poids de" in page and "1.0 → 0.6" in page
    assert dl.post(f"/proposals/{props[0]['id']}", {"apply": "1"}).json()["ok"]
    with dl.ctx() as ctx:
        m = dl.mod("model")
        assert m.get_source(m.db(ctx), dl.user["id"], noisy)["weight"] == 0.6
        assert m.proposals(m.db(ctx), dl.user["id"]) == []
    # Thumbs toggle; a second click takes it back.
    assert dl.post(f"/s/{noise[0]}/act", {"act": "down"}).json()["reaction"] == 0
    # Past reactions lower the source in the ranking.
    dl.digest()
    sel = [r[0] for r in dl.conn().execute("SELECT story_id FROM selections ORDER BY rank")]
    first_noise = min(sel.index(s) for s in sel if s in noise[1:] or s in noise)
    assert first_noise > 0


def test_actualiser_waits_for_a_collection_started_after_the_click(dl):
    dl.standard_web()
    dl.add_source("https://news.example.org/feed.xml")
    dl.collect()
    dl.digest()
    with dl.ctx() as ctx:
        m = dl.mod("model")
        m.update_profile(m.db(ctx), dl.user["id"], refresh_asked=T0 + 10)      # clicked while that collection ran
    dl.digest()
    assert dl.client.get(APP + "/status").json()["pending"] is True               # not served by the older collection
    dl.set_now(T0 + 20)
    dl.collect()                                                                    # the next one serves it
    assert dl.client.get(APP + "/status").json()["pending"] is False
