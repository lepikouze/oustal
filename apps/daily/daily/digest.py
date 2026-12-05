"""Summary windows and "À la une" (job "digest", every 5 minutes).

Each person has two windows a day: the morning one from their morning time (06:45 by default) and the evening one from
their evening time (17:45). When a window starts (or the first run inside it, after a restart) the person's stories
are ranked, the 20 best become "À la une", their articles are read in full, summarised, and the digest is written —
once per window. "Actualiser" asks for the same work again, after a collection."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta

from . import clock, collect, model, rank, summary

log = logging.getLogger("oustal.app.daily")


def _hm(value, default):
    v = value if model.CLOCK_RE.match(str(value or "")) else default
    h, m = v.split(":")
    return int(h), int(m)


def window(local: datetime, morning="06:45", evening="17:45") -> tuple[str, datetime]:
    """(key, start) of the window ``local`` (an aware datetime) is in: ``2026-11-30-am`` from the morning time,
    ``2026-11-30-pm`` from the evening time until the next morning."""
    mh, mm = _hm(morning, "06:45")
    eh, em = _hm(evening, "17:45")
    m = local.replace(hour=mh, minute=mm, second=0, microsecond=0)
    e = local.replace(hour=eh, minute=em, second=0, microsecond=0)
    if e <= m:
        e = m + timedelta(hours=11)
    if local >= e:
        return f"{local.date().isoformat()}-pm", e
    if local >= m:
        return f"{local.date().isoformat()}-am", m
    prev = local - timedelta(days=1)
    pe = prev.replace(hour=eh, minute=em, second=0, microsecond=0)
    return f"{prev.date().isoformat()}-pm", pe


def candidates(conn, uid, since: float, exclude=()) -> list[int]:
    rows = conn.execute(
        "SELECT DISTINCT i.story_id FROM items i JOIN item_feeds f ON f.item_id = i.id JOIN sources s ON s.feed_id = f.feed_id "
        "JOIN stories st ON st.id = i.story_id WHERE s.owner_id = ? AND s.active = 1 AND st.latest >= ? ORDER BY i.story_id",
        (uid, since)).fetchall()
    return [r[0] for r in rows if r[0] not in exclude]


def rank_window(conn, uid, key: str, start: datetime, now=None) -> list[rank.Scored]:
    """Rank the person's stories for a window and store its "À la une" (20 at most). The evening window takes what
    is new since the morning and was not in the morning's selection."""
    now = now or clock.ts()
    person = model.person(conn, uid, now)
    exclude = set()
    if key.endswith("-pm"):
        am = key[:-3] + "-am"
        exclude = {r["story_id"] for r in model.selection(conn, uid, am)}
        since = start.timestamp() - 12 * 3600
    else:
        since = start.timestamp() - 24 * 3600
    ids = candidates(conn, uid, min(since, now - 6 * 3600), exclude)
    items = model.story_items(conn, ids)
    scored = [s for s in (rank.score(sid, items.get(sid, []), person, now) for sid in ids) if s is not None]
    chosen = rank.select(scored)
    with conn:
        conn.execute("DELETE FROM selections WHERE owner_id = ? AND window = ?", (uid, key))
        for n, s in enumerate(chosen):
            conn.execute("INSERT INTO selections(owner_id, window, story_id, rank, score, topic_id, words) VALUES (?,?,?,?,?,?,?)",
                         (uid, key, s.story_id, n, s.score, s.topic_id, json.dumps(s.words, ensure_ascii=False)))
    return chosen


def build(ctx, conn, uid, key: str, start: datetime, uctx=None):
    """The whole work of a window for one person: rank, read, summarise, digest."""
    chosen = rank_window(conn, uid, key, start)
    ids = [s.story_id for s in chosen]
    collect.read_stories(conn, ids)
    summary.summarize(ctx, conn, ids)
    uctx = uctx or ctx.for_user(uid)
    rows = model.rows(conn, uid, ids)
    bullets, made_by_ai = summary.digest_bullets(uctx, conn, rows) if uctx is not None else ([], False)
    with conn:
        conn.execute("INSERT INTO digests(owner_id, window, created_at, bullets, ai) VALUES (?,?,?,?,?) "
                     "ON CONFLICT(owner_id, window) DO UPDATE SET created_at = excluded.created_at, bullets = excluded.bullets, ai = excluded.ai",
                     (uid, key, clock.ts(), json.dumps(bullets, ensure_ascii=False), int(made_by_ai)))
    return chosen


def run(ctx):
    """For each person: a window that started without its digest gets one; "Actualiser" redoes the current one.
    Summaries missing in a current selection (the model was down) are tried again."""
    conn = model.db(ctx)
    built = 0
    profiles = conn.execute("SELECT p.* FROM profiles p WHERE EXISTS (SELECT 1 FROM sources s WHERE s.owner_id = p.owner_id "
                            "AND s.active = 1) ORDER BY p.owner_id").fetchall()
    for prof in profiles:
        uid = prof["owner_id"]
        uctx = ctx.for_user(uid)
        if uctx is None:
            continue
        try:
            key, start = window(clock.local(uctx), prof["morning"], prof["evening"])
            # "Actualiser" is served by a collection that started after it was asked (a collection already running
            # when the button was pressed runs once more: the digest waits for that one).
            collected = (model.get_state(conn, "last_collect", {}) or {}).get("at") or 0
            asked = prof["refresh_asked"] is not None and prof["refresh_asked"] <= collected
            if prof["refresh_asked"] is not None and not asked and model.digest(conn, uid, key) is not None:
                continue
            if asked or model.digest(conn, uid, key) is None:
                try:
                    build(ctx, conn, uid, key, start, uctx)
                finally:
                    if asked:                        # "Actualiser" is done (the page waiting for it reloads now)
                        model.update_profile(conn, uid, refresh_asked=None)
                built += 1
            else:
                missing = [r["story_id"] for r in model.selection(conn, uid, key)]
                summary.summarize(ctx, conn, missing)
        except Exception:
            log.exception("daily: digest for user %s failed", uid)
    return built
