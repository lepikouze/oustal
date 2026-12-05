"""What the pages show, built from ``model``: times, the "why for you" line, À la une grouped by topic, the reader."""
from __future__ import annotations

import json
import re
from datetime import datetime

from . import clock, digest, model, rank, summary
from . import text as text_mod


def when(ctx, ts) -> str:
    """14:32 today, "hier 18:05", "28 nov." this year, "28/11/2025" before."""
    if not ts:
        return ""
    now = clock.local(ctx)
    d = datetime.fromtimestamp(ts, now.tzinfo)
    if d.date() == now.date():
        return d.strftime("%H:%M")
    if (now.date() - d.date()).days == 1:
        return ctx.t("daily.yesterday", time=d.strftime("%H:%M"))
    month = ctx.t(f"daily.month.{d.month}")
    if d.year == now.year:
        return f"{d.day} {month}"
    return d.strftime("%d/%m/%Y")


def ago(ctx, ts) -> str:
    if not ts:
        return ctx.t("daily.never")
    mins = int(max(0, clock.ts() - ts) // 60)
    if mins < 1:
        return ctx.t("daily.ago.now")
    if mins < 60:
        return ctx.t("daily.ago.min", n=mins)
    if mins < 48 * 60:
        return ctx.t("daily.ago.h", n=mins // 60)
    return ctx.t("daily.ago.d", n=mins // 1440)


def current_window(ctx, conn, uid) -> tuple[str, datetime]:
    prof = model.profile(conn, uid)
    return digest.window(clock.local(ctx), prof["morning"], prof["evening"])


def why(ctx, conn, uid, story_id, topic_id=None, words=None) -> str:
    """"Pourquoi pour toi", from the person's topics (code, not the model)."""
    p = model.person(conn, uid)
    if topic_id is None and words is None:
        s = rank.score(story_id, model.story_items(conn, [story_id]).get(story_id, []), p, clock.ts())
        if s is None:
            return ""
        topic_id, words = s.topic_id, s.words
    topic = p.topics.get(topic_id)
    if topic and words:
        return ctx.t("daily.why.topic_words", topic=topic["name"], words=", ".join(words[:4]))
    if topic:
        return ctx.t("daily.why.topic", topic=topic["name"])
    if words:
        return ctx.t("daily.why.words", words=", ".join(words[:4]))
    return ""


def decorate(ctx, rows):
    for r in rows:
        r["when"] = when(ctx, r["published"])
        for a in r["angles"]:
            a["when"] = when(ctx, a["published"])
    return rows


def front(ctx, conn, uid) -> dict:
    """À la une: the current window's selection (or the last one while the new one is being made), grouped by topic
    in the order of their best story, and its digest."""
    key, start = current_window(ctx, conn, uid)
    sel = model.selection(conn, uid, key)
    shown = key
    if not sel:
        last = model.latest_window(conn, uid)
        if last:
            sel, shown = model.selection(conn, uid, last), last
    dig = model.digest(conn, uid, shown)
    ids = [s["story_id"] for s in sel]
    rows = {r["id"]: r for r in decorate(ctx, model.rows(conn, uid, ids))}
    topics = {t["id"]: t["name"] for t in model.topics(conn, uid)}
    groups, order = {}, []
    for s in sel:
        r = rows.get(s["story_id"])
        if r is None:
            continue
        r["rank"] = s["rank"]
        try:
            r["words"] = json.loads(s["words"] or "[]")
        except ValueError:
            r["words"] = []
        tid = s["topic_id"] if s["topic_id"] in topics else None
        if tid not in groups:
            groups[tid] = []
            order.append(tid)
        groups[tid].append(r)
    by_id = rows
    if dig:
        for b in dig["bullets"]:
            b["refs"] = [{"id": i, "source": by_id[i]["source"]} for i in b.get("stories", []) if i in by_id][:3]
    part, day = shown.rsplit("-", 1)[1], shown.rsplit("-", 1)[0]
    return {"key": shown, "current": shown == key, "part": part, "day": day, "digest": dig,
            "groups": [{"topic_id": tid, "name": topics.get(tid) or ctx.t("daily.topic.none"), "rows": groups[tid]} for tid in order],
            "count": len(rows), "unread": sum(1 for r in rows.values() if not r["read"]),
            "ai_down": summary.ai_down(ctx, conn)}


def reader(ctx, conn, uid, story_id) -> dict:
    rows = decorate(ctx, model.rows(conn, uid, [story_id]))
    if not rows:
        raise model.NotFound()
    r = rows[0]
    r["why"] = why(ctx, conn, uid, story_id)
    lead = conn.execute("SELECT body_html, body_text, read_state, feed_html FROM items WHERE id = ?", (r["angles"][0]["id"],)).fetchone()
    body = (lead["body_html"] or lead["feed_html"] or "") if lead else ""
    m = re.match(r"\s*<h2>(.*?)</h2>", body, re.S)
    if m and text_mod.fold(text_mod.html_to_text(m.group(1))) == text_mod.fold(r["angles"][0]["title"]):
        body = body[m.end():]                          # the article's own title, already above
    r["body_html"] = body
    r["read_state"] = lead["read_state"] if lead else ""
    tags = {t.id: t for t in ctx.tags()}
    r["tag_objs"] = [tags[t] for t in r["tags"] if t in tags]
    r["all_tags"] = list(tags.values())
    r["ai_down"] = summary.ai_down(ctx, conn)
    return r
