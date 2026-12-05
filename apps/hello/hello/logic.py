"""What Hello does with its data. Every function takes the AppContext given by the core."""
import time
from datetime import date, datetime, timedelta

from oustal_sdk import (AgendaItem, Attention, CardLine, CommandResult, Day, GlanceTile, RecentItem, Reminder,
                        SearchResult, TodayCard)
from oustal_sdk.when import describe, parse

VERSION = "1.2.0"
# Mood → Lucide icon drawn by the core.
MOODS = {"smile": "smile", "sun": "sun", "heart": "heart", "coffee": "coffee"}
SHOWN = 5


def add(ctx, text, mood="smile", due_on="", due_time=""):
    text = (text or "").strip()[:200]
    if not text:
        raise ValueError("empty greeting")
    mood = mood if mood in MOODS else "smile"
    try:
        due_on = date.fromisoformat(due_on).isoformat() if due_on else ""
    except ValueError:
        due_on = ""
    due_time = due_time if due_on and len(due_time or "") == 5 and due_time[2] == ":" else ""
    with ctx.db:
        cur = ctx.db.execute("INSERT INTO greetings(owner_id, text, mood, created_at, due_on, due_time) VALUES (?,?,?,?,?,?)",
                             (ctx.user.id, text, mood, time.time(), due_on, due_time))
    return cur.lastrowid


def get(ctx, gid):
    row = ctx.db.execute("SELECT * FROM greetings WHERE id = ? AND owner_id = ?", (gid, ctx.user.id)).fetchone()
    return dict(row) if row else None


def latest(ctx, limit=20):
    rows = ctx.db.execute("SELECT * FROM greetings WHERE owner_id = ? ORDER BY created_at DESC, id DESC LIMIT ?",
                          (ctx.user.id, limit)).fetchall()
    return [dict(r) for r in rows]


def count(ctx):
    return ctx.db.execute("SELECT COUNT(*) FROM greetings WHERE owner_id = ?", (ctx.user.id,)).fetchone()[0]


def mark_done(ctx, gid):
    with ctx.db:
        cur = ctx.db.execute("UPDATE greetings SET done_at = ? WHERE id = ? AND owner_id = ? AND done_at IS NULL",
                             (time.time(), gid, ctx.user.id))
    return cur.rowcount == 1


# --- Planned greetings ------------------------------------------------------------------------------------------------

def _today(ctx):
    return ctx.now().date()


def due(ctx):
    """Planned greetings not said yet, due today or before (overdue first)."""
    rows = ctx.db.execute("SELECT * FROM greetings WHERE owner_id = ? AND due_on != '' AND due_on <= ? AND done_at IS NULL "
                          "ORDER BY due_on, due_time = '', due_time, id", (ctx.user.id, _today(ctx).isoformat())).fetchall()
    return [dict(r) for r in rows]


def done_today(ctx):
    now = ctx.now()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    rows = ctx.db.execute("SELECT * FROM greetings WHERE owner_id = ? AND due_on != '' AND due_on <= ? AND done_at >= ?",
                          (ctx.user.id, _today(ctx).isoformat(), start)).fetchall()
    return [dict(r) for r in rows]


def _at(ctx, g):
    if not g["due_on"] or not g["due_time"]:
        return None
    d = date.fromisoformat(g["due_on"])
    h, m = (int(x) for x in g["due_time"].split(":"))
    return datetime(d.year, d.month, d.day, h, m, tzinfo=ctx.now().tzinfo)


def _short(ctx, iso):
    d = date.fromisoformat(iso)
    return d.strftime("%d/%m") if ctx.lang == "fr" else d.strftime("%b %d").replace(" 0", " ")


def _detail(ctx, g):
    today = _today(ctx).isoformat()
    if g["due_on"] < today:
        return ctx.t("hello.due.on", date=_short(ctx, g["due_on"])), "danger"
    return (g["due_time"] or ctx.t("hello.due.today")), ""


# --- What the core shows ------------------------------------------------------------------------------------------------

def today_card(ctx):
    planned = due(ctx)
    if planned:
        return TodayCard(
            title=ctx.t("hello.card.title"), icon="hand", link="/", link_label=ctx.t("hello.card.link"), count=len(planned),
            lines=[CardLine(text=g["text"], detail=_detail(ctx, g)[0], level=_detail(ctx, g)[1], link=f"/g/{g['id']}",
                            check=f"/api/done/{g['id']}") for g in planned[:SHOWN]],
            more=max(0, len(planned) - SHOWN))
    items = latest(ctx, 3)
    return TodayCard(
        title=ctx.t("hello.card.title"), icon="hand", link="/", link_label=ctx.t("hello.card.link"),
        lines=[CardLine(text=g["text"], detail=ctx.t("hello.mood." + g["mood"]) if g["mood"] in MOODS else "",
                        link=f"/g/{g['id']}") for g in items],
        empty=ctx.t("hello.card.empty"),
    )


def day(ctx):
    planned, said = due(ctx), done_today(ctx)
    today = _today(ctx).isoformat()
    overdue = [g for g in planned if g["due_on"] < today]
    now = ctx.now()
    agenda = []
    for g in planned + said:
        at = _at(ctx, g)
        if g["due_on"] == today and at is not None:
            agenda.append(AgendaItem(title=g["text"], at=at, link=f"/g/{g['id']}", done=bool(g["done_at"]),
                                     due=not g["done_at"] and at <= now))
    return Day(
        summary=[ctx.t("hello.day.summary", n=len(planned))] if planned else [],
        done=len(said), total=len(planned) + len(said), agenda=agenda,
        highlights=[g["text"] for g in planned],
        tiles=[GlanceTile(label=ctx.t("hello.card.title"), value=str(len(planned)), link="/",
                          sub=ctx.t("hello.tile.overdue", n=len(overdue)) if overdue else ctx.t("hello.tile.left"),
                          over=bool(overdue))] if planned or said else [],
    )


def attention(ctx):
    planned = due(ctx)
    today = _today(ctx).isoformat()
    overdue = [g for g in planned if g["due_on"] < today]
    out = []
    if overdue:
        out.append(Attention(title=ctx.t("hello.attn.overdue", n=len(overdue)), level="danger", card="hello", priority=20,
                             icon="hand", link="/", key="overdue",
                             detail=overdue[0]["text"] if len(overdue) == 1 else ""))
    now = ctx.now()
    for g in planned:
        at = _at(ctx, g)
        if g["due_on"] == today and at is not None and at <= now:
            out.append(Attention(title=ctx.t("hello.attn.now", text=g["text"]), detail=g["due_time"], level="warn",
                                 card="hello", priority=10, icon="hand", link=f"/g/{g['id']}", key=f"now{g['id']}"))
    return out


def reminders(ctx, start, end):
    """Planned greetings with a time are reminded at that time (the core delivers each once)."""
    rows = ctx.db.execute("SELECT * FROM greetings WHERE owner_id = ? AND due_time != '' AND done_at IS NULL AND due_on BETWEEN ? AND ?",
                          (ctx.user.id, (start - timedelta(days=1)).date().isoformat(), (end + timedelta(days=1)).date().isoformat())).fetchall()
    out = []
    for g in map(dict, rows):
        at = _at(ctx, g)
        if at is not None and start <= at <= end:
            out.append(Reminder(key=f"g{g['id']}@{g['due_on']}T{g['due_time']}", title=g["text"], at=at,
                                body=ctx.t("hello.reminder.body"), link=f"/g/{g['id']}"))
    return out


def recent(ctx, kind, entity_id):
    """Re-check an item shown in "Pick up where you left off": still there and still this person's."""
    if kind != "greeting" or not str(entity_id).isdigit():
        return None
    g = get(ctx, int(entity_id))
    if g is None:
        return None
    return RecentItem(title=g["text"], link=f"/g/{g['id']}", detail=ctx.t("hello.recent.detail"), icon="hand")


def search(ctx, query):
    rows = ctx.db.execute("SELECT * FROM greetings WHERE owner_id = ? AND text LIKE ? ORDER BY created_at DESC LIMIT 10",
                          (ctx.user.id, f"%{query}%")).fetchall()
    return [SearchResult(title=r["text"], detail=ctx.t("hello.search.detail"), link=f"/g/{r['id']}", icon="hand") for r in rows]


def badge(ctx):
    return count(ctx) or None


def to_text(ctx):
    return "\n".join(g["text"] for g in latest(ctx, 20))


# --- The palette command: "mot appeler mamie demain 15h" / "greeting call grandma tomorrow 3pm" ----------------------

def _plan(ctx, text):
    w = parse(text, _today(ctx))
    title = w.rest or text.strip()
    day_ = w.day or (_today(ctx) if w.time else None)
    return w, title, day_


def command_guess(ctx, text):
    w = parse(text, _today(ctx))
    return w.found and len(text.split()) >= 2 and bool(w.rest)


def command_preview(ctx, text):
    w, title, _ = _plan(ctx, text)
    when = describe(w, _today(ctx), ctx.lang) if w.found else ""
    return ctx.t("hello.cmd.preview", text=title), ctx.t("hello.cmd.when", when=when) if when else ""


def command_run(ctx, text):
    w, title, day_ = _plan(ctx, text)
    gid = add(ctx, title, "smile", day_.isoformat() if day_ else "", w.time or "")
    return CommandResult(message=ctx.t("hello.cmd.done", text=title), link=f"/g/{gid}")


def add_greeting_action(ctx, text, mood="smile"):
    return {"id": add(ctx, text, mood), "count": count(ctx)}


def list_greetings_action(ctx, limit=10):
    return {"greetings": [{"text": g["text"], "mood": g["mood"]} for g in latest(ctx, max(1, min(limit, 50)))]}
