"""The collection, shared by the household (job "collect", every 30 minutes, and at once after "Actualiser").

Each feed followed by at least one person is fetched once; an article is stored once (its normalised address is the
key) and remembers every feed it appeared in. New articles are grouped into stories, then the "urgent" notifications
go out.

Source kinds are pluggable: ``KINDS`` maps a kind ("rss", "github") to the function that fetches a feed of that kind
and the one that reads an article of it in full. Reddit is not one of them: it stopped serving RSS feeds (public and
private) on 13 November 2026; a source using its approved API, if one is ever granted, would be a new entry here.

Full reading happens later, only for the stories retained in a selection (``read_stories``)."""
from __future__ import annotations

import logging
import re
from urllib.parse import urlsplit

from . import clock, extract, feeds, fetch, model, rank
from . import text as text_mod

log = logging.getLogger("oustal.app.daily")

FEED_ACCEPT = "application/rss+xml, application/atom+xml, application/xml;q=0.9, text/xml;q=0.8, */*;q=0.5"
PER_FEED = 30
URGENT_PER_DAY = 4
URGENT_FRESH = 12 * 3600


def _clean_error(exc) -> str:
    """A short reason without addresses or secrets (a private feed address holds a token)."""
    msg = str(exc) if isinstance(exc, fetch.FetchError) else type(exc).__name__
    msg = re.sub(r"https?://\S+", "…", msg)
    return msg[:160]


def _mark(conn, feed_id, ok: bool, error="", entries=None, **extra):
    now = clock.ts()
    with conn:
        if ok:
            conn.execute("UPDATE feeds SET last_try = ?, last_ok = ?, fails = 0, error = '' WHERE id = ?", (now, now, feed_id))
            if entries is not None:
                conn.execute("UPDATE feeds SET entries = ? WHERE id = ?", (entries, feed_id))
        else:
            conn.execute("UPDATE feeds SET last_try = ?, last_error = ?, fails = fails + 1, error = ? WHERE id = ?",
                         (now, now, error[:200], feed_id))
        for k, v in extra.items():
            conn.execute(f"UPDATE feeds SET {k} = ? WHERE id = ?", (v, feed_id))


# --- Storing articles --------------------------------------------------------------------------------------------------------------

def store(conn, feed, entries, new_ids: list, kind=None):
    """Insert the entries of one feed (or link the articles already known to this feed). Returns the count added."""
    kind = kind or feed["kind"]
    now = clock.ts()
    added = 0
    repo = ""
    if kind == "github":
        parts = urlsplit(feed["url"]).path.strip("/").split("/")
        repo = parts[1] if len(parts) > 1 else ""
    for e in entries[:PER_FEED]:
        link = e.link
        if not link:
            continue
        norm = text_mod.norm_url(link)
        row = conn.execute("SELECT id FROM items WHERE norm = ?", (norm,)).fetchone()
        if row:
            with conn:
                conn.execute("INSERT OR IGNORE INTO item_feeds(item_id, feed_id) VALUES (?, ?)", (row["id"], feed["id"]))
            continue
        title = text_mod.clip(e.title, 300)
        raw = e.content or e.summary
        alt = ""
        plain = text_mod.html_to_text(raw)
        teaser = text_mod.html_to_text(e.summary) if (e.summary and e.content and kind == "rss") else plain
        if kind == "github" and repo and repo.lower() not in title.lower():
            title = f"{repo} {title}"
        feed_html = text_mod.sanitize(raw, base=link, limit=30000)
        with conn:
            cur = conn.execute(
                "INSERT INTO items(feed_id, norm, alt_norm, link, title, author, published, seen_at, extract, feed_html, body_text, read_state) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (feed["id"], norm, alt, link, title, e.author, feeds.entry_time(e, now), now, text_mod.clip(teaser or plain, 700), feed_html,
                 plain[:20000] if kind == "github" else "", ""))
            conn.execute("INSERT OR IGNORE INTO item_feeds(item_id, feed_id) VALUES (?, ?)", (cur.lastrowid, feed["id"]))
        new_ids.append(cur.lastrowid)
        added += 1
    return added


def fetch_feed(conn, feed, new_ids) -> int:
    try:
        ans = fetch.get(feed["url"], accept=FEED_ACCEPT, etag=feed["etag"], modified=feed["modified"])
    except fetch.FetchError as exc:
        _mark(conn, feed["id"], False, _clean_error(exc))
        return 0
    if ans.not_modified:
        _mark(conn, feed["id"], True)
        return 0
    try:
        parsed = feeds.parse(ans.content, base=ans.url)
    except feeds.FeedError as exc:
        _mark(conn, feed["id"], False, "not a feed: " + str(exc)[:80])
        return 0
    n = store(conn, feed, parsed.entries, new_ids)
    _mark(conn, feed["id"], True, entries=len(parsed.entries), etag=ans.headers.get("etag", "")[:200],
          modified=ans.headers.get("last-modified", "")[:100])
    if parsed.title and not feed["title"]:
        with conn:
            conn.execute("UPDATE feeds SET title = ?, site = ? WHERE id = ?", (text_mod.clip(parsed.title, 120), parsed.link[:300], feed["id"]))
    return n


# --- Grouping --------------------------------------------------------------------------------------------------------------------

def group(conn, item_ids) -> set:
    """Attach new articles to stories (created when none matches). Returns the ids of the stories created."""
    if not item_ids:
        return set()
    q = ",".join("?" * len(item_ids))
    items = [dict(r) for r in conn.execute(f"SELECT id, feed_id, norm, alt_norm, title, published, seen_at FROM items WHERE id IN ({q}) AND story_id IS NULL", item_ids)]
    if not items:
        return set()
    since = min(i["published"] for i in items) - rank.GROUP_SECONDS
    cands = {}
    for r in conn.execute("SELECT id, tokens, latest FROM stories WHERE latest >= ? ORDER BY id", (since,)):
        cands[r["id"]] = rank.Candidate(r["id"], set((r["tokens"] or "").split()), set(), r["latest"])
    if cands:
        cq = ",".join("?" * len(cands))
        for r in conn.execute(f"SELECT story_id, feed_id, norm, alt_norm FROM items WHERE story_id IN ({cq})", list(cands)):
            cands[r["story_id"]].links |= {x for x in (r["norm"], r["alt_norm"]) if x}
            cands[r["story_id"]].feeds.add(r["feed_id"])
    order = list(cands.values())
    created = set()
    with conn:
        for it in sorted(items, key=lambda x: (x["published"], x["norm"], x["id"])):
            tk = text_mod.tokens(it["title"])
            found = rank.find_story(it["norm"], it["alt_norm"], tk, it["published"], order, it["feed_id"])
            if found is None:
                cur = conn.execute("INSERT INTO stories(tokens, first_seen, latest) VALUES (?, ?, ?)",
                                   (" ".join(sorted(tk)), it["seen_at"], it["published"]))
                found = rank.Candidate(cur.lastrowid, set(), set(), it["published"])
                order.append(found)
                created.add(found.id)
            found.tokens |= tk
            found.links |= {x for x in (it["norm"], it["alt_norm"]) if x}
            found.feeds.add(it["feed_id"])
            found.latest = max(found.latest, it["published"])
            conn.execute("UPDATE items SET story_id = ? WHERE id = ?", (found.id, it["id"]))
            conn.execute("UPDATE stories SET tokens = ?, latest = MAX(latest, ?), first_seen = MIN(first_seen, ?) WHERE id = ?",
                         (" ".join(sorted(found.tokens))[:2000], it["published"], it["seen_at"], found.id))
    return created


# --- The job ---------------------------------------------------------------------------------------------------------------------

def run(ctx):
    """One collection for the household."""
    conn = model.db(ctx)
    now = clock.ts()
    rows = conn.execute("SELECT f.* FROM feeds f WHERE EXISTS (SELECT 1 FROM sources s WHERE s.feed_id = f.id AND s.active = 1) "
                        "ORDER BY f.id").fetchall()
    first = {r["id"] for r in rows if r["last_ok"] is None}
    new_ids: list[int] = []
    for f in rows:
        kind = KINDS.get(f["kind"])
        if kind is None:                                 # a kind this version cannot read (removed or not built yet)
            _mark(conn, f["id"], False, "unsupported source kind")
            continue
        try:
            kind["fetch"](conn, dict(f), new_ids)
        except Exception as exc:                         # one feed never stops the others
            log.warning("daily: feed %s failed: %s", f["id"], exc)
            _mark(conn, f["id"], False, type(exc).__name__)
    refresh = conn.execute("SELECT 1 FROM profiles WHERE refresh_asked IS NOT NULL LIMIT 1").fetchone() is not None
    created = group(conn, new_ids)
    try:
        notify_urgent(ctx, conn, created, first)
    except Exception:
        log.exception("daily: urgent notifications failed")
    model.set_state(conn, "last_collect", {"at": now, "added": len(new_ids), "took": round(clock.ts() - now, 1)})
    if refresh:
        ctx.run_job("digest")
    return len(new_ids)


# --- Full reading of the stories retained ----------------------------------------------------------------------------------------

def read_release(conn, item) -> str:
    """Release notes are whole in the feed: nothing to fetch."""
    feed_text = text_mod.html_to_text(item["feed_html"]) if item["feed_html"] else ""
    state = "full" if len(item["body_text"] or feed_text) >= 20 else "partial"
    with conn:
        conn.execute("UPDATE items SET read_state = ?, body_html = feed_html, body_text = ? WHERE id = ?",
                     (state, item["body_text"] or feed_text, item["id"]))
    return state


def read_article(conn, item) -> str:
    """Read one article in full when possible; returns its reading state (full / partial / failed)."""
    feed_text = text_mod.html_to_text(item["feed_html"]) if item["feed_html"] else ""
    link = item["link"]
    same_host = (urlsplit(link).hostname or "") == (urlsplit(item["url"]).hostname or "")
    html_, plain, state = "", "", "failed"
    if link and (same_host or not fetch.private_host(link)):
        try:
            ans = fetch.get(link, accept="text/html,application/xhtml+xml;q=0.9,*/*;q=0.5")
            if "html" in ans.headers.get("content-type", "text/html"):
                html_, plain = extract.extract(ans.text(), ans.url)
        except fetch.FetchError:
            pass
    if extract.is_full(plain):
        state = "full"
    elif extract.is_full(feed_text):
        html_, plain, state = item["feed_html"], feed_text, "full"
    else:
        if len(plain) < len(feed_text):
            html_, plain = item["feed_html"], feed_text
        state = "partial" if (plain or item["extract"]) else "failed"
    with conn:
        conn.execute("UPDATE items SET read_state = ?, body_html = ?, body_text = ? WHERE id = ?",
                     (state, html_ or "", (plain or "")[:20000], item["id"]))
    return state


def read_stories(conn, story_ids):
    """Read in full the articles of these stories not read yet (shared: each article once for the household)."""
    if not story_ids:
        return
    q = ",".join("?" * len(story_ids))
    items = conn.execute(f"SELECT i.*, f.kind, f.url FROM items i JOIN feeds f ON f.id = i.feed_id "
                         f"WHERE i.story_id IN ({q}) AND i.read_state = '' ORDER BY i.published DESC", list(story_ids)).fetchall()
    for it in items:
        try:
            kind = KINDS.get(it["kind"])
            if kind is None:
                continue
            kind["read"](conn, dict(it))
        except Exception as exc:
            log.warning("daily: reading item %s failed: %s", it["id"], exc)
            with conn:
                conn.execute("UPDATE items SET read_state = 'failed' WHERE id = ?", (it["id"],))


# The source kinds Daily can read (see the module's docstring).
KINDS = {
    "rss": {"fetch": fetch_feed, "read": read_article},
    "github": {"fetch": fetch_feed, "read": read_release},
}


# --- "Urgent" notifications ------------------------------------------------------------------------------------------------------

def strong_match(titles: list[str], from_topic: bool, keywords: list[str]) -> bool:
    """A story strongly matches the urgent topic when it comes from one of the topic's sources and names one of its
    keywords (any of them when the topic has none), or when it names two of its keywords from anywhere."""
    hay = text_mod.fold(" ".join(titles))
    hits = {w for w in keywords if w and re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", hay)}
    return (from_topic and (not keywords or bool(hits))) or len(hits) >= 2


def notify_urgent(ctx, conn, created: set, first_fetch: set):
    if not created:
        return 0
    now = clock.ts()
    sent = 0
    q = ",".join("?" * len(created))
    items = [dict(r) for r in conn.execute(
        f"SELECT i.story_id, i.title, i.published, f.feed_id FROM items i JOIN item_feeds f ON f.item_id = i.id "
        f"WHERE i.story_id IN ({q}) ORDER BY i.story_id", list(created))]
    for prof in conn.execute("SELECT * FROM profiles WHERE urgent_topic_id IS NOT NULL").fetchall():
        uid = prof["owner_id"]
        topic = conn.execute("SELECT * FROM topics WHERE id = ? AND owner_id = ?", (prof["urgent_topic_id"], uid)).fetchone()
        if not topic:
            continue
        keywords = [text_mod.fold(w) for w in model.words(topic["keywords"])]
        srcs = {r["feed_id"]: r["topic_id"] for r in conn.execute("SELECT feed_id, topic_id FROM sources WHERE owner_id = ? AND active = 1", (uid,))}
        budget = URGENT_PER_DAY - conn.execute("SELECT COUNT(*) FROM notified WHERE owner_id = ? AND sent_at >= ?", (uid, now - 86400)).fetchone()[0]
        by_story = {}
        for it in items:
            if it["feed_id"] in srcs and it["feed_id"] not in first_fetch and now - it["published"] <= URGENT_FRESH:
                by_story.setdefault(it["story_id"], []).append(it)
        uctx = None
        for sid in sorted(by_story, key=lambda s: -max(i["published"] for i in by_story[s])):
            if budget <= 0:
                break
            its = by_story[sid]
            if not strong_match([i["title"] for i in its], any(srcs[i["feed_id"]] == topic["id"] for i in its), keywords):
                continue
            with conn:
                cur = conn.execute("INSERT OR IGNORE INTO notified(owner_id, story_id, sent_at) VALUES (?,?,?)", (uid, sid, now))
            if cur.rowcount != 1:
                continue
            uctx = uctx or ctx.for_user(uid)
            if uctx is None:
                break
            uctx.notify(uctx.t("daily.urgent.title", topic=topic["name"]), text_mod.clip(its[0]["title"], 200), f"/s/{sid}")
            budget -= 1
            sent += 1
    return sent


# --- Retention ---------------------------------------------------------------------------------------------------------------------

def purge(ctx):
    """Job "purge": articles seen more than 60 days ago go, unless their story is saved or tagged by someone."""
    conn = model.db(ctx)
    cutoff = clock.ts() - model.RETENTION_DAYS * 86400
    keep = "(SELECT story_id FROM marks WHERE saved IS NOT NULL UNION SELECT story_id FROM story_tags)"
    with conn:
        n = conn.execute(f"DELETE FROM items WHERE seen_at < ? AND (story_id IS NULL OR story_id NOT IN {keep})", (cutoff,)).rowcount
        conn.execute("DELETE FROM item_feeds WHERE item_id NOT IN (SELECT id FROM items)")
        gone = "(SELECT id FROM stories WHERE id NOT IN (SELECT story_id FROM items WHERE story_id IS NOT NULL))"
        for table in ("marks", "selections", "notified", "story_tags"):
            conn.execute(f"DELETE FROM {table} WHERE story_id IN {gone}")
        conn.execute(f"DELETE FROM stories WHERE id IN {gone}")
        conn.execute("DELETE FROM digests WHERE created_at < ?", (cutoff,))
        conn.execute("DELETE FROM feeds WHERE id NOT IN (SELECT feed_id FROM sources) AND id NOT IN (SELECT feed_id FROM items) "
                     "AND id NOT IN (SELECT feed_id FROM item_feeds)")
    return n
