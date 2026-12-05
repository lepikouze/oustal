"""What the Calendar gives the core: the Schedule and Coming up cards of Today, the day (summary, agenda — "Next at …"
—, morning summary), "Needs you" (an event starting soon, a multi-day event starting tomorrow), reminders (inbox +
Telegram, once per occurrence), recents, search, palette commands and the actions the assistant will use (lot 5).
Each hook only sees what the person may see (``model`` checks access)."""
from __future__ import annotations

import functools
from datetime import date, datetime, time, timedelta

from oustal_sdk import (AgendaItem, Attention, CardLine, CommandResult, Day, RecentItem, Reminder, SearchResult,
                        TodayCard)
from oustal_sdk.when import fold, parse as parse_when

from . import model, quick, recur, routes, sync, views

SHOWN = 8


def _link(o) -> str:
    return f"/e/{o['id']}" + (f"?occ={o['stamp']}" if o["recurring"] and not o["override"] else "")


def _shown(ctx, occs):
    """Free/busy-only calendars stay out of Today (as in the reference app: they only say "Busy"), and so do events
    whose label is unticked in the calendar's side panel."""
    hidden = set(model.prefs(ctx)["hidden_tags"])
    return [o for o in occs if not o["busy"] and not (o["label"] and o["label"].id in hidden)]


def _today_occs(ctx, day=None):
    tz = model.user_tz(ctx)
    day = day or ctx.now().date()
    a, b = recur.day_bounds(day, tz)
    return _shown(ctx, model.occurrences(ctx, a, b))


def today_cards(ctx):
    tz = model.user_tz(ctx)
    now = ctx.now()
    occs = _today_occs(ctx)
    allday = [o for o in occs if o["all_day"]]
    timed = [o for o in occs if not o["all_day"]]
    lines = []
    for o in allday:
        lines.append(CardLine(text=o["title"], detail=ctx.t("cal.all_day"), link=_link(o)))
    nxt = next((o for o in timed if o["end"] > now), None)
    for o in timed:
        s, e = o["start"].astimezone(tz), o["end"].astimezone(tz)
        detail = f"{s:%H:%M} · " + ctx.t("cal.until", time=e.strftime("%H:%M")) + (f" · {o['location']}" if o["location"] else "")
        lines.append(CardLine(text=o["title"], detail=detail, link=_link(o), done=o["end"] <= now,
                              level="warn" if o is nxt and o["start"] <= now + timedelta(minutes=30) else ""))
    schedule = TodayCard(key="schedule", title=ctx.t("cal.card.schedule"), icon="calendar-clock", link="/?view=day",
                         link_label=ctx.t("cal.card.open"), lines=lines[:SHOWN], more=max(0, len(lines) - SHOWN),
                         count=len(occs) or None, empty=ctx.t("cal.card.clear_day"))
    # Coming up: the next seven days, by day.
    tomorrow = now.date() + timedelta(days=1)
    a, _ = recur.day_bounds(tomorrow, tz)
    b, _ = recur.day_bounds(tomorrow + timedelta(days=7), tz)
    soon = _shown(ctx, model.occurrences(ctx, a, b))
    coming = []
    for o in soon[:16]:
        d = o["start"] if o["all_day"] else o["start"].astimezone(tz).date()
        if o["all_day"] and d < tomorrow:
            d = tomorrow
        day_label = ctx.t("cal.tomorrow") if d == tomorrow else views.short_day(ctx, d)
        detail = day_label + ("" if o["all_day"] else f" · {o['start'].astimezone(tz):%H:%M}") + (f" · {o['location']}" if o["location"] else "")
        coming.append(CardLine(text=o["title"], detail=detail, link=_link(o)))
    coming_card = TodayCard(key="coming", title=ctx.t("cal.card.coming"), icon="calendar-range", link="/?view=schedule",
                            link_label=ctx.t("cal.card.open"), lines=coming[:SHOWN], more=max(0, len(coming) - SHOWN),
                            empty=ctx.t("cal.card.nothing_week"))
    return [schedule, coming_card]


def day(ctx):
    occs = _today_occs(ctx)
    if not occs:
        return Day()
    tz = model.user_tz(ctx)
    now = ctx.now()
    agenda = []
    for o in occs:
        if o["all_day"]:
            agenda.append(AgendaItem(title=o["title"], at=None, link=_link(o)))
        else:
            agenda.append(AgendaItem(title=o["title"], at=o["start"].astimezone(tz), end=o["end"].astimezone(tz), link=_link(o),
                                     done=o["end"] <= now, due=o["start"] <= now < o["end"]))
    n = len(occs)
    return Day(summary=[ctx.t("cal.day.events", n=n) if n > 1 else ctx.t("cal.day.event_one")], agenda=agenda,
               highlights=[o["title"] for o in occs])


def attention(ctx):
    """An event starting within 30 minutes (warn, "due now" priority), a stay of several days starting tomorrow or
    the day after (info), as in the reference app."""
    now = ctx.now()
    tz = model.user_tz(ctx)
    out = []
    soon = _shown(ctx, model.occurrences(ctx, now.astimezone(recur.UTC), (now + timedelta(minutes=30)).astimezone(recur.UTC)))
    for o in soon:
        if o["all_day"] or o["start"] < now - timedelta(minutes=1) or o["busy"]:
            continue
        minutes = max(0, int((o["start"] - now).total_seconds() // 60))
        detail = ctx.t("cal.attn.in_min", n=minutes) if minutes else ctx.t("cal.attn.now")
        if o["location"]:
            detail += f" · {o['location']}"
        out.append(Attention(title=o["title"], detail=detail, level="warn", link=_link(o), icon="calendar-clock",
                             card="schedule", priority=10, key=f"cal-soon-{o['key']}"))
    a, _ = recur.day_bounds(now.date() + timedelta(days=1), tz)
    b, _ = recur.day_bounds(now.date() + timedelta(days=3), tz)
    for o in _shown(ctx, model.occurrences(ctx, a, b)):
        if not o["all_day"] or o["busy"] or (o["end"] - o["start"]).days < 2:
            continue
        if o["start"] <= now.date():
            continue
        nights = (o["end"] - o["start"]).days - 1 or 1
        when = ctx.t("cal.tomorrow") if o["start"] == now.date() + timedelta(days=1) else views.short_day(ctx, o["start"])
        out.append(Attention(title=ctx.t("cal.attn.starts", title=o["title"], when=when), detail=ctx.t("cal.attn.nights", n=nights),
                             level="info", link=_link(o), icon="luggage", card="coming", priority=50, key=f"cal-stay-{o['key']}"))
    return out


def reminders(ctx, start, end):
    tz = model.user_tz(ctx)
    out = []
    for o, minutes, at in model.due_reminders(ctx, start, end):
        if o["all_day"]:
            lead = ctx.t("cal.rem.body_today") if minutes < 1440 else ctx.t("cal.rem.body_days", n=minutes // 1440)
            body = lead
        else:
            s = o["start"].astimezone(tz)
            if minutes == 0:
                lead = ctx.t("cal.rem.body_now")
            elif minutes < 60:
                lead = ctx.t("cal.rem.body_min", n=minutes)
            elif minutes % 1440 == 0:
                lead = ctx.t("cal.rem.body_days", n=minutes // 1440)
            else:
                lead = ctx.t("cal.rem.body_h", n=minutes // 60)
            body = f"{lead} · {views.short_day(ctx, s.date())}, {s:%H:%M}"
        if o["location"]:
            body += f" · {o['location']}"
        out.append(Reminder(key=f"ev {o['uid']} {o['stamp']} {minutes}", title=o["title"], at=at, body=body, link=_link(o)))
    return out


def recent(ctx, kind, entity_id):
    if kind != "event":
        return None
    try:
        ev, cal = model.get_event(ctx, entity_id, "read")
    except (model.NotFound, model.Forbidden):
        return None
    now = ctx.now().astimezone(recur.UTC)
    nxt = recur.occurrences(ev["start"], ev["end"], ev["all_day"], ev["tz"], ev["rrule"], ev["exdates"], now, now + timedelta(days=400))
    if nxt:
        st, s, e = nxt[0]
        occ = {"all_day": ev["all_day"], "start": s, "end": e}
        link = f"/e/{ev['id']}" + (f"?occ={st}" if ev["rrule"] else "")
    else:
        occ = {"all_day": ev["all_day"], "start": ev["start"], "end": ev["end"]}
        link = f"/e/{ev['id']}"
    return RecentItem(title=ev["title"], link=link, detail=views.when_text(ctx, occ), icon="calendar")


def search(ctx, query):
    out = []
    for e in model.search(ctx, query, limit=20):
        occ = {"all_day": e["all_day"], "start": e["occ_start"], "end": e["occ_end"]}
        detail = views.when_text(ctx, occ) + (f" · {e['location']}" if e["location"] else "") + (f" · #{e['label'].name}" if e.get("label") else "")
        out.append(SearchResult(title=e["title"], link=f"/e/{e['id']}" + (f"?occ={e['occ_stamp']}" if e["rrule"] else ""),
                                detail=detail, icon="calendar"))
    return out


def to_text(ctx):
    tz = model.user_tz(ctx)
    now = ctx.now()
    a = now.astimezone(recur.UTC)
    occs = model.occurrences(ctx, a, a + timedelta(days=7))
    lines = [f"- {views.when_text(ctx, o)}: {o['title']}" + (f" ({o['location']})" if o["location"] else "") for o in occs[:40]]
    return "Events of the next 7 days (time zone " + model.tz_name(ctx) + "):\n" + ("\n".join(lines) or "- none")


# --- Palette commands -------------------------------------------------------------------------------------------------------

def command_guess(ctx, text):
    """Free text with a time and a day looks like an event (suggested only, never preselected)."""
    w = parse_when(text, ctx.now().date())
    return bool(w.time and w.day and w.rest.strip())


def command_preview(ctx, text):
    if not text.strip():
        return ctx.t("cal.cmd.new"), ctx.t("cal.cmd.hint")
    q, detail = routes.quick_preview(ctx, text)
    return ctx.t("cal.cmd.preview", title=q.title or ctx.t("cal.untitled_event")), detail


def command_run(ctx, text):
    if not text.strip():
        return CommandResult(ctx.t("cal.cmd.empty"), "/?new=1")
    ev, detail = routes.quick_create(ctx, text)
    return CommandResult(ctx.t("cal.added", title=ev["title"], when=detail), f"/e/{ev['id']}")


# --- Actions for the assistant (lot 5) and other apps -----------------------------------------------------------------------

def _tool(fn):
    @functools.wraps(fn)
    def run(ctx, **kw):
        try:
            return fn(ctx, **kw)
        except model.NotFound:
            raise ValueError("no such event or calendar")
        except model.Forbidden:
            raise ValueError("this calendar cannot be changed by this person")
    return run


def _parse_when(ctx, value, all_day=False):
    """"2026-12-03", "2026-12-03T10:00" (the person's time zone) or with an offset → date or aware UTC datetime."""
    value = str(value or "").strip()
    if not value:
        raise ValueError("missing date")
    tz = model.user_tz(ctx)
    if len(value) == 10:
        d = date.fromisoformat(value)
        return d if all_day else recur.local_dt(d, "09:00", tz).astimezone(recur.UTC)
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return dt.date() if all_day else dt.astimezone(recur.UTC)


def _occ_out(ctx, o):
    tz = model.user_tz(ctx)
    d = {"id": o["id"], "occurrence": o["stamp"], "title": o["title"], "all_day": o["all_day"], "calendar": o["calendar"],
         "calendar_id": o["calendar_id"], "location": o["location"], "repeats": o["recurring"], "can_edit": o["can_edit"],
         "label": o["label"].name if o.get("label") else ""}
    if o["all_day"]:
        d.update({"start": o["start"].isoformat(), "end": (o["end"] - timedelta(days=1)).isoformat()})
    else:
        d.update({"start": o["start"].astimezone(tz).isoformat(timespec="minutes"), "end": o["end"].astimezone(tz).isoformat(timespec="minutes")})
    if o["notes"]:
        d["notes"] = o["notes"][:500]
    return d


@_tool
def ai_list_events(ctx, start, end, query="", tag=""):
    """Occurrences in a range, optionally matching words (title, place, label) and / or carrying one label (``tag``,
    by name: the person's own core tags, decision 13). Each comes with its label."""
    a = _parse_when(ctx, start)
    b = _parse_when(ctx, end)
    if len(str(start).strip()) == 10:
        a = recur.day_bounds(date.fromisoformat(str(start).strip()), model.user_tz(ctx))[0]
    if len(str(end).strip()) == 10:
        b = recur.day_bounds(date.fromisoformat(str(end).strip()), model.user_tz(ctx))[1]
    if b <= a or b - a > timedelta(days=370):
        raise ValueError("the range must be positive and one year at most")
    want = None
    if str(tag or "").strip():
        want = model.find_tag(ctx, tag)
        if want is None:
            return {"time_zone": model.tz_name(ctx), "events": [], "unknown_tag": str(tag), "labels": [t.name for t in ctx.tags()]}
    words = [w.lstrip("#") for w in fold(query or "").split() if w.lstrip("#")]

    def hay(o):
        return fold(" ".join((o["title"], o["location"], o["label"].name if o["label"] else "")))
    occs = [o for o in model.occurrences(ctx, a, b) if all(w in hay(o) for w in words)
            and (want is None or (o["label"] is not None and o["label"].id == want.id))]
    return {"time_zone": model.tz_name(ctx), "events": [_occ_out(ctx, o) for o in occs[:200]]}


@_tool
def ai_find_free_slots(ctx, start, end, duration_minutes=60, day_start="08:00", day_end="20:00", calendar_ids=None):
    """Free slots of at least ``duration_minutes`` between ``day_start`` and ``day_end`` each day of the range, around
    every visible event (shared calendars included, free/busy ones too)."""
    tz = model.user_tz(ctx)
    a_day = date.fromisoformat(str(start)[:10])
    b_day = date.fromisoformat(str(end)[:10])
    if b_day < a_day or (b_day - a_day).days > 62:
        raise ValueError("the range must be 62 days at most")
    duration = timedelta(minutes=max(5, min(int(duration_minutes or 60), 24 * 60)))
    a, _ = recur.day_bounds(a_day, tz)
    _, b = recur.day_bounds(b_day, tz)
    busy = []
    for o in model.occurrences(ctx, a, b, calendar_ids=set(calendar_ids) if calendar_ids else None):
        if o["all_day"]:
            continue
        busy.append((o["start"], o["end"]))
    busy.sort()
    slots = []
    d = a_day
    now = ctx.now()
    while d <= b_day and len(slots) < 50:
        ws = max(recur.local_dt(d, day_start, tz), now.replace(second=0, microsecond=0)).astimezone(recur.UTC)
        we = recur.local_dt(d, day_end, tz).astimezone(recur.UTC)
        cur = ws
        for s, e in busy:
            if e <= cur or s >= we:
                continue
            if s - cur >= duration:
                slots.append((cur, s))
            cur = max(cur, e)
        if we - cur >= duration:
            slots.append((cur, we))
        d += timedelta(days=1)
    return {"time_zone": model.tz_name(ctx), "slots": [{"start": s.astimezone(tz).isoformat(timespec="minutes"),
                                                         "end": e.astimezone(tz).isoformat(timespec="minutes")} for s, e in slots]}


def _calendar_for(ctx, calendar_id=None, calendar=None):
    if calendar_id:
        return model.get_calendar(ctx, calendar_id, "edit")
    if calendar:
        for c in model.calendars(ctx):
            if c["can_edit"] and c["display_name"].lower() == str(calendar).lower():
                return c
        raise ValueError("no calendar of that name that can be changed")
    return model.default_calendar(ctx)


@_tool
def ai_create_event(ctx, title, start, end="", all_day=False, location="", notes="", calendar_id=0, calendar="",
                    repeat="", reminders=None):
    cal = _calendar_for(ctx, calendar_id, calendar)
    s = _parse_when(ctx, start, all_day)
    if end:
        e = _parse_when(ctx, end, all_day)
        if all_day:
            e = e + timedelta(days=1)
    else:
        e = s + (timedelta(days=1) if all_day else timedelta(hours=1))
    p = model.prefs(ctx)
    rem = reminders if reminders is not None else ([] if all_day or p["reminder"] < 0 else [p["reminder"]])
    ev = model.create_event(ctx, cal["id"], {"title": title, "start": s, "end": e, "all_day": all_day, "location": location,
                                             "notes": notes, "rrule": repeat or "", "tz": model.tz_name(ctx), "reminders": rem})
    o, _e, _c = model.occurrence(ctx, ev["id"])
    return {"created": _occ_out(ctx, o)}


@_tool
def ai_move_event(ctx, id, start, end="", occurrence="", scope="this"):
    ev, _cal = model.get_event(ctx, id, "edit")
    o, _e, _c = model.occurrence(ctx, id, occurrence or None)
    s = _parse_when(ctx, start, o["all_day"])
    e = _parse_when(ctx, end, o["all_day"]) if end else s + (o["end"] - o["start"])
    if o["all_day"] and end:
        e = e + timedelta(days=1)
    out = model.update_event(ctx, id, {"start": s, "end": e}, scope if scope in ("this", "following", "all") else "this",
                             occurrence or None)
    o2, _e, _c = model.occurrence(ctx, out["id"])
    return {"moved": _occ_out(ctx, o2)}


@_tool
def ai_update_event(ctx, id, title=None, location=None, notes=None, occurrence="", scope="all"):
    fields = {k: v for k, v in (("title", title), ("location", location), ("notes", notes)) if v is not None}
    out = model.update_event(ctx, id, fields, scope if scope in ("this", "following", "all") else "all", occurrence or None)
    o, _e, _c = model.occurrence(ctx, out["id"])
    return {"updated": _occ_out(ctx, o)}


@_tool
def ai_delete_event(ctx, id, occurrence="", scope="all"):
    got = model.delete_event(ctx, id, scope if scope in ("this", "following", "all") else "all", occurrence or None)
    return {"deleted": got["title"]}


def ai_undo(ctx, args, result):
    """Core API 1.5: an event created by the assistant is deleted again by "Undo these changes"."""
    created = (result or {}).get("created") if isinstance(result, dict) else None
    if not created or not created.get("id"):
        return
    try:
        model.delete_event(ctx, created["id"], "all", None)
    except Exception:          # already gone or no longer editable
        pass


def ai_context(ctx, path):
    """Core API 1.5: the event open on screen (``/e/<id>``), for Ask AI."""
    import re as _re
    m = _re.match(r"^/e/(\d+)", path or "")
    if not m:
        if (path or "/").split("?", 1)[0] != "/":
            return ""
        from urllib.parse import parse_qs, urlsplit
        from . import prompts
        p = model.prefs(ctx)
        view = prompts.view_of(ctx, path)
        q = parse_qs(urlsplit(path).query)
        try:
            d = date.fromisoformat((q.get("d") or [""])[0][:10])
        except ValueError:
            d = ctx.now().date()
        a, b = views.view_range(view, d, p["week_start"])
        return (f"Calendar on screen: {view} view from {a.isoformat()} to {(b - timedelta(days=1)).isoformat()} "
                f"(today is {ctx.now().date().isoformat()}).")
    try:
        o, _e, _c = model.occurrence(ctx, int(m.group(1)))
    except Exception:
        return ""
    out = _occ_out(ctx, o)
    return "Event: " + ", ".join(f"{k}: {v}" for k, v in out.items() if v not in ("", None, False))


@_tool
def ai_calendars(ctx):
    return {"calendars": [{"id": c["id"], "name": c["display_name"], "role": c["role"], "can_edit": c["can_edit"],
                           "kind": c["kind"]} for c in model.calendars(ctx)]}


def sync_job(ctx):
    sync.run_due(ctx)


AI_BRIEF = ("The Calendar keeps the person's events in several calendars (their own, shared ones, some synced with Google, "
            "iCloud or CalDAV). Times are in the person's time zone (ISO 8601, e.g. 2026-12-03T10:00); all-day events use "
            "dates. A repeat is an iCalendar RRULE (FREQ=WEEKLY;BYDAY=TU). Before moving or deleting, get the id and the "
            "occurrence with list_events (tag: a label name, to list the events with that label); for a repeating event say "
            "scope: this (one occurrence), following or all. Use "
            "find_free_slots before proposing a time. Confirm in one line with a natural date; never claim a change you "
            "did not make.")


def account_entries(ctx):
    """Core API 1.6: this person's connected calendar accounts and subscriptions, for the account page's "Connected
    accounts" (status and last sync, a link to the calendar settings)."""
    from oustal_sdk import AccountEntry

    from . import sync
    kinds = {"google": ("Google", "calendar"), "icloud": ("iCloud", "cloud"), "caldav": ("CalDAV", "calendar-clock")}
    out = []
    for a in sync.accounts(ctx):
        kind, icon = kinds.get(a["kind"], (a["kind"], "calendar"))
        status = {"ok": "ok", "new": "warn", "auth": "error", "error": "error"}.get(a["status"], "warn")
        detail = a["last_error"] if status == "error" and a.get("last_error") else \
            ctx.t("cal.acc.n_calendars", n=len(a["calendars"]))
        out.append(AccountEntry(title=a["name"] or kind, kind=kind, status=status, detail=detail[:160],
                                last_sync=a["last_sync"], link="/settings", icon=icon))
    for c in sync.subscriptions(ctx):
        status = "error" if c.get("last_error") else ("ok" if c.get("last_sync") else "warn")
        out.append(AccountEntry(title=c["name"], kind="ICS", status=status, detail=(c.get("last_error") or "")[:160],
                                last_sync=c.get("last_sync"), link="/settings", icon="rss"))
    return out
