"""What Tasks & reminders gives the core: Today card, the day (summary, progress, agenda, tile), "Needs you",
reminders, "Pick up where you left off", search, sidebar badge, palette commands, AI actions and a text for the
assistant. Each hook only sees what the person may see (``model`` checks access)."""
from __future__ import annotations

import re
from datetime import date, datetime

from oustal_sdk import (AgendaItem, Attention, CardLine, CommandResult, Day, GlanceTile, RecentItem, Reminder,
                        SearchResult, TodayCard)

from . import model, quick, recur, views

SHOWN = 6


def _open_due(ctx):
    """Open tasks due today or before, overdue first, then by time and priority."""
    iso = model.today(ctx).isoformat()
    found = model.tasks(ctx, "t.done = 0 AND t.due IS NOT NULL AND t.due <= :d", {"d": iso})
    found.sort(key=model.sort_key)
    return found


def _at(ctx, t):
    if not t["due"] or not t["time"]:
        return None
    return model.moment(t, "09:00", ctx.now().tzinfo)


def _line_detail(ctx, t, today):
    d = date.fromisoformat(t["due"])
    if d < today:
        return ctx.t("tasks.card.due_on", date=views.short_day(ctx, d)), "danger"
    bits = [t["time"]] if t["time"] else []
    if not t["list_inbox"]:
        bits.append(t["list_name"])
    return " · ".join(bits) or ctx.t("tasks.today"), ""


def today_card(ctx):
    due = _open_due(ctx)
    today = model.today(ctx)
    lines = []
    for t in due[:SHOWN]:
        detail, level = _line_detail(ctx, t, today)
        lines.append(CardLine(text=t["title"], detail=detail, level=level, link=f"/?task={t['id']}",
                              check=f"/t/{t['id']}/toggle" if t["can_edit"] else ""))
    title = ctx.t("tasks.card.title_n", n=len(due)) if due else ctx.t("tasks.card.title")
    return TodayCard(key="tasks", title=title, icon="list-todo", link="/", link_label=ctx.t("tasks.card.link"),
                     lines=lines, empty=ctx.t("tasks.card.empty"), more=max(0, len(due) - SHOWN),
                     level="danger" if any(t["due"] < today.isoformat() for t in due) else "")


def day(ctx):
    due = _open_due(ctx)
    today = model.today(ctx)
    iso = today.isoformat()
    overdue = [t for t in due if t["due"] < iso]
    done_log = model.log_since(ctx, model.start_of_day(ctx))
    now = ctx.now()
    agenda = []
    for t in due:
        at = _at(ctx, t)
        if t["due"] == iso and at is not None:
            agenda.append(AgendaItem(title=t["title"], at=at, link=f"/?task={t['id']}", due=at <= now))
    for g in done_log:
        t = next((x for x in model.tasks(ctx, "t.id = :id", {"id": g["task_id"]})), None)
        if t and t["time"] and g["due"] == iso:
            d = date.fromisoformat(iso)
            h, m = (int(x) for x in t["time"].split(":"))
            agenda.append(AgendaItem(title=g["title"], at=datetime(d.year, d.month, d.day, h, m, tzinfo=now.tzinfo),
                                     link=f"/?task={t['id']}", done=True))
    if not due and not done_log:
        return Day()
    return Day(
        summary=[ctx.t("tasks.day.summary", n=len(due))] if due else [],
        done=len(done_log), total=len(due) + len(done_log), agenda=agenda,
        highlights=[t["title"] for t in due],
        tiles=[GlanceTile(label=ctx.t("tasks.card.title"), value=str(len(due)), link="/",
                          sub=ctx.t("tasks.tile.overdue", n=len(overdue)) if overdue else ctx.t("tasks.tile.left"),
                          over=bool(overdue))],
    )


def attention(ctx):
    iso = model.today(ctx).isoformat()
    overdue = [t for t in _open_due(ctx) if t["due"] < iso]
    if not overdue:
        return []
    return [Attention(title=ctx.t("tasks.attn.overdue", n=len(overdue)), level="danger", card="tasks", priority=20,
                      icon="list-todo", link="/", key="overdue", detail=overdue[0]["title"] if len(overdue) == 1 else "")]


def reminders(ctx, start, end):
    """Each alert of each visible open task, at its moment (the core sends each key once, inbox + Telegram). A shared
    list reminds every member, each with their own settings."""
    p = model.prefs(ctx)
    out = []
    for t, mins, at in model.due_reminders(ctx, start, end):
        out.append(Reminder(key=f"t{t['id']}:{t['due']}:{t['time'] or ''}:{mins}", title=t["title"], at=at,
                            body=views.reminder_body(ctx, t, mins, p["default_time"]), link=f"/?task={t['id']}"))
    return out


def recent(ctx, kind, entity_id):
    try:
        if kind == "task":
            t = model.get_task(ctx, entity_id)
            return RecentItem(title=t["title"], link=f"/?task={t['id']}", detail=t["list_name"], icon="list-todo")
        if kind == "list":
            lst = model.get_list(ctx, entity_id)
            return RecentItem(title=f"{lst['emoji']} {lst['name']}".strip(), link=f"/lists/{lst['id']}",
                              detail=ctx.t("tasks.recent.list"), icon="list")
    except model.NotFound:
        return None
    return None


def search(ctx, query):
    today = model.today(ctx)
    out = []
    for t in model.search(ctx, query, limit=10):
        if t["done"]:
            detail = ctx.t("tasks.search.done")
        elif t["due"]:
            d = date.fromisoformat(t["due"])
            detail = (ctx.t("tasks.card.due_on", date=views.day_word(ctx, d, today)) + (f" {t['time']}" if t["time"] else ""))
        else:
            detail = ctx.t("tasks.search.task")
        if not t["list_inbox"]:
            detail += f" · {t['list_name']}"
        if t["tags"]:
            detail += " · " + " ".join("#" + name for name in t["tags"])
        out.append(SearchResult(title=t["title"], link=f"/?task={t['id']}", detail=detail, icon="circle-check" if t["done"] else "circle"))
    return out


def badge(ctx):
    return len(_open_due(ctx)) or None


def to_text(ctx):
    """A short readable summary for the assistant (lot 5): overdue, today, the next 14 days, no date, lists."""
    today = model.today(ctx)
    lines = []
    for t in model.tasks(ctx, "t.done = 0", order="t.due IS NULL, t.due, t.time IS NULL, t.time, t.position", limit=300):
        when = t["due"] or "no date"
        if t["time"]:
            when += " " + t["time"]
        rep = f" (repeats {recur.describe(t['repeat'], ctx.t, 'en')})" if t["repeat"] else ""
        lines.append(f"- [{t['id']}] {t['title']} — {when}{rep} — list {t['list_name']}" + (f" — priority {t['priority']}" if t["priority"] else ""))
    lists = ", ".join(lst["name"] for lst in model.lists(ctx))
    return f"Today is {today.isoformat()}.\nOpen tasks:\n" + ("\n".join(lines) or "(none)") + f"\nLists: {lists}"


# --- Palette commands: "tâche acheter du pain demain 18h", "rappelle-moi d'appeler maman lundi", "task …", "remind me …" ----

_LEADING = re.compile(r"^\s*(?:de\s+|d'|d’|to\s+|about\s+|que\s+)", re.IGNORECASE)


def _plan(ctx, text):
    from .routes import _plan as plan
    parsed, due, target = plan(ctx, _LEADING.sub("", text or ""))
    return parsed, due, target


def _preview(ctx, text, remind=False):
    parsed, due, target = _plan(ctx, text)
    title = parsed.title or text.strip()
    bits = []
    today = model.today(ctx)
    if due:
        bits.append(ctx.t("tasks.cmd.due", when=views.day_word(ctx, due, today) + (f" {parsed.time}" if parsed.time else "")))
    if parsed.repeat:
        bits.append(recur.describe(parsed.repeat, ctx.t, ctx.lang))
    if parsed.list_name:
        bits.append("#" + parsed.list_name)
    if parsed.priority:
        bits.append(ctx.t(f"tasks.priority.{parsed.priority}"))
    if remind and due:
        bits.append(ctx.t("tasks.cmd.with_reminder"))
    key = "tasks.cmd.preview_remind" if remind else "tasks.cmd.preview"
    return ctx.t(key, title=title), " · ".join(bits)


def _run(ctx, text, remind=False):
    from .routes import add_from_text
    clean = _LEADING.sub("", text or "")
    parsed, due, _ = _plan(ctx, text)
    alerts = [0] if remind and due else None
    t = add_from_text(ctx, clean, alerts=alerts)
    key = "tasks.cmd.done_remind" if remind and t["due"] else "tasks.cmd.done"
    return CommandResult(message=ctx.t(key, title=t["title"]), link=f"/?task={t['id']}")


def command_guess(ctx, text):
    parsed, due, _ = _plan(ctx, text)
    return (due is not None or parsed.repeat is not None) and len(text.split()) >= 2 and bool(parsed.title)


def command_preview(ctx, text):
    return _preview(ctx, text)


def command_run(ctx, text):
    return _run(ctx, text)


def remind_preview(ctx, text):
    return _preview(ctx, text, remind=True)


def remind_run(ctx, text):
    return _run(ctx, text, remind=True)


# --- AI actions (used by the assistant from lot 5; callable today through the core's tool endpoint) ----------------------------

def _tool(fn):
    """The core answers a ValueError with 422: an id the person cannot see is "not found", never a crash."""
    import functools

    @functools.wraps(fn)
    def run(ctx, **kw):
        try:
            return fn(ctx, **kw)
        except model.NotFound:
            raise ValueError("no such task or list")
        except model.Forbidden:
            raise ValueError("not allowed: the list is read-only for this person, or only its owner can do that")
    return run


@_tool
def ai_add_tasks(ctx, tasks):
    created = []
    for item in (tasks or [])[:100]:
        if not isinstance(item, dict):
            continue
        list_id = None
        if item.get("list"):
            wanted = quick.norm(str(item["list"]))
            hit = next((lst for lst in model.lists(ctx) if quick.norm(lst["name"]) == wanted and lst["can_edit"]), None)
            list_id = hit["id"] if hit else model.create_list(ctx, str(item["list"]))["id"]
        t = model.create_task(ctx, str(item.get("title") or ""), list_id=list_id, due=item.get("due"), time_=item.get("time"),
                              repeat=item.get("repeat"), priority=item.get("priority") or 0, tags=item.get("tags") or [],
                              notes=str(item.get("notes") or ""), alerts=item.get("alerts"), steps_=item.get("steps") or [])
        created.append({"id": t["id"], "title": t["title"], "due": t["due"], "time": t["time"], "list": t["list_name"]})
    return {"added": created}


@_tool
def ai_update_task(ctx, id, **fields):
    allowed = {k: v for k, v in fields.items() if k in ("title", "notes", "due", "time", "priority", "tags", "alerts", "repeat")}
    before = model.writable_task(ctx, id)
    token = model._save_undo(ctx, model._snapshot_tasks(ctx, [before["id"]]))
    t = model.update_task(ctx, id, **allowed)
    for s in fields.get("add_steps") or []:
        model.add_step(ctx, t["id"], str(s))
    return {"id": t["id"], "title": t["title"], "due": t["due"], "time": t["time"], "undo": [token]}


@_tool
def ai_complete_tasks(ctx, ids, done=True):
    out, tokens = [], []
    for i in ids[:100]:
        r = model.complete(ctx, i) if done else model.reopen(ctx, i)
        if r.get("undo"):
            tokens.append(r["undo"])
        out.append({"id": r["task"]["id"], "done": r["task"]["done"], "due": r["task"]["due"]})
    return {"tasks": out, "undo": tokens}


def ai_undo(ctx, args, result):
    """Core API 1.5: take back one call of the assistant (the app's own undo tokens, newest first; a token of more than
    a day is gone)."""
    if not isinstance(result, dict):
        return
    if "added" in result:
        ids = [t["id"] for t in result["added"] if isinstance(t, dict) and t.get("id")]
        for i in ids:
            try:
                model.delete_tasks(ctx, [i])
            except (model.NotFound, model.Forbidden):
                pass
        return
    for token in reversed(result.get("undo") or []):
        try:
            model.undo(ctx, token)
        except model.NotFound:
            pass


@_tool
def ai_postpone_tasks(ctx, ids=None, day=None, days=None, overdue=False):
    today = model.today(ctx)
    if overdue:
        ids = [t["id"] for t in model.tasks(ctx, "t.done = 0 AND t.due < :d", {"d": today.isoformat()}) if t["can_edit"]]
    ids = ids or []
    if days is not None:
        moved, tokens = 0, []
        for i in ids:
            t = model.get_task(ctx, i)
            base = date.fromisoformat(t["due"]) if t["due"] else today
            tokens.append(model.move(ctx, [i], base.fromordinal(base.toordinal() + int(days)))["undo"])
            moved += 1
        return {"moved": moved, "undo": tokens}
    r = model.move(ctx, ids, day or today)
    return {"moved": r["count"], "undo": [r["undo"]]}


@_tool
def ai_delete_tasks(ctx, ids):
    r = model.delete_tasks(ctx, ids[:100])
    return {"deleted": [t["id"] for t in r["tasks"]], "undo": [r["undo"]]}


def ai_context(ctx, path):
    """Core API 1.5: the task open on screen (``?task=<id>``), else the list shown (``/lists/<id>``), for Ask AI."""
    import re as _re
    m = _re.search(r"[?&]task=(\d+)", path or "")
    if not m:
        lm = _re.match(r"^/lists/(\d+)", path or "")
        if not lm:
            return ""
        try:
            v = views.list_view(ctx, int(lm.group(1)))
        except (model.NotFound, model.Forbidden):
            return ""
        lst = v["list"]
        rows = model.tasks(ctx, "t.list_id = :l AND t.done = 0", {"l": lst["id"]}, order="t.position, t.id", limit=60)
        lines = [f"- [{t['id']}] {t['title']}" + (f" (due {t['due']})" if t["due"] else "") for t in rows]
        return f"List {lst['id']} \"{lst['name']}\" on screen, open tasks:\n" + ("\n".join(lines) or "(none)")
    try:
        t = model.get_task(ctx, int(m.group(1)))
    except (model.NotFound, model.Forbidden):
        return ""
    parts = [f"Task {t['id']}: {t['title']}", f"list: {t['list_name']}"]
    if t["due"]:
        parts.append(f"due {t['due']}" + (f" {t['time']}" if t["time"] else ""))
    if t["notes"]:
        parts.append("notes: " + t["notes"][:1500])
    parts.append("done" if t["done"] else "open")
    return " · ".join(parts)


@_tool
def ai_find_tasks(ctx, query="", include_done=False, tag=""):
    """Keywords (title, notes, tag names) and / or one tag by name; each task with its tags (the person's own)."""
    tag_id = None
    if str(tag or "").strip():
        hit = model.find_tag(ctx, tag)
        if hit is None:
            return {"tasks": [], "unknown_tag": str(tag), "tags": [tg.name for tg in ctx.tags()]}
        tag_id = hit.id
    if query or tag_id:
        found = model.search(ctx, query, limit=50, tag_id=tag_id, include_done=bool(include_done))
    else:
        found = model.tasks(ctx, "t.done = 0", limit=50)
    return {"tasks": [{"id": t["id"], "title": t["title"], "due": t["due"], "time": t["time"], "list": t["list_name"],
                       "done": t["done"], "priority": t["priority"], "tags": t["tags"]}
                      for t in found if include_done or not t["done"]]}


@_tool
def ai_agenda(ctx, done_since=""):
    v = views.today_view(ctx)
    out = {"date": model.today(ctx).isoformat(),
           "overdue": [{"id": r["id"], "title": r["title"], "due": r["due"]} for r in v["overdue"]],
           "today": [{"id": r["id"], "title": r["title"], "time": r["time"]} for r in v["due_today"]],
           "done_today": [r["title"] for r in v["done"]]}
    since = model._iso_day(done_since) if done_since else None
    if since:                                     # what was done since a day ("Qu'ai-je fait cette semaine ?")
        from datetime import date as _date, datetime as _dt
        tz = ctx.now().tzinfo
        out["done_since"] = [{"title": g["title"], "list": "" if g["list_inbox"] else g["list_name"],
                              "done": _dt.fromtimestamp(g["at"], tz).strftime("%Y-%m-%d %H:%M")}
                             for g in model.log_since(ctx, model.start_of_day(ctx, _date.fromisoformat(since)))][:200]
    return out


@_tool
def ai_tasks_between(ctx, start, end, include_done=False):
    """Tasks with a due day in [start, end) (YYYY-MM-DD), for the assistant and for other apps (the Calendar shows them
    through ``ctx.call_action``): a repeating task appears on its next due day only. ``tag_ids`` / ``tags`` are the
    person's own core tags on each task (decision 13), so the Calendar hides a task whose label is unticked."""
    a, b = model._iso_day(start), model._iso_day(end)
    if not a or not b:
        raise ValueError("start and end must be YYYY-MM-DD")
    where = "t.due IS NOT NULL AND t.due >= :a AND t.due < :b" + ("" if include_done else " AND t.done = 0")
    found = model.tasks(ctx, where, {"a": a, "b": b}, order="t.due, COALESCE(t.time, '99:99'), t.position", limit=500)
    return {"tasks": [{"id": t["id"], "title": t["title"], "due": t["due"], "time": t["time"], "done": t["done"],
                       "list": t["list_name"] if not t["list_inbox"] else "", "inbox": t["list_inbox"],
                       "color": t["list_color"] or "", "priority": t["priority"], "repeats": bool(t["repeat"]),
                       "tag_ids": t["tag_ids"], "tags": t["tags"], "link": f"/?task={t['id']}"} for t in found]}


AI_BRIEF = ("Tasks & reminders keeps the person's to-dos in lists (Inbox by default; some lists are shared with other "
            "people of the household). Turn plain language into fields: a day (YYYY-MM-DD), a time (HH:MM), a repeat "
            "({freq, interval, weekdays 0=Mon, month_day, from_completion}), priority 0-3, tags, steps. Put a task in "
            "the list that fits, else the Inbox; never create lists nobody asked for. Bills and renewals get an early "
            "reminder (alerts are minutes before the due moment). Get ids with find_tasks or agenda before changing "
            "anything; find_tasks takes a tag name (tag) to list the tasks with that tag. Confirm in one line with a "
            "natural date; never claim a reminder you did not set.")

AI_ACTIONS_SPEC = {
    "task_item": {"type": "object", "properties": {
        "title": {"type": "string"}, "notes": {"type": "string"}, "list": {"type": "string"},
        "due": {"type": "string", "description": "YYYY-MM-DD"}, "time": {"type": "string", "description": "HH:MM"},
        "alerts": {"type": "array", "items": {"type": "integer"}}, "repeat": {"type": "object"},
        "priority": {"type": "integer"}, "tags": {"type": "array", "items": {"type": "string"}},
        "steps": {"type": "array", "items": {"type": "string"}}}, "required": ["title"]},
}
