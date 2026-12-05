"""The Apps page (grid, edit mode, pins, order) and the store (catalogue, install, update, rollback, remove).

Everyone chooses which installed apps are on their Apps page and pinned in their sidebar; only administrators install,
update, roll back or remove app code.
"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from .. import web
from ..appsys.store import StoreError, add_for_user
from ..auth import Redirect, admin, core_of, signed_in
from ..db import all_, one

router = APIRouter()


@router.get("/apps")
def apps_page(request: Request, edit: int = 0, user=Depends(signed_in)):
    core = core_of(request)
    with core.db.tx() as conn:
        mine = core.host.user_apps(conn, user)
    pins = sorted([a for a in mine if a["pinned"]], key=lambda a: (a["pin_position"], a["id"]))
    return web.render(core, request, "apps/apps.html", user, active="apps", mine=mine, pinned_list=pins, edit=bool(edit))


def _installed(conn, app_id):
    return one(conn, "SELECT * FROM apps WHERE id = ? AND state != 'removed'", app_id)


@router.post("/my-apps/{app_id}/add")
async def my_app_add(request: Request, app_id: str, user=Depends(signed_in)):
    core = core_of(request)
    await web.form(request)
    with core.db.tx() as conn:
        if not _installed(conn, app_id):
            raise HTTPException(404)
        add_for_user(conn, user["id"], app_id)
    web.flash(request, "apps.flash.added")
    raise Redirect("/apps")


@router.post("/my-apps/{app_id}/remove")
async def my_app_remove(request: Request, app_id: str, user=Depends(signed_in)):
    core = core_of(request)
    await web.form(request)
    with core.db.tx() as conn:
        conn.execute("DELETE FROM user_apps WHERE user_id = ? AND app_id = ?", (user["id"], app_id))
    web.flash(request, "apps.flash.removed")
    raise Redirect("/apps?edit=1")


@router.post("/my-apps/{app_id}/pin")
async def my_app_pin(request: Request, app_id: str, user=Depends(signed_in)):
    core = core_of(request)
    data = await web.form(request)
    with core.db.tx() as conn:
        row = one(conn, "SELECT * FROM user_apps WHERE user_id = ? AND app_id = ?", user["id"], app_id)
        if not row:
            raise HTTPException(404)
        pinned = not row["pinned"] if data.get("pinned") is None else data.get("pinned") == "1"
        pos = conn.execute("SELECT COALESCE(MAX(pin_position), -1) + 1 FROM user_apps WHERE user_id = ?", (user["id"],)).fetchone()[0]
        conn.execute("UPDATE user_apps SET pinned = ?, pin_position = ? WHERE user_id = ? AND app_id = ?",
                     (int(pinned), pos if pinned else 0, user["id"], app_id))
    if request.headers.get("x-requested-with") == "fetch":
        return {"pinned": pinned}
    back = str(data.get("back") or "/apps?edit=1")
    raise Redirect(back if back.startswith("/") and not back.startswith("//") else "/apps")


async def _order_from(request):
    if request.headers.get("content-type", "").startswith("application/json"):
        web.check_csrf_header(request)
        body = await request.json()
        return [str(x) for x in body.get("order", [])], True
    data = await web.form(request)
    return [x for x in str(data.get("order", "")).split(",") if x], False


@router.post("/my-apps/order")
async def my_apps_order(request: Request, user=Depends(signed_in)):
    """New order of the Apps grid (drag and drop sends the whole list)."""
    core = core_of(request)
    order, is_json = await _order_from(request)
    with core.db.tx() as conn:
        mine = [r["app_id"] for r in all_(conn, "SELECT app_id FROM user_apps WHERE user_id = ? ORDER BY position", user["id"])]
        ordered = [a for a in order if a in mine] + [a for a in mine if a not in order]
        for i, app_id in enumerate(ordered):
            conn.execute("UPDATE user_apps SET position = ? WHERE user_id = ? AND app_id = ?", (i, user["id"], app_id))
    if is_json:
        return {"order": ordered}
    raise Redirect("/apps?edit=1")


@router.post("/my-apps/pins/order")
async def my_pins_order(request: Request, user=Depends(signed_in)):
    core = core_of(request)
    order, is_json = await _order_from(request)
    with core.db.tx() as conn:
        pinned = [r["app_id"] for r in all_(conn, "SELECT app_id FROM user_apps WHERE user_id = ? AND pinned = 1 "
                                                  "ORDER BY pin_position", user["id"])]
        ordered = [a for a in order if a in pinned] + [a for a in pinned if a not in order]
        for i, app_id in enumerate(ordered):
            conn.execute("UPDATE user_apps SET pin_position = ? WHERE user_id = ? AND app_id = ?", (i, user["id"], app_id))
    if is_json:
        return {"order": ordered}
    raise Redirect("/apps?edit=1")


@router.post("/my-apps/{app_id}/move")
async def my_app_move(request: Request, app_id: str, user=Depends(signed_in)):
    """Without JavaScript: move one app a step earlier or later (``field`` = grid or pins)."""
    core = core_of(request)
    data = await web.form(request)
    step = -1 if data.get("dir") == "up" else 1
    column = "pin_position" if data.get("field") == "pins" else "position"
    extra = "AND pinned = 1" if column == "pin_position" else ""
    with core.db.tx() as conn:
        ids = [r["app_id"] for r in all_(conn, f"SELECT app_id FROM user_apps WHERE user_id = ? {extra} ORDER BY {column}, app_id",
                                         user["id"])]
        if app_id in ids:
            i = ids.index(app_id)
            j = max(0, min(len(ids) - 1, i + step))
            ids[i], ids[j] = ids[j], ids[i]
            for pos, a in enumerate(ids):
                conn.execute(f"UPDATE user_apps SET {column} = ? WHERE user_id = ? AND app_id = ?", (pos, user["id"], a))
    raise Redirect("/apps?edit=1")


# --- Store ---------------------------------------------------------------------------------------------------------

@router.get("/apps/store")
def store_page(request: Request, refresh: int = 0, user=Depends(signed_in)):
    core = core_of(request)
    t = web.translator_for(core, request, user)
    entries, errors = core.store.entries(t.lang, refresh=bool(refresh) and user["is_admin"])
    with core.db.tx() as conn:
        mine = {r["app_id"] for r in all_(conn, "SELECT app_id FROM user_apps WHERE user_id = ?", user["id"])}
    for e in entries:
        e["mine"] = e["id"] in mine
        e["history"] = core.store.history(e["id"], 5) if user["is_admin"] and (e["installed"] or e["state"]) else []
    if not user["is_admin"]:
        entries = [e for e in entries if e["installed"]]
    store_errors = [{"source": core.store.source_info(source), "error": exc} for source, exc in errors.items()]
    return web.render(core, request, "apps/store.html", user, t=t, active="apps", entries=entries,
                      store_errors=store_errors)


def _store_action(request, fn, ok_key, **kw):
    core = core_of(request)
    try:
        result = fn(**kw)
    except StoreError as exc:
        web.flash(request, exc.key, "err", detail=exc.detail)
        return None
    lang = web.translator_for(core, request, request.state.user).lang
    name = next((e["name"] for e in core.store.entries(lang)[0] if e["id"] == kw["app_id"]), kw["app_id"])
    values = {k: str(v) for k, v in result.items() if isinstance(v, (str, int))}
    web.flash(request, ok_key, **{**values, "name": name})
    core.store.invalidate()
    return result


@router.post("/store/{app_id}/install")
async def store_install(request: Request, app_id: str, user=Depends(admin)):
    core = core_of(request)
    data = await web.form(request)
    version = str(data.get("version") or "").strip() or None
    source = str(data.get("source") or "").strip() or None
    _store_action(request, core.store.install, "store.flash.installed", app_id=app_id, version=version, actor=user,
                  source=source)
    raise Redirect("/apps/store")


@router.post("/store/{app_id}/rollback")
async def store_rollback(request: Request, app_id: str, user=Depends(admin)):
    core = core_of(request)
    await web.form(request)
    _store_action(request, core.store.rollback, "store.flash.rolled_back", app_id=app_id, actor=user)
    raise Redirect("/apps/store")


@router.post("/store/{app_id}/remove")
async def store_remove(request: Request, app_id: str, user=Depends(admin)):
    core = core_of(request)
    await web.form(request)
    _store_action(request, core.store.remove, "store.flash.removed", app_id=app_id, actor=user)
    raise Redirect("/apps/store")


@router.post("/store/refresh")
async def store_refresh(request: Request, user=Depends(admin)):
    await web.form(request)
    raise Redirect("/apps/store?refresh=1")


# JSON variants for scripts and the e2e journey.
@router.get("/api/store")
def api_store(request: Request, user=Depends(admin)):
    core = core_of(request)
    entries, errors = core.store.entries("en", refresh=True)
    return {"apps": entries, "errors": {source: exc.key for source, exc in errors.items()}}


@router.post("/api/store/{app_id}/{action}")
async def api_store_action(request: Request, app_id: str, action: str, user=Depends(admin)):
    core = core_of(request)
    web.check_csrf_header(request)
    body = {}
    if request.headers.get("content-type", "").startswith("application/json"):
        body = await request.json()
    try:
        if action == "install":
            result = core.store.install(app_id, body.get("version"), actor=user, source=body.get("source"))
        elif action == "rollback":
            result = core.store.rollback(app_id, actor=user)
        elif action == "remove":
            result = core.store.remove(app_id, actor=user)
        else:
            raise HTTPException(404)
    except StoreError as exc:
        return JSONResponse({"error": exc.key, "detail": exc.detail}, status_code=400)
    core.store.invalidate()
    return json.loads(json.dumps(result, default=str))
