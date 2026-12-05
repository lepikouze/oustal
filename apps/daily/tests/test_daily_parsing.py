"""Pure parts: feed parsing (RSS, Atom, RDF, malformed), addresses, the sanitiser against XSS, full-article
extraction, OPML, grouping and ranking determinism, the 20-item limit, the summary parser and the windows."""
from __future__ import annotations

import random
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from daily_kit import fixture, pure

feeds = pure("feeds")
text = pure("text")
extract = pure("extract")
rank = pure("rank")


def test_rss_two():
    f = feeds.parse(fixture("rss.xml"))
    assert f.kind == "rss" and f.title == "Le Quotidien du Homelab" and len(f.entries) == 3
    e = f.entries[0]
    assert e.title.startswith("Proxmox VE 9.2") and e.link.startswith("https://news.example.org/proxmox-9-2")
    assert e.author == "Alice" and e.published == datetime(2026, 11, 29, 7, 0, tzinfo=ZoneInfo("UTC")).timestamp()
    assert "<b>Proxmox</b>" in e.summary
    assert "Un long texte" in f.entries[1].content and f.entries[1].summary.startswith("Compose simplifie les profils &")


def test_atom_and_xhtml_content():
    f = feeds.parse(fixture("atom.xml"))
    assert f.kind == "atom" and f.link == "https://ai.example.net/"
    assert [e.link for e in f.entries] == ["https://ai.example.net/2026/proxmox-92/", "https://ai.example.net/2026/qwen4/"]
    assert f.entries[1].published == datetime(2026, 11, 29, 7, 0, tzinfo=ZoneInfo("UTC")).timestamp()
    assert "<em>Qwen</em>" in f.entries[1].content and "xmlns" not in f.entries[1].content


def test_rdf():
    raw = b"""<?xml version="1.0"?><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns="http://purl.org/rss/1.0/"
      xmlns:dc="http://purl.org/dc/elements/1.1/"><channel><title>RDF</title><link>https://rdf.example/</link></channel>
      <item><title>Un</title><link>https://rdf.example/1</link><dc:date>2026-11-28T10:00:00+01:00</dc:date></item></rdf:RDF>"""
    f = feeds.parse(raw)
    assert f.kind == "rdf" and f.entries[0].link == "https://rdf.example/1" and f.entries[0].published


def test_malformed_feed_still_gives_its_items():
    f = feeds.parse(fixture("malformed.xml"))
    assert f.kind == "loose"
    assert [e.title for e in f.entries] == ["Titre avec & esperluette nue", "Second élément"]
    assert f.entries[0].link == "https://broken.example.com/a?x=1&y=2" and f.entries[0].published


@pytest.mark.parametrize("raw", [b"", b"<html><body>Not found</body></html>", b"<?xml version='1.0'?><note>hi</note>", b"garbage"])
def test_not_a_feed(raw):
    with pytest.raises(feeds.FeedError):
        feeds.parse(raw)


def test_entity_expansion_is_refused():
    bomb = (b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">]>'
            b'<rss version="2.0"><channel><title>&lol2;</title><item><title>x</title><link>https://a.example/x</link></item></channel></rss>')
    f = feeds.parse(bomb)                 # the DOCTYPE is dropped: the undefined entity makes it a loose parse, no expansion
    assert "lollol" not in f.title and f.entries[0].link == "https://a.example/x"


def test_dates():
    assert feeds.parse_date("Sun, 29 Nov 2026 08:00:00 +0100") == feeds.parse_date("2026-11-29T07:00:00Z")
    assert feeds.parse_date("2026-11-29") and feeds.parse_date("nonsense") is None
    e = feeds.Entry(title="t", link="l", published=2_000_000_000.0)
    assert feeds.entry_time(e, now=1_900_000_000.0) == 1_900_000_000.0       # never in the future


def test_norm_url():
    assert text.norm_url("http://www.Example.org/a/?utm_source=x&b=2&a=1#frag") == "https://example.org/a?a=1&b=2"
    assert text.norm_url("https://example.org/a") == text.norm_url("http://example.org/a/")
    assert text.norm_url("https://example.org/a?fbclid=1&xtor=RSS") == "https://example.org/a"


XSS = ['<script>alert(1)</script>', '<img src=x onerror=alert(1)>', '<a href="javascript:alert(1)">x</a>',
       '<iframe src="https://evil"></iframe>', '<svg onload=alert(1)><script>alert(2)</script></svg>', '<p onmouseover="alert(1)">t</p>',
       '<a href="data:text/html,<script>alert(1)</script>">d</a>', '<style>body{}</style>', '<object data=x></object>',
       '<form action=x><input name=a></form>', '<math><mi xlink:href="javascript:alert(1)">m</mi></math>',
       '<a href=" javascript:alert(1)">s</a>', '<p style="background:url(javascript:alert(1))">s</p>', '<<script>script>alert(1)<</script>/script>']


@pytest.mark.parametrize("payload", XSS)
def test_sanitiser_drops_everything_active(payload):
    out = text.sanitize(payload + "<p>ok <a href='/rel'>lien</a></p>", base="https://site.example/a/")
    low = out.lower()
    for bad in ("<script", "onerror", "onload", "onmouseover", "javascript:", "<iframe", "<svg", "<style", "<object", "<form",
                "<input", "style=", "data:text", "<math", "<img"):
        assert bad not in low, (payload, out)
    assert '<a href="https://site.example/rel" rel="noopener noreferrer nofollow" target="_blank">lien</a>' in out


def test_sanitiser_keeps_structure():
    out = text.sanitize("<h1>T</h1><p>a<b>b</b><i>i</i></p><ul><li>1<li>2</ul><blockquote>q</blockquote><pre><code>x &lt; y</code></pre>")
    assert out == "<h2>T</h2><p>a<strong>b</strong><em>i</em></p><ul><li>1</li><li>2</li></ul><blockquote>q</blockquote><pre><code>x &lt; y</code></pre>"


def test_html_to_text():
    assert text.html_to_text("<p>a &amp; b</p><script>x</script><div>c</div>") == "a & b\nc"


def test_article_extraction_is_clean():
    html, plain = extract.extract(fixture("article.html").decode(), "https://news.example.org/proxmox-9-2")
    assert extract.is_full(plain)
    assert plain.startswith("Proxmox VE 9.2 sort") and "déplacer des disques" in plain and "grappes de plusieurs nœuds" in plain
    for noise in ("Accueil", "cookies", "Partager", "À lire aussi", "droits réservés", "window.evil", "color:red"):
        assert noise not in plain, noise
    low = html.lower()
    for bad in ("<script", "onclick", "onerror", "javascript:", "<iframe", "<img", "tracker.example"):
        assert bad not in low, bad
    assert '<a href="https://news.example.org/security"' in html


def test_extraction_of_nothing():
    assert extract.extract("", "") == ("", "")
    html, plain = extract.extract("<html><body><nav>menu</nav></body></html>", "")
    assert not extract.is_full(plain)


def test_ld_json_article_body_wins_when_longer():
    body = "Paragraphe un très long. " * 40 + "\n" + "Paragraphe deux, encore. " * 20
    page = ('<html><head><script type="application/ld+json">{"@type":"NewsArticle","articleBody":' + __import__("json").dumps(body) +
            '}</script></head><body><div class="paywall"><p>Abonnez-vous pour lire la suite de cet article passionnant, vraiment.</p></div></body></html>')
    html, plain = extract.extract(page, "")
    assert "Paragraphe deux" in plain and html.startswith("<p>")


# --- Grouping and ranking ------------------------------------------------------------------------------------------------------

ITEMS = [
    {"id": 1, "norm": "https://a.example/pve", "alt_norm": "", "title": "Proxmox VE 9.2 released with new storage manager", "published": 1000.0},
    {"id": 2, "norm": "https://b.example/x", "alt_norm": "", "title": "Proxmox VE 9.2 released: storage manager and more", "published": 1100.0},
    {"id": 3, "norm": "https://aggregator.example/1", "alt_norm": "https://a.example/pve", "title": "It is out!", "published": 1200.0},
    {"id": 4, "norm": "https://c.example/qwen", "alt_norm": "", "title": "Qwen 4 runs locally with llama.cpp", "published": 900.0},
    {"id": 5, "norm": "https://d.example/old", "alt_norm": "", "title": "Proxmox VE 9.2 released with new storage manager",
     "published": 1000.0 + 3 * 86400},
]


def test_grouping_is_deterministic():
    want = rank.cluster(ITEMS)
    assert sorted(want) == [[1, 2, 3], [4], [5]]                       # same link (an aggregator's entry), close titles; 3 days later: new
    same_feed = [dict(i, feed_id=1) for i in ITEMS[:2]]                       # one feed never covers a story twice
    assert sorted(rank.cluster(same_feed)) == [[1], [2]]
    for seed in range(20):
        shuffled = ITEMS[:]
        random.Random(seed).shuffle(shuffled)
        assert sorted(rank.cluster(shuffled)) == sorted(want)


def _person():
    p = rank.Person()
    p.topics = {1: {"name": "Homelab", "weight": 1.2, "keywords": ["proxmox", "docker"]}, 2: {"name": "IA", "weight": 1.0, "keywords": ["qwen"]}}
    p.sources = {10: {"id": 100, "name": "A", "weight": 1.0, "topic_id": 1}, 11: {"id": 101, "name": "B", "weight": 0.8, "topic_id": 1},
                 12: {"id": 102, "name": "C", "weight": 1.0, "topic_id": 2}}
    p.excluded = ["horoscope"]
    return p


def test_score_formula_and_exclusions():
    p = _person()
    now = 10_000.0
    one = rank.score(1, [{"feed_id": 10, "title": "Proxmox news", "extract": "", "published": now}], p, now)
    two = rank.score(2, [{"feed_id": 10, "title": "Proxmox news", "extract": "", "published": now},
                         {"feed_id": 11, "title": "Proxmox too", "extract": "", "published": now}], p, now)
    assert one.score == pytest.approx(min(1, (1.0 * 1.2 * 1.0 + 0.15) / 2), abs=1e-4) and one.topic_id == 1 and one.words == ["proxmox"]
    assert two.score > one.score and two.sources == 2
    old = rank.score(3, [{"feed_id": 10, "title": "Proxmox news", "extract": "", "published": now - 36 * 3600}], p, now)
    assert old.score < one.score
    assert rank.score(4, [{"feed_id": 10, "title": "Horoscope Proxmox", "extract": "", "published": now}], p, now) is None
    assert rank.score(5, [{"feed_id": 99, "title": "not mine", "extract": "", "published": now}], p, now) is None
    p.source_taste = {100: -3}
    assert rank.score(1, [{"feed_id": 10, "title": "Proxmox news", "extract": "", "published": now}], p, now).score < one.score


def test_selection_keeps_twenty_with_topic_balance_and_is_stable():
    scored = [rank.Scored(i, round(1 - i / 100, 3), 1 if i < 40 else 2, [], 1000.0 + i, 1) for i in range(60)]
    picked = rank.select(scored)
    assert len(picked) == 20
    assert sum(1 for s in picked if s.topic_id == 2) == 6                 # each topic up to 6 first, then the best fill up
    assert sum(1 for s in picked if s.topic_id == 1) == 14
    few = rank.select([rank.Scored(i, 1 - i / 100, 1, [], 1000.0, 1) for i in range(30)] + [rank.Scored(99, 0.01, 2, [], 1.0, 1)])
    assert len(few) == 20 and any(s.story_id == 99 for s in few)          # at least 2 (here 1) of a topic that has some
    again = rank.select(list(reversed(scored)))
    assert [s.story_id for s in again] == [s.story_id for s in picked]
    ties = [rank.Scored(i, 0.5, 1, [], 1000.0, 1) for i in (5, 3, 9)]
    assert [s.story_id for s in rank.select(ties)] == [3, 5, 9]


def test_proposals_from_votes():
    out = rank.proposals({100: (0, 3), 101: (3, 0), 102: (1, 2)}, {1: (5, 0)}, {100: 1.0, 101: 1.0, 102: 1.0}, {1: 1.0})
    assert ("source_down", 100, 0.6) in out and ("source_up", 101, 1.25) in out and ("topic_up", 1, 1.2) in out
    assert not any(t == 102 for _, t, _ in out)


def test_summary_parser():
    summary = pure("summary")
    s, p = summary.parse("SUMMARY: Deux sources [1][2] parlent de Proxmox.\nPOINTS:\n- Stockage revu\n- Sauvegardes plus rapides\n")
    assert s == "Deux sources [1][2] parlent de Proxmox." and p == ["Stockage revu", "Sauvegardes plus rapides"]
    s, p = summary.parse("Réponse libre sans format.")
    assert s == "Réponse libre sans format." and p == []


def test_windows():
    digest = pure("digest")
    tz = ZoneInfo("Europe/Paris")
    w = lambda h, m, d=30: digest.window(datetime(2026, 11, d, h, m, tzinfo=tz))[0]
    assert w(6, 44) == "2026-11-29-pm" and w(6, 45) == "2026-11-30-am" and w(17, 44) == "2026-11-30-am" and w(17, 45) == "2026-11-30-pm"
    assert w(23, 59) == "2026-11-30-pm"
    key, start = digest.window(datetime(2026, 11, 30, 9, 0, tzinfo=tz), "08:00", "20:30")
    assert key == "2026-11-30-am" and start.hour == 8
