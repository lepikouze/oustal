"""Pages and actions of the Calendar, mounted by the core under /apps/calendar (sign-in and CSRF checked before).

Every action works as a plain form post (redirect back, no JavaScript needed) and as a fetch call answering JSON
(``X-Requested-With: fetch``). Ids are checked by ``model`` (someone else's calendar or event answers 404, exactly like
a missing one; a read-only one answers 403 on a change).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from oustal_sdk import AppContext, context

from . import caldav, google, ical, model, quick, recur, sync, views

router = APIRouter()
public_router = APIRouter()


# --- Plumbing ----------------------------------------------------------------------------------------------------------

def _fetch(request: Request) -> bool:
    return request.headers.get("x-requested-with") == "fetch" or "application/json" in request.headers.get("accept", "")


async def _data(request: Request) -> dict:
    if request.headers.get("content-type", "").startswith("application/json"):
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(400, "bad json")
        return body if isinstance(body, dict) else {}
    form = await request.form()
    out = {}
    for key in form.keys():
        if key == "_csrf":
            continue
        values = form.getlist(key)
        out[key[:-2] if key.endswith("[]") else key] = values if key.endswith("[]") else values[-1]
    return out


def _safe_next(target, default="/"):
    target = str(target or default)
    if not target.startswith("/") or target.startswith("//") or "\\" in target:
        return default
    return target


def _back(ctx, data, default="/"):
    return RedirectResponse(ctx.url(_safe_next(data.get("next"), default)), status_code=303)


def _answer(request, ctx, data, payload, default="/"):
    return JSONResponse(payload) if _fetch(request) else _back(ctx, data, default)


def _guard(fn):
    try:
        return fn()
    except model.NotFound:
        raise HTTPException(404)
    except model.Forbidden:
        raise HTTPException(403)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


def _day(value, default: date) -> date:
    try:
        return date.fromisoformat(str(value)[:10]) if value else default
    except ValueError:
        return default


def _tags(ctx):
    return ctx.tags()


def _render(ctx, template, **kw):
    p = model.prefs(ctx)
    cals = model.calendars(ctx)
    editable = [c for c in cals if c["can_edit"]]
    kw.setdefault("page_title", None)
    return ctx.render(template, prefs=p, calendars=cals, editable=editable, tags=_tags(ctx), people=ctx.people(), sync_info=_sync_info(ctx, cals),
                      palette=model.PALETTE, reminder_choices=model.REMINDER_CHOICES, tasks_on=views.tasks_available(ctx), meals_on=views.meals_available(ctx),
                      today_iso=ctx.now().date().isoformat(), **kw)


def _sync_info(ctx, cals) -> dict:
    """For the side panel's sync button: the calendars this person may sync now (their own synced calendars and
    subscriptions), with when they last synced (the account's last sync that worked; a subscription's last read)."""
    mine = [c for c in cals if c["is_owner"] and c["kind"] in ("google", "caldav", "ics")]
    if not mine:
        return {}
    acc = {r["id"]: r for r in ctx.db.execute("SELECT id, last_sync, status FROM accounts WHERE owner_id = ?", (ctx.user.id,))}
    out = {}
    for c in mine:
        if c["kind"] == "ics":
            out[c["id"]] = {"last": c.get("last_sync")}
        elif c.get("account_id") in acc:
            out[c["id"]] = {"last": acc[c["account_id"]]["last_sync"]}
    return out


@router.post("/c/{cid}/sync")
async def sync_calendar(request: Request, cid: int, ctx: AppContext = Depends(context)):
    """The sync button next to a synced calendar or a subscription in the side panel: syncs that calendar's account
    (or reads that subscription) now. Only its owner may (the account is theirs); anyone else gets 404 or 403."""
    data = await _data(request)
    c = _guard(lambda: model.get_calendar(ctx, cid))
    if not c["is_owner"] or c["kind"] not in ("google", "caldav", "ics"):
        raise HTTPException(403)
    error = ""
    if c["kind"] == "ics":
        try:
            sync.sync_ics(ctx, c)
        except Exception as exc:              # kept on the calendar, as the job does
            sync._cal_error(ctx, c["id"], str(exc))
            error = str(exc)
    else:
        if not c.get("account_id"):
            raise HTTPException(403)
        _guard(lambda: sync.get_account(ctx, c["account_id"]))
        error = sync.sync_account(ctx, c["account_id"]).get("error") or ""
    if _fetch(request):
        if error:
            return JSONResponse({"error": ctx.t("cal.acc.sync_failed", error=error)}, status_code=400)
        return JSONResponse({"ok": True, "message": ctx.t("cal.sync.done")})
    return _back(ctx, data)


# --- Main page --------------------------------------------------------------------------------------------------------------

@router.get("/")
def home(request: Request, view: str = "", d: str = "", days: int = 30, ctx: AppContext = Depends(context)):
    p = model.prefs(ctx)
    if view in model.VIEWS and view != p["view"]:
        p = model.save_prefs(ctx, view=view)
    view = p["view"]
    today = ctx.now().date()
    day = _day(d, today)
    data = {"view": view, "day": day, "iso": day.isoformat(), "title": views.title_for(ctx, view, day, p["week_start"]),
            "title_short": views.short_title_for(ctx, view, day, p["week_start"]),
            "prev": views.step(view, day, -1).isoformat(), "next": views.step(view, day, 1).isoformat(),
            "mini": views.mini_month(ctx, p, day, view)}
    if view in ("day", "week"):
        a, b = views.view_range(view, day, p["week_start"])
        data["grid"] = views.time_grid(ctx, p, a, b)
    elif view == "month":
        data["grid"] = views.month_grid(ctx, p, day)
    else:
        data["grid"] = views.schedule(ctx, p, day, max(30, min(int(days or 30), 365)))
    share_roles = {}
    for c in model.calendars(ctx):
        if c["is_owner"] and c["shared"]:
            share_roles[c["id"]] = {m["id"]: m["role"] for m in model.members(ctx, c["id"])}
    return _render(ctx, "home.html", cv=data, countries=views.holiday_countries() if p["holidays"] else [],
                   feed=model.feed_token(ctx), feed_url=_feed_url(ctx), zones=_zones() if p["tz2"] else [], share_roles=share_roles)


def _feed_url(ctx):
    token = model.feed_token(ctx)
    return ctx.public_url(f"/public/feed/{token}.ics") if token else ""


_ZONES = []


def _zones():
    if not _ZONES:
        from zoneinfo import available_timezones
        _ZONES.extend(sorted(z for z in available_timezones() if "/" in z and not z.startswith(("Etc/", "SystemV/", "posix/", "right/"))))
    return _ZONES


@router.get("/countries")
def countries(ctx: AppContext = Depends(context)):
    return JSONResponse({"countries": views.holiday_countries()})


@router.get("/search")
def search_page(q: str = "", ctx: AppContext = Depends(context)):
    found = model.search(ctx, q[:200]) if q.strip() else []
    tz = model.user_tz(ctx)
    rows = [{"title": e["title"], "link": f"/e/{e['id']}" + (f"?occ={e['occ_stamp']}" if e["rrule"] else ""),
             "when": views.when_text(ctx, {"all_day": e["all_day"], "start": e["occ_start"], "end": e["occ_end"]}),
             "calendar": e["calendar"]["display_name"], "color": e["calendar"]["color_class"], "location": e["location"]} for e in found]
    return _render(ctx, "search.html", q=q, rows=rows, page_title=ctx.t("cal.search"))


# --- Events ------------------------------------------------------------------------------------------------------------------

def _detail_vars(ctx, occ, ev, cal):
    master = model.master_of(ctx, ev)
    tz = model.user_tz(ctx)
    start_local = master["start"].astimezone(recur.zone(master["tz"])) if not master["all_day"] else master["start"]
    people = {p.id: p for p in ctx.people(include_self=True)}
    creator = people.get(ev.get("created_by"))
    return {"occ": occ, "ev": ev, "cal": cal, "when": views.when_text(ctx, occ), "zone": views.zone_note(ctx, occ),
            "repeat_text": recur.describe(master["rrule"], start_local, views.lang(ctx)) if master["rrule"] else "",
            "creator": creator.name if creator and (not ctx.user or creator.id != ctx.user.id) else "",
            "reminders_text": [_reminder_label(ctx, m) for m in occ["reminders"]],
            "tz": tz}


def _reminder_label(ctx, minutes):
    return ctx.t(f"cal.rem.{minutes}") if minutes in model.REMINDER_CHOICES else ctx.t("cal.rem.n", n=minutes)


@router.get("/e/{eid}")
def event_page(request: Request, eid: int, occ: str = "", panel: int = 0, ctx: AppContext = Depends(context)):
    o, ev, cal = _guard(lambda: model.occurrence(ctx, eid, occ or None))
    if not o["busy"]:
        ctx.record_open("event", str(o["master_id"]), o["title"], f"/e/{o['id']}" + (f"?occ={o['stamp']}" if o["recurring"] and not o["override"] else ""),
                        views.when_text(ctx, o))
    vars_ = _detail_vars(ctx, o, ev, cal)
    if panel:
        return _render(ctx, "_event.html", panel=True, **vars_)
    return _render(ctx, "event_page.html", page_title=o["title"], **vars_)


def _editor_values(ctx, ev=None, occ=None, prefill=None):
    """Values of the editor fields (strings), for a new event or an occurrence of an existing one."""
    tz = model.user_tz(ctx)
    p = model.prefs(ctx)
    if ev is None:
        f = prefill or {}
        start, end, all_day = f.get("start"), f.get("end"), bool(f.get("all_day"))
        if start is None:
            now = ctx.now()
            start = (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
            end = start + timedelta(hours=1)
        rule = f.get("rrule", "")
        values = {"title": f.get("title", ""), "location": f.get("location", ""), "notes": "", "calendar_id": f.get("calendar_id") or model.default_calendar(ctx)["id"],
                  "reminders": [] if all_day or p["reminder"] < 0 else [p["reminder"]], "label": None, "tz": model.tz_name(ctx)}
    else:
        start, end, all_day = occ["start"], occ["end"], occ["all_day"]
        master = model.master_of(ctx, ev)
        rule = master["rrule"]
        values = {"title": ev["title"], "location": ev["location"], "notes": ev["notes"], "calendar_id": ev["calendar_id"],
                  "reminders": ev["reminders"], "label": model.label_of(ctx, master["id"]), "tz": ev["tz"]}
    if all_day:
        sd, ed = start, end - timedelta(days=1)
        values.update({"start_date": sd.isoformat(), "end_date": max(ed, sd).isoformat(), "start_time": "09:00", "end_time": "10:00"})
        anchor = sd
    else:
        s, e = start.astimezone(tz), end.astimezone(tz)
        values.update({"start_date": s.date().isoformat(), "start_time": s.strftime("%H:%M"), "end_date": e.date().isoformat(),
                       "end_time": e.strftime("%H:%M")})
        anchor = s.date()
    values["all_day"] = all_day
    choice = recur.rule_choice(rule)
    values["rule"] = choice
    values["rule_text"] = rule
    values["repeat"] = _repeat_key(choice, rule, anchor)
    values["anchor"] = anchor
    values["anchor_weekday"] = recur.WORDS[views.lang(ctx)]["days"][anchor.weekday()]
    values["anchor_nth"] = recur.WORDS[views.lang(ctx)]["nth"][recur.nth_of(anchor)]
    values["anchor_month"] = recur.WORDS[views.lang(ctx)]["months"][anchor.month - 1]
    return values


def _repeat_key(choice, rule, anchor):
    """Which entry of the Repeat menu a rule is (else "custom")."""
    if not rule:
        return ""
    p = recur.parse_rule(rule)
    plain = choice["interval"] == 1 and not choice["until"] and not choice["count"] and set(p) <= {"FREQ", "INTERVAL", "BYDAY", "WKST"}
    if choice["freq"] == "weekdays" and plain:
        return "weekdays"
    if not plain:
        return "custom"
    if choice["freq"] == "daily" and not choice["weekdays"]:
        return "daily"
    if choice["freq"] == "weekly" and choice["weekdays"] in ([], [anchor.weekday()]):
        return "weekly"
    if choice["freq"] == "monthly":
        return "monthly_nth" if choice["month_mode"] == "nth" else ("monthly" if "BYDAY" not in p else "custom")
    if choice["freq"] == "yearly" and "BYDAY" not in p:
        return "yearly"
    return "custom"


@router.get("/e/{eid}/edit")
def edit_page(eid: int, occ: str = "", panel: int = 0, ctx: AppContext = Depends(context)):
    o, ev, cal = _guard(lambda: model.occurrence(ctx, eid, occ or None))
    if not cal["can_edit"] or o["busy"]:
        raise HTTPException(403)
    values = _editor_values(ctx, ev, o)
    kw = {"values": values, "occ": o, "ev": ev, "cal": cal, "panel": bool(panel), "zones": _zones()}
    return _render(ctx, "_editor.html" if panel else "editor_page.html", page_title=ctx.t("cal.edit_event"), **kw)


@router.get("/new")
def new_page(d: str = "", start: str = "", end: str = "", all_day: int = 0, text: str = "", calendar_id: int = 0, panel: int = 0,
             ctx: AppContext = Depends(context)):
    tz = model.user_tz(ctx)
    prefill = {}
    if text.strip():
        q = quick.parse_event(text, ctx.now(), model.prefs(ctx)["week_start"])
        prefill = {"title": q.title, "start": q.start, "end": q.end, "all_day": q.all_day, "rrule": q.rrule, "location": q.location}
    elif start:
        try:
            s = datetime.fromisoformat(start)
            e = datetime.fromisoformat(end) if end else s + timedelta(hours=1)
            s = s.replace(tzinfo=tz) if s.tzinfo is None else s
            e = e.replace(tzinfo=tz) if e.tzinfo is None else e
            prefill = {"start": s.astimezone(recur.UTC), "end": e.astimezone(recur.UTC)}
        except ValueError:
            prefill = {}
    elif d:
        day = _day(d, ctx.now().date())
        if all_day:
            prefill = {"start": day, "end": day + timedelta(days=1), "all_day": True}
        else:
            s = recur.local_dt(day, "09:00", tz) if day != ctx.now().date() else None
            if s is not None:
                prefill = {"start": s.astimezone(recur.UTC), "end": (s + timedelta(hours=1)).astimezone(recur.UTC)}
    if calendar_id:
        prefill["calendar_id"] = calendar_id
    values = _editor_values(ctx, None, None, prefill)
    kw = {"values": values, "occ": None, "ev": None, "cal": None, "panel": bool(panel), "zones": _zones()}
    return _render(ctx, "_editor.html" if panel else "editor_page.html", page_title=ctx.t("cal.new_event"), **kw)


def _int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def editor_fields(ctx, data, base_rule="") -> tuple[dict, object]:
    """Fields of the editor form → model fields (and the label: a tag id, None, or ... when not sent)."""
    tzn = data.get("tz") if recur.valid_zone(data.get("tz")) else model.tz_name(ctx)
    tz = recur.zone(tzn)
    all_day = str(data.get("all_day", "")) in ("1", "on", "true", "True")
    today = ctx.now().date()
    sd = _day(data.get("start_date"), today)
    ed = _day(data.get("end_date"), sd)
    fields = {"all_day": all_day, "tz": tzn}
    for key in ("title", "location", "notes"):
        if key in data:
            fields[key] = data.get(key) or ""
    if all_day:
        fields["start"] = sd
        fields["end"] = max(ed, sd) + timedelta(days=1)
    else:
        st = str(data.get("start_time") or "09:00")[:5]
        et = str(data.get("end_time") or "")[:5]
        try:
            s = recur.local_dt(sd, st, tz)
        except ValueError:
            raise ValueError("bad start time")
        try:
            e = recur.local_dt(ed, et, tz) if et else s + timedelta(hours=1)
        except ValueError:
            e = s + timedelta(hours=1)
        if e <= s and ed == sd:
            e = recur.local_dt(sd + timedelta(days=1), et, tz) if et and e < s else s + timedelta(hours=1)
        fields["start"], fields["end"] = s.astimezone(recur.UTC), e.astimezone(recur.UTC)
    rep = str(data.get("repeat", "keep" if base_rule else ""))
    anchor = sd
    if rep == "keep":
        pass
    elif rep == "":
        fields["rrule"] = ""
    elif rep in ("daily", "weekly", "monthly", "monthly_nth", "yearly", "weekdays"):
        freq = {"monthly_nth": "monthly"}.get(rep, rep)
        fields["rrule"] = recur.build_rule(freq, 1, [anchor.weekday()] if rep == "weekly" else [], "nth" if rep == "monthly_nth" else "day",
                                           anchor, all_day=all_day, tz_name=tzn)
    elif rep == "custom":
        freq = str(data.get("freq") or "weekly")
        days = data.get("byday") or []
        days = [days] if isinstance(days, str) else days
        ends = str(data.get("ends") or "never")
        until = _day(data.get("until"), None) if ends == "until" and data.get("until") else None
        count = _int(data.get("count")) if ends == "count" else None
        fields["rrule"] = recur.build_rule(freq, max(1, _int(data.get("interval"), 1)), [_int(x) for x in days],
                                           str(data.get("month_mode") or "day"), anchor, until, count or None, all_day, tzn)
    if "reminders" in data or "reminders_sent" in data:
        rem = data.get("reminders") or []
        rem = [rem] if isinstance(rem, str) else rem
        fields["reminders"] = [_int(x) for x in rem if str(x).lstrip("-").isdigit() and _int(x) >= 0]
    label = ...
    if "label" in data:
        label = _int(data.get("label")) or None
    if data.get("calendar_id"):
        fields["calendar_id"] = _int(data.get("calendar_id"))
    return fields, label


def _event_payload(ctx, ev, message):
    return {"message": message, "id": ev["id"], "link": ctx.url(f"/e/{ev['id']}"),
            "day": (ev["start"] if ev["all_day"] else ev["start"].astimezone(model.user_tz(ctx)).date()).isoformat()}


@router.post("/events")
async def create(request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    fields, label = _guard(lambda: editor_fields(ctx, data))
    cid = fields.pop("calendar_id", None) or model.default_calendar(ctx)["id"]
    ev = _guard(lambda: model.create_event(ctx, cid, fields, label=None if label is ... else label))
    msg = ctx.t("cal.added", title=ev["title"], when=views.short_day(ctx, ev["start"] if ev["all_day"] else ev["start"].astimezone(model.user_tz(ctx)).date()))
    return _answer(request, ctx, {**data, "next": data.get("next") or f"/?d={_event_payload(ctx, ev, '')['day']}"}, _event_payload(ctx, ev, msg))


@router.post("/e/{eid}")
async def update(request: Request, eid: int, ctx: AppContext = Depends(context)):
    data = await _data(request)
    ev, _cal = _guard(lambda: model.get_event(ctx, eid, "edit"))
    master = model.master_of(ctx, ev)
    fields, label = _guard(lambda: editor_fields(ctx, data, master["rrule"]))
    scope = str(data.get("scope") or "all")
    stamp = str(data.get("occ") or "") or None
    out = _guard(lambda: model.update_event(ctx, eid, fields, scope if scope in ("this", "following", "all") else "all", stamp, label))
    return _answer(request, ctx, {**data, "next": data.get("next") or f"/?d={_event_payload(ctx, out, '')['day']}"},
                   _event_payload(ctx, out, ctx.t("cal.saved", title=out["title"])))


@router.post("/e/{eid}/move")
async def move(request: Request, eid: int, ctx: AppContext = Depends(context)):
    """Drag and drop: new start and end of one occurrence (ISO; without offset = the person's time zone), or a day
    (``start_day``) for a move in the month view or the all-day row."""
    data = await _data(request)
    ev, _cal = _guard(lambda: model.get_event(ctx, eid, "edit"))
    fields = {}
    try:
        if data.get("start_day"):
            sd = date.fromisoformat(str(data["start_day"]))
            if ev["all_day"]:
                o, _e, _c = model.occurrence(ctx, eid, data.get("occ") or None)
                fields = {"start": sd, "end": sd + (o["end"] - o["start"])}
            else:
                o, _e, _c = model.occurrence(ctx, eid, data.get("occ") or None)
                tz = model.user_tz(ctx)
                s = o["start"].astimezone(tz)
                ns = datetime.combine(sd, s.timetz().replace(tzinfo=None), tzinfo=tz)
                fields = {"start": ns.astimezone(recur.UTC), "end": (ns + (o["end"] - o["start"])).astimezone(recur.UTC)}
        else:
            tz = model.user_tz(ctx)
            s = datetime.fromisoformat(str(data["start"]))
            e = datetime.fromisoformat(str(data["end"]))
            s = s.replace(tzinfo=tz) if s.tzinfo is None else s          # wall-clock times of the person's zone
            e = e.replace(tzinfo=tz) if e.tzinfo is None else e
            fields = {"start": s.astimezone(recur.UTC), "end": e.astimezone(recur.UTC), "all_day": False}
    except (KeyError, ValueError) as exc:
        raise HTTPException(400, str(exc))
    except model.NotFound:
        raise HTTPException(404)
    scope = str(data.get("scope") or "this")
    out = _guard(lambda: model.update_event(ctx, eid, fields, scope if scope in ("this", "following", "all") else "this",
                                            data.get("occ") or None))
    return JSONResponse(_event_payload(ctx, out, ctx.t("cal.moved", title=out["title"])))


@router.post("/e/{eid}/delete")
async def delete(request: Request, eid: int, ctx: AppContext = Depends(context)):
    data = await _data(request)
    scope = str(data.get("scope") or "all")
    got = _guard(lambda: model.delete_event(ctx, eid, scope if scope in ("this", "following", "all") else "all", data.get("occ") or None))
    return _answer(request, ctx, data, {"message": ctx.t("cal.deleted", title=got["title"])})


@router.post("/e/{eid}/duplicate")
async def duplicate(request: Request, eid: int, ctx: AppContext = Depends(context)):
    data = await _data(request)
    ev = _guard(lambda: model.duplicate_event(ctx, eid))
    return _answer(request, ctx, {**data, "next": f"/e/{ev['id']}"}, _event_payload(ctx, ev, ctx.t("cal.duplicated", title=ev["title"])))


# --- Quick add ------------------------------------------------------------------------------------------------------------

def quick_preview(ctx, text):
    q = quick.parse_event(text, ctx.now(), model.prefs(ctx)["week_start"])
    occ = {"all_day": q.all_day, "start": q.start, "end": q.end}
    detail = views.when_text(ctx, occ)
    if q.rrule:
        anchor = q.start if q.all_day else q.start.astimezone(model.user_tz(ctx))
        detail += " · " + recur.describe(q.rrule, anchor, views.lang(ctx))
    if q.location:
        detail += " · " + q.location
    return q, detail


@router.get("/quick/preview")
def preview(text: str = "", ctx: AppContext = Depends(context)):
    if not text.strip():
        return JSONResponse({"title": "", "detail": ""})
    q, detail = quick_preview(ctx, text[:300])
    return JSONResponse({"title": q.title or ctx.t("cal.untitled_event"), "detail": detail, "ok": bool(q.title)})


def quick_create(ctx, text, calendar_id=None):
    q, detail = quick_preview(ctx, text[:300])
    if not q.title:
        raise ValueError("an event needs a title")
    cal = model.get_calendar(ctx, calendar_id, "edit") if calendar_id else model.default_calendar(ctx)
    p = model.prefs(ctx)
    reminders = [] if q.all_day or p["reminder"] < 0 else [p["reminder"]]
    ev = model.create_event(ctx, cal["id"], {"title": q.title, "start": q.start, "end": q.end, "all_day": q.all_day,
                                            "rrule": q.rrule, "location": q.location, "tz": model.tz_name(ctx), "reminders": reminders})
    return ev, detail


@router.post("/quick")
async def quick_add(request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    ev, detail = _guard(lambda: quick_create(ctx, str(data.get("text") or ""), data.get("calendar_id") or None))
    payload = _event_payload(ctx, ev, ctx.t("cal.added", title=ev["title"], when=detail))
    return _answer(request, ctx, {**data, "next": f"/?d={payload['day']}"}, payload)


# --- Preferences, calendars, labels -------------------------------------------------------------------------------------

@router.post("/prefs")
async def prefs(request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    changes = {k: v for k, v in data.items() if k in model.PREFS and k != "hidden_tags"}
    if "show_tasks_sent" in data:
        changes["show_tasks"] = data.get("show_tasks", "0")
    if "show_meals_sent" in data:
        changes["show_meals"] = data.get("show_meals", "0")
    if "holidays_on" in data:
        changes["holidays"] = (data.get("holidays") or "FR") if str(data.get("holidays_on")) == "1" else ""
    if "tz2_on" in data:
        changes["tz2"] = (data.get("tz2") or "America/New_York") if str(data.get("tz2_on")) == "1" else ""
    p = model.save_prefs(ctx, **changes)
    return _answer(request, ctx, data, {"ok": True, "prefs": {k: v for k, v in p.items() if k != "hidden_tags"}})


@router.post("/c/new")
async def new_calendar(request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    share = data.get("share") or []
    share = [share] if isinstance(share, str) else share
    is_group = str(data.get("group", "")) == "1"
    roles = {s: (data.get(f"role_{s}") if data.get(f"role_{s}") in ("read", "edit") else "edit") for s in share}
    c = _guard(lambda: model.create_calendar(ctx, str(data.get("name") or ""), data.get("color"),
                                             roles or None, is_group=is_group))
    return _answer(request, ctx, data, {"message": ctx.t("cal.calendar_made", name=c["display_name"]), "id": c["id"]})


@router.post("/c/{cid}")
async def edit_calendar(request: Request, cid: int, ctx: AppContext = Depends(context)):
    data = await _data(request)
    c = _guard(lambda: model.update_calendar(ctx, cid, data.get("name"), data.get("color")))
    return _answer(request, ctx, data, {"message": ctx.t("cal.calendar_saved", name=c["display_name"])})


@router.post("/c/{cid}/share")
async def share_calendar(request: Request, cid: int, ctx: AppContext = Depends(context)):
    data = await _data(request)
    entries = {k[5:]: v for k, v in data.items() if k.startswith("role_") and v in ("busy", "read", "edit")}
    got = _guard(lambda: model.set_members(ctx, cid, entries))
    return _answer(request, ctx, data, {"message": ctx.t("cal.shared_saved"), "members": got})


@router.post("/c/{cid}/hidden")
async def hide_calendar(request: Request, cid: int, ctx: AppContext = Depends(context)):
    data = await _data(request)
    _guard(lambda: model.set_hidden(ctx, cid, str(data.get("hidden", "1")) == "1"))
    return _answer(request, ctx, data, {"ok": True})


@router.post("/c/{cid}/delete")
async def delete_calendar(request: Request, cid: int, ctx: AppContext = Depends(context)):
    data = await _data(request)
    c = _guard(lambda: model.get_calendar(ctx, cid))
    if c["is_owner"]:
        _guard(lambda: model.delete_calendar(ctx, cid))
    else:
        _guard(lambda: model.leave_calendar(ctx, cid))
    return _answer(request, ctx, data, {"message": ctx.t("cal.calendar_removed", name=c["display_name"])})


@router.post("/c/{cid}/leave")
async def leave_calendar(request: Request, cid: int, ctx: AppContext = Depends(context)):
    data = await _data(request)
    _guard(lambda: model.leave_calendar(ctx, cid))
    return _answer(request, ctx, data, {"ok": True})


@router.post("/labels")
async def new_label(request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    tag = _guard(lambda: ctx.tag_create(str(data.get("name") or ""), str(data.get("color") or "")))
    return _answer(request, ctx, data, {"id": tag.id, "name": tag.name, "tone": tag.tone})


@router.post("/labels/{tid}/toggle")
async def toggle_label(request: Request, tid: int, ctx: AppContext = Depends(context)):
    data = await _data(request)
    hidden = set(model.prefs(ctx)["hidden_tags"])
    hidden.symmetric_difference_update({tid})
    model.save_prefs(ctx, hidden_tags=sorted(hidden))
    return _answer(request, ctx, data, {"hidden": tid in hidden})


@router.post("/tasks/{tid}/done")
async def task_done(request: Request, tid: int, ctx: AppContext = Depends(context)):
    """Tick a task shown in the calendar, through the Tasks app's own action (one source of truth)."""
    data = await _data(request)
    try:
        ctx.call_action("tasks__complete_tasks", ids=[tid])
    except (KeyError, ValueError):
        raise HTTPException(404)
    return _answer(request, ctx, data, {"message": ctx.t("cal.task_done")})


# --- Subscribe link -------------------------------------------------------------------------------------------------------

@router.post("/feed")
async def make_feed(request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    model.feed_token(ctx, create=True, reset=str(data.get("reset", "")) == "1")
    return _answer(request, ctx, data, {"url": _feed_url(ctx)})


@router.post("/feed/delete")
async def drop_feed(request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    model.drop_feed(ctx)
    return _answer(request, ctx, data, {"ok": True})


@public_router.get("/feed/{token}.ics")
def feed(token: str, ctx: AppContext = Depends(context)):
    """The private subscribe link: the person's events (own calendars and the ones shared with them in full), read-only."""
    uid = model.feed_user(ctx.db, token)
    if uid is None:
        raise HTTPException(404)
    items = feed_items(ctx, uid)
    return Response(ical.feed(items, "Oustal"), media_type="text/calendar; charset=utf-8",
                    headers={"Cache-Control": "private, max-age=300"})


def feed_items(ctx, uid):
    rows = ctx.db.execute("SELECT c.id FROM calendars c LEFT JOIN members m ON m.calendar_id = c.id AND m.user_id = ? "
                          "WHERE c.owner_id = ? OR m.role IN ('read', 'edit')", (uid, uid)).fetchall()
    ids = [r["id"] for r in rows]
    if not ids:
        return []
    marks = ",".join("?" for _ in ids)
    cutoff = recur.iso_utc(datetime.now(recur.UTC) - timedelta(days=180))
    out = []
    for r in ctx.db.execute(f"SELECT * FROM events WHERE deleted = 0 AND parent_id IS NULL AND calendar_id IN ({marks}) AND span_end > ?",
                            (*ids, cutoff)).fetchall():
        m = model._event(r)
        overrides = [model._event(o) for o in ctx.db.execute("SELECT * FROM events WHERE parent_id = ? AND deleted = 0", (m["id"],))]
        out.append((m, overrides))
    return out


# --- Settings: connected calendars, subscriptions, preferences -------------------------------------------------------------

def _settings(ctx, request, error="", **kw):
    conf = sync.google_config(ctx)
    return _render(ctx, "settings.html", page_title=ctx.t("cal.settings"), accounts=sync.accounts(ctx), subs=sync.subscriptions(ctx),
                   google_ready=bool(conf["client_id"] and conf["has_secret"]), google_conf=conf, redirect_uri=sync.redirect_uri(ctx),
                   error=error, is_admin=bool(ctx.user and ctx.user.is_admin), feed_url=_feed_url(ctx),
                   tz_label=model.tz_name(ctx), every={"google": sync.GOOGLE_EVERY_MINUTES, "caldav": sync.CALDAV_EVERY_MINUTES}, **kw)


@router.get("/settings")
def settings_page(request: Request, ctx: AppContext = Depends(context)):
    return _settings(ctx, request, error=request.query_params.get("error", ""), notice=request.query_params.get("notice", ""))


def _settings_back(ctx, request, payload, error=""):
    if _fetch(request):
        return JSONResponse(payload, status_code=400 if error else 200)
    q = {"error": error} if error else ({"notice": payload.get("message", "")} if payload.get("message") else {})
    return RedirectResponse(ctx.url("/settings") + ("?" + urlencode(q) if q else ""), status_code=303)


@router.post("/settings/prefs")
async def settings_prefs(request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    model.save_prefs(ctx, **{k: v for k, v in data.items() if k in ("week_start", "reminder", "default_calendar")})
    return _settings_back(ctx, request, {"message": ctx.t("cal.prefs_saved")})


@router.post("/accounts/caldav")
async def add_caldav(request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    kind = "icloud" if data.get("kind") == "icloud" else "caldav"
    try:
        account = sync.add_caldav(ctx, kind, str(data.get("url") or ""), str(data.get("username") or "").strip(), str(data.get("password") or ""))
    except caldav.AuthError:
        return _settings_back(ctx, request, {"error": "auth"}, ctx.t("cal.acc.err_auth"))
    except (caldav.DavError, ValueError) as exc:
        return _settings_back(ctx, request, {"error": str(exc)}, ctx.t("cal.acc.err_other", error=str(exc)))
    return _settings_back(ctx, request, {"message": ctx.t("cal.acc.added", name=account["name"]), "id": account["id"],
                                         "calendars": account["discovered"]})


@router.post("/accounts/{aid}/calendars")
async def account_calendars(request: Request, aid: int, ctx: AppContext = Depends(context)):
    data = await _data(request)
    urls = data.get("url") or []
    urls = [urls] if isinstance(urls, str) else urls
    _guard(lambda: sync.choose_calendars(ctx, aid, urls))
    result = sync.sync_account(ctx, aid) if urls else {}
    return _settings_back(ctx, request, {"message": ctx.t("cal.acc.chosen"), "sync": result})


@router.post("/accounts/{aid}/sync")
async def account_sync(request: Request, aid: int, ctx: AppContext = Depends(context)):
    _guard(lambda: sync.get_account(ctx, aid))
    result = sync.sync_account(ctx, aid)
    if result.get("error"):
        return _settings_back(ctx, request, {"error": result["error"], "sync": result}, ctx.t("cal.acc.sync_failed", error=result["error"]))
    return _settings_back(ctx, request, {"message": ctx.t("cal.acc.synced", n=result["pulled"] + result["pushed"]), "sync": result})


@router.post("/accounts/{aid}/rediscover")
async def account_rediscover(request: Request, aid: int, ctx: AppContext = Depends(context)):
    account = _guard(lambda: sync.get_account(ctx, aid))
    try:
        sync.rediscover(ctx, account)
    except (caldav.DavError, google.GoogleError) as exc:
        return _settings_back(ctx, request, {"error": str(exc)}, ctx.t("cal.acc.err_other", error=str(exc)))
    return _settings_back(ctx, request, {"message": ctx.t("cal.acc.refreshed")})


@router.post("/accounts/{aid}/password")
async def account_password(request: Request, aid: int, ctx: AppContext = Depends(context)):
    data = await _data(request)
    _guard(lambda: sync.update_password(ctx, aid, str(data.get("password") or "")))
    result = sync.sync_account(ctx, aid)
    return _settings_back(ctx, request, {"message": ctx.t("cal.acc.password_saved"), "sync": result})


@router.post("/accounts/{aid}/delete")
async def account_delete(request: Request, aid: int, ctx: AppContext = Depends(context)):
    _guard(lambda: sync.remove_account(ctx, aid))
    return _settings_back(ctx, request, {"message": ctx.t("cal.acc.removed")})


@router.post("/subscriptions")
async def add_subscription(request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    try:
        c = sync.add_subscription(ctx, str(data.get("name") or ""), str(data.get("url") or ""), data.get("color"))
    except ValueError as exc:
        return _settings_back(ctx, request, {"error": str(exc)}, ctx.t("cal.acc.err_other", error=str(exc)))
    return _settings_back(ctx, request, {"message": ctx.t("cal.sub.added", name=c["display_name"]), "id": c["id"]})


@router.post("/subscriptions/{cid}/sync")
async def subscription_sync(request: Request, cid: int, ctx: AppContext = Depends(context)):
    c = _guard(lambda: model.get_calendar(ctx, cid, "owner"))
    if c["kind"] != "ics":
        raise HTTPException(404)
    try:
        sync.sync_ics(ctx, c)
    except (caldav.DavError, ValueError) as exc:
        sync._cal_error(ctx, c["id"], str(exc))
        return _settings_back(ctx, request, {"error": str(exc)}, ctx.t("cal.acc.sync_failed", error=str(exc)))
    return _settings_back(ctx, request, {"message": ctx.t("cal.sub.refreshed")})


@router.post("/settings/google")
async def google_settings(request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    _guard(lambda: sync.save_google_config(ctx, str(data.get("client_id") or ""), str(data.get("client_secret") or "")))
    return _settings_back(ctx, request, {"message": ctx.t("cal.google.saved")})


@router.get("/google/connect")
def google_connect(request: Request, ctx: AppContext = Depends(context)):
    try:
        url = sync.google_start(ctx)
    except ValueError:
        return RedirectResponse(ctx.url("/settings?" + urlencode({"error": ctx.t("cal.google.not_ready")})), status_code=303)
    return RedirectResponse(url, status_code=303)


@router.get("/google/callback")
def google_callback(request: Request, code: str = "", state: str = "", error: str = "", ctx: AppContext = Depends(context)):
    if error or not code:
        return RedirectResponse(ctx.url("/settings?" + urlencode({"error": ctx.t("cal.google.refused")})), status_code=303)
    try:
        account = sync.google_finish(ctx, code, state)
    except (ValueError, google.GoogleError) as exc:
        return RedirectResponse(ctx.url("/settings?" + urlencode({"error": ctx.t("cal.acc.err_other", error=str(exc))})), status_code=303)
    sync.sync_account(ctx, account["id"])
    return RedirectResponse(ctx.url("/settings?" + urlencode({"notice": ctx.t("cal.acc.added", name=account["name"])})), status_code=303)
