"""Daily's data. Feeds, items and stories are shared by the household; everything else belongs to one person and every
function here takes that person's id and only returns what they may see. A story is visible to someone when one of
their active sources carries it, or when they saved or tagged it."""
from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

from . import clock, rank, starter
from . import text as text_mod

PERIODS = {"24h": 86400, "3d": 3 * 86400, "7d": 7 * 86400, "30d": 30 * 86400, "all": 0}
DEFAULT_PERIOD = "3d"
RETENTION_DAYS = 60
COLORS = 8


class NotFound(Exception):
    pass


def db(ctx):
    """The app's connection, with ``fold()`` (lower case without accents) for searches."""
    conn = ctx.db
    if not getattr(ctx, "_daily_fold", False):
        conn.create_function("fold", 1, lambda s: text_mod.fold(s or ""), deterministic=True)
        try:
            ctx._daily_fold = True
        except AttributeError:
            pass
    return conn


def get_state(conn, key, default=None):
    row = conn.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def set_state(conn, key, value):
    with conn:
        conn.execute("INSERT INTO state(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                     (key, json.dumps(value)))


# --- Addresses --------------------------------------------------------------------------------------------------------------

_REDDIT = re.compile(r"^(?:https?://)?(?:[\w-]+\.)?reddit\.com(?:[/?#:]|$)|^/?r/[A-Za-z0-9_]{2,40}/?$|^(?:https?://)?redd\.it/", re.I)
_GH = re.compile(r"^https?://(?:www\.)?github\.com/([\w.-]+)/([\w.-]+)(?:/releases(?:\.atom)?|/tags(?:\.atom)?)?/?$", re.I)


class RedditGone(ValueError):
    """Reddit stopped serving RSS feeds (public and private) on 13 November 2026: a reddit.com address is refused with
    a message of its own. A future source kind using Reddit's approved API would register in ``collect.KINDS``."""


def detect(value: str) -> tuple[str, str, str]:
    """(address, kind, a name) for what a person typed: "github.com/owner/repo" (its releases), or any http(s) feed
    address (RSS / Atom: blogs, news sites, hnrss.org, Lemmy communities…). Raises RedditGone for a Reddit address,
    ValueError for anything else unusable."""
    value = (value or "").strip()
    if _REDDIT.search(value):
        raise RedditGone("reddit")
    if not re.match(r"^https?://", value, re.I) and re.match(r"^[\w.-]+\.[a-z]{2,}(/|$)", value, re.I):
        value = "https://" + value
    if not text_mod.safe_http(value):
        raise ValueError("bad address")
    g = _GH.match(value)
    if g and g.group(2).lower() not in ("releases",):
        repo = g.group(2).removesuffix(".git")
        return f"https://github.com/{g.group(1)}/{repo}/releases.atom", "github", repo
    if re.search(r"codeberg\.org/[\w.-]+/[\w.-]+/releases\.rss$", value, re.I):
        return value, "github", value.rstrip("/").split("/")[-2]
    host = (urlsplit(value).hostname or "").removeprefix("www.")
    return value, "rss", host


# --- Feeds and sources --------------------------------------------------------------------------------------------------------

def ensure_feed(conn, url: str, kind: str) -> int:
    norm = text_mod.norm_url(url)
    row = conn.execute("SELECT id FROM feeds WHERE norm = ?", (norm,)).fetchone()
    if row:
        return row["id"]
    with conn:
        cur = conn.execute("INSERT INTO feeds(url, norm, kind, created_at) VALUES (?, ?, ?, ?)", (url, norm, kind, clock.ts()))
    return cur.lastrowid


def add_source(conn, uid: int, value: str, name: str = "", topic_id=None, weight: float = 1.0, active: int = 1):
    """Follow a feed (created once for the household). Returns (source id, created). Raises ValueError."""
    url, kind, guess = detect(value)
    feed_id = ensure_feed(conn, url, kind)
    if topic_id is not None and not conn.execute("SELECT 1 FROM topics WHERE id = ? AND owner_id = ?", (topic_id, uid)).fetchone():
        topic_id = None
    row = conn.execute("SELECT id, active FROM sources WHERE owner_id = ? AND feed_id = ?", (uid, feed_id)).fetchone()
    if row:
        if not row["active"] and active:
            with conn:
                conn.execute("UPDATE sources SET active = 1 WHERE id = ?", (row["id"],))
        return row["id"], False
    ensure_profile(conn, uid)
    with conn:
        cur = conn.execute("INSERT INTO sources(owner_id, feed_id, name, topic_id, weight, active, created_at) VALUES (?,?,?,?,?,?,?)",
                           (uid, feed_id, (name or "").strip()[:80], topic_id, clamp_weight(weight), int(bool(active)), clock.ts()))
    return cur.lastrowid, True


def clamp_weight(value, lo=0.0, hi=3.0) -> float:
    try:
        v = float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return 1.0
    return round(max(lo, min(hi, v)), 2)


def health(feed, now=None) -> str:
    """ok | warn | down | unknown (never tried). down: the last try failed; warn: a failure in the last day, or
    nothing received for 3 days."""
    now = now or clock.ts()
    ok, err = feed["last_ok"], feed["last_error"]
    if not ok and not err:
        return "unknown"
    if err and (not ok or err > ok):
        return "down"
    if (err and now - err < 86400) or (ok and now - ok > 3 * 86400):
        return "warn"
    return "ok"


def source_name(row) -> str:
    return (row["name"] or "").strip() or (row["ftitle"] or "").strip() or (urlsplit(row["url"]).hostname or "?").removeprefix("www.")


def sources(conn, uid: int) -> list[dict]:
    rows = conn.execute(
        "SELECT s.*, f.url, f.kind, f.title AS ftitle, f.last_ok, f.last_error, f.last_try, f.error, f.entries, f.fails "
        "FROM sources s JOIN feeds f ON f.id = s.feed_id WHERE s.owner_id = ? ORDER BY lower(COALESCE(NULLIF(s.name, ''), f.title, f.url))",
        (uid,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["display"] = source_name(r)
        d["health"] = health(r)
        d["color"] = r["feed_id"] % COLORS
        out.append(d)
    return out


def get_source(conn, uid: int, sid) -> dict:
    row = conn.execute("SELECT s.*, f.url, f.kind, f.title AS ftitle FROM sources s JOIN feeds f ON f.id = s.feed_id "
                       "WHERE s.id = ? AND s.owner_id = ?", (_int(sid), uid)).fetchone()
    if not row:
        raise NotFound()
    return dict(row)


def update_source(conn, uid, sid, name=None, topic_id="keep", weight=None, active=None):
    get_source(conn, uid, sid)
    sets, args = [], []
    if name is not None:
        sets.append("name = ?"); args.append(str(name).strip()[:80])
    if topic_id != "keep":
        tid = _int(topic_id) if topic_id not in (None, "") else None
        if tid is not None and not conn.execute("SELECT 1 FROM topics WHERE id = ? AND owner_id = ?", (tid, uid)).fetchone():
            tid = None
        sets.append("topic_id = ?"); args.append(tid)
    if weight is not None:
        sets.append("weight = ?"); args.append(clamp_weight(weight))
    if active is not None:
        sets.append("active = ?"); args.append(int(bool(active)))
    if sets:
        with conn:
            conn.execute(f"UPDATE sources SET {', '.join(sets)} WHERE id = ? AND owner_id = ?", (*args, _int(sid), uid))


def delete_source(conn, uid, sid):
    get_source(conn, uid, sid)
    with conn:
        conn.execute("DELETE FROM sources WHERE id = ? AND owner_id = ?", (_int(sid), uid))


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return -1


# --- Topics and profile ----------------------------------------------------------------------------------------------------

def ensure_profile(conn, uid: int) -> dict:
    row = conn.execute("SELECT * FROM profiles WHERE owner_id = ?", (uid,)).fetchone()
    if row:
        return dict(row)
    with conn:
        conn.execute("INSERT OR IGNORE INTO profiles(owner_id, created_at) VALUES (?, ?)", (uid, clock.ts()))
    return dict(conn.execute("SELECT * FROM profiles WHERE owner_id = ?", (uid,)).fetchone())


def profile(conn, uid: int) -> dict:
    row = conn.execute("SELECT * FROM profiles WHERE owner_id = ?", (uid,)).fetchone()
    return dict(row) if row else {"owner_id": uid, "excluded": "", "morning": "06:45", "evening": "17:45", "urgent_topic_id": None,
                                  "refresh_asked": None}


CLOCK_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def update_profile(conn, uid, **fields):
    ensure_profile(conn, uid)
    allowed = {"excluded", "morning", "evening", "urgent_topic_id", "refresh_asked"}
    sets = {k: v for k, v in fields.items() if k in allowed}
    if "urgent_topic_id" in sets and sets["urgent_topic_id"] is not None:
        if not conn.execute("SELECT 1 FROM topics WHERE id = ? AND owner_id = ?", (sets["urgent_topic_id"], uid)).fetchone():
            sets["urgent_topic_id"] = None
    if sets:
        with conn:
            conn.execute(f"UPDATE profiles SET {', '.join(k + ' = ?' for k in sets)} WHERE owner_id = ?", (*sets.values(), uid))


def words(value: str) -> list[str]:
    return [w.strip() for w in re.split(r"[,;\n]", value or "") if w.strip()]


def topics(conn, uid: int) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM topics WHERE owner_id = ? ORDER BY position, id", (uid,)).fetchall()]


def add_topic(conn, uid, name, weight=1.0, keywords="") -> int:
    name = (name or "").strip()[:40]
    if not name:
        raise ValueError("name")
    row = conn.execute("SELECT id FROM topics WHERE owner_id = ? AND lower(name) = lower(?)", (uid, name)).fetchone()
    if row:
        return row["id"]
    ensure_profile(conn, uid)
    pos = conn.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM topics WHERE owner_id = ?", (uid,)).fetchone()[0]
    with conn:
        cur = conn.execute("INSERT INTO topics(owner_id, name, weight, keywords, position, created_at) VALUES (?,?,?,?,?,?)",
                           (uid, name, clamp_weight(weight), ", ".join(words(keywords))[:600], pos, clock.ts()))
    return cur.lastrowid


def get_topic(conn, uid, tid) -> dict:
    row = conn.execute("SELECT * FROM topics WHERE id = ? AND owner_id = ?", (_int(tid), uid)).fetchone()
    if not row:
        raise NotFound()
    return dict(row)


def update_topic(conn, uid, tid, name=None, weight=None, keywords=None):
    get_topic(conn, uid, tid)
    sets, args = [], []
    if name is not None and name.strip():
        sets.append("name = ?"); args.append(name.strip()[:40])
    if weight is not None:
        sets.append("weight = ?"); args.append(clamp_weight(weight))
    if keywords is not None:
        sets.append("keywords = ?"); args.append(", ".join(words(keywords))[:600])
    if sets:
        with conn:
            conn.execute(f"UPDATE topics SET {', '.join(sets)} WHERE id = ? AND owner_id = ?", (*args, _int(tid), uid))


def delete_topic(conn, uid, tid):
    get_topic(conn, uid, tid)
    with conn:
        conn.execute("UPDATE sources SET topic_id = NULL WHERE topic_id = ? AND owner_id = ?", (_int(tid), uid))
        conn.execute("UPDATE profiles SET urgent_topic_id = NULL WHERE urgent_topic_id = ? AND owner_id = ?", (_int(tid), uid))
        conn.execute("DELETE FROM topics WHERE id = ? AND owner_id = ?", (_int(tid), uid))


def started(conn, uid) -> bool:
    return bool(conn.execute("SELECT 1 FROM sources WHERE owner_id = ? UNION SELECT 1 FROM topics WHERE owner_id = ? LIMIT 1",
                             (uid, uid)).fetchone())


def apply_starter(conn, uid, lang="fr") -> int:
    """The suggested topics and sources (``starter``), added to an empty profile. Returns the sources added."""
    ids = {}
    for key, fr, en, weight, kw in starter.TOPICS:
        ids[key] = add_topic(conn, uid, fr if lang == "fr" else en, weight, kw)
    n = 0
    for url, name, key, weight in starter.SOURCES:
        _, created = add_source(conn, uid, url, name, ids.get(key), weight)
        n += int(created)
    if not profile(conn, uid).get("excluded"):
        update_profile(conn, uid, excluded=starter.EXCLUDED)
    return n


def person(conn, uid: int, now=None) -> rank.Person:
    """What the ranking needs about one person: topics, active sources by feed, excluded words, taste."""
    now = now or clock.ts()
    p = rank.Person()
    for t in topics(conn, uid):
        p.topics[t["id"]] = {"name": t["name"], "weight": t["weight"], "keywords": [text_mod.fold(w) for w in words(t["keywords"])]}
    for s in conn.execute("SELECT * FROM sources WHERE owner_id = ? AND active = 1", (uid,)).fetchall():
        p.sources[s["feed_id"]] = {"id": s["id"], "name": s["name"], "weight": s["weight"], "topic_id": s["topic_id"]}
    p.excluded = [text_mod.fold(w) for w in words(profile(conn, uid).get("excluded", ""))]
    for sid, tid, net in _votes(conn, uid, now - RETENTION_DAYS * 86400):
        p.source_taste[sid] = p.source_taste.get(sid, 0) + net
        if tid:
            p.topic_taste[tid] = p.topic_taste.get(tid, 0) + net
    return p


def _votes(conn, uid, since):
    """(source id, topic id, reaction) for each of the person's reactions since ``since``, once per source of theirs
    that carried the story."""
    rows_ = conn.execute(
        "SELECT DISTINCT s.id, s.topic_id, m.reaction, m.story_id FROM marks m JOIN items i ON i.story_id = m.story_id "
        "JOIN item_feeds f ON f.item_id = i.id JOIN sources s ON s.feed_id = f.feed_id AND s.owner_id = m.owner_id "
        "WHERE m.owner_id = ? AND m.reaction != 0 AND m.reacted_at >= ?", (uid, since)).fetchall()
    return [(r[0], r[1], r[2]) for r in rows_]


# --- Stories as one person sees them -------------------------------------------------------------------------------------------

VISIBLE = ("(EXISTS (SELECT 1 FROM items vi JOIN item_feeds vf ON vf.item_id = vi.id JOIN sources vs ON vs.feed_id = vf.feed_id "
           "WHERE vi.story_id = st.id AND vs.owner_id = :uid AND vs.active = 1) "
           "OR EXISTS (SELECT 1 FROM marks vm WHERE vm.story_id = st.id AND vm.owner_id = :uid AND vm.saved IS NOT NULL) "
           "OR EXISTS (SELECT 1 FROM story_tags vt WHERE vt.story_id = st.id AND vt.owner_id = :uid))")


def visible(conn, uid, story_id) -> bool:
    return bool(conn.execute(f"SELECT 1 FROM stories st WHERE st.id = :sid AND {VISIBLE}", {"sid": _int(story_id), "uid": uid}).fetchone())


def check(conn, uid, story_id) -> int:
    sid = _int(story_id)
    if not visible(conn, uid, sid):
        raise NotFound()
    return sid


def story_items(conn, story_ids) -> dict:
    """story id -> [{"feed_id", "title", "extract", "published", ...}] (one entry per feed an article appeared in)."""
    out = {}
    ids = list(story_ids)
    for chunk in range(0, len(ids), 500):
        part = ids[chunk:chunk + 500]
        q = ",".join("?" * len(part))
        for r in conn.execute(f"SELECT i.id, i.story_id, i.title, i.extract, i.published, f.feed_id FROM items i "
                              f"JOIN item_feeds f ON f.item_id = i.id WHERE i.story_id IN ({q})", part).fetchall():
            out.setdefault(r["story_id"], []).append(dict(r))
    return out


def rows(conn, uid: int, story_ids: list[int], tags_by_id=None) -> list[dict]:
    """What a list row and the reader need for each story, in the order given: lead article, the person's sources
    carrying it (the "angles"), their marks, the summary. Stories the person may not see are skipped."""
    if not story_ids:
        return []
    q = ",".join("?" * len(story_ids))
    stories = {r["id"]: dict(r) for r in conn.execute(f"SELECT * FROM stories WHERE id IN ({q})", story_ids).fetchall()}
    marks = {r["story_id"]: dict(r) for r in conn.execute(f"SELECT * FROM marks WHERE owner_id = ? AND story_id IN ({q})",
                                                          (uid, *story_ids)).fetchall()}
    tagged = {}
    for r in conn.execute(f"SELECT story_id, tag_id FROM story_tags WHERE owner_id = ? AND story_id IN ({q})", (uid, *story_ids)).fetchall():
        tagged.setdefault(r["story_id"], []).append(r["tag_id"])
    items = {}
    for r in conn.execute(
            f"SELECT i.*, f.feed_id AS via, fd.kind, fd.title AS ftitle, fd.url, s.id AS sid, s.name, s.topic_id, s.weight "
            f"FROM items i JOIN item_feeds f ON f.item_id = i.id JOIN feeds fd ON fd.id = f.feed_id "
            f"LEFT JOIN sources s ON s.feed_id = f.feed_id AND s.owner_id = ? AND s.active = 1 "
            f"WHERE i.story_id IN ({q}) ORDER BY i.published, i.id", (uid, *story_ids)).fetchall():
        items.setdefault(r["story_id"], []).append(dict(r))
    out = []
    for sid in story_ids:
        st = stories.get(sid)
        all_items = items.get(sid, [])
        if st is None or not all_items:
            continue
        mine = [i for i in all_items if i["sid"] is not None]
        m = marks.get(sid, {})
        if not mine and not (m.get("saved") or tagged.get(sid)):
            continue
        seen, angles = set(), []
        for i in (mine or all_items):
            if i["id"] in seen:
                continue
            seen.add(i["id"])
            i["source"] = source_name(i)
            i["color"] = i["via"] % COLORS
            angles.append(i)
        lead = angles[0]
        try:
            points = json.loads(st["points"] or "[]")
        except ValueError:
            points = []
        out.append({
            "id": sid, "title": lead["title"], "link": lead["link"], "source": lead["source"], "initial": (lead["source"][:1] or "?").upper(),
            "color": lead["color"], "kind": lead["kind"], "published": max(i["published"] for i in angles),
            "extract": lead["extract"], "angles": angles, "n_sources": len({i["via"] for i in angles}),
            "read": bool(m.get("read")), "saved": bool(m.get("saved")), "reaction": m.get("reaction", 0) or 0,
            "tags": tagged.get(sid, []), "summary": st["summary"], "points": points if isinstance(points, list) else [],
            "summary_full": bool(st["summary_full"]), "summarized": bool(st["summary"]),
            "topic_id": next((i["topic_id"] for i in mine if i["topic_id"]), None),
            "full": all(i["read_state"] == "full" for i in angles),
        })
    return out


def list_ids(conn, uid, period=DEFAULT_PERIOD, unread=False, topic=None, source=None, tag=None, query="", saved=False,
             limit=100, offset=0, seconds=None) -> list[int]:
    args = {"uid": uid, "limit": int(limit), "offset": int(offset)}
    where = [VISIBLE]
    secs = seconds if seconds is not None else PERIODS.get(period, PERIODS[DEFAULT_PERIOD])
    if secs and not saved:
        where.append("st.latest >= :since")
        args["since"] = clock.ts() - secs
    if unread:
        where.append("NOT EXISTS (SELECT 1 FROM marks m WHERE m.story_id = st.id AND m.owner_id = :uid AND m.read = 1)")
    if saved:
        where.append("EXISTS (SELECT 1 FROM marks m WHERE m.story_id = st.id AND m.owner_id = :uid AND m.saved IS NOT NULL)")
    if topic is not None or source is not None:
        cond = ["fs.owner_id = :uid", "fs.active = 1"]
        if topic is not None:
            cond.append("fs.topic_id = :topic"); args["topic"] = _int(topic)
        if source is not None:
            cond.append("fs.id = :source"); args["source"] = _int(source)
        where.append("EXISTS (SELECT 1 FROM items fi JOIN item_feeds ff ON ff.item_id = fi.id JOIN sources fs ON fs.feed_id = ff.feed_id "
                     f"WHERE fi.story_id = st.id AND {' AND '.join(cond)})")
    if tag is not None:
        where.append("EXISTS (SELECT 1 FROM story_tags t WHERE t.story_id = st.id AND t.owner_id = :uid AND t.tag_id = :tag)")
        args["tag"] = _int(tag)
    terms = text_mod.fold(query).split()[:6]
    for n, w in enumerate(terms):
        where.append(f"EXISTS (SELECT 1 FROM items qi WHERE qi.story_id = st.id AND (fold(qi.title) LIKE :q{n} OR fold(qi.extract) LIKE :q{n}))")
        args[f"q{n}"] = f"%{w}%"
    order = "(SELECT MAX(m.saved) FROM marks m WHERE m.story_id = st.id AND m.owner_id = :uid) DESC" if saved else "st.latest DESC"
    sql = f"SELECT st.id FROM stories st WHERE {' AND '.join(where)} ORDER BY {order}, st.id DESC LIMIT :limit OFFSET :offset"
    return [r["id"] for r in conn.execute(sql, args).fetchall()]


def counts(conn, uid, period=DEFAULT_PERIOD) -> dict:
    """Unread stories per source id, per topic id (None: no topic) and in all, over the period."""
    secs = PERIODS.get(period, PERIODS[DEFAULT_PERIOD])
    since = clock.ts() - secs if secs else 0
    base = ("FROM sources s JOIN item_feeds f ON f.feed_id = s.feed_id JOIN items i ON i.id = f.item_id "
            "JOIN stories st ON st.id = i.story_id LEFT JOIN marks m ON m.story_id = st.id AND m.owner_id = s.owner_id "
            "WHERE s.owner_id = ? AND s.active = 1 AND st.latest >= ? AND COALESCE(m.read, 0) = 0")
    by_source = {r[0]: r[1] for r in conn.execute(f"SELECT s.id, COUNT(DISTINCT st.id) {base} GROUP BY s.id", (uid, since))}
    by_topic = {r[0]: r[1] for r in conn.execute(f"SELECT s.topic_id, COUNT(DISTINCT st.id) {base} GROUP BY s.topic_id", (uid, since))}
    total = conn.execute(f"SELECT COUNT(DISTINCT st.id) {base}", (uid, since)).fetchone()[0]
    return {"source": by_source, "topic": by_topic, "total": total}


# --- Marks ---------------------------------------------------------------------------------------------------------------------

def mark(conn, uid, story_id, read=None, saved=None, reaction=None) -> dict:
    sid = check(conn, uid, story_id)
    now = clock.ts()
    with conn:
        conn.execute("INSERT OR IGNORE INTO marks(owner_id, story_id) VALUES (?, ?)", (uid, sid))
        if read is not None:
            conn.execute("UPDATE marks SET read = ? WHERE owner_id = ? AND story_id = ?", (int(bool(read)), uid, sid))
        if saved is not None:
            conn.execute("UPDATE marks SET saved = ? WHERE owner_id = ? AND story_id = ?", (now if saved else None, uid, sid))
        if reaction is not None:
            r = max(-1, min(1, int(reaction)))
            conn.execute("UPDATE marks SET reaction = ?, reacted_at = ? WHERE owner_id = ? AND story_id = ?",
                         (r, now if r else None, uid, sid))
    if reaction is not None:
        refresh_proposals(conn, uid)
    return dict(conn.execute("SELECT * FROM marks WHERE owner_id = ? AND story_id = ?", (uid, sid)).fetchone())


def set_tags(conn, uid, story_id, tag_ids):
    sid = check(conn, uid, story_id)
    with conn:
        conn.execute("DELETE FROM story_tags WHERE owner_id = ? AND story_id = ?", (uid, sid))
        for t in sorted({int(x) for x in tag_ids}):
            conn.execute("INSERT OR IGNORE INTO story_tags(owner_id, story_id, tag_id) VALUES (?,?,?)", (uid, sid, t))


# --- Proposals from reactions ----------------------------------------------------------------------------------------------------

def refresh_proposals(conn, uid):
    since = clock.ts() - 30 * 86400
    src_votes, topic_votes = {}, {}
    for sid, tid, r in _votes(conn, uid, since):
        up, down = src_votes.get(sid, (0, 0))
        src_votes[sid] = (up + (r > 0), down + (r < 0))
        if tid:
            up, down = topic_votes.get(tid, (0, 0))
            topic_votes[tid] = (up + (r > 0), down + (r < 0))
    srcs = {r["id"]: r["weight"] for r in conn.execute("SELECT id, weight FROM sources WHERE owner_id = ?", (uid,))}
    tops = {r["id"]: r["weight"] for r in conn.execute("SELECT id, weight FROM topics WHERE owner_id = ?", (uid,))}
    for kind, target, value in rank.proposals(src_votes, topic_votes, srcs, tops):
        known = conn.execute("SELECT 1 FROM proposals WHERE owner_id = ? AND kind = ? AND target_id = ? AND (state = 'open' OR created_at >= ?)",
                             (uid, kind, target, since)).fetchone()
        if not known:
            with conn:
                conn.execute("INSERT INTO proposals(owner_id, kind, target_id, value, created_at) VALUES (?,?,?,?,?)",
                             (uid, kind, target, value, clock.ts()))


def proposals(conn, uid) -> list[dict]:
    out = []
    for p in conn.execute("SELECT * FROM proposals WHERE owner_id = ? AND state = 'open' ORDER BY id", (uid,)).fetchall():
        p = dict(p)
        if p["kind"].startswith("source"):
            row = conn.execute("SELECT s.*, f.title AS ftitle, f.url FROM sources s JOIN feeds f ON f.id = s.feed_id WHERE s.id = ? AND s.owner_id = ?",
                               (p["target_id"], uid)).fetchone()
            if not row:
                continue
            p["name"], p["current"] = source_name(row), row["weight"]
        else:
            row = conn.execute("SELECT * FROM topics WHERE id = ? AND owner_id = ?", (p["target_id"], uid)).fetchone()
            if not row:
                continue
            p["name"], p["current"] = row["name"], row["weight"]
        out.append(p)
    return out


def decide_proposal(conn, uid, pid, apply: bool):
    p = conn.execute("SELECT * FROM proposals WHERE id = ? AND owner_id = ? AND state = 'open'", (_int(pid), uid)).fetchone()
    if not p:
        raise NotFound()
    if apply:
        if p["kind"].startswith("source"):
            update_source(conn, uid, p["target_id"], weight=p["value"])
        else:
            update_topic(conn, uid, p["target_id"], weight=p["value"])
    with conn:
        conn.execute("UPDATE proposals SET state = ? WHERE id = ?", ("applied" if apply else "dismissed", p["id"]))


# --- Selections and digests -------------------------------------------------------------------------------------------------------

def selection(conn, uid, window) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM selections WHERE owner_id = ? AND window = ? ORDER BY rank", (uid, window))]


def latest_window(conn, uid) -> str | None:
    row = conn.execute("SELECT window FROM digests WHERE owner_id = ? ORDER BY created_at DESC LIMIT 1", (uid,)).fetchone()
    return row["window"] if row else None


def digest(conn, uid, window) -> dict | None:
    row = conn.execute("SELECT * FROM digests WHERE owner_id = ? AND window = ?", (uid, window)).fetchone()
    if not row:
        return None
    d = dict(row)
    try:
        d["bullets"] = json.loads(d["bullets"] or "[]")
    except ValueError:
        d["bullets"] = []
    return d
