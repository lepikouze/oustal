"""Pages (with and without JavaScript), CSP and no inline script or style, French / English texts, the SDK
contributions (Today card, morning summary headlines, recents, search, palette commands in both languages, AI actions,
Ask AI context, account entry, badge, core tags), per-person isolation (route sweep with another account), and the
app's life in the store (package, local registry, install, update with a migration, roll back)."""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
from html import unescape

from daily_kit import APP, APP_DIR, ROOT, T0, dl, fixture, llm  # noqa: F401
from oustal_sdk.testing import password_for

VERSION = re.search(r'^version = "([^"]+)"', (APP_DIR / "oustal-app.toml").read_text(), re.M).group(1)


def seeded(dl, user=None, topic="Homelab"):
    dl.standard_web()
    t = dl.add_topic(topic, "proxmox, docker", user=user)
    dl.add_source("https://news.example.org/feed.xml", user=user, topic=t)
    dl.add_source("https://ai.example.net/atom.xml", user=user, topic=t)
    dl.collect()
    dl.digest()
    db = dl.conn()
    return {r["title"][:6]: r["story_id"] for r in db.execute("SELECT title, story_id FROM items")}


def test_pages_render_and_start_screen(dl):
    page = unescape(dl.client.get(APP + "/").text)
    assert "Bienvenue dans Daily" in page and "Utiliser ces sources" in page and "selfhosted@lemmy.world" in page
    assert "reddit" not in page.lower()
    for path in ("/all", "/saved", "/sources", "/profile", "/refresh", "/all?period=all&unread=1&q=x"):
        r = dl.client.get(APP + path)
        assert r.status_code == 200, (path, r.text[-2000:])
    ids = seeded(dl)
    for path in ("/", "/all", f"/s/{ids['Proxmo']}", f"/s/{ids['Proxmo']}?from=/all", f"/s/{ids['Proxmo']}?panel=1", "/saved",
                 "/sources", "/profile", "/all?period=24h", "/all?topic=1", "/all?source=1", "/all?q=proxmox"):
        r = dl.client.get(APP + path)
        assert r.status_code == 200, (path, r.text[-2000:])
    tabs = dl.client.get(APP + "/").text
    for label in ("À la une", "Tout", "À lire plus tard", "Sources", "Profil et réglages", "Actualiser"):
        assert unescape(label) in unescape(tabs), label
    assert dl.client.get(APP + "/s/999999").status_code == 404


def test_row_markup_dense_and_works_without_js(dl):
    ids = seeded(dl)
    page = dl.client.get(APP + "/all").text
    row = re.search(r'<article class="dl-row[^"]*" data-story="%d".*?</article>' % ids["Proxmo"], page, re.S).group(0)
    assert 'class="dl-ico' in row and 'dl-row-title' in row and 'dl-row-src' in row and 'dl-row-ex' in row and 'dl-row-time' in row
    assert 'dl-pill' in row and ">2<" in row.replace("</svg>", "")                     # grouped: two sources
    assert 'is-unread' in row and "<img" not in page                                    # no thumbnails
    for act in ("up", "down", "save"):
        assert f'value="{act}"' in row
    # The row is a link to the story's page (no JavaScript): it marks it read and shows the reader.
    href = re.search(r'href="([^"]+)" data-open', row).group(1)
    assert href.startswith(APP + f"/s/{ids['Proxmo']}?from=")
    assert "Lire l'original" in unescape(dl.client.get(href.replace("&amp;", "&")).text)
    assert "is-unread" not in re.search(r'<article class="dl-row[^"]*" data-story="%d"' % ids["Proxmo"], dl.client.get(APP + "/all").text).group(0)
    # A form post without JavaScript redirects back.
    token = dl.headers()["X-CSRF-Token"]
    r = dl.client.post(APP + f"/s/{ids['Proxmo']}/act", data={"_csrf": token, "act": "save", "next": "/all"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == APP + "/all"
    assert "Proxmox" in dl.client.get(APP + "/saved").text
    bad = dl.client.post(APP + f"/s/{ids['Proxmo']}/act", data={"_csrf": token, "act": "save", "next": "//evil.example"}, follow_redirects=False)
    assert bad.headers["location"] == APP + f"/s/{ids['Proxmo']}"                          # never another site


def test_unread_and_period_filters_and_counts(dl):
    ids = seeded(dl)
    all_ = dl.client.get(APP + "/all?period=all").text
    assert all_.count('<article class="dl-row') == 4
    dl.client.get(APP + f"/s/{ids['Docker']}")
    unread = dl.client.get(APP + "/all?period=all&unread=1").text
    assert unread.count('<article class="dl-row') == 3 and "Docker Compose" not in unread
    assert dl.client.get(APP + "/all?period=24h").text.count('<article class="dl-row') == 4
    dl.set_now(T0 + 2 * 86400)
    assert dl.client.get(APP + "/all?period=24h").text.count('<article class="dl-row') == 0
    assert dl.client.get(APP + "/all?period=3d").text.count('<article class="dl-row') == 4
    dl.set_now(T0)
    page = dl.client.get(APP + "/all?period=all").text
    assert re.search(r'Homelab</span><span class="dl-count">3</span>', page)
    found = dl.client.get(APP + "/all?period=all&q=qwen").text
    assert found.count('<article class="dl-row') == 1 and "Qwen 4" in found
    accents = dl.client.get(APP + "/all?period=all&q=DEPENDANCES").text           # case and accents do not matter
    assert accents.count('<article class="dl-row') == 1


def test_no_inline_script_or_style_and_csp(dl):
    ids = seeded(dl)
    for path in ("/", "/all", "/saved", "/sources", "/profile", f"/s/{ids['Proxmo']}", f"/s/{ids['Proxmo']}?panel=1"):
        r = dl.client.get(APP + path)
        html = r.text
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), path
        assert " style=" not in html and "<style" not in html, path
        assert not re.search(r"<[^>]+\son[a-z]+=", html), path
        csp = r.headers.get("content-security-policy", "")
        if not path.endswith("panel=1"):
            assert csp and "'unsafe-inline'" not in csp and "script-src 'self'" in csp
    for name in ("daily.js", "daily.css"):
        assert dl.client.get(APP + f"/static/{VERSION}/{name}").status_code == 200


def test_reader_mode_html_is_sanitised_in_the_page(dl):
    ids = seeded(dl)
    page = dl.client.get(APP + f"/s/{ids['Proxmo']}").text
    prose = re.search(r'<div class="dl-prose">(.*?)</div>', page, re.S).group(1)
    assert "déplacer des disques" in prose
    for bad in ("<script", "onclick", "onerror", "javascript:", "<iframe", "<img"):
        assert bad not in prose.lower()


def test_translations_complete_and_english(dl):
    fr = json.loads((APP_DIR / "locales" / "fr.json").read_text())
    en = json.loads((APP_DIR / "locales" / "en.json").read_text())
    assert set(fr) == set(en)
    for k in fr:
        if isinstance(fr[k], str):
            assert set(re.findall(r"{(\w+)}", fr[k])) == set(re.findall(r"{(\w+)}", en[k])), k
    for dyn in ([f"daily.health.{h}" for h in ("ok", "warn", "down", "unknown")] + [f"daily.kind.{k}" for k in ("rss", "github")]
                + [f"daily.period.{p}" for p in ("24h", "3d", "7d", "30d", "all")] + [f"daily.digest.{p}" for p in ("am", "pm")]
                + [f"daily.proposals.{k}" for k in ("source_up", "source_down", "topic_up", "topic_down")] + [f"daily.month.{i}" for i in range(1, 13)]):
        assert dyn in fr, dyn
    with dl.core.db.tx() as conn:
        conn.execute("UPDATE users SET lang = 'en' WHERE id = ?", (dl.user["id"],))
    page = dl.client.get(APP + "/").text
    assert "Welcome to Daily" in page and "Use these sources" in page


def test_starter_pack_for_one_person_only(dl):
    claire, cc = dl.add_user("claire")
    r = dl.post("/starter")
    assert r.status_code == 200 and r.json()["ok"]
    from daily_kit import pure
    starter = pure("starter")
    db = dl.conn()
    assert db.execute("SELECT COUNT(*) FROM sources WHERE owner_id = ?", (dl.user["id"],)).fetchone()[0] == len(starter.SOURCES)
    assert db.execute("SELECT COUNT(*) FROM topics WHERE owner_id = ?", (dl.user["id"],)).fetchone()[0] == len(starter.TOPICS)
    assert db.execute("SELECT COUNT(*) FROM sources WHERE owner_id = ?", (claire["id"],)).fetchone()[0] == 0
    assert "Bienvenue dans Daily" in cc.get(APP + "/").text                         # she starts empty
    # The first collection ran on the fake web: every address asked once, none of them Reddit's.
    asked = [u for u, _ in dl.web.requests]
    assert len(asked) == len(starter.SOURCES) and not any("reddit" in u for u in asked)
    assert dl.post("/starter").json()["ok"] is False                               # once


def test_sdk_contributions(dl):
    ids = seeded(dl)
    from oustal import morning, today
    from oustal import accounts
    with dl.core.db.tx() as conn:
        user = accounts.get(conn, dl.user["id"])
        conn.execute("INSERT OR IGNORE INTO user_apps(user_id, app_id, position) VALUES (?, 'daily', 0)", (dl.user["id"],))
    cards = dl.client.get("/api/today/cards").json()
    card = next(c for c in cards["cards"] if c["key"] == "daily")
    assert card["title"] == "Daily" and card["count"] == 4 and 3 <= len(card["lines"]) <= 5
    assert card["lines"][0]["link"].startswith("/apps/daily/s/")
    # Morning summary: the summary bit and three headlines on their own line.
    text = morning.compose(dl.core, user)
    assert text and "articles à la une" in text[0] and "\nÀ la une : " in text[1] and text[1].count(" · ") >= 2
    # Recents: recorded when opened ("Pick up where you left off" on Today).
    dl.client.get(APP + f"/s/{ids['Proxmo']}")
    state, item = dl.core.host.resolve_recent(user, "daily", "story", str(ids["Proxmo"]))
    assert state == "ok" and item.link == f"/s/{ids['Proxmo']}"
    page = dl.client.get("/today").text
    assert "Proxmox VE 9.2" in unescape(page)
    # Palette search and commands, French and English.
    found = dl.client.get("/api/palette?q=qwen").json()
    assert any("Qwen 4" in r["title"] for s in found["sections"] for r in s["rows"])
    do = dl.client.get("/api/palette?q=ajoute le flux https://new.example.org/rss").json()["sections"][0]
    assert do["id"] == "do" and "new.example.org" in json.dumps(do["rows"][0])
    dl.web.add("https://new.example.org/rss", fixture("rss.xml"))
    r = dl.client.post("/api/palette/run", json={"command": do["rows"][0]["command"], "text": do["rows"][0].get("text", "")}, headers=dl.headers())
    assert r.status_code == 200 and "Source ajoutée" in r.json()["message"]
    assert dl.conn().execute("SELECT COUNT(*) FROM feeds WHERE url = 'https://new.example.org/rss'").fetchone()[0] == 1
    en = dl.client.get("/api/palette?q=add feed https://lemmy.world/feeds/c/homelab.xml").json()["sections"][0]
    assert en["id"] == "do" and "lemmy.world" in json.dumps(en["rows"][0])
    d = dl.client.get("/api/palette?q=daily proxmox").json()["sections"][0]
    assert d["id"] == "do"
    r = dl.client.post("/api/palette/run", json={"command": d["rows"][0]["command"], "text": d["rows"][0].get("text", "")}, headers=dl.headers())
    assert r.json()["link"].startswith("/apps/daily/all?period=all&q=proxmox")
    # AI actions (chat, AI tasks, Hermes).
    run = lambda name, **a: dl.core.host.run_ai_action(user, "daily__" + name, a)
    res = run("search_items", query="proxmox", days=7)
    assert res["stories"] and res["stories"][0]["title"].startswith("Proxmox") and len(res["stories"][0]["sources"]) == 2
    dl.set_now(T0 + 3 * 86400)
    assert run("search_items", query="proxmox", days=1)["stories"] == []
    assert run("search_items", query="proxmox", days=7)["stories"]
    dl.set_now(T0)
    top = run("topic_digest", topic="homelab", days=7)
    assert top["count"] == 4 and "links" not in top and top["stories"][0]["link"].startswith("https://")
    assert "error" in run("topic_digest", topic="cuisine")
    assert run("saved_items")["saved"] == []
    dl.post(f"/s/{ids['Qwen 4'[:6]]}/act", {"act": "save"})
    assert run("saved_items")["saved"][0]["title"].startswith("Qwen 4")
    tools = {t["name"] for t in dl.core.host.ai_tools(user)}
    assert {"daily__search_items", "daily__topic_digest", "daily__saved_items"} <= tools
    # Ask AI knows the story on screen.
    ctx_text = dl.core.host.ai_context(user, "daily", f"/s/{ids['Proxmo']}")
    assert "Proxmox VE 9.2" in ctx_text and "news.example.org" in ctx_text
    # Badge: unread in the selection.
    assert dl.core.host.badges(user, ["daily"])["daily"] >= 1


def test_core_tags_on_stories(dl):
    ids = seeded(dl)
    r = dl.post(f"/s/{ids['Proxmo']}/tags", {"name": "#Veille"})
    assert r.status_code == 200 and r.json()["tags"][0]["name"] == "Veille"
    with dl.ctx() as ctx:
        tags = {t.name: t.id for t in ctx.tags()}
    assert "Veille" in tags                                                       # a core tag, shared by every app
    page = dl.client.get(APP + f"/all?tag={tags['Veille']}").text
    assert page.count('<article class="dl-row') == 1 and "Veille" in page
    r = dl.post(f"/s/{ids['Proxmo']}/tags", {"remove": str(tags["Veille"])})
    assert r.json()["tags"] == []


def test_isolation_route_sweep_with_another_account(dl):
    ids = seeded(dl, topic="Veille Louis")
    pve = ids["Proxmo"]
    dl.post(f"/s/{pve}/act", {"act": "save"})
    dl.post(f"/s/{pve}/act", {"act": "up"})
    dl.post(f"/s/{pve}/tags", {"name": "secret-louis"})
    with dl.ctx() as ctx:
        m = dl.mod("model")
        src = m.sources(m.db(ctx), dl.user["id"])[0]["id"]
        topic = m.topics(m.db(ctx), dl.user["id"])[0]["id"]
    claire, cc = dl.add_user("claire")
    ch = dl.headers(cc)
    # Pages: nothing of Louis's.
    for path in ("/", "/all?period=all", "/saved", "/sources", "/profile", f"/all?period=all&topic={topic}", f"/all?period=all&source={src}"):
        page = cc.get(APP + path).text
        for secret in ("Proxmox VE 9.2", "Veille Louis", "news.example.org", "secret-louis"):
            assert secret not in page, (path, secret)
    # Every story route answers 404, every write to his things too.
    for path in (f"/s/{pve}", f"/s/{pve}?panel=1", f"/s/{pve}?from=/all"):
        assert cc.get(APP + path).status_code == 404, path
    for path, data in ((f"/s/{pve}/act", {"act": "save"}), (f"/s/{pve}/act", {"act": "up"}), (f"/s/{pve}/tags", {"name": "x"}),
                       (f"/sources/{src}", {"weight": "3"}), (f"/sources/{src}/delete", {}), (f"/topics/{topic}", {"name": "pris"}),
                       (f"/topics/{topic}/delete", {})):
        assert cc.post(APP + path, data=data, headers=ch).status_code == 404, path
    with dl.ctx() as ctx:
        m = dl.mod("model")
        assert m.get_source(m.db(ctx), dl.user["id"], src)["weight"] == 1.0
        assert m.get_topic(m.db(ctx), dl.user["id"], topic)["name"] == "Veille Louis"
    # Settings and proposals are per person.
    assert cc.post(APP + "/proposals/1", data={"apply": "1"}, headers=ch).status_code == 404
    cc.post(APP + "/profile", data={"morning": "05:00", "urgent_topic_id": str(topic)}, headers=ch)
    db = dl.conn()
    mine = db.execute("SELECT * FROM profiles WHERE owner_id = ?", (dl.user["id"],)).fetchone()
    hers = db.execute("SELECT * FROM profiles WHERE owner_id = ?", (claire["id"],)).fetchone()
    assert mine["morning"] == "06:45" and hers["morning"] == "05:00" and hers["urgent_topic_id"] is None   # not his topic
    # Search, palette, recents, Today, AI actions, Ask AI, OPML export, status: nothing either.
    assert cc.get("/api/palette?q=proxmox").json()["count"] == 0
    from oustal import accounts
    with dl.core.db.tx() as conn:
        her = accounts.get(conn, claire["id"])
    assert dl.core.host.run_ai_action(her, "daily__search_items", {"query": "proxmox"})["stories"] == []
    assert dl.core.host.run_ai_action(her, "daily__saved_items", {})["saved"] == []
    assert dl.core.host.run_ai_action(her, "daily__topic_digest", {"topic": "Veille Louis"}).get("error")
    assert dl.core.host.ai_context(her, "daily", f"/s/{pve}") == ""
    with dl.core.db.tx() as conn:
        conn.execute("INSERT OR IGNORE INTO user_apps(user_id, app_id, position) VALUES (?, 'daily', 0)", (claire["id"],))
    assert dl.core.host.resolve_recent(her, "daily", "story", str(pve))[0] == "gone"
    assert "news.example.org" not in cc.get(APP + "/sources/export.opml").text
    assert "Proxmox" not in unescape(cc.get("/today").text)
    # Following the same feed gives her the shared article, never his marks or tags.
    dl.add_source("https://news.example.org/feed.xml", user=claire)
    page = cc.get(APP + f"/s/{pve}").text
    assert cc.get(APP + f"/s/{pve}").status_code == 200
    acts = re.search(r'<form class="dl-acts.*?</form>', page, re.S).group(0)
    assert "secret-louis" not in page and 'aria-pressed="true"' not in acts
    assert "Le Quotidien du Homelab" in page and "Blog IA locale" not in page          # only her sources' angles


def test_job_context_for_user_and_background_priority(dl, llm):
    """SDK 1.8 as Daily uses it: a job acts for each person (their language, time zone, notifications)."""
    dl.setup_ai(llm)
    with dl.bg() as ctx:
        u = ctx.for_user(dl.user["id"])
        assert u.user.id == dl.user["id"] and u.lang == "fr" and u.t("daily.tab.front") == "À la une"
        assert ctx.for_user(99999) is None
        import pytest
        with pytest.raises(ValueError):
            u.for_user(dl.user["id"])
    seen = []
    orig = dl.core.ai.complete

    def spy(*a, **kw):
        seen.append(kw.get("priority"))
        return orig(*a, **kw)
    dl.core.ai.complete = spy
    seeded(dl)
    from oustal.ai import queue
    assert seen and all(p == queue.LOW for p in seen)


def run(*args):
    return subprocess.run([sys.executable, str(ROOT / "tools" / "oustal_apps.py"), *map(str, args)], capture_output=True, text=True, cwd=ROOT)


def test_checks_and_packages(tmp_path):
    r = run("check", APP_DIR)
    assert r.returncode == 0 and r.stdout.strip() == f"daily {VERSION}: ok (schema 1)", r.stdout + r.stderr
    r = run("package", APP_DIR, "-o", tmp_path)
    assert r.returncode == 0, r.stderr
    with tarfile.open(tmp_path / f"daily-{VERSION}.tar.gz") as tar:
        names = tar.getnames()
    assert {"oustal-app.toml", "daily/__init__.py", "daily/collect.py", "static/daily.js", "static/daily.css", "locales/fr.json",
            "locales/en.json", "migrations/0001_init.sql", "templates/front.html"} <= set(names)
    assert not any(n.startswith("tests") for n in names)


def bump(tmp_path, version):
    folder = tmp_path / f"daily-{version}"
    shutil.copytree(APP_DIR, folder, ignore=shutil.ignore_patterns("tests", "__pycache__"))
    toml = folder / "oustal-app.toml"
    toml.write_text(toml.read_text().replace(f'version = "{VERSION}"', f'version = "{version}"'))
    (folder / "migrations" / "0002_probe.sql").write_text("ALTER TABLE topics ADD COLUMN probe TEXT NOT NULL DEFAULT '';\n")
    return folder


def test_install_update_rollback_from_a_local_registry(tmp_path):
    from fastapi.testclient import TestClient

    from oustal import accounts
    from oustal.appsys.store import publish_local
    from oustal.config import Config
    from oustal.main import create_app
    registry = tmp_path / "registry"
    publish_local(APP_DIR, registry)
    nxt = ".".join(VERSION.split(".")[:2] + [str(int(VERSION.split(".")[2]) + 1)])
    publish_local(bump(tmp_path, nxt), registry)
    app = create_app(Config.from_env(data=tmp_path / "data", store_dir=str(registry), reminders_loop=False, bootstrap_admin="admin:" + password_for("admin")))
    core = app.state.core
    core.sync_notifications = True
    try:
        with core.db.tx() as conn:
            admin = accounts.by_username(conn, "admin")
        client = TestClient(app)
        page = client.get("/auth/login")
        token = re.search(r'name="_csrf" value="([^"]+)"', page.text).group(1)
        client.post("/auth/login", data={"_csrf": token, "username": "admin", "password": password_for("admin")})
        h = {"X-CSRF-Token": re.search(r'<meta name="csrf" content="([^"]+)"', client.get("/account").text).group(1), "X-Requested-With": "fetch"}
        cat = core.store.catalogue(refresh=True)
        assert cat["daily"]["versions"] == [nxt, VERSION]
        assert core.store.install("daily", VERSION, actor=admin)["kind"] == "installed"
        with core.db.tx() as conn:
            conn.execute("INSERT OR IGNORE INTO user_apps(user_id, app_id, position) VALUES (?, 'daily', 0)", (admin["id"],))
        assert client.post(APP + "/topics", data={"name": "Avant la mise à jour"}, headers=h).status_code == 200
        r = core.store.install("daily", nxt, actor=admin)
        assert r["kind"] == "updated" and r["schema"]["from"] == 1 and r["schema"]["to"] == 2
        assert "Avant la mise à jour" in client.get(APP + "/profile").text
        assert client.post(APP + "/topics", data={"name": "Après"}, headers=h).status_code == 200
        core.store.rollback("daily", actor=admin)
        page = client.get(APP + "/profile").text
        assert "Avant la mise à jour" in page and 'value="Après"' not in page
        assert sqlite3.connect(core.host.db_path("daily")).execute("PRAGMA user_version").fetchone()[0] == 1
        core.store.remove("daily", actor=admin)
        assert client.get(APP + "/", follow_redirects=False).status_code == 404
        core.store.install("daily", VERSION, actor=admin)
        assert "Avant la mise à jour" in client.get(APP + "/profile").text
    finally:
        core.close()
