"""What Hello does with its data. Every function takes the AppContext given by the core."""
import time

from oustal_sdk import CardLine, SearchResult, TodayCard

VERSION = "1.0.0"
MOODS = {}


def add(ctx, text):
    text = (text or "").strip()[:200]
    if not text:
        raise ValueError("empty greeting")
    with ctx.db:
        cur = ctx.db.execute("INSERT INTO greetings(owner_id, text, created_at) VALUES (?,?,?)",
                             (ctx.user.id, text, time.time()))
    return cur.lastrowid


def latest(ctx, limit=20):
    rows = ctx.db.execute("SELECT * FROM greetings WHERE owner_id = ? ORDER BY created_at DESC, id DESC LIMIT ?",
                          (ctx.user.id, limit)).fetchall()
    return [dict(r) for r in rows]


def count(ctx):
    return ctx.db.execute("SELECT COUNT(*) FROM greetings WHERE owner_id = ?", (ctx.user.id,)).fetchone()[0]


def today_card(ctx):
    items = latest(ctx, 3)
    return TodayCard(
        title=ctx.t("hello.card.title"), icon="hand", link="/", link_label=ctx.t("hello.card.link"), count=count(ctx),
        lines=[CardLine(text=g["text"], link="/") for g in items],
        empty=ctx.t("hello.card.empty"),
    )


def search(ctx, query):
    rows = ctx.db.execute("SELECT * FROM greetings WHERE owner_id = ? AND text LIKE ? ORDER BY created_at DESC LIMIT 10",
                          (ctx.user.id, f"%{query}%")).fetchall()
    return [SearchResult(title=r["text"], detail=ctx.t("hello.search.detail"), link="/", icon="hand") for r in rows]


def badge(ctx):
    return count(ctx) or None


def to_text(ctx):
    return "\n".join(g["text"] for g in latest(ctx, 20))


def add_greeting_action(ctx, text):
    return {"id": add(ctx, text), "count": count(ctx)}


def list_greetings_action(ctx, limit=10):
    return {"greetings": [{"text": g["text"]} for g in latest(ctx, max(1, min(limit, 50)))]}
