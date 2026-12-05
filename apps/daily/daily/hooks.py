"""What Daily gives the core: the Today card, the morning summary's headlines, recents, search, palette commands, AI
actions, the item on screen for Ask AI and the badge. Everything goes
through ``model`` with the person's id: nobody sees another person's sources, marks or selections."""
from __future__ import annotations

import re

from oustal_sdk import CardLine, CommandResult, Day, RecentItem, SearchResult, TodayCard

from . import clock, model, views
from . import text as text_mod

CARD_LINES = 5

AI_BRIEF = ("Daily is the person's news reader: their sources (RSS / Atom feeds, GitHub releases) grouped by topic, a selection "
            "\"À la une\" of the 20 best stories per morning / evening window, AI summaries made only from the text read, "
            "and stories saved for later. Use daily__search_items to find stories, daily__topic_digest for a topic over a "
            "period (summarise from what it returns, citing the links), daily__saved_items for the reading list.")


def _front_rows(ctx):
    conn = model.db(ctx)
    data = views.front(ctx, conn, ctx.user.id)
    return sorted((r for g in data["groups"] for r in g["rows"]), key=lambda r: r.get("rank", 0)), data


def today_card(ctx):
    conn = model.db(ctx)
    if not model.started(conn, ctx.user.id):
        return None
    rows, data = _front_rows(ctx)
    best = sorted(rows, key=lambda r: (r["read"], r.get("rank", 0)))[:CARD_LINES]      # the best unread first
    lines = [CardLine(text=r["title"], detail=f'{r["source"]} · {r["when"]}', link=f'/s/{r["id"]}') for r in best]
    return TodayCard(key="daily", title=ctx.t("daily.card.title"), icon="newspaper", link="/", link_label=ctx.t("daily.card.open"),
                     lines=lines, count=data["unread"], empty=ctx.t("daily.card.empty"), more=max(0, len(rows) - len(lines)))


def day(ctx):
    conn = model.db(ctx)
    if not model.started(conn, ctx.user.id):
        return None
    rows, data = _front_rows(ctx)
    if not rows:
        return None
    unread = [r for r in rows if not r["read"]] or rows
    return Day(summary=[ctx.t("daily.day.summary", n=data["unread"])] if data["unread"] else [],
               headlines=[r["title"] for r in unread[:3]])


def badge(ctx):
    conn = model.db(ctx)
    if not model.started(conn, ctx.user.id):
        return None
    return views.front(ctx, conn, ctx.user.id)["unread"] or None


def recent(ctx, kind, entity_id):
    if kind != "story":
        return None
    conn = model.db(ctx)
    rows = model.rows(conn, ctx.user.id, [model._int(entity_id)])
    if not rows:
        return None
    r = rows[0]
    return RecentItem(title=r["title"], link=f'/s/{r["id"]}', detail=r["source"], icon="newspaper")


def search(ctx, query):
    conn = model.db(ctx)
    ids = model.list_ids(conn, ctx.user.id, period="all", query=query, limit=8)
    return [SearchResult(title=r["title"], link=f'/s/{r["id"]}', detail=f'{r["source"]} · {views.when(ctx, r["published"])}', icon="newspaper")
            for r in model.rows(conn, ctx.user.id, ids)]


def ai_context(ctx, path):
    m = re.match(r"^/s/(\d+)", path or "")
    if not m:
        return ""
    conn = model.db(ctx)
    rows = model.rows(conn, ctx.user.id, [int(m.group(1))])
    if not rows:
        return ""
    r = rows[0]
    angles = "\n".join(f'- {a["source"]}: {a["title"]} ({a["link"]})' for a in r["angles"][:6])
    body = r["summary"] or r["extract"]
    return f'Story on screen: {r["title"]}\nSummary: {body}\nSources:\n{angles}'


def to_text(ctx):
    rows, data = _front_rows(ctx)
    lines = [f'- [{r["id"]}] {r["title"]} ({r["source"]}){" (read)" if r["read"] else ""}' for r in rows[:20]]
    return "Daily, À la une:\n" + ("\n".join(lines) or "(nothing yet)")


# --- Palette commands ---------------------------------------------------------------------------------------------------------

def feed_preview(ctx, text):
    value = (text or "").strip()
    if not value:
        return ctx.t("daily.cmd.feed_empty"), ""
    try:
        url, kind, name = model.detect(value)
    except model.RedditGone:
        return ctx.t("daily.sources.reddit_gone"), value[:80]
    except ValueError:
        return ctx.t("daily.cmd.feed_bad"), value[:80]
    return ctx.t("daily.cmd.feed_preview", name=name), url


def feed_run(ctx, text):
    value = (text or "").strip()
    if not value:
        return CommandResult(message="", link="/sources")
    conn = model.db(ctx)
    try:
        sid, created = model.add_source(conn, ctx.user.id, value)
    except model.RedditGone:
        return CommandResult(message=ctx.t("daily.sources.reddit_gone"), link="/sources")
    except ValueError:
        return CommandResult(message=ctx.t("daily.cmd.feed_bad"), link="/sources")
    ctx.run_job("collect")
    src = model.get_source(conn, ctx.user.id, sid)
    name = src["name"] or model.detect(value)[2]
    return CommandResult(message=ctx.t("daily.cmd.feed_done" if created else "daily.cmd.feed_known", name=name), link="/sources")


def daily_preview(ctx, text):
    q = (text or "").strip()
    return (ctx.t("daily.cmd.search", q=q[:60]), "") if q else (ctx.t("daily.cmd.open"), "")


def daily_run(ctx, text):
    q = (text or "").strip()
    if not q:
        return CommandResult(message="", link="/")
    from urllib.parse import quote
    return CommandResult(message="", link=f"/all?period=all&q={quote(q)}")


# --- AI actions (chat, AI tasks and Hermes) --------------------------------------------------------------------------------------

def _story_json(ctx, r, with_summary=True):
    out = {"id": r["id"], "title": r["title"], "source": r["source"], "date": views.when(ctx, r["published"]),
           "published": int(r["published"]), "link": r["link"], "sources": [{"name": a["source"], "title": a["title"], "link": a["link"]} for a in r["angles"][:5]],
           "read": r["read"], "saved": r["saved"]}
    if with_summary:
        out["summary"] = r["summary"] or ""
        out["extract"] = text_mod.clip(r["extract"], 300)
        out["read_in_full"] = r["full"]
    return out


def _days(args, default=7):
    try:
        return max(1, min(60, int(args.get("days") or default)))
    except (TypeError, ValueError):
        return default


def ai_search(ctx, query="", days=7, topic="", limit=10):
    conn = model.db(ctx)
    tid = _topic_id(conn, ctx.user.id, topic)
    if topic and tid is None:
        return {"stories": [], "note": f"no topic named {topic!r}", "topics": [t["name"] for t in model.topics(conn, ctx.user.id)]}
    ids = _ids_since(conn, ctx.user.id, _days({"days": days}), query=query, topic=tid, limit=max(1, min(30, int(limit or 10))))
    return {"stories": [_story_json(ctx, r) for r in model.rows(conn, ctx.user.id, ids)]}


def ai_topic(ctx, topic, days=7):
    conn = model.db(ctx)
    tid = _topic_id(conn, ctx.user.id, topic)
    if tid is None:
        return {"error": f"no topic named {topic!r}", "topics": [t["name"] for t in model.topics(conn, ctx.user.id)]}
    ids = _ids_since(conn, ctx.user.id, _days({"days": days}), topic=tid, limit=25)
    rows = model.rows(conn, ctx.user.id, ids)
    return {"topic": topic, "days": _days({"days": days}), "count": len(rows),
            "instructions": "Summarise from these summaries and extracts only, citing each story's link; say when a story was not read in full.",
            "stories": [_story_json(ctx, r) for r in rows]}


def ai_saved(ctx, limit=20):
    conn = model.db(ctx)
    ids = model.list_ids(conn, ctx.user.id, saved=True, limit=max(1, min(50, int(limit or 20))))
    return {"saved": [_story_json(ctx, r, with_summary=False) for r in model.rows(conn, ctx.user.id, ids)]}


def _topic_id(conn, uid, name):
    name = text_mod.fold(name or "").strip()
    if not name:
        return None
    for t in model.topics(conn, uid):
        if text_mod.fold(t["name"]) == name:
            return t["id"]
    for t in model.topics(conn, uid):
        if name in text_mod.fold(t["name"]):
            return t["id"]
    return None


def _ids_since(conn, uid, days, query="", topic=None, limit=10):
    return model.list_ids(conn, uid, query=query, topic=topic, limit=limit, seconds=days * 86400)


def collect_job(ctx):
    from . import collect
    return collect.run(ctx)


def digest_job(ctx):
    from . import digest
    return digest.run(ctx)


def purge_job(ctx):
    from . import collect
    return collect.purge(ctx)


def now_ts():
    return clock.ts()
