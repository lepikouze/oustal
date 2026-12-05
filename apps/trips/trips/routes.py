"""Pages and actions of Trips, mounted by the core under /apps/trips (sign-in and CSRF checked before).

A person sees only their own trips and those shared with them; someone who has not added Trips to their Apps page
gets a page saying so. Every action works as a plain form post (redirect back, with the undo banner) and as a fetch
call answering JSON (``X-Requested-With: fetch``): ``{"message", "undo", "reload" | "redirect"}``. After every change
the calendar job is started (it does something only for trips linked to a calendar)."""
from __future__ import annotations

import dataclasses
import re
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

from oustal_sdk import AIError, AppContext, MenuItem, PrimaryAction, Tab, context

from . import airports, confirm, hooks, links, logic, model, packing as packing_mod, views
from . import tz as tzm

router = APIRouter()
GATE = "trips__list_trips"            # one of Trips' actions: present when Trips is on the person's Apps page
TABS = ("plan", "bookings", "documents", "packing", "money", "check", "settings")


# --- Plumbing ----------------------------------------------------------------------------------------------------------------

def allowed(ctx) -> bool:
    try:
        return ctx.user is not None and GATE in ctx.actions()
    except Exception:
        return False


def member(ctx: AppContext = Depends(context)):
    if not allowed(ctx):
        raise HTTPException(403, "Trips is not on your Apps page")
    return ctx


def _fetch(request: Request) -> bool:
    return request.headers.get("x-requested-with") == "fetch" or "application/json" in request.headers.get("accept", "")


async def _data(request: Request) -> dict:
    if request.headers.get("content-type", "").startswith("application/json"):
        try:
            data = await request.json()
        except ValueError:
            raise HTTPException(400, "bad json")
        return data if isinstance(data, dict) else {}
    form = await request.form()
    out = {}
    for key in form.keys():
        if key == "_csrf":
            continue
        values = form.getlist(key)
        if key.endswith("[]"):
            out[key[:-2]] = [v for v in values if isinstance(v, str)]
        else:
            out[key] = values[-1] if values else ""
    return out


def _next(data, default="/"):
    target = str(data.get("next") or default)
    if not target.startswith("/") or target.startswith("//") or "\\" in target:
        target = default
    return target


def _answer(request, ctx, data, default="/", flash="", undo="", kind="ok", redirect=None, kick=True, **payload):
    """JSON for the page script, else a redirect (with the undo banner when there is something to take back)."""
    kw = payload.pop("kw", {})
    message = payload.pop("message", None) or (ctx.t(flash, **kw) if flash else "")
    if kick and kind == "ok":
        links.kick(ctx)
    target = redirect or _next(data, default)
    if _fetch(request):
        out = {"ok": kind == "ok", "message": message, **payload}
        if undo:
            out["undo"] = ctx.url(f"/undo/{undo}")
        if redirect:
            out["redirect"] = ctx.url(redirect)
        return JSONResponse(out, status_code=200 if kind == "ok" else 400)
    if undo:
        sep = "&" if "?" in target else "?"
        target = f"{target}{sep}{urlencode({'undo': undo, 'msg': flash or 'trips.saved'})}"
    elif message and ctx.request is not None:
        ctx.request.session["flash"] = {"key": flash or "trips.saved", "kind": "err" if kind != "ok" else "ok", "kw": kw}
    return RedirectResponse(ctx.url(target), status_code=303)


def _fail(request, ctx, data, key, default="/", **kw):
    return _answer(request, ctx, data, default=default, flash=key, kind="err", kick=False, kw=kw)


def _here(ctx):
    req = ctx.request
    base = ctx.url("").rstrip("/")
    return str(req.url.path).removeprefix(base) + (("?" + req.url.query) if req.url.query else "")


def _not_member(ctx):
    return ctx.render("not_member.html", status_code=403, page_title=ctx.t("trips.name"))


def _spec(ctx, trip=None, tab="trips"):
    """The app bar of the page: on a trip's pages, the tabs lead to that trip and the main button adds what the tab
    is about; elsewhere, the app's own."""
    from . import APP
    if trip is None:
        return APP
    tid = trip["id"]
    tabs = [Tab("trips", "trips.tab.trips", "plane", "/"), Tab("plan", "trips.tab.plan", "calendar-days", f"/t/{tid}/plan"),
            Tab("bookings", "trips.tab.bookings", "ticket", f"/t/{tid}/bookings"), Tab("packing", "trips.tab.packing", "luggage", f"/t/{tid}/packing"),
            Tab("money", "trips.tab.money", "wallet", f"/t/{tid}/money")]
    primary = None
    if trip["can_edit"]:
        primary = {"plan": PrimaryAction("trips.plan.add", "plus", f"/t/{tid}/plan?add=1"),
                   "bookings": PrimaryAction("trips.bk.add", "plus", f"/t/{tid}/bookings?add=1"),
                   "documents": PrimaryAction("trips.doc.add", "plus", f"/t/{tid}/documents?add=1"),
                   "packing": PrimaryAction("trips.pk.add", "plus", f"/t/{tid}/packing?add=1"),
                   "money": PrimaryAction("trips.money.add", "plus", f"/t/{tid}/money?add=1")}.get(tab)
    menu = [MenuItem("trips.menu.check", "list-checks", f"/t/{tid}/check"),
            MenuItem("trips.menu.settings", "settings", f"/t/{tid}/settings")]
    if trip["can_edit"]:
        menu.insert(0, MenuItem("trips.menu.paste", "clipboard-paste", f"/t/{tid}/bookings?paste=1"))
    menu.append(MenuItem("trips.menu.all", "plane", "/"))
    return dataclasses.replace(APP, tabs=tabs, primary_action=primary, menu=menu)


def _banner(ctx):
    undo = ctx.request.query_params.get("undo", "")
    msg = ctx.request.query_params.get("msg", "")
    text = ctx.t(msg) if re.fullmatch(r"trips\.[a-z_.]+", msg or "") else ""
    if not text or "{" in text or text == msg:
        text = ctx.t("trips.saved")
    return {"undo": ctx.url(f"/undo/{undo}"), "message": text} if re.fullmatch(r"[A-Za-z0-9_-]{8,40}", undo or "") else None


def _page(ctx, template, tab, trip=None, **kw):
    lg = views.lang(ctx)
    tab_key = {"documents": "bookings", "check": "plan", "settings": "plan"}.get(tab, tab)
    return ctx.render(template, current_tab=tab_key, page_tab=tab, here=_here(ctx), banner=_banner(ctx), lang=lg, page_spec=_spec(ctx, trip, tab),
                      v=views, logic=logic, tzm=tzm, today=ctx.now().date().isoformat(), trip=trip,
                      page_title=f"{trip['title']}" if trip else ctx.t("trips.name"),
                      money=lambda m, c=None: views.money(m, c or (trip or {}).get("currency", "EUR"), lg),
                      day_label=lambda d, **a: views.day_label(d, lg, **a), range_label=lambda a, b, **k: views.range_label(a, b, lg, **k),
                      minutes=lambda m: views.minutes(m, lg), **kw)


def _trip(ctx, tid, write=False):
    try:
        return model.trip_for(ctx.db, ctx.user.id, tid, write=write)
    except model.NotFound:
        raise HTTPException(404)
    except model.Forbidden:
        raise HTTPException(403, "read only")


def _people(ctx):
    try:
        return ctx.people(include_self=True)
    except Exception:
        return []


def _tags(ctx):
    try:
        return ctx.tags()
    except Exception:
        return []


def _head(ctx, data):
    """What every trip page shows at the top: countdown, travellers, the check's count, the note's link."""
    now = ctx.now()
    issues = logic.checks(data, now.tzinfo, now.date(), views.lang(ctx))
    serious = [c for c in issues if c["severity"] == "error"]
    return {"countdown": views.countdown(ctx, data, now.date()), "issues": issues, "serious": serious,
            "warnings": [c for c in issues if c["severity"] == "warning"],
            "note_id": links.note_of(ctx.db, ctx.user.id, data["id"]), "status": logic.status(data, now.date()),
            "nights": views.nights(data["start_date"], data["end_date"])}


def _record(ctx, data):
    try:
        ctx.record_open("trip", str(data["id"]), f"{data['emoji']} {data['title']}", f"/t/{data['id']}/plan",
                        views.range_label(data["start_date"], data["end_date"], views.lang(ctx)))
    except Exception:
        pass


def _last_trip(ctx):
    conn = ctx.db
    t = hooks.featured(ctx, conn, horizon=3650)
    if t is not None:
        return t["id"]
    trips = model.trips_for(conn, ctx.user.id)
    if not trips:
        return None
    return max(trips, key=lambda x: x["updated_at"] or 0)["id"]


# --- Home: the trips ------------------------------------------------------------------------------------------------------

def _groups(ctx, trips, today):
    groups = {"now": [], "soon": [], "draft": [], "past": []}
    for t in trips:
        data = model.load(ctx.db, t)
        st = logic.status(data, today)
        t = dict(t, status_now=st, countdown=views.countdown(ctx, data, today), places=", ".join(d["name"] for d in data["destinations"]),
                 travellers=[x["name"] for x in data["travellers"]], nights=views.nights(t["start_date"], t["end_date"]))
        if st == "active":
            groups["now"].append(t)
        elif st == "done":
            groups["past"].append(t)
        elif t["start_date"]:
            groups["soon"].append(t)
        else:
            groups["draft"].append(t)
    groups["past"].sort(key=lambda x: x["start_date"] or "", reverse=True)
    return groups


def _home(request, ctx, new=False):
    if not allowed(ctx):
        return _not_member(ctx)
    conn = ctx.db
    qp = request.query_params
    trips = model.trips_for(conn, ctx.user.id)
    tags = _tags(ctx)
    tag = model._int(qp.get("tag"))
    if tag is not None:
        keep = model.trips_with_tag(conn, ctx.user.id, tag)
        trips = [t for t in trips if t["id"] in keep]
    used = set()
    for r in conn.execute("SELECT DISTINCT tag_id FROM tags WHERE kind = 'trip' AND user_id = ?", (ctx.user.id,)):
        used.add(r[0])
    today = ctx.now().date()
    people = [p for p in _people(ctx) if p.id != ctx.user.id]
    prefill = {"title": (qp.get("title") or "")[:120], "start": tzm.norm_day(qp.get("start")), "end": tzm.norm_day(qp.get("end"))}
    return _page(ctx, "home.html", "trips", groups=_groups(ctx, trips, today), total=len(trips), show_past=qp.get("show") == "past" or tag is not None,
                 open_new=new or qp.get("new") == "1", people=people, tags=tags, used_tags=[t for t in tags if t.id in used], tag=tag,
                 emojis=model.EMOJIS, currencies=tzm.CURRENCIES, prefill=prefill)


@router.get("/")
def home(request: Request, ctx: AppContext = Depends(context)):
    return _home(request, ctx)


@router.get("/new")
def new_page(request: Request, ctx: AppContext = Depends(context)):
    return _home(request, ctx, new=True)


@router.get("/plan")
@router.get("/bookings")
@router.get("/packing")
@router.get("/money")
def tab_redirect(request: Request, ctx: AppContext = Depends(context)):
    if not allowed(ctx):
        return _not_member(ctx)
    tid = _last_trip(ctx)
    if tid is None:
        return RedirectResponse(ctx.url("/"), status_code=303)
    tab = request.url.path.rstrip("/").rsplit("/", 1)[-1]
    return RedirectResponse(ctx.url(f"/t/{tid}/{tab}"), status_code=303)


@router.post("/new")
async def create(request: Request, ctx: AppContext = Depends(member)):
    data = await _data(request)
    dests = [d.strip() for d in re.split(r"[,;\n]", str(data.get("destinations") or "")) if d.strip()]
    try:
        tid, token = model.create_trip(ctx.db, ctx.user.id, {
            "title": data.get("title"), "start": data.get("start"), "end": data.get("end"), "emoji": data.get("emoji"),
            "currency": data.get("currency"), "destinations": [{"name": d} for d in dests], "me": data.get("me") == "1",
            "accounts": data.get("accounts") or [], "share": data.get("share") or [], "names": [data.get("names") or ""]}, _people(ctx))
    except ValueError:
        return _fail(request, ctx, data, "trips.err.title", "/new")
    return _answer(request, ctx, data, flash="trips.created", undo=token, redirect=f"/t/{tid}/plan", kw={"title": data.get("title") or (dests[0] if dests else "")})


@router.post("/undo/{token}")
async def undo(token: str, request: Request, ctx: AppContext = Depends(member)):
    data = await _data(request)
    got = model.apply_undo(ctx.db, ctx.user.id, token)
    if got is None:
        return _fail(request, ctx, data, "trips.undo.gone")
    _kind, tid = got
    exists = ctx.db.execute("SELECT 1 FROM trips WHERE id = ?", (tid,)).fetchone()
    return _answer(request, ctx, data, flash="trips.undone", redirect=_next(data, f"/t/{tid}/plan") if exists else "/", reload=True)


# --- A trip: the programme --------------------------------------------------------------------------------------------------

def _load(ctx, tid):
    if not allowed(ctx):
        return None, None
    trip = _trip(ctx, tid)
    data = model.load(ctx.db, trip)
    _record(ctx, data)
    return trip, data


@router.get("/t/{tid}")
def trip_root(tid: int, ctx: AppContext = Depends(context)):
    return RedirectResponse(ctx.url(f"/t/{tid}/plan"), status_code=303)


@router.get("/t/{tid}/plan")
def plan_page(tid: int, request: Request, ctx: AppContext = Depends(context)):
    trip, data = _load(ctx, tid)
    if trip is None:
        return _not_member(ctx)
    now = ctx.now()
    today = now.date().isoformat()
    days = logic.day_summary(data, now.tzinfo)
    d = request.query_params.get("d") or ""
    if d != "ideas":
        d = tzm.norm_day(d)
        all_days = [x["date"] for x in days] + sorted({it["day"] for it in data["items"] if it["day"]})
        if not d:
            d = today if today in all_days else (days[0]["date"] if days else "ideas")
    lg = views.lang(ctx)
    head = _head(ctx, data)
    rows, stay, meta, day_issues = [], None, {}, []
    if d != "ideas":
        for r in logic.day_rows(data, d, now.tzinfo):
            if r["kind"] == "booking":
                b = r["booking"]
                zone = b.get("start_tz") if r["edge"] == "start" else (b.get("end_tz") or b.get("start_tz"))
                local = b["start_local"] if r["edge"] == "start" else b["end_local"]
                r = dict(r, text=views.moment_text(ctx, {"kind": "booking", "booking": b, "edge": r["edge"]}, lg),
                         zone=tzm.abbr(local, zone), icon=logic.TYPE_ICON.get(b["type"], "ticket"))
            rows.append(r)
        stay = logic.stay_for_night(data, d)
        meta = data["days"].get(d) or {}
        day_issues = [{**c, "text": views.check_text(ctx, c, lg)} for c in head["issues"] if c.get("day") == d]
    ideas = [it for it in data["items"] if not it["day"]]
    prio = {"must": 0, "want": 1, "maybe": 2, "": 3, None: 3}
    ideas.sort(key=lambda it: (prio.get(it["priority"], 3), it["position"], it["id"]))
    trip_days = [x["date"] for x in days]
    extra = sorted({it["day"] for it in data["items"] if it["day"] and it["day"] not in trip_days})
    return _page(ctx, "plan.html", "plan", trip, data=data, head=head, days=days, extra_days=extra, d=d, rows=rows, stay=stay, meta=meta,
                 day_issues=day_issues, ideas=ideas, zone=logic.day_zone(data, d) if d != "ideas" else "",
                 place=logic.place_of_day(data, d) if d != "ideas" else "", open_add=request.query_params.get("add") == "1",
                 item_types=model.ITEM_TYPES, priorities=model.PRIORITIES, item_icon=logic.ITEM_ICON,
                 bookings=data["bookings"], day_choices=trip_days + extra)


async def _guard(request, ctx, tid, write=True):
    data = await _data(request)
    try:
        trip = model.trip_for(ctx.db, ctx.user.id, tid, write=write)
    except model.NotFound:
        raise HTTPException(404)
    except model.Forbidden:
        return data, None
    return data, trip


def _ro(request, ctx, data, tid):
    return _fail(request, ctx, data, "trips.err.read_only", f"/t/{tid}/plan")


def _item_data(data):
    keys = ("title", "time", "duration_min", "type", "place", "address", "area", "cost", "currency", "url", "travel_after", "priority",
            "hours", "status", "notes", "day", "booking_id")
    out = {k: data[k] for k in keys if k in data}
    if "book_ahead_sent" in data:
        out["book_ahead"] = data.get("book_ahead") == "1"
    return out


@router.post("/t/{tid}/items")
async def item_add(tid: int, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid)
    if trip is None:
        return _ro(request, ctx, data, tid)
    row = _item_data(data)
    day = row.get("day") or ""
    try:
        _ids, token = model.add_items(ctx.db, ctx.user.id, tid, [row], kind="items_added")
    except ValueError:
        return _fail(request, ctx, data, "trips.err.title", f"/t/{tid}/plan?d={day or 'ideas'}")
    return _answer(request, ctx, data, default=f"/t/{tid}/plan?d={day or 'ideas'}", flash="trips.plan.added" if day else "trips.plan.idea_added",
                   undo=token, reload=True)


@router.post("/t/{tid}/items/{iid}")
async def item_edit(tid: int, iid: int, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid)
    if trip is None:
        return _ro(request, ctx, data, tid)
    try:
        token = model.update_item(ctx.db, ctx.user.id, tid, iid, _item_data(data))
    except model.NotFound:
        raise HTTPException(404)
    except ValueError:
        return _fail(request, ctx, data, "trips.err.title", f"/t/{tid}/plan")
    return _answer(request, ctx, data, default=f"/t/{tid}/plan", flash="trips.saved", undo=token, reload=True)


@router.post("/t/{tid}/items/{iid}/{op}")
async def item_op(tid: int, iid: int, op: str, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid)
    if trip is None:
        return _ro(request, ctx, data, tid)
    conn = ctx.db
    try:
        if op == "place":
            day = tzm.norm_day(data.get("day"))
            token = model.place_item(conn, ctx.user.id, tid, iid, day)
            flash, kw = ("trips.plan.placed", {"day": views.day_label(day, views.lang(ctx))}) if day else ("trips.plan.to_ideas", {})
            return _answer(request, ctx, data, default=f"/t/{tid}/plan", flash=flash, kw=kw, undo=token, reload=True)
        if op in ("up", "down"):
            token = model.move_item(conn, ctx.user.id, tid, iid, op)
            return _answer(request, ctx, data, default=f"/t/{tid}/plan", undo=token, reload=True, flash="trips.saved")
        if op == "delete":
            token = model.delete_item(conn, ctx.user.id, tid, iid)
            return _answer(request, ctx, data, default=f"/t/{tid}/plan", flash="trips.deleted", undo=token, reload=True)
        if op == "done":
            it = model.get_item(conn, tid, iid)
            token = model.update_item(conn, ctx.user.id, tid, iid, {"status": "planned" if it["status"] == "done" else "done"})
            return _answer(request, ctx, data, default=f"/t/{tid}/plan", flash="trips.saved", undo=token, reload=True)
    except model.NotFound:
        raise HTTPException(404)
    raise HTTPException(404)


@router.post("/t/{tid}/days/{day}")
async def day_edit(tid: int, day: str, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid)
    if trip is None:
        return _ro(request, ctx, data, tid)
    if data.get("sort") == "1":
        token = model.sort_day(ctx.db, ctx.user.id, tid, tzm.norm_day(day))
    else:
        try:
            token = model.set_day(ctx.db, ctx.user.id, tid, day, {k: data[k] for k in ("theme", "notes", "tz") if k in data})
        except ValueError:
            raise HTTPException(400)
    return _answer(request, ctx, data, default=f"/t/{tid}/plan?d={day}", flash="trips.saved", undo=token, reload=True)


@router.get("/t/{tid}/check")
def check_page(tid: int, ctx: AppContext = Depends(context)):
    trip, data = _load(ctx, tid)
    if trip is None:
        return _not_member(ctx)
    head = _head(ctx, data)
    lg = views.lang(ctx)
    rows = []
    for c in head["issues"]:
        if c.get("document_id"):
            link = f"/t/{tid}/documents#doc-{c['document_id']}"
        elif c.get("booking_ids"):
            link = f"/t/{tid}/bookings?b={c['booking_ids'][0]}#b-{c['booking_ids'][0]}"
        elif c.get("day"):
            link = f"/t/{tid}/plan?d={c['day']}"
        elif c["kind"] == "missing_rate":
            link = f"/t/{tid}/money#rates"
        else:
            link = f"/t/{tid}/plan"
        rows.append({**c, "text": views.check_text(ctx, c, lg), "link": link})
    return _page(ctx, "check.html", "check", trip, data=data, head=head, rows=rows)


# --- Bookings and documents ------------------------------------------------------------------------------------------------

@router.get("/t/{tid}/bookings")
def bookings_page(tid: int, request: Request, ctx: AppContext = Depends(context)):
    trip, data = _load(ctx, tid)
    if trip is None:
        return _not_member(ctx)
    qp = request.query_params
    f = qp.get("f") or ""
    lg = views.lang(ctx)
    head = _head(ctx, data)
    rows = []
    for b in data["bookings"]:
        if f and (b["type"] != f):
            continue
        dur = None
        if b["type"] in model.TRANSPORT and b["start_local"] and b["end_local"]:
            dd = tzm.duration(b["start_local"], b["start_tz"], b["end_local"], b["end_tz"], ctx.now().tzinfo)
            dur = int(dd.total_seconds() // 60) if dd is not None else None
        rows.append({**b, "label": logic.booking_label(b, lg), "icon": logic.TYPE_ICON.get(b["type"], "ticket"), "duration": dur,
                     "issues": [{**c, "text": views.check_text(ctx, c, lg)} for c in head["issues"] if b["id"] in (c.get("booking_ids") or [])],
                     "from_city": airports.city(b["from_code"], lg), "to_city": airports.city(b["to_code"], lg),
                     "start_abbr": tzm.abbr(b["start_local"], b["start_tz"]), "end_abbr": tzm.abbr(b["end_local"], b["end_tz"] or b["start_tz"])})
    types = sorted({b["type"] for b in data["bookings"]}, key=model.BOOKING_TYPES.index)
    open_id = model._int(qp.get("b"))
    return _page(ctx, "bookings.html", "bookings", trip, data=data, head=head, rows=rows, f=f, types=types, open_id=open_id,
                 open_add=qp.get("add") == "1", open_paste=qp.get("paste") == "1", ai_ok=_ai_ok(ctx),
                 booking_types=model.BOOKING_TYPES, booking_statuses=model.BOOKING_STATUSES, currencies=tzm.CURRENCIES,
                 zones=_zones(data))


def _ai_ok(ctx):
    try:
        return bool(ctx.ai_available())
    except Exception:
        return False


def _zones(data):
    """Time zones offered in the forms: the trip's places, the airports' zones in the trip, then common ones."""
    seen = []
    for d in data["destinations"]:
        if d["tz"]:
            seen.append(d["tz"])
    for b in data["bookings"]:
        seen += [z for z in (b["start_tz"], b["end_tz"]) if z]
    seen += ["Europe/Paris", "Europe/London", "Europe/Lisbon", "Europe/Madrid", "Europe/Rome", "Europe/Berlin", "Europe/Athens",
             "Africa/Casablanca", "America/New_York", "America/Montreal", "America/Los_Angeles", "Asia/Tokyo", "Asia/Bangkok",
             "Indian/Reunion", "America/Martinique", "America/Guadeloupe", "Pacific/Tahiti", "UTC"]
    return list(dict.fromkeys(seen))


def _booking_data(data):
    keys = ("type", "title", "provider", "number", "from_code", "to_code", "from_place", "to_place", "address", "terminal", "seat", "cabin",
            "confirmation", "cost", "currency", "status", "url", "phone", "notes", "start_date", "start_time", "end_date", "end_time",
            "start_tz", "end_tz")
    out = {k: data[k] for k in keys if k in data}
    if "paid_sent" in data:
        out["paid"] = data.get("paid") == "1"
    if "travellers_sent" in data:
        out["travellers"] = data.get("travellers") or []
    for z in ("start_tz", "end_tz"):
        if out.get(z) == "":
            out.pop(z)
    return out


@router.post("/t/{tid}/bookings")
async def booking_add(tid: int, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid)
    if trip is None:
        return _ro(request, ctx, data, tid)
    try:
        bid, warn, token = model.add_booking(ctx.db, ctx.user.id, tid, _booking_data(data))
    except ValueError as exc:
        return _fail(request, ctx, data, "trips.err.booking", f"/t/{tid}/bookings?add=1", why=str(exc))
    return _answer(request, ctx, data, default=f"/t/{tid}/bookings?b={bid}#b-{bid}", flash="trips.bk.added", undo=token,
                   redirect=f"/t/{tid}/bookings?b={bid}#b-{bid}")


@router.post("/t/{tid}/bookings/{bid}")
async def booking_edit(tid: int, bid: int, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid)
    if trip is None:
        return _ro(request, ctx, data, tid)
    try:
        if data.get("delete") == "1":
            token = model.delete_booking(ctx.db, ctx.user.id, tid, bid)
            return _answer(request, ctx, data, default=f"/t/{tid}/bookings", flash="trips.deleted", undo=token, reload=True)
        _warn, token = model.update_booking(ctx.db, ctx.user.id, tid, bid, _booking_data(data))
    except model.NotFound:
        raise HTTPException(404)
    except ValueError as exc:
        return _fail(request, ctx, data, "trips.err.booking", f"/t/{tid}/bookings?b={bid}", why=str(exc))
    return _answer(request, ctx, data, default=f"/t/{tid}/bookings?b={bid}#b-{bid}", flash="trips.saved", undo=token, reload=True)


@router.post("/t/{tid}/paste")
async def paste(tid: int, request: Request, ctx: AppContext = Depends(member)):
    """« Coller une confirmation »: the local model reads the pasted text, the code checks what it gave."""
    data, trip = await _guard(request, ctx, tid)
    if trip is None:
        return _ro(request, ctx, data, tid)
    text = str(data.get("text") or "").strip()
    if not text:
        return _fail(request, ctx, data, "trips.paste.empty", f"/t/{tid}/bookings?paste=1")
    if not _ai_ok(ctx):
        return _fail(request, ctx, data, "trips.paste.no_ai", f"/t/{tid}/bookings")
    full = model.load(ctx.db, trip)
    try:
        answer = ctx.ai(confirm.prompt(text, ctx.now().date().isoformat()), system=confirm.SYSTEM, max_tokens=1500, timeout=180)
    except AIError:
        return _fail(request, ctx, data, "trips.paste.busy", f"/t/{tid}/bookings?paste=1")
    rows, _notes = confirm.clean(confirm.parse_answer(answer), text, full["travellers"])
    if not rows:
        return _fail(request, ctx, data, "trips.paste.nothing", f"/t/{tid}/bookings?paste=1")
    got = model.add_bookings(ctx.db, ctx.user.id, tid, rows, source="paste")
    n_ok = len(got["added"]) + len(got["updated"])
    if not n_ok:
        return _fail(request, ctx, data, "trips.paste.nothing", f"/t/{tid}/bookings?paste=1")
    first = (got["added"] + got["updated"])[0]
    return _answer(request, ctx, data, flash="trips.paste.done", kw={"n": n_ok, "skipped": len(got["skipped"])}, undo=got["undo"],
                   redirect=f"/t/{tid}/bookings?b={first}#b-{first}")


@router.get("/t/{tid}/documents")
def documents_page(tid: int, request: Request, ctx: AppContext = Depends(context)):
    trip, data = _load(ctx, tid)
    if trip is None:
        return _not_member(ctx)
    head = _head(ctx, data)
    lg = views.lang(ctx)
    issues = logic.document_issues(data, ctx.now().date())
    by_doc = {}
    for c in issues:
        if c.get("document_id"):
            by_doc.setdefault(c["document_id"], []).append(views.check_text(ctx, c, lg))
    general = [views.check_text(ctx, c, lg) for c in issues if not c.get("document_id")]
    groups = []
    for t in data["travellers"] + [None]:
        tid_ = t["id"] if t else None
        docs = [d for d in data["documents"] if d["traveller_id"] == tid_]
        if t is not None or docs:
            groups.append({"traveller": t, "docs": docs})
    return _page(ctx, "documents.html", "documents", trip, data=data, head=head, groups=groups, by_doc=by_doc, general=general,
                 open_add=request.query_params.get("add") == "1", doc_types=model.DOC_TYPES, doc_statuses=model.DOC_STATUSES)


def _doc_data(data):
    keys = ("type", "title", "country", "number", "issued", "expires", "remind_on", "status", "url", "notes", "traveller_id")
    out = {k: data[k] for k in keys if k in data}
    if not str(out.get("number") or "").strip():
        out.pop("number", None)               # left empty: the last characters already kept stay
    return out


@router.post("/t/{tid}/documents")
async def document_add(tid: int, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid)
    if trip is None:
        return _ro(request, ctx, data, tid)
    did, token = model.add_document(ctx.db, ctx.user.id, tid, _doc_data(data))
    return _answer(request, ctx, data, default=f"/t/{tid}/documents#doc-{did}", flash="trips.doc.added", undo=token, reload=True)


@router.post("/t/{tid}/documents/{did}")
async def document_edit(tid: int, did: int, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid)
    if trip is None:
        return _ro(request, ctx, data, tid)
    try:
        if data.get("delete") == "1":
            token = model.delete_document(ctx.db, ctx.user.id, tid, did)
            return _answer(request, ctx, data, default=f"/t/{tid}/documents", flash="trips.deleted", undo=token, reload=True)
        token = model.update_document(ctx.db, ctx.user.id, tid, did, _doc_data(data))
    except model.NotFound:
        raise HTTPException(404)
    return _answer(request, ctx, data, default=f"/t/{tid}/documents#doc-{did}", flash="trips.saved", undo=token, reload=True)


# --- Packing ------------------------------------------------------------------------------------------------------------------

@router.get("/t/{tid}/packing")
def packing_page(tid: int, request: Request, ctx: AppContext = Depends(context)):
    trip, data = _load(ctx, tid)
    if trip is None:
        return _not_member(ctx)
    qp = request.query_params
    who = qp.get("who") or ""
    names = logic.traveller_names(data)
    items = data["packing"]
    if who == "common":
        items = [p for p in items if p["traveller_id"] is None]
    elif model._int(who) in names:
        items = [p for p in items if p["traveller_id"] == model._int(who)]
    hide = qp.get("hide") == "1"
    shown = [p for p in items if not (hide and p["packed"])]
    cats = []
    for c in packing_mod.CATEGORIES:
        rows = [p for p in shown if p["category"] == c]
        if rows:
            cats.append({"key": c, "rows": rows, "packed": sum(1 for p in rows if p["packed"])})
    lg = views.lang(ctx)
    return _page(ctx, "packing.html", "packing", trip, data=data, head=_head(ctx, data), cats=cats, names=names, who=who, hide=hide,
                 progress=logic.packing_progress(data), templates=[(k, packing_mod.label(k, lg)) for k in packing_mod.NAMES],
                 categories=packing_mod.CATEGORIES, open_add=qp.get("add") == "1")


@router.post("/t/{tid}/packing")
async def packing_add(tid: int, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid)
    if trip is None:
        return _ro(request, ctx, data, tid)
    template = data.get("template") if data.get("template") in packing_mod.NAMES else ""
    items = []
    for name in re.split(r"[\n;]", str(data.get("name") or "")):
        if name.strip():
            items.append({"name": name.strip(), "category": data.get("category"), "traveller_id": data.get("traveller_id"),
                          "qty": data.get("qty") or 1, "essential": data.get("essential") == "1"})
    if not template and not items:
        return _fail(request, ctx, data, "trips.pk.empty", f"/t/{tid}/packing")
    travellers = [model._int(x) for x in data.get("for") or []] or None
    n, token = model.add_packing(ctx.db, ctx.user.id, tid, template, items, views.lang(ctx), travellers)
    return _answer(request, ctx, data, default=f"/t/{tid}/packing", flash="trips.pk.added", kw={"n": n}, undo=token, reload=True)


@router.post("/t/{tid}/packing/{pid}/{op}")
async def packing_op(tid: int, pid: int, op: str, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid)
    if trip is None:
        return _ro(request, ctx, data, tid)
    conn = ctx.db
    try:
        if op == "toggle":
            on = data.get("packed") == "1"
            _n, token = model.set_packed(conn, ctx.user.id, tid, [pid], on)
            prog = logic.packing_progress(model.load(conn, trip))
            return _answer(request, ctx, data, default=f"/t/{tid}/packing", undo=token, packed=on, progress=prog,
                           message=ctx.t("trips.pk.progress", packed=prog["packed"], total=prog["total"]))
        if op == "edit":
            token = model.update_packing_item(conn, ctx.user.id, tid, pid, {k: data[k] for k in ("name", "category", "qty", "traveller_id") if k in data}
                                              | ({"essential": data.get("essential") == "1"} if "essential_sent" in data else {}))
            return _answer(request, ctx, data, default=f"/t/{tid}/packing", flash="trips.saved", undo=token, reload=True)
        if op == "delete":
            _n, token = model.delete_packing(conn, ctx.user.id, tid, [pid])
            return _answer(request, ctx, data, default=f"/t/{tid}/packing", flash="trips.deleted", undo=token, reload=True)
    except model.NotFound:
        raise HTTPException(404)
    raise HTTPException(404)


@router.post("/t/{tid}/packing-all")
async def packing_all(tid: int, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid)
    if trip is None:
        return _ro(request, ctx, data, tid)
    if data.get("op") == "clear":
        ids = [p["id"] for p in model.load(ctx.db, trip)["packing"]]
        if not ids:
            return _answer(request, ctx, data, default=f"/t/{tid}/packing")
        _n, token = model.delete_packing(ctx.db, ctx.user.id, tid, ids)
        return _answer(request, ctx, data, default=f"/t/{tid}/packing", flash="trips.pk.cleared", undo=token, reload=True)
    _n, token = model.set_packed(ctx.db, ctx.user.id, tid, [], False)
    return _answer(request, ctx, data, default=f"/t/{tid}/packing", flash="trips.pk.unpacked", undo=token, reload=True)


# --- Money --------------------------------------------------------------------------------------------------------------------

@router.get("/t/{tid}/money")
def money_page(tid: int, request: Request, ctx: AppContext = Depends(context)):
    trip, data = _load(ctx, tid)
    if trip is None:
        return _not_member(ctx)
    today = ctx.now().date()
    names = logic.traveller_names(data)
    expenses = []
    for e in data["expenses"]:
        split = logic.expense_split(data, e)
        expenses.append({**e, "home": logic.expense_home(data, e), "payer": names.get(e["paid_by"], ""),
                         "among": [names[i] for i in split if i in names], "split_ids": list(split)})
    foreign = sorted({e["currency"] for e in data["expenses"]} | {b["currency"] for b in data["bookings"] if b.get("cost")} | set(data["rates"])
                     - {data["currency"]})
    return _page(ctx, "money.html", "money", trip, data=data, head=_head(ctx, data), budget=logic.budget_status(data, today),
                 settle=logic.settle_up(data), expenses=expenses, names=names, categories=model.CATEGORIES, currencies=tzm.CURRENCIES,
                 foreign=foreign, open_add=request.query_params.get("add") == "1",
                 me=(model.my_traveller(data, ctx.user.id) or {}).get("id"))


def _expense_data(data):
    out = {k: data[k] for k in ("label", "amount", "currency", "day", "category", "paid_by", "booking_id") if k in data}
    if "split" in data:
        out["split"] = data["split"]
        out["among"] = data.get("among") or []
        out["shares"] = {k[6:]: v for k, v in data.items() if k.startswith("share_") and str(v).strip()}
    return out


@router.post("/t/{tid}/expenses")
async def expense_add(tid: int, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid)
    if trip is None:
        return _ro(request, ctx, data, tid)
    try:
        _eid, token = model.add_expense(ctx.db, ctx.user.id, tid, _expense_data(data))
    except ValueError as exc:
        return _fail(request, ctx, data, "trips.err.expense", f"/t/{tid}/money?add=1", why=str(exc))
    return _answer(request, ctx, data, default=f"/t/{tid}/money", flash="trips.money.saved", undo=token, reload=True)


@router.post("/t/{tid}/expenses/{eid}")
async def expense_edit(tid: int, eid: int, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid)
    if trip is None:
        return _ro(request, ctx, data, tid)
    try:
        if data.get("delete") == "1":
            token = model.delete_expense(ctx.db, ctx.user.id, tid, eid)
            return _answer(request, ctx, data, default=f"/t/{tid}/money", flash="trips.deleted", undo=token, reload=True)
        token = model.update_expense(ctx.db, ctx.user.id, tid, eid, _expense_data(data))
    except model.NotFound:
        raise HTTPException(404)
    except ValueError as exc:
        return _fail(request, ctx, data, "trips.err.expense", f"/t/{tid}/money", why=str(exc))
    return _answer(request, ctx, data, default=f"/t/{tid}/money", flash="trips.saved", undo=token, reload=True)


@router.post("/t/{tid}/settle")
async def settle(tid: int, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid)
    if trip is None:
        return _ro(request, ctx, data, tid)
    try:
        amount = model._int(data.get("amount_minor"))
        if amount is None:
            amount = tzm.to_minor(data.get("amount"), trip["currency"])
        _sid, token = model.add_settlement(ctx.db, ctx.user.id, tid, data.get("from_id"), data.get("to_id"), amount, ctx.now().date().isoformat())
    except ValueError:
        return _fail(request, ctx, data, "trips.err.settle", f"/t/{tid}/money")
    return _answer(request, ctx, data, default=f"/t/{tid}/money", flash="trips.money.settled", undo=token, reload=True)


@router.post("/t/{tid}/rates")
async def rates(tid: int, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid)
    if trip is None:
        return _ro(request, ctx, data, tid)
    got = {k[5:]: v for k, v in data.items() if k.startswith("rate_")}
    if data.get("new_code"):
        got[data["new_code"]] = data.get("new_rate") or ""
    token = model.set_rates(ctx.db, ctx.user.id, tid, got, ctx.now().date().isoformat())
    return _answer(request, ctx, data, default=f"/t/{tid}/money#rates", flash="trips.saved", undo=token, reload=True)


@router.post("/t/{tid}/budget")
async def budget(tid: int, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid)
    if trip is None:
        return _ro(request, ctx, data, tid)
    token = model.set_budget(ctx.db, ctx.user.id, tid, {k[7:]: v for k, v in data.items() if k.startswith("budget_")})
    return _answer(request, ctx, data, default=f"/t/{tid}/money#budget", flash="trips.saved", undo=token, reload=True)


# --- Settings, sharing and the other apps ---------------------------------------------------------------------------------------

@router.get("/t/{tid}/settings")
def settings_page(tid: int, ctx: AppContext = Depends(context)):
    trip, data = _load(ctx, tid)
    if trip is None:
        return _not_member(ctx)
    people = [p for p in _people(ctx) if p.id != trip["owner_id"]]
    owner = next((p for p in _people(ctx) if p.id == trip["owner_id"]), None)
    acts = links._actions(ctx)
    tags = _tags(ctx)
    return _page(ctx, "settings.html", "settings", trip, data=data, head=_head(ctx, data), people=people, owner=owner,
                 roles=model.members(ctx.db, tid), calendars=links.calendars(ctx) if trip["can_edit"] else [],
                 has_calendar="calendar__create_event" in acts, has_tasks="tasks__add_tasks" in acts, has_notes="notes__create_note" in acts,
                 tags=tags, my_tags=set(model.tag_ids(ctx.db, ctx.user.id, "trip", tid)), emojis=model.EMOJIS, currencies=tzm.CURRENCIES,
                 statuses=model.STATUSES, kinds=model.TRAVELLER_KINDS, zones=_zones(data),
                 cal_mine=trip["cal_user_id"] in (None, ctx.user.id))


@router.post("/t/{tid}/settings")
async def settings_save(tid: int, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid)
    if trip is None:
        return _ro(request, ctx, data, tid)
    fields = {k: data[k] for k in ("title", "emoji", "start", "end", "status", "notes", "currency", "passport_months") if k in data}
    token = model.update_trip(ctx.db, ctx.user.id, tid, fields)
    return _answer(request, ctx, data, default=f"/t/{tid}/settings", flash="trips.saved", undo=token, reload=True)


@router.post("/t/{tid}/destinations")
async def destinations_save(tid: int, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid)
    if trip is None:
        return _ro(request, ctx, data, tid)
    names, zones = data.get("dname") or [], data.get("dtz") or []
    starts, ends = data.get("dstart") or [], data.get("dend") or []
    rows = []
    for i, n in enumerate(names):
        rows.append({"name": n, "tz": zones[i] if i < len(zones) else "", "start": starts[i] if i < len(starts) else "",
                     "end": ends[i] if i < len(ends) else ""})
    token = model.save_destinations(ctx.db, ctx.user.id, tid, rows)
    return _answer(request, ctx, data, default=f"/t/{tid}/settings#places", flash="trips.saved", undo=token, reload=True)


@router.post("/t/{tid}/travellers")
async def traveller_add(tid: int, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid)
    if trip is None:
        return _ro(request, ctx, data, tid)
    try:
        _new, token = model.add_traveller(ctx.db, ctx.user.id, tid, data.get("name"), None, data.get("kind") or "adult")
    except ValueError:
        return _fail(request, ctx, data, "trips.err.name", f"/t/{tid}/settings#travellers")
    return _answer(request, ctx, data, default=f"/t/{tid}/settings#travellers", flash="trips.saved", undo=token, reload=True)


@router.post("/t/{tid}/travellers/{trav}")
async def traveller_edit(tid: int, trav: int, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid)
    if trip is None:
        return _ro(request, ctx, data, tid)
    try:
        if data.get("delete") == "1":
            token = model.remove_traveller(ctx.db, ctx.user.id, tid, trav)
        else:
            fields = {k: data[k] for k in ("name", "kind", "passport_country") if k in data}
            if "is_me_sent" in data:
                fields["is_me"] = data.get("is_me") == "1"
            token = model.update_traveller(ctx.db, ctx.user.id, tid, trav, fields)
    except model.NotFound:
        raise HTTPException(404)
    return _answer(request, ctx, data, default=f"/t/{tid}/settings#travellers", flash="trips.saved", undo=token, reload=True)


@router.post("/t/{tid}/sharing")
async def sharing(tid: int, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid)
    if trip is None or not trip["is_owner"]:
        return _fail(request, ctx, data, "trips.err.owner_only", f"/t/{tid}/settings")
    roles = {k[5:]: v for k, v in data.items() if k.startswith("role_") and v in model.ROLES}
    token = model.set_sharing(ctx.db, ctx.user.id, tid, roles)
    return _answer(request, ctx, data, default=f"/t/{tid}/settings#sharing", flash="trips.saved", undo=token, reload=True)


@router.post("/t/{tid}/tags")
async def tags_save(tid: int, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid, write=False)
    ids = {t.id for t in _tags(ctx)}
    chosen = [i for i in (model._int(x) for x in data.get("tags") or []) if i in ids]
    if data.get("new_tag"):
        try:
            chosen.append(ctx.tag_create(str(data["new_tag"])[:40]).id)
        except ValueError:
            pass
    model.set_tags(ctx.db, ctx.user.id, "trip", tid, chosen)
    return _answer(request, ctx, data, default=f"/t/{tid}/settings#tags", flash="trips.saved", reload=True, kick=False)


@router.post("/t/{tid}/calendar")
async def calendar_save(tid: int, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid)
    if trip is None:
        return _ro(request, ctx, data, tid)
    cal = model._int(data.get("calendar_id"))
    if cal is not None and cal not in {c["id"] for c in links.calendars(ctx)}:
        return _fail(request, ctx, data, "trips.err.calendar", f"/t/{tid}/settings#calendar")
    links.set_calendar(ctx.db, ctx.user.id, tid, cal, data.get("journeys") == "1")
    return _answer(request, ctx, data, default=f"/t/{tid}/settings#calendar", flash="trips.cal.saved" if cal is not None else "trips.cal.off", reload=True)


def _tasks_link(ctx, tid):
    """The trip's list in Tasks, through one of its tasks (its page shows the list)."""
    row = ctx.db.execute("SELECT task_id FROM task_links WHERE trip_id = ? AND user_id = ? ORDER BY task_id LIMIT 1",
                         (tid, ctx.user.id)).fetchone()
    return f"/apps/tasks/t/{row[0]}" if row else "/apps/tasks/"


@router.post("/t/{tid}/tasks")
async def to_tasks(tid: int, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid, write=False)
    if "tasks__add_tasks" not in links._actions(ctx):
        return _fail(request, ctx, data, "trips.tasks.missing", f"/t/{tid}/settings")
    trip = _trip(ctx, tid)
    got = links.send_to_tasks(ctx, ctx.db, model.load(ctx.db, trip), with_packing=data.get("packing") == "1")
    if not got["total"] and not got["closed"]:
        return _answer(request, ctx, data, default=f"/t/{tid}/plan", flash="trips.tasks.nothing", kick=False)
    return _answer(request, ctx, data, default=f"/t/{tid}/plan", flash="trips.tasks.sent", kick=False,
                   kw={"list": got["list"], "added": got["added"], "updated": got["updated"], "closed": got["closed"]},
                   link=_tasks_link(ctx, tid))


@router.post("/t/{tid}/note")
async def to_note(tid: int, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid, write=False)
    if "notes__create_note" not in links._actions(ctx):
        return _fail(request, ctx, data, "trips.note.missing", f"/t/{tid}/settings")
    trip = _trip(ctx, tid)
    try:
        nid = links.trip_note(ctx, ctx.db, model.load(ctx.db, trip))
    except Exception:
        return _fail(request, ctx, data, "trips.err.note", f"/t/{tid}/plan")
    if _fetch(request):
        return JSONResponse({"ok": True, "message": ctx.t("trips.note.ready"), "redirect": f"/apps/notes/n/{nid}"})
    return RedirectResponse(f"/apps/notes/n/{nid}", status_code=303)


@router.post("/t/{tid}/duplicate")
async def duplicate(tid: int, request: Request, ctx: AppContext = Depends(member)):
    data, _trip_ = await _guard(request, ctx, tid, write=False)
    new, token = model.duplicate_trip(ctx.db, ctx.user.id, tid, start=data.get("start"), title=data.get("title"))
    return _answer(request, ctx, data, flash="trips.duplicated", undo=token, redirect=f"/t/{new}/plan")


@router.post("/t/{tid}/delete")
async def delete(tid: int, request: Request, ctx: AppContext = Depends(member)):
    data, trip = await _guard(request, ctx, tid)
    if trip is None or not trip["is_owner"]:
        return _fail(request, ctx, data, "trips.err.owner_only", f"/t/{tid}/settings")
    token = model.delete_trip(ctx.db, ctx.user.id, tid)
    return _answer(request, ctx, data, flash="trips.trip_deleted", undo=token, redirect="/")


@router.get("/airport")
def airport(q: str = "", ctx: AppContext = Depends(member)):
    """The zone of an airport code, for the booking form (filled as the code is typed)."""
    a = airports.get(q)
    if a is None:
        return JSONResponse({"found": False})
    return JSONResponse({"found": True, "tz": a[3], "city": airports.city(q, views.lang(ctx))})

