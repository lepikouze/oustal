"""Core pages and APIs: Today and its Customise menu, the morning summary setting, the Ctrl K palette, chat and
AI Task placeholders (lot 5), inbox, the generated stylesheet of app colours, and the JSON APIs that expose what apps
provide (Today cards, AI actions)."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from .. import morning, notify, palette, recents, today as today_mod, web
from ..auth import Redirect, admin, core_of, signed_in
from ..db import one

router = APIRouter()


@router.get("/")
def root(user=Depends(signed_in)):
    raise Redirect("/today")


def _today_context(core, request, user):
    t = web.translator_for(core, request, user)
    return t, today_mod.build(core, user, t)


@router.get("/today")
def today(request: Request, user=Depends(signed_in)):
    core = core_of(request)
    t, data = _today_context(core, request, user)
    return web.render(core, request, "pages/today.html", user, t=t, active="today", d=data)


@router.get("/api/today")
def api_today(request: Request, user=Depends(signed_in)):
    """The computed day as JSON (what the page shows)."""
    core = core_of(request)
    t, d = _today_context(core, request, user)
    return {"date": d["now"].date().isoformat(), "now": d["now"].isoformat(), "greeting": d["greeting"],
            "summary": d["summary"], "next": d["next"], "progress": d["progress"], "attention": d["attention"],
            "tiles": d["tiles"], "recents": d["recents"], "cards": d["cards"], "morning": d["morning"],
            "layout": {"hidden": sorted(d["hidden"]), "order": d["order"]}, "customise": d["customise"]}


def _grid(core, request, user):
    return today_mod.grid_sections(core, user, web.translator_for(core, request, user))


@router.put("/api/today/layout")
async def api_today_layout(request: Request, user=Depends(signed_in)):
    """Customise: ``{"hidden": [...], "order": [...]}`` (either may be left out), checked against the known cards."""
    core = core_of(request)
    web.check_csrf_header(request)
    try:
        payload = await request.json()
        return today_mod.save_layout(core, user, payload, _grid(core, request, user))
    except (ValueError, json.JSONDecodeError) as exc:
        return JSONResponse({"error": str(exc) or "invalid layout"}, status_code=422)


@router.post("/today/layout")
async def today_layout_form(request: Request, user=Depends(signed_in)):
    """The same without JavaScript: the Customise form (checkboxes, ↑/↓ buttons, reset)."""
    core = core_of(request)
    data = await web.form(request)
    grid = _grid(core, request, user)
    hidden, order = today_mod.layout(user, grid)
    if data.get("reset"):
        payload = {"hidden": [], "order": []}
    elif data.get("move"):
        key, _, way = str(data.get("move")).rpartition(":")
        if key in order:
            i = order.index(key)
            j = i - 1 if way == "up" else i + 1
            if 0 <= j < len(order):
                order[i], order[j] = order[j], order[i]
        payload = {"order": order}
    else:
        shown = set(data.getlist("show"))
        payload = {"hidden": [k for k in today_mod.all_keys(grid) if k not in shown]}
    today_mod.save_layout(core, user, payload, grid)
    raise Redirect("/today")


async def _morning_payload(request):
    if request.headers.get("content-type", "").startswith("application/json"):
        web.check_csrf_header(request)
        data = await request.json()
        if not isinstance(data, dict):
            raise HTTPException(422, "invalid")
        return data, True
    data = await web.form(request)
    return {"on": data.get("on") in ("1", "on", "true"), "time": data.get("time", "")}, request.headers.get("x-requested-with") == "fetch"


@router.put("/api/today/morning")
@router.post("/today/morning")
async def today_morning(request: Request, user=Depends(signed_in)):
    """Morning summary on/off and time (from the Today card; the same setting as the account page)."""
    core = core_of(request)
    data, as_json = await _morning_payload(request)
    at = str(data.get("time") or morning.prefs(user)["time"])
    if not morning.valid_clock(at):
        if as_json:
            return JSONResponse({"error": "time must be HH:MM"}, status_code=422)
        at = morning.prefs(user)["time"]
    result = morning.set_prefs(core, user["id"], bool(data.get("on")), at)
    if as_json:
        return result
    raise Redirect("/today")


@router.post("/api/morning/deliver")
async def api_morning_deliver(request: Request, user=Depends(admin)):
    """Run one pass of the morning summary scheduler now (the background loop does it every minute)."""
    web.check_csrf_header(request)
    return {"sent": morning.send_due(core_of(request))}


@router.get("/api/today/recents")
def api_recents(request: Request, user=Depends(signed_in)):
    return {"items": recents.listing(core_of(request), user)}


@router.post("/today/recents/clear")
async def recents_clear(request: Request, user=Depends(signed_in)):
    core = core_of(request)
    await web.form(request)
    recents.clear(core, user["id"])
    if request.headers.get("x-requested-with") == "fetch":
        return {"ok": True}
    raise Redirect("/today")


@router.delete("/api/today/recents/{app_id}/{kind}/{entity_id}")
def recents_forget(request: Request, app_id: str, kind: str, entity_id: str, user=Depends(signed_in)):
    web.check_csrf_header(request)
    recents.forget(core_of(request), user["id"], app_id, kind, entity_id)
    return {"ok": True}


@router.get("/app-colors.css")
def apps_css(request: Request):
    css = core_of(request).host.colour_css()
    return Response(css, media_type="text/css", headers={"Cache-Control": "public, max-age=31536000, immutable"})


# --- Palette (Ctrl K) ---------------------------------------------------------------------------------------------------

@router.get("/api/palette")
def api_palette(request: Request, q: str = "", when: str = "", frm: str = "", to: str = "", user=Depends(signed_in)):
    """Sections of the "Add anything" palette for what is typed (see ``oustal.palette``); ``when`` (today, yesterday,
    7d, 30d, month, custom with ``frm``/``to``) is the Date filter: chats only, browsed by period without words."""
    core = core_of(request)
    return palette.build(core, user, q, web.translator_for(core, request, user), when=when[:10], frm=frm[:10], to=to[:10])


@router.post("/api/palette/run")
async def api_palette_run(request: Request, user=Depends(signed_in)):
    """Do a command: ``{"command": "app:name", "text": "..."}`` → ``{"message", "link", "navigate"}``."""
    core = core_of(request)
    web.check_csrf_header(request)
    try:
        data = await request.json()
        if not isinstance(data, dict):
            raise ValueError
    except (ValueError, json.JSONDecodeError):
        return JSONResponse({"error": "invalid JSON"}, status_code=400)
    try:
        return palette.run(core, user, data.get("command", ""), str(data.get("text") or ""))
    except KeyError:
        return JSONResponse({"error": "unknown command"}, status_code=404)
    except ValueError as exc:
        return JSONResponse({"error": str(exc) or "invalid"}, status_code=422)


@router.get("/api/search")
def api_search(request: Request, q: str = "", user=Depends(signed_in)):
    """Plain keyword search (places and app results), flat — kept for scripts; the palette uses ``/api/palette``."""
    core = core_of(request)
    t = web.translator_for(core, request, user)
    query = q.strip()[:200]
    results = []
    if query:
        lowered = palette.norm(query)
        for p in palette.places(core, user, t):
            if not p.get("app") and any(lowered in m for m in p["match"]):
                results.append({"group": t("search.group.pages"), "title": p["title"], "detail": "", "link": p["link"], "icon": p["icon"]})
        for r in core.host.search(user, query):
            results.append({"group": r["app_name"], "title": r["title"], "detail": r["detail"], "link": r["link"],
                            "icon": r["icon"]})
    return {"query": query, "results": results}


# --- Inbox -------------------------------------------------------------------------------------------------------------

@router.get("/notifications")
def notifications_page(request: Request, user=Depends(signed_in)):
    core = core_of(request)
    items, unread = notify.inbox(core, user["id"], limit=100)
    return web.render(core, request, "pages/notifications.html", user, items=items, unread_total=unread)


@router.post("/notifications/read")
async def notifications_read(request: Request, user=Depends(signed_in)):
    core = core_of(request)
    data = await web.form(request)
    nid = data.get("id")
    notify.mark_read(core, user["id"], int(nid) if nid and str(nid).isdigit() else None)
    back = str(data.get("back", "/notifications"))
    raise Redirect(back if back.startswith("/") and not back.startswith("//") else "/notifications")


@router.get("/notifications/{nid}/open")
def notification_open(request: Request, nid: int, user=Depends(signed_in)):
    core = core_of(request)
    with core.db.tx() as conn:
        row = one(conn, "SELECT * FROM notifications WHERE id = ? AND user_id = ?", nid, user["id"])
    if not row:
        raise HTTPException(404)
    notify.mark_read(core, user["id"], nid)
    raise Redirect(row["link"] or "/notifications")


@router.get("/api/notifications")
def api_notifications(request: Request, user=Depends(signed_in)):
    core = core_of(request)
    items, unread = notify.inbox(core, user["id"], limit=30)
    return {"unread": unread, "items": [{k: i[k] for k in ("id", "title", "body", "link", "app_id", "created_at", "read_at")}
                                        for i in items]}


# --- What apps provide, as JSON --------------------------------------------------------------------------------------

@router.get("/api/today/cards")
def api_today_cards(request: Request, user=Depends(signed_in)):
    return {"cards": core_of(request).host.today_cards(user)}


@router.get("/api/ai/tools")
def api_ai_tools(request: Request, user=Depends(signed_in)):
    return {"tools": core_of(request).host.ai_tools(user)}


@router.post("/api/ai/tools/{name}")
async def api_ai_run(request: Request, name: str, user=Depends(signed_in)):
    core = core_of(request)
    web.check_csrf_header(request)
    try:
        args = await request.json()
    except (ValueError, json.JSONDecodeError):
        return JSONResponse({"error": "invalid JSON"}, status_code=400)
    try:
        result = core.host.run_ai_action(user, name, args or {})
    except KeyError:
        return JSONResponse({"error": "unknown tool"}, status_code=404)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=422)
    return {"result": result}


@router.post("/api/reminders/deliver")
async def api_deliver_reminders(request: Request, user=Depends(admin)):
    """Deliver due reminders now (the background loop does it every minute)."""
    web.check_csrf_header(request)
    return {"sent": core_of(request).host.deliver_due_reminders()}
