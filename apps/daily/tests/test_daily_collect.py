"""The collection, from a fake web (no network): one fetch per feed for the whole household, articles stored once,
honest User-Agent, source health, polite pacing and the retry after a 429, GitHub releases, full reading of the stories
retained (clean text, nothing active), grouping into stories, and Reddit refused with its message (no RSS since
13/11/2026)."""
from __future__ import annotations

import json

from daily_kit import APP, T0, dl, fixture  # noqa: F401


def test_shared_feed_fetched_once_and_items_stored_once(dl):
    web = dl.standard_web()
    claire, cc = dl.add_user("claire")
    dl.add_source("https://news.example.org/feed.xml")
    dl.add_source("http://www.news.example.org/feed.xml/", user=claire)          # the same feed, written differently
    dl.add_source("https://ai.example.net/atom.xml")
    n = dl.collect()
    assert n == 5                                                                   # 3 + 2 articles, each once
    assert len(web.asked("news.example.org/feed.xml")) == 1
    db = dl.conn()
    assert db.execute("SELECT COUNT(*) FROM feeds").fetchone()[0] == 2
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 5
    assert db.execute("SELECT COUNT(DISTINCT owner_id) FROM sources").fetchone()[0] == 2
    # Tracking parameters gone from the key; the two Proxmox articles (two feeds) are one story with two angles.
    row = db.execute("SELECT * FROM items WHERE title LIKE 'Proxmox VE 9.2 sort avec%'").fetchone()
    assert row["norm"] == "https://news.example.org/proxmox-9-2"
    other = db.execute("SELECT * FROM items WHERE link LIKE 'https://ai.example.net/2026/proxmox%'").fetchone()
    assert other["story_id"] == row["story_id"]
    assert db.execute("SELECT COUNT(*) FROM stories").fetchone()[0] == 4
    # Collected again: nothing new, nothing stored twice.
    assert dl.collect() == 0
    assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 5
    # Every request names the app.
    ua = dl.mod("fetch").UA
    assert ua.startswith("Oustal-Daily/") and all(u == ua for _, u in web.requests)


def test_feed_content_is_sanitised_and_extracts_are_text(dl):
    dl.standard_web()
    dl.add_source("https://news.example.org/feed.xml")
    dl.collect()
    row = dl.conn().execute("SELECT * FROM items WHERE link LIKE '%compose-profiles'").fetchone()
    assert "<script" not in row["feed_html"] and "alert" not in row["feed_html"] and "<p>Un long texte sur Compose.</p>" in row["feed_html"]
    first = dl.conn().execute("SELECT * FROM items WHERE link LIKE '%proxmox-9-2%'").fetchone()
    assert first["extract"] == "La nouvelle version de Proxmox apporte un gestionnaire de stockage."


def test_health_marks(dl):
    web = dl.standard_web()
    web.add("https://dead.example.com/rss", b"gone", status=404)
    web.add("https://html.example.com/rss", b"<html><body>hello</body></html>", ctype="text/html")
    a = dl.add_source("https://dead.example.com/rss")
    b = dl.add_source("https://html.example.com/rss")
    c = dl.add_source("https://broken.example.com/rss")
    page = dl.client.get(APP + "/sources").text
    assert page.count("Pas encore relevée") >= 3
    dl.collect()
    with dl.ctx() as ctx:
        m = dl.mod("model")
        srcs = {s["id"]: s for s in m.sources(m.db(ctx), dl.user["id"])}
    assert srcs[a]["health"] == "down" and srcs[a]["error"] == "HTTP 404"
    assert srcs[b]["health"] == "down" and "not a feed" in srcs[b]["error"]
    assert srcs[c]["health"] == "ok" and srcs[c]["entries"] == 2               # malformed but readable
    page = dl.client.get(APP + "/sources").text
    assert "En panne" in page and "HTTP 404" in page and "2 en panne" in page
    # A dead feed never stops the others; once it answers again it is OK.
    web.add("https://dead.example.com/rss", fixture("rss.xml"))
    dl.set_now(T0 + 100)
    dl.collect()
    with dl.ctx() as ctx:
        m = dl.mod("model")
        assert {s["id"]: s for s in m.sources(m.db(ctx), dl.user["id"])}[a]["health"] == "warn"   # failed in the last day
    dl.set_now(T0 + 2 * 86400)
    dl.collect()
    with dl.ctx() as ctx:
        m = dl.mod("model")
        assert {s["id"]: s for s in m.sources(m.db(ctx), dl.user["id"])}[a]["health"] == "ok"


def test_conditional_requests(dl):
    web = dl.standard_web()
    web.add("https://news.example.org/feed.xml", fixture("rss.xml"), headers={"etag": '"v1"'})
    dl.add_source("https://news.example.org/feed.xml")
    dl.collect()
    seen = []
    orig = web.handler

    def spy(request):
        seen.append(request.headers.get("if-none-match"))
        return orig(request)
    import httpx
    dl.mod("fetch").TRANSPORT = httpx.MockTransport(spy)
    dl.collect()
    assert seen == ['"v1"']


def test_429_is_tried_again_once_after_a_pause_and_hosts_are_paced(dl):
    import httpx
    dl.add_source("https://news.example.org/feed.xml")
    dl.add_source("https://news.example.org/other.xml")
    calls = []

    def handler(request):
        calls.append(str(request.url))
        if len(calls) == 1:
            return httpx.Response(429, content=b"slow down")
        return httpx.Response(200, content=fixture("rss.xml"), headers={"content-type": "application/rss+xml"})
    dl.mod("fetch").TRANSPORT = httpx.MockTransport(handler)
    dl.collect()
    assert len(calls) == 3 and 30.0 in dl.time.sleeps
    assert dl.conn().execute("SELECT COUNT(*) FROM items").fetchone()[0] == 3
    # Same host: at least a second between two requests (the 429 pause already covered the second one).
    t = dl.mod("fetch")
    before = len(dl.time.sleeps)
    t.get("https://news.example.org/feed.xml")
    t.get("https://news.example.org/feed.xml")
    assert dl.time.sleeps[before:] and all(x <= 1.0 for x in dl.time.sleeps[before:])


def test_github_releases(dl):
    dl.standard_web()
    dl.add_source("github.com/acme/widget")
    dl.collect()
    db = dl.conn()
    assert db.execute("SELECT kind, url FROM feeds").fetchone()[:] == ("github", "https://github.com/acme/widget/releases.atom")
    item = db.execute("SELECT * FROM items").fetchone()
    assert item["title"] == "widget v2.1.0" and "Faster sync between nodes" in item["extract"]
    assert "<img" not in item["feed_html"] and "onerror" not in item["feed_html"] and "<li>Fix a crash on start.</li>" in item["feed_html"]
    with dl.bg() as ctx:
        m = dl.mod("model")
        dl.mod("collect").read_stories(m.db(ctx), [item["story_id"]])
    assert dl.conn().execute("SELECT read_state FROM items").fetchone()[0] == "full"


def test_full_reading_only_for_retained_and_clean(dl):
    web = dl.standard_web()
    dl.add_source("https://news.example.org/feed.xml")
    dl.collect()
    assert not web.asked("/proxmox-9-2")                                        # nothing read before being retained
    db = dl.conn()
    sid = db.execute("SELECT story_id FROM items WHERE link LIKE '%proxmox-9-2%'").fetchone()[0]
    other = db.execute("SELECT story_id FROM items WHERE link LIKE '%compose-profiles'").fetchone()[0]
    with dl.bg() as ctx:
        m = dl.mod("model")
        dl.mod("collect").read_stories(m.db(ctx), [sid, other])
    row = dl.conn().execute("SELECT * FROM items WHERE story_id = ?", (sid,)).fetchone()
    assert row["read_state"] == "full" and "déplacer des disques" in row["body_text"]
    for bad in ("<script", "onclick", "onerror", "javascript:", "<iframe", "<img"):
        assert bad not in row["body_html"].lower()
    short = dl.conn().execute("SELECT * FROM items WHERE story_id = ?", (other,)).fetchone()
    assert short["read_state"] == "partial"                                      # the article page is missing: the feed's text only
    # Each article is read once for the household.
    n = len(web.asked("/proxmox-9-2"))
    with dl.bg() as ctx:
        m = dl.mod("model")
        dl.mod("collect").read_stories(m.db(ctx), [sid])
    assert len(web.asked("/proxmox-9-2")) == n == 1


def test_reader_does_not_read_internal_addresses_from_a_feed(dl):
    web = dl.web
    web.add("https://news.example.org/feed.xml", b"""<rss version="2.0"><channel><title>x</title>
      <item><title>Internal page link</title><link>http://127.0.0.1:9/admin</link></item></channel></rss>""")
    dl.add_source("https://news.example.org/feed.xml")
    dl.collect()
    sid = dl.conn().execute("SELECT story_id FROM items").fetchone()[0]
    with dl.bg() as ctx:
        m = dl.mod("model")
        dl.mod("collect").read_stories(m.db(ctx), [sid])
    assert not web.asked("127.0.0.1")


def test_add_source_detects_kinds(dl):
    m = dl.mod("model")
    assert m.detect("https://lemmy.world/feeds/c/selfhosted.xml?sort=Hot")[1] == "rss"
    assert m.detect("https://hnrss.org/newest?points=150")[1] == "rss"
    assert m.detect("https://github.com/ggml-org/llama.cpp") == ("https://github.com/ggml-org/llama.cpp/releases.atom", "github", "llama.cpp")
    assert m.detect("simonwillison.net/atom/everything/")[0] == "https://simonwillison.net/atom/everything/"
    import pytest
    for bad in ("", "javascript:alert(1)", "not a url", "ftp://x.example/feed"):
        with pytest.raises(ValueError):
            m.detect(bad)


def test_reddit_addresses_are_refused_with_a_clear_message(dl):
    """Reddit stopped serving RSS feeds (public and private) on 13/11/2026: no Reddit source can be added, and the
    person is told why, in the Sources form, from the palette and in an OPML import."""
    import pytest
    from html import unescape
    m = dl.mod("model")
    for value in ("https://www.reddit.com/r/selfhosted/top/.rss?t=day", "r/homelab", "reddit.com/r/LocalLLaMA",
                  "https://old.reddit.com/.json?feed=abc&user=x", "https://redd.it/abc123"):
        with pytest.raises(m.RedditGone):
            m.detect(value)
    assert m.detect("https://notreddit.com.example.org/feed")[1] == "rss"
    r = dl.post("/sources", {"url": "https://www.reddit.com/r/selfhosted/"})
    assert r.status_code == 400 and "Reddit ne propose plus de flux RSS depuis le 13/11/2026" in r.json()["error"]
    token = dl.headers()["X-CSRF-Token"]
    r = dl.client.post(APP + "/sources", data={"_csrf": token, "url": "r/selfhosted", "next": "/sources"})
    assert r.status_code == 200 and "Reddit ne propose plus de flux RSS depuis le 13/11/2026" in unescape(r.text)
    pal = dl.client.get("/api/palette?q=ajoute le flux r/selfhosted").json()["sections"][0]["rows"][0]
    assert "13/11/2026" in pal["title"]
    run = dl.client.post("/api/palette/run", json={"command": pal["command"], "text": pal.get("text", "")}, headers=dl.headers())
    assert "13/11/2026" in run.json()["message"]
    opml = (b'<opml version="2.0"><body><outline text="r" xmlUrl="https://www.reddit.com/r/selfhosted/.rss"/>'
            b'<outline text="ok" xmlUrl="https://news.example.org/feed.xml"/></body></opml>')
    r = dl.client.post(APP + "/sources/import", files={"file": ("x.opml", opml, "text/xml")}, headers=dl.headers())
    assert r.json()["added"] == 1 and r.json()["skipped"] == 1
    assert dl.conn().execute("SELECT COUNT(*) FROM feeds WHERE url LIKE '%reddit%'").fetchone()[0] == 0
    assert dl.mod("collect").KINDS.keys() == {"rss", "github"}
