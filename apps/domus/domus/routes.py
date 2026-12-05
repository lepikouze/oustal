"""Pages and actions of Domus, mounted by the core under /apps/domus (sign-in and CSRF checked before).

A person sees only their own places and those shared with them; someone who has not added Domus to their Apps page
gets a page saying so. Every action works as a plain form post (redirect back, with the undo banner) and as a fetch
call answering JSON (``X-Requested-With: fetch``): ``{"message", "undo", "reload" | "redirect"}``. Files are served
only through ``/p/<place>/f/<paper>`` after the access check, with a Content-Security-Policy that runs nothing."""
from __future__ import annotations

import csv
import dataclasses
import io
import json
import re
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from oustal_sdk import AIError, AppContext, MenuItem, PrimaryAction, Tab, context

from . import files, hooks, links, logic, model, views, vision
from .text import fold, line

router = APIRouter()
GATE = "domus__list_places"           # one of Domus' actions: present when Domus is on the person's Apps page
TABS = ("plan", "rooms", "items", "papers", "care")


# --- Plumbing ----------------------------------------------------------------------------------------------------------------

def allowed(ctx) -> bool:
    try:
        return ctx.user is not None and GATE in ctx.actions()
    except Exception:
        return False


def member(ctx: AppContext = Depends(context)):
    if not allowed(ctx):
        raise HTTPException(403, "Domus is not on your Apps page")
    return ctx


def _fetch(request: Request) -> bool:
    return request.headers.get("x-requested-with") == "fetch" or "application/json" in request.headers.get("accept", "")


async def _data(request: Request) -> tuple[dict, dict]:
    """(fields, files {name: [(filename, bytes)]}) of a JSON body or a form."""
    if request.headers.get("content-type", "").startswith("application/json"):
        try:
            data = await request.json()
        except ValueError:
            raise HTTPException(400, "bad json")
        return (data if isinstance(data, dict) else {}), {}
    form = await request.form()
    out, ups = {}, {}
    for key in form.keys():
        if key == "_csrf":
            continue
        values = form.getlist(key)
        uploads = [v for v in values if hasattr(v, "read") and getattr(v, "filename", None)]
        if uploads:
            ups[key] = [(u.filename, await u.read()) for u in uploads]
            continue
        values = [v for v in values if isinstance(v, str)]
        if key.endswith("[]"):
            out[key[:-2]] = values
        else:
            out[key] = values[-1] if values else ""
    return out, ups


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
        target = f"{target}{sep}{urlencode({'undo': undo, 'msg': flash or 'domus.saved'})}"
    elif message and ctx.request is not None:
        ctx.request.session["flash"] = {"key": flash or "domus.saved", "kind": "err" if kind != "ok" else "ok", "kw": kw}
    return RedirectResponse(ctx.url(target), status_code=303)


def _fail(request, ctx, data, key, default="/", **kw):
    return _answer(request, ctx, data, default=default, flash=key, kind="err", kick=False, kw=kw)


def _here(ctx):
    req = ctx.request
    base = ctx.url("").rstrip("/")
    return str(req.url.path).removeprefix(base) + (("?" + req.url.query) if req.url.query else "")


def _not_member(ctx):
    return ctx.render("not_member.html", status_code=403, page_title=ctx.t("domus.name"))


def _spec(ctx, place=None, tab="plan"):
    """The app bar of the page: on a place's pages, the tabs lead to that place and the main button adds what the tab
    is about (an item, a paper, an upkeep)."""
    from . import APP
    if place is None:
        return APP
    pid = place["id"]
    tabs = [Tab("plan", "domus.tab.plan", "map", f"/p/{pid}/plan"), Tab("rooms", "domus.tab.rooms", "door-open", f"/p/{pid}/rooms"),
            Tab("items", "domus.tab.items", "package", f"/p/{pid}/items"), Tab("papers", "domus.tab.papers", "file-text", f"/p/{pid}/papers"),
            Tab("care", "domus.tab.care", "wrench", f"/p/{pid}/care")]
    primary = None
    if place["can_edit"]:
        primary = {"papers": PrimaryAction("domus.paper.add", "plus", f"/p/{pid}/papers?add=1"),
                   "care": PrimaryAction("domus.care.add", "plus", f"/p/{pid}/care?add=1")}.get(
            tab, PrimaryAction("domus.item.add", "plus", f"/p/{pid}/items?add=1"))
    menu = [MenuItem("domus.menu.new_place", "plus", "/?new=1"), MenuItem("domus.menu.clothes", "shirt", f"/p/{pid}/clothes"),
            MenuItem("domus.menu.export", "file-down", f"/p/{pid}/export.csv"), MenuItem("domus.menu.settings", "settings", f"/p/{pid}/settings"),
            MenuItem("domus.menu.places", "house", "/places")]
    return dataclasses.replace(APP, tabs=tabs, primary_action=primary, menu=menu)


def _banner(ctx):
    undo = ctx.request.query_params.get("undo", "")
    msg = ctx.request.query_params.get("msg", "")
    text = ctx.t(msg) if re.fullmatch(r"domus\.[a-z_.]+", msg or "") else ""
    if not text or "{" in text or text == msg:
        text = ctx.t("domus.saved")
    return {"undo": ctx.url(f"/undo/{undo}"), "message": text} if re.fullmatch(r"[A-Za-z0-9_-]{8,40}", undo or "") else None


def _ai_ok(ctx):
    try:
        return bool(ctx.ai_available())
    except Exception:
        return False


def _page(ctx, template, tab, place=None, **kw):
    lg = views.lang(ctx)
    today = ctx.now().date()
    places = model.places_for(ctx.db, ctx.user.id)
    return ctx.render(template, current_tab=tab if tab in TABS else None, page_tab=tab, here=_here(ctx), banner=_banner(ctx), lang=lg,
                      page_spec=_spec(ctx, place, tab), vw=views, logic=logic, today=today, place=place, places=places,
                      page_title=place["name"] if place else ctx.t("domus.name"),
                      money=lambda c: views.money(c, lg), day=lambda d, year=True: views.day_label(d, lg, year),
                      short=lambda d: views.short_day(d, lg, today), when=lambda d: views.when(ctx, d, today),
                      area=lambda a: views.area(a, lg), size=lambda n: views.file_size(n, lg), ai_ok=_ai_ok(ctx), categories=model.CATEGORIES,
                      clothing_types=model.CLOTHING_TYPES, styles=model.STYLES, states=model.STATES, paper_kinds=model.PAPER_KINDS, **kw)


def _place(ctx, pid, write=False):
    try:
        return model.place_for(ctx.db, ctx.user.id, pid, write=write)
    except model.NotFound:
        raise HTTPException(404)
    except model.Forbidden:
        raise HTTPException(403, "read only")


def _load(ctx, pid):
    """(place, data) for a page; also remembers it as the last place opened."""
    if not allowed(ctx):
        return None, None
    place = _place(ctx, pid)
    data = model.load(ctx.db, place)
    try:
        if ctx.get_state("last_place") != place["id"]:
            ctx.set_state("last_place", place["id"])
        ctx.record_open("place", str(place["id"]), f"{place['emoji']} {place['name']}", f"/p/{place['id']}/plan", ctx.t(f"domus.kind.{place['kind']}"))
    except Exception:
        pass
    return place, data


def _tags(ctx):
    try:
        return ctx.tags()
    except Exception:
        return []


def _people(ctx):
    try:
        return ctx.people()
    except Exception:
        return []


def _last_place(ctx):
    places = model.places_for(ctx.db, ctx.user.id)
    if not places:
        return None
    try:
        last = ctx.get_state("last_place")
    except Exception:
        last = None
    return next((p for p in places if p["id"] == last), places[0])


async def _guard(request, ctx, pid, write=True):
    data, ups = await _data(request)
    try:
        place = model.place_for(ctx.db, ctx.user.id, pid, write=write)
    except model.NotFound:
        raise HTTPException(404)
    except model.Forbidden:
        return data, ups, None
    return data, ups, place


def _ro(request, ctx, data, pid):
    return _fail(request, ctx, data, "domus.err.read_only", f"/p/{pid}/plan")


# --- Home, places, search ------------------------------------------------------------------------------------------------------

@router.get("/")
def home(request: Request, ctx: AppContext = Depends(context)):
    if not allowed(ctx):
        return _not_member(ctx)
    qp = request.query_params
    p = _last_place(ctx)
    if p is None or qp.get("new") == "1":
        return _places_page(request, ctx, open_new=True if p is not None else qp.get("new") == "1")
    data = model.load(ctx.db, p)
    has_plan = any(r["pts"] for r in data["rooms"])
    return RedirectResponse(ctx.url(f"/p/{p['id']}/{'plan' if has_plan or not data['rooms'] else 'rooms'}"), status_code=303)


def _places_page(request, ctx, open_new=False):
    conn = ctx.db
    today = ctx.now().date()
    cards = []
    for p in model.places_for(conn, ctx.user.id):
        data = model.load(conn, p)
        dl = logic.deadlines(data, today, 30)
        cards.append({**p, "rooms": len(data["rooms"]), "items": len(data["items"]), "papers": len(data["papers"]), "next": dl[0] if dl else None})
    qp = request.query_params
    return _page(ctx, "places.html", "places", None, cards=cards, open_new=open_new, people=_people(ctx), kinds=model.PLACE_KINDS,
                 emojis=model.EMOJIS, prefill=line(qp.get("name"), 80))


@router.get("/places")
def places_page(request: Request, ctx: AppContext = Depends(context)):
    if not allowed(ctx):
        return _not_member(ctx)
    return _places_page(request, ctx, open_new=request.query_params.get("new") == "1")


@router.get("/plan")
@router.get("/rooms")
@router.get("/items")
@router.get("/papers")
@router.get("/care")
def tab_redirect(request: Request, ctx: AppContext = Depends(context)):
    if not allowed(ctx):
        return _not_member(ctx)
    p = _last_place(ctx)
    if p is None:
        return RedirectResponse(ctx.url("/?new=1"), status_code=303)
    tab = request.url.path.rstrip("/").rsplit("/", 1)[-1]
    q = ("?" + request.url.query) if request.url.query else ""
    return RedirectResponse(ctx.url(f"/p/{p['id']}/{tab}{q}"), status_code=303)


@router.post("/new")
async def create_place(request: Request, ctx: AppContext = Depends(member)):
    data, _ups = await _data(request)
    kind = data.get("kind") if data.get("kind") in model.PLACE_KINDS else "house"
    try:
        pid, token = model.create_place(ctx.db, ctx.user.id, {
            "name": data.get("name"), "kind": kind, "address": data.get("address"), "emoji": data.get("emoji"), "notes": data.get("notes"),
            # Shared read and write with the other accounts unless the form says otherwise (its boxes are ticked by default).
            "share": (data.get("share") or []) if ("share_sent" in data or "share" in data) else [p.id for p in _people(ctx)], "levels": [ctx.t("domus.level.ground")] if kind in ("house", "flat", "second_home") else []},
            _people(ctx))
    except ValueError:
        return _fail(request, ctx, data, "domus.err.name", "/?new=1")
    try:
        ctx.set_state("last_place", pid)
    except Exception:
        pass
    return _answer(request, ctx, data, flash="domus.place.created", undo=token, redirect=f"/p/{pid}/{'plan' if kind in ('house', 'flat', 'second_home') else 'rooms'}",
                   kw={"name": line(data.get("name"), 80)})


@router.post("/undo/{token}")
async def undo(token: str, request: Request, ctx: AppContext = Depends(member)):
    data, _ups = await _data(request)
    got = model.apply_undo(ctx.db, ctx.user.id, token)
    if got is None:
        return _fail(request, ctx, data, "domus.undo.gone")
    _kind, pid = got
    exists = ctx.db.execute("SELECT 1 FROM places WHERE id = ?", (pid,)).fetchone()
    return _answer(request, ctx, data, flash="domus.undone", redirect=_next(data, f"/p/{pid}/plan") if exists else "/", reload=True)


@router.get("/search")
def search_page(request: Request, ctx: AppContext = Depends(context)):
    if not allowed(ctx):
        return _not_member(ctx)
    q = line(request.query_params.get("q"), 120)
    hits = hooks.search_places(ctx, ctx.db, q, limit=60) if q else []
    p = _last_place(ctx)
    return _page(ctx, "search.html", "items", p, q=q, hits=hits, search_page=True)


@router.post("/api/done/{pid}/{kid}")
async def today_done(pid: int, kid: int, request: Request, ctx: AppContext = Depends(member)):
    """The tick box of the Today card: the upkeep is done today."""
    try:
        nxt, _token = model.mark_done(ctx.db, ctx.user.id, pid, kid, ctx.now().date())
    except (model.NotFound, model.Forbidden):
        raise HTTPException(404)
    links.kick(ctx)
    return JSONResponse({"message": ctx.t("domus.care.done_next", day=views.day_label(nxt, views.lang(ctx)))})


# --- Plan --------------------------------------------------------------------------------------------------------------------

def _level_view(data, level):
    """The rooms of a level as drawn (shape, label point, edges, pins of their items, alerts) and the viewBox."""
    today_rooms = [r for r in data["rooms"] if r["level_id"] == (level["id"] if level else None) and r["pts"]]
    out = []
    for r in today_rooms:
        its = [i for i in data["items"] if i["room_id"] == r["id"] and i["kind"] == "thing" and i["category"] != "clothing"]
        pins = logic.pins(r, its)
        lx, ly = logic.label_spot(r["pts"])
        out.append({**r, "label": (lx, ly), "size": logic.label_size(r), "edges": logic.edges(r["pts"]), "path": " ".join(f"{x},{y}" for x, y in r["pts"]),
                    "pins": [{"item": i, "x": pins[i["id"]][0], "y": pins[i["id"]][1]} for i in its if i["id"] in pins]})
    return out, logic.level_box(today_rooms, level)


def _alerts(data, today):
    """Item ids with an orange pin: a warranty ending within 90 days, an upkeep late."""
    out = set()
    for it in data["items"]:
        if logic.warranty_state(it, today) == "soon":
            out.add(it["id"])
    for u in data["upkeep"]:
        if u.get("item_id") and logic.upkeep_state(u, today) == "late":
            out.add(u["item_id"])
    return out


@router.get("/p/{pid}")
def place_root(pid: int, ctx: AppContext = Depends(context)):
    return RedirectResponse(ctx.url(f"/p/{pid}/plan"), status_code=303)


@router.get("/p/{pid}/plan")
def plan_page(pid: int, request: Request, ctx: AppContext = Depends(context)):
    place, data = _load(ctx, pid)
    if place is None:
        return _not_member(ctx)
    qp = request.query_params
    lid = model._int(qp.get("level"))
    level = data["level_by_id"].get(lid) if lid is not None else None
    if level is None:
        drawn = [lv for lv in data["levels"] if any(r["level_id"] == lv["id"] and r["pts"] for r in data["rooms"])]
        level = (drawn or data["levels"] or [None])[0]
    rooms, box = _level_view(data, level)
    today = ctx.now().date()
    sel = data["room_by_id"].get(model._int(qp.get("room")))
    panel = _room_panel(data, sel, today) if sel else None
    edit = qp.get("edit") == "1" and place["can_edit"] and level is not None
    unplaced = [r for r in data["rooms"] if not r["pts"] and (r["level_id"] in (None, level["id"] if level else None))]
    editor = None
    if edit:
        editor = {"level": level["id"], "rooms": [{"id": r["id"], "name": r["name"], "color": r["color"], "points": r["pts"],
                                                    "level": r["level_id"]} for r in data["rooms"]
                                                   if r["level_id"] in (None, level["id"])],
                  "bg": ctx.url(f"/p/{pid}/levels/{level['id']}/background") if level.get("bg_paper_id") else "",
                  "bg_scale": level.get("bg_scale"), "bg_x": level.get("bg_x") or 0, "bg_y": level.get("bg_y") or 0, "bg_w": level.get("bg_w"),
                  "bg_h": level.get("bg_h"), "save": ctx.url(f"/p/{pid}/plan/{level['id']}"), "scale": ctx.url(f"/p/{pid}/levels/{level['id']}"),
                  "items": ctx.url(f"/p/{pid}/i/"), "room_url": ctx.url(f"/p/{pid}/r/"),
                  "levels": [{"id": lv["id"], "name": lv["name"]} for lv in data["levels"] if lv["id"] != level["id"]],
                  "pins": [{"id": p["item"]["id"], "name": p["item"]["name"], "room": r["id"], "x": p["x"], "y": p["y"],
                            "kept": p["item"]["pos_x"] is not None and (p["item"]["pos_x"], p["item"]["pos_y"]) == (p["x"], p["y"])}
                           for r in rooms for p in r["pins"]]}
    return _page(ctx, "plan.html", "plan", place, data=data, level=level, rooms=rooms, box=box, sel=sel, panel=panel, edit=edit, editor=editor,
                 editor_json=json.dumps(editor) if editor else "", unplaced=unplaced, alerts=_alerts(data, today),
                 has_plan=any(r["pts"] for r in data["rooms"]), open_bg=qp.get("bg") == "1", open_level=qp.get("lv") == "1", scale_mode=qp.get("scale") == "1",
                 cat_icon=logic.CATEGORY_ICON)


def _room_panel(data, r, today):
    its = [i for i in data["items"] if i["room_id"] == r["id"]]
    return {"room": r, "level": data["level_by_id"].get(r["level_id"]), "items": [i for i in its if i["spot_id"] is None],
            "spots": [{**s, "items": [i for i in its if i["spot_id"] == s["id"]]} for s in data["spots"] if s["room_id"] == r["id"]],
            "papers": [p for p in data["papers"] if p["room_id"] == r["id"]],
            "upkeep": [u for u in data["upkeep"] if u["room_id"] == r["id"]], "count": len(its)}


@router.post("/p/{pid}/plan/{lid}")
async def plan_save(pid: int, lid: int, request: Request, ctx: AppContext = Depends(member)):
    data, _ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    shapes = data.get("shapes") if isinstance(data.get("shapes"), list) else []
    pins = data.get("pins") if isinstance(data.get("pins"), list) else None
    try:
        token = model.save_plan(ctx.db, ctx.user.id, pid, lid, shapes, pins)
    except model.NotFound:
        raise HTTPException(404)
    return _answer(request, ctx, data, default=f"/p/{pid}/plan?level={lid}", flash="domus.plan.saved", undo=token)


@router.post("/p/{pid}/levels")
async def level_add(pid: int, request: Request, ctx: AppContext = Depends(member)):
    data, _ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    try:
        lid, token = model.add_level(ctx.db, ctx.user.id, pid, data.get("name"))
    except ValueError:
        return _fail(request, ctx, data, "domus.err.name", f"/p/{pid}/plan")
    if not token:                                                             # the same floor written otherwise
        name = model._level(ctx.db, pid, lid)["name"]
        return _answer(request, ctx, data, flash="domus.level.exists", kw={"name": name}, redirect=f"/p/{pid}/plan?level={lid}")
    return _answer(request, ctx, data, flash="domus.level.added", undo=token, redirect=f"/p/{pid}/plan?level={lid}")


@router.post("/p/{pid}/levels/{lid}")
async def level_edit(pid: int, lid: int, request: Request, ctx: AppContext = Depends(member)):
    data, _ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    conn = ctx.db
    try:
        if data.get("delete") == "1":
            token = model.delete_level(conn, ctx.user.id, pid, lid)
            return _answer(request, ctx, data, flash="domus.level.deleted", undo=token, redirect=f"/p/{pid}/plan")
        if data.get("merge_into") not in (None, ""):
            into = model._int(data.get("merge_into"))
            token = model.merge_level(conn, ctx.user.id, pid, lid, into)
            to = model._level(conn, pid, into)
            edit = "&edit=1" if data.get("edit") == "1" else ""
            return _answer(request, ctx, data, flash="domus.level.merged", kw={"name": to["name"]}, undo=token,
                           redirect=f"/p/{pid}/plan?level={into}{edit}")
        if data.get("clear_bg") == "1":
            token = model.update_level(conn, ctx.user.id, pid, lid, {"bg_paper_id": None, "bg_scale": None, "bg_w": None, "bg_h": None})
            return _answer(request, ctx, data, flash="domus.saved", undo=token, redirect=f"/p/{pid}/plan?level={lid}")
        fields = {k: data[k] for k in ("name", "position", "bg_scale", "bg_x", "bg_y") if k in data}
        token = model.update_level(conn, ctx.user.id, pid, lid, fields)
    except model.NotFound:
        raise HTTPException(404)
    except ValueError as e:
        key = {"same": "domus.level.merge_same", "level_exists": "domus.level.exists_other"}.get(str(e), "domus.err.scale")
        return _fail(request, ctx, data, key, f"/p/{pid}/plan?level={lid}")
    return _answer(request, ctx, data, default=f"/p/{pid}/plan?level={lid}", flash="domus.saved", undo=token, reload=True)


@router.post("/p/{pid}/levels/{lid}/background")
async def level_background(pid: int, lid: int, request: Request, ctx: AppContext = Depends(member)):
    """"Importer un plan": a picture (or a PDF: the plan as a paper of the place, and its picture) shown under the
    drawing. Its first scale makes it 12 m wide; "Mettre à l'échelle" sets the real one."""
    data, ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    up = (ups.get("file") or [None])[0]
    if not up:
        return _fail(request, ctx, data, "domus.err.no_file", f"/p/{pid}/plan?level={lid}")
    name, raw = up
    conn = ctx.db
    try:
        model._level(conn, pid, lid)
    except model.NotFound:
        raise HTTPException(404)
    folder = ctx.files_dir()
    try:
        original = files.save(folder, raw, name)              # the plan itself, among the place's papers
        raw = files.read(folder, original["stored"])          # a HEIC photo is a JPEG now
        picture = files.pdf_image(raw) if original["ext"] == "pdf" else raw
        if not picture:
            return _fail(request, ctx, data, "domus.err.pdf_no_image", f"/p/{pid}/plan?level={lid}")
        model.add_paper(conn, ctx.user.id, pid, original, {"kind": "plan", "title": logic.title_from_file(name)}, undo=False)
        small, _w, _h = files.reduce(picture, side=2400, quality=86)
        w, h = files.size_of(small)
        stored = files.save(folder, small, re.sub(r"\.[a-z0-9]+$", "", name or "plan", flags=re.I) + ".jpg")
    except files.BadFile as exc:
        return _fail(request, ctx, data, f"domus.err.file_{exc}" if str(exc) in ("size", "type", "heic", "image") else "domus.err.file_type",
                     f"/p/{pid}/plan?level={lid}")
    ppid, _t = model.add_paper(conn, ctx.user.id, pid, stored, {"kind": "plan", "title": ctx.t("domus.plan.bg_title",
                                                                                             level=model._level(conn, pid, lid)["name"])}, undo=False)
    with conn:
        conn.execute("UPDATE papers SET pending = 2 WHERE id = ?", (ppid,))     # the reduced copy under the drawing: not listed
    token = model.update_level(conn, ctx.user.id, pid, lid, {"bg_paper_id": ppid, "bg_w": w, "bg_h": h, "bg_scale": round(1200 / w, 4),
                                                             "bg_x": 0, "bg_y": 0})
    return _answer(request, ctx, data, flash="domus.plan.bg_added", undo=token, redirect=f"/p/{pid}/plan?level={lid}&edit=1&scale=1")


@router.get("/p/{pid}/levels/{lid}/background")
def level_background_get(pid: int, lid: int, ctx: AppContext = Depends(context)):
    if not allowed(ctx):
        raise HTTPException(403)
    place = _place(ctx, pid)
    try:
        lv = model._level(ctx.db, pid, lid)
        p = model.paper_for(ctx.db, ctx.user.id, place["id"], lv["bg_paper_id"])
    except model.NotFound:
        raise HTTPException(404)
    return _file_response(ctx, p, inline=True)


@router.post("/p/{pid}/levels/{lid}/ai-rooms")
async def level_ai_rooms(pid: int, lid: int, request: Request, ctx: AppContext = Depends(member)):
    """"Préremplir les pièces avec l'IA": the rooms the model reads on the level's background (names, level, area
    written), for the person to tick. Nothing is saved here."""
    data, _ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    conn = ctx.db
    try:
        lv = model._level(conn, pid, lid)
        p = model.paper_for(conn, ctx.user.id, pid, lv["bg_paper_id"])
        picture = files.reduce(files.read(ctx.files_dir(), p["stored"]))[0]
    except (model.NotFound, FileNotFoundError, files.BadFile):
        return _fail(request, ctx, data, "domus.err.no_background", f"/p/{pid}/plan?level={lid}")
    levels = [dict(r) for r in conn.execute("SELECT id, name FROM levels WHERE place_id = ? ORDER BY position, id", (pid,))]
    existing = [(r["level"] or "", r["name"]) for r in conn.execute(
        "SELECT r.name, l.name AS level FROM rooms r LEFT JOIN levels l ON l.id = r.level_id WHERE r.place_id = ?", (pid,))]
    try:
        rooms = vision.read_plan(ctx, picture, existing, levels, {"id": lv["id"], "name": lv["name"]})
    except AIError:
        return _fail(request, ctx, data, "domus.err.ai", f"/p/{pid}/plan?level={lid}")
    return JSONResponse({"ok": True, "rooms": rooms, "level": lv["name"], "message": ctx.t("domus.ai.rooms_found", n=len(rooms)) if rooms
                         else ctx.t("domus.ai.rooms_none")})


# --- Rooms and spots -------------------------------------------------------------------------------------------------------------

@router.get("/p/{pid}/rooms")
def rooms_page(pid: int, request: Request, ctx: AppContext = Depends(context)):
    place, data = _load(ctx, pid)
    if place is None:
        return _not_member(ctx)
    today = ctx.now().date()
    alerts = _alerts(data, today)
    groups = []
    for lv in data["levels"] + [None]:
        rooms = [r for r in data["rooms"] if r["level_id"] == (lv["id"] if lv else None)]
        if not rooms and lv is None:
            continue
        rows = []
        for r in rooms:
            its = [i for i in data["items"] if i["room_id"] == r["id"]]
            rows.append({**r, "n_items": sum(1 for i in its if i["kind"] == "thing"), "n_loose": sum(i["qty"] for i in its if i["kind"] == "loose"),
                         "spots": [s for s in data["spots"] if s["room_id"] == r["id"]], "alerts": sum(1 for i in its if i["id"] in alerts)})
        groups.append({"level": lv, "rooms": rows})
    loose = [i for i in data["items"] if i["room_id"] is None]
    return _page(ctx, "rooms.html", "rooms", place, data=data, groups=groups, loose=loose, open_add=request.query_params.get("add") == "1")


@router.post("/p/{pid}/rooms")
async def rooms_add(pid: int, request: Request, ctx: AppContext = Depends(member)):
    data, _ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    if isinstance(data.get("rooms"), list):                                   # the rooms ticked after the AI read a plan
        rows = [r for r in data["rooms"] if isinstance(r, dict)]
    elif str(data.get("names") or "").strip():                                # one room per line
        rows = [{"name": n, "level_id": data.get("level_id")} for n in str(data["names"]).splitlines() if n.strip()]
    else:
        rows = [{"name": data.get("name"), "level_id": data.get("level_id"), "area": data.get("area"), "notes": data.get("notes"),
                 "points": data.get("points") if isinstance(data.get("points"), list) else None}]
    try:
        ids, token = model.add_rooms(ctx.db, ctx.user.id, pid, rows, kind="rooms_added")
    except ValueError:
        return _fail(request, ctx, data, "domus.err.name", f"/p/{pid}/rooms")
    if len(ids) == 1:
        return _answer(request, ctx, data, default=f"/p/{pid}/rooms", flash="domus.room.added", undo=token, reload=True, ids=ids)
    return _answer(request, ctx, data, default=f"/p/{pid}/rooms", flash="domus.room.added_many", kw={"n": len(ids)}, undo=token, reload=True, ids=ids)


@router.get("/p/{pid}/r/{rid}")
def room_page(pid: int, rid: int, request: Request, ctx: AppContext = Depends(context)):
    place, data = _load(ctx, pid)
    if place is None:
        return _not_member(ctx)
    r = data["room_by_id"].get(rid)
    if r is None:
        raise HTTPException(404)
    today = ctx.now().date()
    qp = request.query_params
    return _page(ctx, "room.html", "rooms", place, data=data, r=r, panel=_room_panel(data, r, today), alerts=_alerts(data, today),
                 open_edit=qp.get("edit") == "1", open_spot=qp.get("spot") == "1", cat_icon=logic.CATEGORY_ICON)


@router.post("/p/{pid}/r/{rid}")
async def room_edit(pid: int, rid: int, request: Request, ctx: AppContext = Depends(member)):
    data, _ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    try:
        if data.get("delete") == "1":
            token = model.delete_room(ctx.db, ctx.user.id, pid, rid)
            return _answer(request, ctx, data, flash="domus.room.deleted", undo=token, redirect=f"/p/{pid}/rooms")
        token = model.update_room(ctx.db, ctx.user.id, pid, rid, {k: data[k] for k in ("name", "level_id", "area", "notes", "color") if k in data})
    except model.NotFound:
        raise HTTPException(404)
    if "level_id" in data and "name" not in data:                            # "Changer d'étage" in the plan editor
        lv = ctx.db.execute("SELECT l.name FROM rooms r JOIN levels l ON l.id = r.level_id WHERE r.id = ?", (rid,)).fetchone()
        if lv is not None:
            return _answer(request, ctx, data, default=f"/p/{pid}/r/{rid}", flash="domus.room.moved_level", kw={"name": lv["name"]}, undo=token)
    return _answer(request, ctx, data, default=f"/p/{pid}/r/{rid}", flash="domus.saved", undo=token, reload=True)


@router.post("/p/{pid}/r/{rid}/spots")
async def spot_add(pid: int, rid: int, request: Request, ctx: AppContext = Depends(member)):
    data, _ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    try:
        sid, token = model.add_spot(ctx.db, ctx.user.id, pid, rid, data.get("name"), model._bool(data.get("bulk")), data.get("notes"))
    except model.NotFound:
        raise HTTPException(404)
    except ValueError:
        return _fail(request, ctx, data, "domus.err.name", f"/p/{pid}/r/{rid}")
    return _answer(request, ctx, data, default=f"/p/{pid}/r/{rid}#s{sid}", flash="domus.spot.added", undo=token, reload=True)


@router.post("/p/{pid}/s/{sid}")
async def spot_edit(pid: int, sid: int, request: Request, ctx: AppContext = Depends(member)):
    data, _ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    try:
        s = model._spot(ctx.db, pid, sid)
        if data.get("delete") == "1":
            token = model.delete_spot(ctx.db, ctx.user.id, pid, sid)
            return _answer(request, ctx, data, default=f"/p/{pid}/r/{s['room_id']}", flash="domus.spot.deleted", undo=token, reload=True)
        fields = {k: data[k] for k in ("name", "notes", "room_id") if k in data}
        if "bulk_sent" in data:
            fields["bulk"] = data.get("bulk") == "1"
        token = model.update_spot(ctx.db, ctx.user.id, pid, sid, fields)
    except model.NotFound:
        raise HTTPException(404)
    return _answer(request, ctx, data, default=f"/p/{pid}/r/{s['room_id']}#s{sid}", flash="domus.saved", undo=token, reload=True)


@router.post("/p/{pid}/s/{sid}/loose")
async def loose_add(pid: int, sid: int, request: Request, ctx: AppContext = Depends(member)):
    """The quick list of a catch-all spot (one thing per line), or the things ticked after "Photo du contenu"."""
    data, _ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    if isinstance(data.get("things"), list):
        things = [{"name": t.get("name"), "qty": t.get("qty")} for t in data["things"] if isinstance(t, dict)]
    else:
        things = model.parse_loose(data.get("lines"))
    try:
        s = model._spot(ctx.db, pid, sid)
        ids, token = model.add_loose(ctx.db, ctx.user.id, pid, sid, things)
    except model.NotFound:
        raise HTTPException(404)
    except ValueError:
        return _fail(request, ctx, data, "domus.err.empty_list", f"/p/{pid}/r/{s['room_id']}#s{sid}")
    return _answer(request, ctx, data, default=f"/p/{pid}/r/{s['room_id']}#s{sid}", flash="domus.loose.added", kw={"n": len(ids)},
                   undo=token, reload=True)


@router.post("/p/{pid}/s/{sid}/photo")
async def loose_photo(pid: int, sid: int, request: Request, ctx: AppContext = Depends(member)):
    """"Photo du contenu": the model lists what it sees in the open box; the person ticks and saves (nothing saved here)."""
    data, ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    up = (ups.get("file") or [None])[0]
    try:
        model._spot(ctx.db, pid, sid)
    except model.NotFound:
        raise HTTPException(404)
    if not up:
        return _fail(request, ctx, data, "domus.err.no_file")
    try:
        raw = up[1]
        if files.sniff(raw) == "heic":
            raw = files._heic_to_jpeg(raw)
        picture = files.reduce(raw)[0]
    except files.BadFile as exc:
        return _fail(request, ctx, data, f"domus.err.file_{exc}" if str(exc) in ("size", "type", "heic", "image") else "domus.err.file_type")
    try:
        things = vision.read_box(ctx, picture)
    except AIError:
        return _fail(request, ctx, data, "domus.err.ai")
    return JSONResponse({"ok": True, "things": things, "message": ctx.t("domus.ai.things_found", n=len(things)) if things else ctx.t("domus.ai.things_none")})


# --- Items -------------------------------------------------------------------------------------------------------------------

def _item_rows(ctx, datas, qp, today, tags_by_item):
    room = model._int(qp.get("room"))
    cat = qp.get("cat") or ""
    tag = model._int(qp.get("tag"))
    w = qp.get("w") or ""
    q = fold(qp.get("q") or "")
    rows = []
    for data in datas:
        invoiced = {p["item_id"] for p in data["papers"] if p["item_id"] and p["kind"] == "invoice"}
        n_papers = {}
        for p in data["papers"]:
            if p["item_id"]:
                n_papers[p["item_id"]] = n_papers.get(p["item_id"], 0) + 1
        for it in data["items"]:
            if room is not None and it["room_id"] != room:
                continue
            if cat and it["category"] != cat:
                continue
            if tag is not None and tag not in tags_by_item.get(it["id"], []):
                continue
            ws = logic.warranty_state(it, today)
            if w == "running" and ws not in ("running", "soon"):
                continue
            if w == "ended" and ws != "ended":
                continue
            if w == "no_invoice" and (it["id"] in invoiced or it["kind"] == "loose"):
                continue
            if q and not all(word in fold(" ".join([it["name"], it["brand"], it["model"], it["serial"], it["notes"], it["colour"]])) for word in q.split()):
                continue
            rows.append({**it, "where": logic.where(data, it, with_place=len(datas) > 1), "wstate": ws, "wend": logic.warranty_end(it),
                         "n_papers": n_papers.get(it["id"], 0), "pid": data["id"], "place_emoji": data["emoji"]})
    return rows


@router.get("/p/{pid}/items")
def items_page(pid: int, request: Request, ctx: AppContext = Depends(context)):
    place, data = _load(ctx, pid)
    if place is None:
        return _not_member(ctx)
    qp = request.query_params
    today = ctx.now().date()
    conn = ctx.db
    every = qp.get("all") == "1"
    datas = [model.load(conn, p) for p in model.places_for(conn, ctx.user.id)] if every else [data]
    ids = [i["id"] for d in datas for i in d["items"]]
    tags_by_item = model.item_tags(conn, ctx.user.id, ids)
    rows = _item_rows(ctx, datas, qp, today, tags_by_item)
    tags = _tags(ctx)
    used = {t for v in tags_by_item.values() for t in v}
    filters = {k: qp.get(k) or "" for k in ("room", "cat", "tag", "w", "q", "all")}
    return _page(ctx, "items.html", "items", place, data=data, rows=rows, every=every, tags=tags, used_tags=[t for t in tags if t.id in used],
                 filters=filters, no_tag=urlencode({k: v for k, v in filters.items() if v and k != "tag"}), open_add=qp.get("add") == "1", prefill=line(qp.get("name"), 80), cat_icon=logic.CATEGORY_ICON,
                 tag_names={t.id: t for t in tags}, tags_by_item=tags_by_item,
                 add_room=model._int(qp.get("room")), add_spot=model._int(qp.get("spot")))


def _item_form(data):
    keys = ("name", "category", "brand", "model", "serial", "bought_on", "bought_at", "price", "warranty_months", "warranty_end", "qty", "state",
            "notes", "room_id", "spot_id", "clothing_type", "colour", "style", "kind")
    out = {k: data[k] for k in keys if k in data}
    if "spot_id" in out and str(out["spot_id"]).startswith("r"):        # a room chosen in the combined room / spot select
        out["room_id"], out["spot_id"] = out["spot_id"][1:], ""
    if out.get("spot_id") == "":
        out["spot_id"] = None
    if out.get("room_id") == "":
        out["room_id"] = None
    return out


async def _store_papers(ctx, pid, ups, item_id=None, room_id=None, kind="", title="", extra=None, skipped=None):
    """Every file of the form's ``paper`` (or ``file``) field, kept as papers. Returns (ids, error key). With a
    ``skipped`` list, a file whose bytes are those of a paper the item (or the room) already has, or of another file of
    the same form, is not kept twice: its name goes in ``skipped``."""
    ids, seen = [], {}
    uploads = ups.get("paper") or ups.get("file") or []
    folder = ctx.files_dir()
    for name, raw in uploads:
        try:
            data, _kind, _name = files.prepare(raw, name)
            if skipped is not None:
                h = files.digest(data)
                if h in seen.setdefault("new", set()) or h in _digests_kept(ctx, pid, item_id, room_id, len(data), seen):
                    skipped.append(name)
                    continue
                seen["new"].add(h)
            stored = files.save(folder, data, _name)
        except files.BadFile as exc:
            return ids, f"domus.err.file_{exc}" if str(exc) in ("size", "type", "heic", "image") else "domus.err.file_type"
        ppid, _t = model.add_paper(ctx.db, ctx.user.id, pid, stored, {"item_id": item_id, "room_id": room_id, "kind": kind,
                                                                      "title": title if len(uploads) == 1 else "", **(extra or {})},
                                   undo=False)
        ids.append(ppid)
    return ids, ""


def _digests_kept(ctx, pid, item_id, room_id, size, cache) -> set:
    """The SHA-256 of the papers of this size already kept with the item (or the room, or the place)."""
    key = ("kept", size)
    if key not in cache:
        if item_id is not None:
            rows = ctx.db.execute("SELECT stored FROM papers WHERE place_id = ? AND item_id = ? AND size = ?", (pid, item_id, size))
        elif room_id is not None:
            rows = ctx.db.execute("SELECT stored FROM papers WHERE place_id = ? AND room_id = ? AND item_id IS NULL AND size = ?", (pid, room_id, size))
        else:
            rows = ctx.db.execute("SELECT stored FROM papers WHERE place_id = ? AND item_id IS NULL AND room_id IS NULL AND pending = 0 AND size = ?",
                                  (pid, size))
        cache[key] = {files.digest_of(ctx.files_dir(), r[0]) for r in rows} - {""}
    return cache[key]


@router.post("/p/{pid}/items")
async def item_add(pid: int, request: Request, ctx: AppContext = Depends(member)):
    data, ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    row = _item_form(data)
    row["papers"] = data.get("papers") or []
    try:
        ids, token = model.add_items(ctx.db, ctx.user.id, pid, [row])
    except model.NotFound:
        return _fail(request, ctx, data, "domus.err.where", f"/p/{pid}/items?add=1")
    except ValueError:
        return _fail(request, ctx, data, "domus.err.name", f"/p/{pid}/items?add=1")
    twice: list = []
    if ups:
        _ids, err = await _store_papers(ctx, pid, ups, item_id=ids[0], kind="invoice", skipped=twice)
        if err:
            return _fail(request, ctx, data, err, f"/p/{pid}/i/{ids[0]}")
    message = ctx.t("domus.item.added", name=line(data.get("name"), 80))
    if twice:
        message += " " + ctx.t("domus.paper.twice", names=", ".join(twice))
    return _answer(request, ctx, data, message=message, flash="domus.item.added", kw={"name": line(data.get("name"), 80)}, undo=token,
                   redirect=_next(data, f"/p/{pid}/i/{ids[0]}") if data.get("stay") != "1" else None, default=_next(data, f"/p/{pid}/items"),
                   reload=data.get("stay") == "1", id=ids[0])


@router.post("/p/{pid}/ai/read")
async def ai_read(pid: int, request: Request, ctx: AppContext = Depends(member)):
    """"Lire une facture ou une étiquette": the file is kept as a pending paper (attached to the item when it is saved,
    removed after a day otherwise) and the model proposes the item's fields, checked by code."""
    data, ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    up = (ups.get("file") or [None])[0]
    if not up:
        return _fail(request, ctx, data, "domus.err.no_file")
    name, raw = up
    try:
        stored = files.save(ctx.files_dir(), raw, name)
        raw = files.read(ctx.files_dir(), stored["stored"])          # a HEIC photo is a JPEG now
        fields, dropped = vision.read_invoice(ctx, raw, ctx.now().date())
    except files.BadFile as exc:
        return _fail(request, ctx, data, f"domus.err.file_{exc}" if str(exc) in ("size", "type", "heic", "image", "unreadable") else "domus.err.file_type")
    except AIError:
        return _fail(request, ctx, data, "domus.err.ai")
    paper_kind = fields.pop("paper", "invoice")
    ppid, _t = model.add_paper(ctx.db, ctx.user.id, pid, stored, {"kind": paper_kind, "title": logic.title_from_file(name),
                                                                  "doc_date": fields.get("bought_on"), "amount": views.money_input(fields.get("price")) or None},
                               pending=True, undo=False)
    out = dict(fields)
    if "price" in out:
        out["price"] = views.money_input(out["price"])
    found = [k for k in ("name", "brand", "model", "serial", "bought_on", "bought_at", "price", "warranty_months", "warranty_end") if out.get(k)]
    msg = ctx.t("domus.ai.read_ok", n=len(found)) if found else ctx.t("domus.ai.read_none")
    if dropped:
        msg += " " + ctx.t("domus.ai.read_dropped", fields=", ".join(ctx.t(f"domus.field.{k}") for k in dropped if k != "all"))
    return JSONResponse({"ok": True, "fields": out, "dropped": dropped, "paper_id": ppid, "message": msg.strip()})


@router.get("/p/{pid}/i/{iid}")
def item_page(pid: int, iid: int, request: Request, ctx: AppContext = Depends(context)):
    place, data = _load(ctx, pid)
    if place is None:
        return _not_member(ctx)
    it = data["item_by_id"].get(iid)
    if it is None:
        moved = ctx.db.execute("SELECT place_id FROM items WHERE id = ?", (iid,)).fetchone()
        if moved:
            try:
                model.place_for(ctx.db, ctx.user.id, moved[0])
                return RedirectResponse(ctx.url(f"/p/{moved[0]}/i/{iid}"), status_code=303)
            except model.NotFound:
                pass
        raise HTTPException(404)
    try:
        ctx.record_open("item", f"{pid}:{iid}", it["name"], f"/p/{pid}/i/{iid}", logic.where(data, it))
    except Exception:
        pass
    today = ctx.now().date()
    qp = request.query_params
    tags = _tags(ctx)
    mine = model.item_tags(ctx.db, ctx.user.id, [iid]).get(iid, [])
    writable = [p for p in model.places_for(ctx.db, ctx.user.id) if p["can_edit"]]
    targets = []
    for p in writable:
        d = data if p["id"] == pid else model.load(ctx.db, p)
        targets.append({"place": p, "rooms": [{**r, "spots": [s for s in d["spots"] if s["room_id"] == r["id"]]} for r in d["rooms"]]})
    return _page(ctx, "item.html", "items", place, data=data, it=it, wstate=logic.warranty_state(it, today), wend=logic.warranty_end(it),
                 papers=[p for p in data["papers"] if p["item_id"] == iid], upkeep=[u for u in data["upkeep"] if u["item_id"] == iid],
                 history=[n for n in data["interventions"] if n["item_id"] == iid], where=logic.where(data, it), tags=tags, mine=mine,
                 open_edit=qp.get("edit") == "1" or qp.get("complete") == "1", complete=qp.get("complete") == "1", open_move=qp.get("move") == "1",
                 targets=targets, cat_icon=logic.CATEGORY_ICON, can_task=links.can_make_tasks(ctx))


@router.post("/p/{pid}/i/{iid}")
async def item_edit(pid: int, iid: int, request: Request, ctx: AppContext = Depends(member)):
    data, ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    try:
        if data.get("delete") == "1":
            token = model.delete_items(ctx.db, ctx.user.id, pid, [iid])
            return _answer(request, ctx, data, flash="domus.item.deleted", undo=token, redirect=_next(data, f"/p/{pid}/items"))
        token = model.update_item(ctx.db, ctx.user.id, pid, iid, _item_form(data), kind="item_completed" if data.get("kind") == "thing" else "item_updated")
    except model.NotFound:
        raise HTTPException(404)
    except ValueError:
        return _fail(request, ctx, data, "domus.err.name", f"/p/{pid}/i/{iid}?edit=1")
    return _answer(request, ctx, data, default=f"/p/{pid}/i/{iid}", flash="domus.saved", undo=token, reload=True)


@router.post("/p/{pid}/i/{iid}/move")
async def item_move(pid: int, iid: int, request: Request, ctx: AppContext = Depends(member)):
    data, _ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    target = str(data.get("to") or "")                       # "<place>" | "<place>:r<room>" | "<place>:s<spot>"
    m = re.fullmatch(r"(\d+)(?::([rs])(\d+))?", target)
    if not m:
        return _fail(request, ctx, data, "domus.err.where", f"/p/{pid}/i/{iid}")
    dest = int(m.group(1))
    room = int(m.group(3)) if m.group(2) == "r" else None
    spot = int(m.group(3)) if m.group(2) == "s" else None
    try:
        new_pid, token = model.move_item(ctx.db, ctx.user.id, pid, iid, dest, room, spot)
    except model.NotFound:
        raise HTTPException(404)
    except model.Forbidden:
        return _ro(request, ctx, data, pid)
    return _answer(request, ctx, data, flash="domus.item.moved", undo=token, redirect=f"/p/{new_pid}/i/{iid}")


@router.post("/p/{pid}/i/{iid}/pos")
async def item_pos(pid: int, iid: int, request: Request, ctx: AppContext = Depends(member)):
    """The plan editor puts an item's marker down: {x, y, level} in cm (another room under it: the item moves there,
    with Undo), or {auto: 1} to give it back its automatic place in its room."""
    data, _ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    auto = str(data.get("auto") or "") in ("1", "true", "True")
    try:
        room, moved, token = model.place_item(ctx.db, ctx.user.id, pid, iid, None if auto else data.get("x"), data.get("y"), data.get("level"))
    except model.NotFound:
        raise HTTPException(404)
    except ValueError:
        return _fail(request, ctx, data, "domus.plan.pin_outside", f"/p/{pid}/plan")
    it = model._item(ctx.db, pid, iid)
    if auto:
        out = {}
        d = model.load(ctx.db, place)
        r = d["room_by_id"].get(it["room_id"])
        if r and r["pts"]:
            its = [i for i in d["items"] if i["room_id"] == r["id"] and i["kind"] == "thing" and i["category"] != "clothing"]
            p = logic.pins(r, its).get(iid)
            if p:
                out = {"x": p[0], "y": p[1]}
        return _answer(request, ctx, data, default=f"/p/{pid}/i/{iid}", flash="domus.plan.pin_auto_done", undo=token, reload=data.get("reload") == "1", **out)
    if moved:
        return _answer(request, ctx, data, default=f"/p/{pid}/plan", flash="domus.plan.pin_moved", kw={"name": it["name"], "room": room["name"]},
                       undo=token, room=room["id"], moved=True)
    return _answer(request, ctx, data, default=f"/p/{pid}/plan", flash="domus.plan.pin_saved", undo=token, room=room["id"], moved=False)


@router.post("/p/{pid}/i/{iid}/tags")
async def item_tags(pid: int, iid: int, request: Request, ctx: AppContext = Depends(member)):
    data, _ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    ids = [model._int(x) for x in data.get("tags") or []]
    new = line(data.get("new_tag"), 40)
    if new:
        try:
            ids.append(ctx.tag_create(new).id)
        except ValueError:
            pass
    try:
        token = model.set_item_tags(ctx.db, ctx.user.id, pid, iid, [i for i in ids if i is not None])
    except model.NotFound:
        raise HTTPException(404)
    return _answer(request, ctx, data, default=f"/p/{pid}/i/{iid}", flash="domus.saved", undo=token, reload=True)


@router.post("/p/{pid}/i/{iid}/photo")
async def item_photo(pid: int, iid: int, request: Request, ctx: AppContext = Depends(member)):
    data, ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    up = (ups.get("file") or [None])[0]
    try:
        model._item(ctx.db, pid, iid)
    except model.NotFound:
        raise HTTPException(404)
    if data.get("remove") == "1":
        token = model.update_item(ctx.db, ctx.user.id, pid, iid, {"photo_paper_id": None})
        return _answer(request, ctx, data, default=f"/p/{pid}/i/{iid}", flash="domus.saved", undo=token, reload=True)
    if not up:
        return _fail(request, ctx, data, "domus.err.no_file", f"/p/{pid}/i/{iid}")
    try:
        raw = up[1]
        if files.sniff(raw) == "heic":
            raw = files._heic_to_jpeg(raw)
        small = files.reduce(raw)[0]                       # a fresh JPEG, without the place it was taken
        stored = files.save(ctx.files_dir(), small, "photo.jpg")
    except files.BadFile as exc:
        return _fail(request, ctx, data, f"domus.err.file_{exc}" if str(exc) in ("size", "type", "heic", "image") else "domus.err.file_type",
                     f"/p/{pid}/i/{iid}")
    ppid, _t = model.add_paper(ctx.db, ctx.user.id, pid, stored, {"kind": "photo", "title": ctx.t("domus.item.photo")}, undo=False)
    ctx.db.execute("UPDATE papers SET pending = 2 WHERE id = ?", (ppid,))       # the item's own photo: not in the papers list
    ctx.db.commit()
    token = model.update_item(ctx.db, ctx.user.id, pid, iid, {"photo_paper_id": ppid})
    return _answer(request, ctx, data, default=f"/p/{pid}/i/{iid}", flash="domus.item.photo_added", undo=token, reload=True)


# --- Papers and files ------------------------------------------------------------------------------------------------------------

def _file_response(ctx, p, inline=True, thumb=False):
    try:
        raw = files.read(ctx.files_dir(), p["stored"])
    except FileNotFoundError:
        raise HTTPException(404)
    mime = p["mime"]
    if thumb and mime.startswith("image/"):
        try:
            raw, _w, _h = files.reduce(raw, side=files.THUMB_SIDE, quality=80)
            mime = "image/jpeg"
        except files.BadFile:
            pass
    name = p["orig_name"] or (p["title"] + "." + p["stored"].rsplit(".", 1)[-1])
    disp = "inline" if inline else "attachment"
    ascii_name = re.sub(r"[^A-Za-z0-9._ -]", "_", name)[:120] or "document"
    return Response(raw, media_type=mime, headers={
        "Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff",
        "Content-Disposition": f"{disp}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}",
        # Nothing in the file may run or load anything. A PDF opens in the browser's own viewer, which a sandboxed page
        # cannot use: no sandbox for it, but no script source either; a picture is sandboxed as well.
        "Content-Security-Policy": "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; frame-ancestors 'none'"
        if mime == "application/pdf" else "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; frame-ancestors 'none'; sandbox"})


@router.get("/p/{pid}/f/{ppid}")
def paper_file(pid: int, ppid: int, request: Request, ctx: AppContext = Depends(context)):
    if not allowed(ctx):
        raise HTTPException(403)
    try:
        p = model.paper_for(ctx.db, ctx.user.id, pid, ppid)
    except model.NotFound:
        raise HTTPException(404)
    qp = request.query_params
    return _file_response(ctx, p, inline=qp.get("dl") != "1", thumb=qp.get("thumb") == "1")


@router.get("/p/{pid}/papers")
def papers_page(pid: int, request: Request, ctx: AppContext = Depends(context)):
    place, data = _load(ctx, pid)
    if place is None:
        return _not_member(ctx)
    qp = request.query_params
    k = qp.get("k") or ""
    rows = []
    for p in data["papers"]:
        if k and p["kind"] != k:
            continue
        owner = data["item_by_id"].get(p["item_id"]) if p["item_id"] else None
        room = data["room_by_id"].get(p["room_id"]) if p["room_id"] else None
        rows.append({**p, "owner": owner, "room": room})
    kinds = [x for x in model.PAPER_KINDS if any(p["kind"] == x for p in data["papers"])]
    sel = model._int(qp.get("paper"))
    sel_row = next((p for p in rows if p["id"] == sel), None)
    return _page(ctx, "papers.html", "papers", place, data=data, rows=rows, k=k, kinds=kinds, sel=sel_row, open_add=qp.get("add") == "1",
                 add_item=model._int(qp.get("item")), add_room=model._int(qp.get("room")))


@router.post("/p/{pid}/papers")
async def papers_add(pid: int, request: Request, ctx: AppContext = Depends(member)):
    data, ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    if not ups:
        return _fail(request, ctx, data, "domus.err.no_file", f"/p/{pid}/papers?add=1")
    attach = str(data.get("attach") or "")
    item_id = room_id = None
    m = re.fullmatch(r"([ir])(\d+)", attach)
    try:
        if m and m.group(1) == "i":
            item_id = model._item(ctx.db, pid, m.group(2))["id"]
        elif m:
            room_id = model._room(ctx.db, pid, m.group(2))["id"]
    except model.NotFound:
        raise HTTPException(404)
    twice: list = []
    with model.Change(ctx.db, ctx.user.id, pid, "papers_added", ("papers",)) as ch:
        ids, err = await _store_papers(ctx, pid, ups, item_id, room_id, data.get("kind") or "", data.get("title") or "",
                                       {k: data[k] for k in ("doc_date", "amount") if data.get(k)}, skipped=twice)
    if err and not ids:
        return _fail(request, ctx, data, err, f"/p/{pid}/papers?add=1")
    if not ids:                                                # every file was already there
        return _fail(request, ctx, data, "domus.paper.all_twice", f"/p/{pid}/papers", names=", ".join(twice))
    message = ctx.t("domus.paper.added", n=len(ids)) + (" " + ctx.t("domus.paper.twice", names=", ".join(twice)) if twice else "")
    default = _next(data, f"/p/{pid}/papers?paper={ids[0]}" if len(ids) == 1 else f"/p/{pid}/papers")
    return _answer(request, ctx, data, default=default, message=message, flash="domus.paper.added", kw={"n": len(ids)}, undo=ch.token, reload=True)


@router.post("/p/{pid}/papers/{ppid}")
async def paper_edit(pid: int, ppid: int, request: Request, ctx: AppContext = Depends(member)):
    data, _ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    try:
        if data.get("delete") == "1":
            token = model.delete_paper(ctx.db, ctx.user.id, pid, ppid)
            return _answer(request, ctx, data, default=_next(data, f"/p/{pid}/papers"), flash="domus.paper.deleted", undo=token, reload=True)
        fields = {k: data[k] for k in ("title", "kind", "doc_date", "amount") if k in data}
        if "attach" in data:
            m = re.fullmatch(r"([ir])(\d+)", str(data.get("attach") or ""))
            fields["item_id"] = m.group(2) if m and m.group(1) == "i" else None
            fields["room_id"] = m.group(2) if m and m.group(1) == "r" else None
        token = model.update_paper(ctx.db, ctx.user.id, pid, ppid, fields)
    except model.NotFound:
        raise HTTPException(404)
    return _answer(request, ctx, data, default=_next(data, f"/p/{pid}/papers?paper={ppid}"), flash="domus.saved", undo=token, reload=True)


# --- Upkeep ------------------------------------------------------------------------------------------------------------------

@router.get("/p/{pid}/care")
def care_page(pid: int, request: Request, ctx: AppContext = Depends(context)):
    place, data = _load(ctx, pid)
    if place is None:
        return _not_member(ctx)
    today = ctx.now().date()
    rows = [{**u, "state": logic.upkeep_state(u, today), "item": data["item_by_id"].get(u["item_id"]) if u["item_id"] else None,
             "room": data["room_by_id"].get(u["room_id"]) if u["room_id"] else None} for u in data["upkeep"]]
    rows.sort(key=lambda u: (u["state"] == "off", u["next_due"] or "9999"))
    ending = []
    for it in data["items"]:
        end = logic.warranty_end(it)
        if it["kind"] == "thing" and end and today.isoformat() <= end <= (today.replace(year=today.year + 1)).isoformat() and it["state"] not in ("given", "thrown"):
            from datetime import date as _date
            if (_date.fromisoformat(end) - today).days <= 90:
                ending.append({**it, "wend": end})
    ending.sort(key=lambda x: x["wend"])
    used = {u["template"] for u in data["upkeep"] if u["template"]}
    qp = request.query_params
    return _page(ctx, "care.html", "care", place, data=data, rows=rows, ending=ending, history=data["interventions"][:60],
                 templates=[(k, v) for k, v in model.TEMPLATES.items() if k not in used], open_add=qp.get("add") == "1",
                 sel=model._int(qp.get("u")), can_task=links.can_make_tasks(ctx), add_item=model._int(qp.get("item")),
                 open_repair=qp.get("repair") == "1")


def _upkeep_form(data):
    keys = ("title", "every_months", "month_day", "last_done", "next_due", "remind_days", "notes")
    out = {k: data[k] for k in keys if k in data}
    if "required_sent" in data:
        out["required"] = data.get("required") == "1"
    if "active_sent" in data:
        out["active"] = data.get("active") == "1"
    if "about" in data:
        m = re.fullmatch(r"([ir])(\d+)", str(data.get("about") or ""))
        out["item_id"] = m.group(2) if m and m.group(1) == "i" else None
        out["room_id"] = m.group(2) if m and m.group(1) == "r" else None
    if data.get("schedule") == "every":
        out["month_day"] = ""
    return out


@router.post("/p/{pid}/upkeep")
async def upkeep_add(pid: int, request: Request, ctx: AppContext = Depends(member)):
    data, _ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    today = ctx.now().date()
    rows = []
    for key in data.get("tpl") or []:
        if key in model.TEMPLATES:
            months, required = model.TEMPLATES[key]
            rows.append({"title": ctx.t(f"domus.tpl.{key}"), "every_months": months, "required": required, "template": key})
    if line(data.get("title"), 120):
        rows.append(_upkeep_form(data))
    try:
        ids, token = model.add_upkeep(ctx.db, ctx.user.id, pid, rows, today)
    except model.NotFound:
        raise HTTPException(404)
    except ValueError:
        return _fail(request, ctx, data, "domus.err.title", f"/p/{pid}/care?add=1")
    return _answer(request, ctx, data, default=_next(data, f"/p/{pid}/care"), flash="domus.care.added", kw={"n": len(ids)}, undo=token, reload=True)


@router.post("/p/{pid}/upkeep/{kid}")
async def upkeep_edit(pid: int, kid: int, request: Request, ctx: AppContext = Depends(member)):
    data, _ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    try:
        if data.get("delete") == "1":
            token = model.delete_upkeep(ctx.db, ctx.user.id, pid, kid)
            return _answer(request, ctx, data, default=f"/p/{pid}/care", flash="domus.care.deleted", undo=token, reload=True)
        token = model.update_upkeep(ctx.db, ctx.user.id, pid, kid, _upkeep_form(data), ctx.now().date())
    except model.NotFound:
        raise HTTPException(404)
    except ValueError:
        return _fail(request, ctx, data, "domus.err.title", f"/p/{pid}/care")
    return _answer(request, ctx, data, default=_next(data, f"/p/{pid}/care?u={kid}"), flash="domus.saved", undo=token, reload=True)


@router.post("/p/{pid}/upkeep/{kid}/done")
async def upkeep_done(pid: int, kid: int, request: Request, ctx: AppContext = Depends(member)):
    data, ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    try:
        u = model._upkeep(ctx.db, pid, kid)
        extra = {k: data[k] for k in ("day", "cost", "who", "notes") if k in data}
        if ups:
            ids, err = await _store_papers(ctx, pid, ups, item_id=u["item_id"], room_id=u["room_id"], kind="invoice", title=u["title"])
            if err:
                return _fail(request, ctx, data, err, f"/p/{pid}/care?u={kid}")
            extra["paper_id"] = ids[0] if ids else None
        nxt, token = model.mark_done(ctx.db, ctx.user.id, pid, kid, ctx.now().date(), extra)
    except model.NotFound:
        raise HTTPException(404)
    return _answer(request, ctx, data, default=_next(data, f"/p/{pid}/care"), flash="domus.care.done_next",
                   kw={"day": views.day_label(nxt, views.lang(ctx))}, undo=token, reload=True)


@router.post("/p/{pid}/upkeep/{kid}/task")
async def upkeep_task(pid: int, kid: int, request: Request, ctx: AppContext = Depends(member)):
    """"Créer une tâche" in Tasks (never automatic)."""
    data, _ups, place = await _guard(request, ctx, pid, write=False)
    try:
        u = model._upkeep(ctx.db, pid, kid)
    except model.NotFound:
        raise HTTPException(404)
    item = model._item(ctx.db, pid, u["item_id"]) if u["item_id"] else None
    try:
        links.make_task(ctx, model.place_for(ctx.db, ctx.user.id, pid), u, item, title=line(data.get("title"), 120))
    except (KeyError, ValueError):
        return _fail(request, ctx, data, "domus.err.tasks", f"/p/{pid}/care")
    return _answer(request, ctx, data, default=_next(data, f"/p/{pid}/care?u={kid}"), flash="domus.care.task_made", kick=False,
                   link="/apps/tasks/")


@router.post("/p/{pid}/interventions")
async def intervention_add(pid: int, request: Request, ctx: AppContext = Depends(member)):
    data, ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    fields = {k: data[k] for k in ("title", "day", "who", "cost", "notes", "kind", "item_id") if k in data}
    try:
        if ups:
            ids, err = await _store_papers(ctx, pid, ups, item_id=model._int(data.get("item_id")), kind="invoice", title=line(data.get("title"), 120))
            if err:
                return _fail(request, ctx, data, err, f"/p/{pid}/care")
            fields["paper_id"] = ids[0] if ids else None
        _nid, token = model.add_intervention(ctx.db, ctx.user.id, pid, fields)
    except model.NotFound:
        raise HTTPException(404)
    except ValueError:
        return _fail(request, ctx, data, "domus.err.title", f"/p/{pid}/care?repair=1")
    return _answer(request, ctx, data, default=_next(data, f"/p/{pid}/care"), flash="domus.care.noted", undo=token, reload=True)


@router.post("/p/{pid}/interventions/{nid}/delete")
async def intervention_delete(pid: int, nid: int, request: Request, ctx: AppContext = Depends(member)):
    data, _ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    try:
        token = model.delete_intervention(ctx.db, ctx.user.id, pid, nid)
    except model.NotFound:
        raise HTTPException(404)
    return _answer(request, ctx, data, default=_next(data, f"/p/{pid}/care"), flash="domus.care.removed", undo=token, reload=True)


# --- Clothes left there --------------------------------------------------------------------------------------------------------

@router.get("/p/{pid}/clothes")
def clothes_page(pid: int, request: Request, ctx: AppContext = Depends(context)):
    """"Ce qu'il y a déjà là-bas": the clothes kept in the place, by type, with their colours and styles."""
    place, data = _load(ctx, pid)
    if place is None:
        return _not_member(ctx)
    clothes = [i for i in data["items"] if i["category"] == "clothing" and i["state"] not in ("given", "thrown")]
    groups = []
    for ty in model.CLOTHING_TYPES + ("",):
        its = [i for i in clothes if (i["clothing_type"] or "") == ty]
        if its:
            groups.append({"type": ty, "items": its, "count": sum(i["qty"] for i in its)})
    return _page(ctx, "clothes.html", "items", place, data=data, groups=groups, total=sum(i["qty"] for i in clothes),
                 open_add=request.query_params.get("add") == "1")


# --- Settings, sharing, calendar, export -----------------------------------------------------------------------------------------

@router.get("/p/{pid}/settings")
def settings_page(pid: int, ctx: AppContext = Depends(context)):
    place, data = _load(ctx, pid)
    if place is None:
        return _not_member(ctx)
    roles = model.members(ctx.db, pid)
    return _page(ctx, "settings.html", "settings", place, data=data, roles=roles, people=_people(ctx), kinds=model.PLACE_KINDS, emojis=model.EMOJIS,
                 calendars=links.calendars(ctx) if place["can_edit"] else [])


@router.post("/p/{pid}/settings")
async def settings_save(pid: int, request: Request, ctx: AppContext = Depends(member)):
    data, _ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    token = model.update_place(ctx.db, ctx.user.id, pid, {k: data[k] for k in ("name", "kind", "address", "emoji", "notes") if k in data})
    return _answer(request, ctx, data, default=f"/p/{pid}/settings", flash="domus.saved", undo=token, reload=True)


@router.post("/p/{pid}/sharing")
async def sharing_save(pid: int, request: Request, ctx: AppContext = Depends(member)):
    data, _ups, place = await _guard(request, ctx, pid, write=False)
    roles = {k[5:]: v for k, v in data.items() if k.startswith("role_")}
    try:
        token = model.set_members(ctx.db, ctx.user.id, pid, roles, _people(ctx))
    except model.Forbidden:
        return _fail(request, ctx, data, "domus.err.owner_only", f"/p/{pid}/settings")
    return _answer(request, ctx, data, default=f"/p/{pid}/settings", flash="domus.saved", undo=token, reload=True)


@router.post("/p/{pid}/calendar")
async def calendar_save(pid: int, request: Request, ctx: AppContext = Depends(member)):
    data, _ups, place = await _guard(request, ctx, pid)
    if place is None:
        return _ro(request, ctx, data, pid)
    cal = model._int(data.get("calendar_id"))
    if cal is not None and cal not in {c["id"] for c in links.calendars(ctx)}:
        cal = None
    links.set_calendar(ctx.db, ctx.user.id, pid, cal)
    return _answer(request, ctx, data, default=f"/p/{pid}/settings", flash="domus.saved", reload=True)


@router.post("/p/{pid}/delete")
async def place_delete(pid: int, request: Request, ctx: AppContext = Depends(member)):
    data, _ups, _place = await _guard(request, ctx, pid, write=False)
    try:
        token = model.delete_place(ctx.db, ctx.user.id, pid)
    except model.Forbidden:
        return _fail(request, ctx, data, "domus.err.owner_only", f"/p/{pid}/settings")
    try:
        if ctx.get_state("last_place") == pid:
            ctx.set_state("last_place", None)
    except Exception:
        pass
    return _answer(request, ctx, data, flash="domus.place.deleted", undo=token, redirect="/places")


def _csv(ctx, datas):
    out = io.StringIO()
    w = csv.writer(out, delimiter=";")
    cols = ["place", "room", "spot", "name", "kind", "category", "quantity", "brand", "model", "serial", "bought_on", "bought_at", "price_eur",
            "warranty_end", "state", "papers", "notes"]
    w.writerow([ctx.t(f"domus.csv.{c}") for c in cols])
    for data in datas:
        counts = {}
        for p in data["papers"]:
            if p["item_id"]:
                counts[p["item_id"]] = counts.get(p["item_id"], 0) + 1
        for it in data["items"]:
            r = data["room_by_id"].get(it["room_id"])
            s = data["spot_by_id"].get(it["spot_id"])
            w.writerow([data["name"], r["name"] if r else "", s["name"] if s else "", it["name"], ctx.t(f"domus.kindof.{it['kind']}"),
                        ctx.t(f"domus.cat.{it['category']}") if it["category"] else "", it["qty"], it["brand"], it["model"], it["serial"],
                        it["bought_on"] or "", it["bought_at"], views.money_input(it["price"]), logic.warranty_end(it) or "",
                        ctx.t(f"domus.state.{it['state']}"), counts.get(it["id"], 0), it["notes"].replace("\n", " ")])
    return "﻿" + out.getvalue()


@router.get("/p/{pid}/export.csv")
def export_place(pid: int, ctx: AppContext = Depends(context)):
    if not allowed(ctx):
        raise HTTPException(403)
    place = _place(ctx, pid)
    body = _csv(ctx, [model.load(ctx.db, place)])
    name = re.sub(r"[^A-Za-z0-9_-]+", "-", fold(place["name"])).strip("-") or "domus"
    return Response(body, media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="domus-{name}.csv"'})


@router.get("/export.csv")
def export_all(ctx: AppContext = Depends(context)):
    if not allowed(ctx):
        raise HTTPException(403)
    datas = [model.load(ctx.db, p) for p in model.places_for(ctx.db, ctx.user.id)]
    return Response(_csv(ctx, datas), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="domus.csv"'})
