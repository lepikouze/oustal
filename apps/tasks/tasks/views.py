"""What the pages show, computed for one person in their time zone: task rows with their labels, and the data of the
Today, Upcoming and Lists tabs (same rules as the reference app)."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from . import model, recur

UPCOMING_DAYS = 15          # today + 14 days, empty days included


# --- Dates in words ------------------------------------------------------------------------------------------------------

def short_day(ctx, d: date) -> str:
    """"sam. 28 nov." / "Sat 28 Nov"."""
    wd = ctx.t("tasks.wd.short")[d.weekday()]
    mo = ctx.t("date.months_short")[d.month - 1]
    return f"{wd} {d.day} {mo}"


def long_day(ctx, d: date) -> str:
    """"samedi 28 novembre" / "Saturday, November 28"."""
    return ctx.t("date.long", day=ctx.t("date.days")[d.weekday()], d=d.day, month=ctx.t("date.months")[d.month - 1], y=d.year)


def day_word(ctx, d: date, today: date) -> str:
    delta = (d - today).days
    if delta == 0:
        return ctx.t("tasks.today")
    if delta == 1:
        return ctx.t("tasks.tomorrow")
    if delta == -1:
        return ctx.t("tasks.yesterday")
    label = short_day(ctx, d)
    return label if d.year == today.year else f"{label} {d.year}"


def next_week_day(today: date, week_start: int) -> date:
    return today + timedelta(days=(week_start - today.weekday()) % 7 or 7)


def alert_label(ctx, mins: int, timed: bool, default_time: str) -> str:
    if mins == 0:
        return ctx.t("tasks.alert.at_time") if timed else ctx.t("tasks.alert.on_day", time=default_time)
    if mins % 10080 == 0:
        return ctx.t("tasks.alert.weeks", n=mins // 10080)
    if mins % 1440 == 0:
        return ctx.t("tasks.alert.days", n=mins // 1440)
    if mins % 60 == 0:
        return ctx.t("tasks.alert.hours", n=mins // 60)
    return ctx.t("tasks.alert.minutes", n=mins)


def reminder_body(ctx, t, mins: int, default_time: str) -> str:
    """"À l'heure" / "Due now", "Due in 10 min", "Due tomorrow at 15:00"…, then the start of the notes."""
    if mins == 0:
        body = ctx.t("tasks.due.now") if t["time"] else ctx.t("tasks.due.today")
    elif mins < 60:
        body = ctx.t("tasks.due.in_min", n=mins)
    elif mins % 1440 == 0:
        n = mins // 1440
        body = (ctx.t("tasks.due.tomorrow") if n == 1 else ctx.t("tasks.due.in_days", n=n))
        if t["time"]:
            body = ctx.t("tasks.due.at", base=body, time=t["time"])
    elif mins % 60 == 0:
        body = ctx.t("tasks.due.in_hours", n=mins // 60)
    else:
        body = ctx.t("tasks.due.at_time", time=t["time"] or default_time)
    notes = (t.get("notes") or "").strip()
    if notes:
        body += " · " + notes[:140]
    return body


# --- Rows ----------------------------------------------------------------------------------------------------------------------

def row(ctx, t, today: date, now_clock: str, context: str = "", list_id=None) -> dict:
    """A task as a row of any view. ``context``: "today" shows only the time, "list" hides the list name."""
    due = date.fromisoformat(t["due"]) if t["due"] else None
    late = bool(due and not t["done"] and (due < today or (due == today and t["time"] and t["time"] < now_clock)))
    if due is None:
        label = ""
    elif (context == "today" and due == today) or context == "day":
        label = t["time"] or ""
    else:
        label = day_word(ctx, due, today) + (f" {t['time']}" if t["time"] else "")
    show_list = not t["list_inbox"] and context != "list" and t["list_id"] != list_id
    return {
        "id": t["id"], "title": t["title"], "done": t["done"], "priority": int(t["priority"] or 0),
        "due": t["due"], "time": t["time"], "due_label": label,
        "due_class": "is-late" if late else ("is-today" if due == today and not t["done"] else ""),
        "repeat": bool(t["repeat"]), "alerts": bool(t["alerts"]), "notes": bool((t["notes"] or "").strip()),
        "steps": f"{t['steps_done']}/{t['steps_total']}" if t["steps_total"] else "",
        "tags": t["tags"][:3], "tag_items": t.get("tag_items", [])[:3], "can_edit": t.get("can_edit", True),
        "list": {"id": t["list_id"], "name": t["list_name"], "emoji": t["list_emoji"],
                                         "color": t["list_color"]} if show_list else None,
        "list_id": t["list_id"], "is_tomorrow": due == today + timedelta(days=1), "is_today": due == today,
    }


def _clock_now(ctx) -> str:
    return ctx.now().strftime("%H:%M")


# --- Tabs ----------------------------------------------------------------------------------------------------------------------

def today_view(ctx) -> dict:
    today = model.today(ctx)
    clock = _clock_now(ctx)
    iso = today.isoformat()
    open_ = model.tasks(ctx, "t.done = 0 AND t.due IS NOT NULL AND t.due <= :d", {"d": iso})
    open_.sort(key=model.sort_key)
    overdue = [t for t in open_ if t["due"] < iso]
    due_today = [t for t in open_ if t["due"] == iso]
    done_log = model.log_since(ctx, model.start_of_day(ctx))
    done_rows = [{"id": g["task_id"], "title": g["title"], "at": datetime.fromtimestamp(g["at"], ctx.now().tzinfo).strftime("%H:%M"),
                  "reopen": bool(g["task_exists"]) and bool(g["task_done"]) and not g["repeat"], "log_id": g["id"]} for g in done_log]
    total = len(open_) + len(done_rows)
    upcoming = model.tasks(ctx, "t.done = 0 AND t.due > :d", {"d": iso}, limit=1)
    return {
        "today": today, "date_label": long_day(ctx, today),
        "overdue": [row(ctx, t, today, clock) for t in overdue],
        "due_today": [row(ctx, t, today, clock, "today") for t in due_today],
        "done": done_rows, "progress": {"done": len(done_rows), "total": total, **ring(len(done_rows), total)},
        "has_upcoming": bool(upcoming),
    }


def ring(done, total, size=56, stroke=5):
    import math
    r = (size - stroke) / 2
    c = 2 * math.pi * r
    pct = (done / total) if total else 0
    return {"size": size, "stroke": stroke, "r": round(r, 3), "c": round(c, 3), "half": size / 2,
            "offset": round(c - pct * c, 3)}


def upcoming_view(ctx) -> dict:
    today = model.today(ctx)
    clock = _clock_now(ctx)
    end = today + timedelta(days=UPCOMING_DAYS - 1)
    dated = model.tasks(ctx, "t.done = 0 AND t.due IS NOT NULL AND t.due >= :d", {"d": today.isoformat()})
    dated.sort(key=model.sort_key)
    by_day = {}
    for t in dated:
        by_day.setdefault(t["due"], []).append(t)
    days = []
    for i in range(UPCOMING_DAYS):
        d = today + timedelta(days=i)
        word = ctx.t("tasks.today") if i == 0 else ctx.t("tasks.tomorrow") if i == 1 else ""
        days.append({"iso": d.isoformat(), "word": word, "label": short_day(ctx, d), "weekend": d.weekday() >= 5,
                     "rows": [row(ctx, t, today, clock, "day") for t in by_day.get(d.isoformat(), [])],
                     "add_label": ctx.t("tasks.add_for", day=(word or short_day(ctx, d)).lower() if ctx.lang == "fr" else (word or short_day(ctx, d)))})
    months = []
    for t in dated:
        d = date.fromisoformat(t["due"])
        if d <= end:
            continue
        key = f"{d.year}-{d.month:02d}"
        if not months or months[-1]["key"] != key:
            months.append({"key": key, "label": f"{ctx.t('date.months')[d.month - 1]} {d.year}", "rows": []})
        months[-1]["rows"].append(row(ctx, t, today, clock))
    undated = model.tasks(ctx, "t.done = 0 AND t.due IS NULL", order="t.position, t.id")
    return {"days": days, "months": months, "undated": [row(ctx, t, today, clock) for t in undated],
            "empty": not dated and not undated}


def list_index(ctx) -> dict:
    lists = model.lists(ctx)
    people = {p.id: p for p in ctx.people(include_self=True)}
    for lst in lists:
        lst["owner_name"] = people[lst["owner_id"]].name if lst["owner_id"] in people else ""
    high = model.tasks(ctx, "t.done = 0 AND t.priority = 3")
    return {"lists": lists, "high_count": len(high)}


def list_view(ctx, list_id) -> dict:
    lst = model.get_list(ctx, list_id)
    today = model.today(ctx)
    clock = _clock_now(ctx)
    open_ = model.tasks(ctx, "t.list_id = :l AND t.done = 0", {"l": lst["id"]}, order="t.position, t.id")
    done = model.tasks(ctx, "t.list_id = :l AND t.done = 1", {"l": lst["id"]}, order="t.done_at DESC, t.id DESC")
    people = {p.id: p for p in ctx.people(include_self=True)}
    member_ids = model.members(ctx, lst["id"])
    lst["owner_name"] = people[lst["owner_id"]].name if lst["owner_id"] in people else ""
    lst["member_names"] = [people[u].name for u in member_ids if u in people]
    lst["member_ids"] = member_ids
    lst["member_roles"] = model.member_roles(ctx, lst["id"]) if lst["is_owner"] else {}
    return {"list": lst, "open": [row(ctx, t, today, clock, "list") for t in open_],
            "done": [row(ctx, t, today, clock, "list") for t in done]}


def high_view(ctx) -> dict:
    today = model.today(ctx)
    clock = _clock_now(ctx)
    found = model.tasks(ctx, "t.done = 0 AND t.priority = 3")
    found.sort(key=model.sort_key)
    return {"rows": [row(ctx, t, today, clock) for t in found]}


def completed_view(ctx) -> dict:
    today = model.today(ctx)
    since = model.start_of_day(ctx, today - timedelta(days=6))
    entries = model.log_since(ctx, since)
    tz = ctx.now().tzinfo
    groups = []
    for g in entries:
        at = datetime.fromtimestamp(g["at"], tz)
        d = at.date()
        label = ctx.t("tasks.today") if d == today else ctx.t("tasks.yesterday") if d == today - timedelta(days=1) else short_day(ctx, d)
        if not groups or groups[-1]["iso"] != d.isoformat():
            groups.append({"iso": d.isoformat(), "label": label, "rows": []})
        groups[-1]["rows"].append({"task_id": g["task_id"], "title": g["title"], "time": at.strftime("%H:%M"),
                                   "list": None if g["list_inbox"] else {"name": g["list_name"], "emoji": g["list_emoji"], "color": g["list_color"]},
                                   "reopen": bool(g["task_exists"]) and bool(g["task_done"]) and not g["repeat"],
                                   "exists": bool(g["task_exists"])})
    return {"groups": groups, "week": len(entries), "all": model.log_count(ctx)}


def search_view(ctx, query) -> dict:
    today = model.today(ctx)
    clock = _clock_now(ctx)
    return {"query": query, "rows": [row(ctx, t, today, clock) for t in model.search(ctx, query)]}


# --- The task editor -------------------------------------------------------------------------------------------------------------

def editor(ctx, task_id) -> dict:
    t = model.get_task(ctx, task_id)
    today = model.today(ctx)
    p = model.prefs(ctx)
    due = date.fromisoformat(t["due"]) if t["due"] else None
    nw = next_week_day(today, p["week_start"])
    preset = ("today" if due == today else "tomorrow" if due == today + timedelta(days=1) else
              "next_week" if due == nw else "none" if due is None else "")
    timed = bool(t["time"])
    choices = model.ALERTS_TIMED if timed else model.ALERTS_ALLDAY
    alerts = [{"mins": m, "label": alert_label(ctx, m, timed, p["default_time"]), "on": m in t["alerts"]} for m in choices]
    for m in t["alerts"]:
        if m not in choices:
            alerts.append({"mins": m, "label": alert_label(ctx, m, timed, p["default_time"]), "on": True})
    rep = t["repeat"] or {}
    people = {pp.id: pp for pp in ctx.people(include_self=True)}
    created = datetime.fromtimestamp(t["created_at"], ctx.now().tzinfo).date()
    done_on = datetime.fromtimestamp(t["done_at"], ctx.now().tzinfo).date() if t["done_at"] else None
    lst = model.get_list(ctx, t["list_id"])
    return {
        "task": t, "steps": model.steps(ctx, t["id"]), "lists": model.lists(ctx), "preset": preset,
        "due_long": long_day(ctx, due) if due and due != today else "", "alerts": alerts,
        "repeat": {"freq": rep.get("freq", ""), "interval": rep.get("interval", 1), "weekdays": rep.get("weekdays") or [],
                   "month_day": rep.get("month_day") or (due.day if due else 1), "from_completion": rep.get("from_completion", False),
                   "until": rep.get("until") or ""},
        "repeat_label": recur.describe(t["repeat"], ctx.t, ctx.lang),
        "created_label": day_word(ctx, created, today), "done_label": day_word(ctx, done_on, today) if done_on else "",
        "creator": people[t["created_by"]].name if t["created_by"] in people and t["created_by"] != ctx.user.id else "",
        "shared": lst["shared"], "tags": ", ".join(t["tags"]), "can_edit": t["can_edit"], "role": lst["role"],
        "all_tags": ctx.tags(), "tag_ids": t.get("tag_ids", []),
        "lists_writable": [x for x in model.lists(ctx) if x["can_edit"] or x["id"] == t["list_id"]],
    }
