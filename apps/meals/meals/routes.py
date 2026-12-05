"""Pages and actions of Meals, mounted by the core under /apps/meals (sign-in and CSRF checked before).

Everything is shared by the household; the person must still have Meals on their Apps page (checked here on every
page and action: someone who has not added the app gets a page saying so, never the household's recipes). Every
action works as a plain form post (redirect back) and as a fetch call answering JSON (``X-Requested-With: fetch``):
``{"message", "undo", "reload" | "redirect"}``; a change that can be taken back gives an undo address."""
from __future__ import annotations

import re
from datetime import date, timedelta
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response

from oustal_sdk import AppContext, context

from . import aisles as aisles_mod
from . import export, fetch, images, importer, model, sharednote, views
from . import ingredients as ing_mod

router = APIRouter()
GATE = "meals__find_recipes"          # one of Meals' actions: present when Meals is on the person's Apps page


# --- Plumbing ----------------------------------------------------------------------------------------------------------------------

def allowed(ctx) -> bool:
    try:
        return ctx.user is not None and GATE in ctx.actions()
    except Exception:
        return False


def member(ctx: AppContext = Depends(context)):
    """Actions and data: only for people who have Meals on their Apps page."""
    if not allowed(ctx):
        raise HTTPException(403, "Meals is not on your Apps page")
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


def _with_undo(path, token, msg_key):
    if not token:
        return path
    sep = "&" if "?" in path else "?"
    return f"{path}{sep}{urlencode({'undo': token, 'msg': msg_key})}"


def _answer(request, ctx, data, default="/", flash="", undo="", kind="ok", redirect=None, **payload):
    """JSON for the page script, else a redirect (with the undo banner when there is something to take back)."""
    kw = payload.pop("kw", {})
    message = ctx.t(flash, **kw) if flash else ""
    target = redirect or _next(data, default)
    if _fetch(request):
        out = {"ok": kind == "ok", "message": message, **payload}
        if undo:
            out["undo"] = ctx.url(f"/undo/{undo}")
        if redirect:
            out["redirect"] = ctx.url(redirect)
        return JSONResponse(out, status_code=200 if kind == "ok" else 400)
    if undo:
        target = _with_undo(target, undo, flash)
    elif flash and ctx.request is not None:
        ctx.request.session["flash"] = {"key": flash, "kind": "err" if kind != "ok" else "ok", "kw": kw}
    return RedirectResponse(ctx.url(target), status_code=303)


def _here(ctx):
    req = ctx.request
    base = ctx.url("").rstrip("/")
    return str(req.url.path).removeprefix(base) + (("?" + req.url.query) if req.url.query else "")


def _not_member(ctx):
    return ctx.render("not_member.html", status_code=403, page_title=ctx.t("meals.name"))


def _page(ctx, template, tab, **kw):
    conn = model.db(ctx)
    undo = ctx.request.query_params.get("undo", "")
    msg = ctx.request.query_params.get("msg", "")
    text = ctx.t(msg) if re.fullmatch(r"meals\.[a-z_.]+", msg or "") else ""
    if "{" in text or text == msg:
        text = ctx.t("meals.undo.banner")
    banner = {"undo": ctx.url(f"/undo/{undo}"), "message": text} if undo else None
    return ctx.render(template, current_tab=tab, here=_here(ctx), banner=banner,
                      lang=views.lang(ctx), minutes=lambda m: views.minutes(m, views.lang(ctx)), conn=conn, **kw)


def _recipe_or_404(conn, rid):
    try:
        return model.get(conn, rid)
    except model.NotFound:
        raise HTTPException(404)


def _tags(ctx):
    try:
        return ctx.tags()
    except Exception:
        return []


# --- Recipes ------------------------------------------------------------------------------------------------------------------------

@router.get("/")
def home(request: Request, ctx: AppContext = Depends(context)):
    if not allowed(ctx):
        return _not_member(ctx)
    conn = model.db(ctx)
    q = (request.query_params.get("q") or "").strip()[:100]
    tag = model._int(request.query_params.get("tag"))
    fav = request.query_params.get("fav") == "1"
    tags = _tags(ctx)
    names = {t.id: t.name for t in tags}
    rows = model.recipes(conn, ctx.user.id, query=q, tag=tag, favourites=fav, tag_names=names)
    used = set()
    for r in model.recipes(conn, ctx.user.id, tag_names=names):
        used.update(r["tag_ids"])
    return _page(ctx, "recipes.html", "recipes", recipes=rows, q=q, tag=tag, fav=fav, tags=tags,
                 used_tags=[t for t in tags if t.id in used], tag_by_id={t.id: t for t in tags},
                 total=conn.execute("SELECT COUNT(*) FROM recipes WHERE deleted_at IS NULL").fetchone()[0])


@router.get("/new")
def new_page(request: Request, ctx: AppContext = Depends(context)):
    if not allowed(ctx):
        return _not_member(ctx)
    qp = request.query_params
    draft = {"title": (qp.get("title") or "")[:200], "source_url": qp.get("source") or "", "servings": 4, "description": "",
             "prep_min": None, "cook_min": None, "ingredients_text": "", "steps_text": "", "keywords": "", "notes": ""}
    return _page(ctx, "edit.html", "recipes", recipe=None, draft=draft, tags=_tags(ctx), mine=[],
                 import_error=qp.get("import_error", ""), mode=qp.get("mode") or ("manual" if qp.get("title") else "manual"))


async def _form_recipe(request) -> tuple[dict, bytes | None, bool]:
    form = await request.form()
    data = {}
    for k in ("title", "description", "servings", "prep_min", "cook_min", "ingredients", "steps", "source_url", "keywords", "notes"):
        if k in form:
            data[k] = str(form.get(k) or "")
    photo, remove = None, form.get("remove_photo") == "1"
    up = form.get("photo")
    if up is not None and hasattr(up, "read"):
        raw = await up.read()
        if raw:
            photo = raw
    tag_ids = [v for v in form.getlist("tags") if isinstance(v, str)]
    new_tag = str(form.get("new_tag") or "").strip()
    data["_tags"], data["_new_tag"] = tag_ids, new_tag
    return data, photo, remove


def _apply_tags(ctx, conn, rid, data):
    ids = list(data.get("_tags") or [])
    for name in [n.strip() for n in re.split(r"[,]", data.get("_new_tag") or "") if n.strip()][:5]:
        try:
            ids.append(str(ctx.tag_create(name).id))
        except (ValueError, Exception):
            pass
    mine = {str(t.id) for t in _tags(ctx)}
    model.set_tags(conn, ctx.user.id, rid, [i for i in ids if i in mine])


@router.post("/new")
async def create(request: Request, ctx: AppContext = Depends(member)):
    conn = model.db(ctx)
    data, photo, _ = await _form_recipe(request)
    if not (data.get("title") or "").strip():
        return _answer(request, ctx, data, "/new", "meals.edit.need_title", kind="err")
    if photo:
        try:
            data["photo"] = images.reencode(photo)[0]
        except images.BadImage:
            return _answer(request, ctx, data, "/new", "meals.edit.bad_photo", kind="err")
    rid = model.create(conn, ctx.user.id, data)
    _apply_tags(ctx, conn, rid, data)
    return _answer(request, ctx, data, f"/r/{rid}", "meals.edit.created", redirect=f"/r/{rid}", id=rid)


@router.post("/import")
async def import_url(request: Request, ctx: AppContext = Depends(member)):
    data = await _data(request)
    conn = model.db(ctx)
    url = str(data.get("url") or "").strip()[:2000]
    try:
        got = importer.read(url, allow_private=model.allow_private(conn))
    except importer.NoRecipe as exc:
        target = "/new?" + urlencode({"title": exc.title, "source": url, "import_error": "none"})
        if _fetch(request):
            return JSONResponse({"ok": False, "message": ctx.t("meals.import.none"), "redirect": ctx.url(target)}, status_code=200)
        return RedirectResponse(ctx.url(target), status_code=303)
    except fetch.FetchError as exc:
        key = f"meals.import.err.{exc.code}"
        target = "/new?" + urlencode({"mode": "import", "import_error": exc.code, "source": url})
        if _fetch(request):
            return JSONResponse({"ok": False, "message": ctx.t(key)}, status_code=400)
        return RedirectResponse(ctx.url(target), status_code=303)
    rid = model.create(conn, ctx.user.id, {
        "title": got["title"] or url, "description": got["description"], "servings": got["servings"] or 4,
        "yield_text": got["yield_text"], "prep_min": got["prep_min"], "cook_min": got["cook_min"], "total_min": got["total_min"],
        "ingredients": "\n".join(got["ingredients"]), "steps": got["steps"], "keywords": got["keywords"],
        "source_url": got["source_url"], "origin": "import", "photo": got["photo"]})
    token = model.created_undo(conn, ctx.user.id, rid, "recipe_import")
    if _fetch(request):
        return JSONResponse({"ok": True, "message": ctx.t("meals.import.done", title=got["title"]), "redirect": ctx.url(f"/r/{rid}"),
                             "undo": ctx.url(f"/undo/{token}"), "id": rid})
    return RedirectResponse(ctx.url(_with_undo(f"/r/{rid}", token, "meals.import.done_short")), status_code=303)


@router.get("/r/{rid}")
def recipe_page(rid: int, request: Request, ctx: AppContext = Depends(context)):
    if not allowed(ctx):
        return _not_member(ctx)
    conn = model.db(ctx)
    r = _recipe_or_404(conn, rid)
    s = views.scaled(r, request.query_params.get("s"), views.lang(ctx))
    ctx.record_open("recipe", str(r["id"]), r["title"], f"/r/{r['id']}", views.minutes(r["total_min"], views.lang(ctx)))
    mine = model.tag_ids(conn, ctx.user.id, rid)
    tags = _tags(ctx)
    today = ctx.now().date()
    days = [{"iso": (today + timedelta(days=i)).isoformat(), "label": views.day_label(today + timedelta(days=i), views.lang(ctx))}
            for i in range(14)]
    return _page(ctx, "recipe.html", "recipes", r=r, s=s, fav=model.is_favourite(conn, ctx.user.id, rid), tags=tags,
                 mine=mine, my_tags=[t for t in tags if t.id in mine], days=days, slots=[(x, views.slot_label(ctx, x)) for x in model.slots(conn)],
                 can_notes=False, page_title=r["title"])


@router.get("/r/{rid}/ingredients")
def recipe_ingredients(rid: int, request: Request, ctx: AppContext = Depends(member)):
    conn = model.db(ctx)
    r = _recipe_or_404(conn, rid)
    s = views.scaled(r, request.query_params.get("s"), views.lang(ctx))
    return ctx.render("_ingredients.html", r=r, s=s)


@router.get("/r/{rid}/cook")
def cook_page(rid: int, request: Request, ctx: AppContext = Depends(context)):
    if not allowed(ctx):
        return _not_member(ctx)
    conn = model.db(ctx)
    r = _recipe_or_404(conn, rid)
    s = views.scaled(r, request.query_params.get("s"), views.lang(ctx))
    return _page(ctx, "cook.html", "recipes", r=r, s=s, page_title=r["title"])


@router.get("/r/{rid}/print")
def print_page(rid: int, request: Request, ctx: AppContext = Depends(context)):
    if not allowed(ctx):
        return _not_member(ctx)
    conn = model.db(ctx)
    r = _recipe_or_404(conn, rid)
    s = views.scaled(r, request.query_params.get("s"), views.lang(ctx))
    return _page(ctx, "print.html", "recipes", r=r, s=s, pdf=request.query_params.get("pdf") == "1",
                 go=request.query_params.get("go") == "1", page_title=r["title"])


@router.get("/r/{rid}/photo")
def recipe_photo(rid: int, ctx: AppContext = Depends(member)):
    data = model.photo(model.db(ctx), rid)
    if not data:
        raise HTTPException(404)
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=31536000, immutable",
                                                            "Content-Disposition": "inline"})


@router.get("/r/{rid}/download.md")
def download_md(rid: int, request: Request, ctx: AppContext = Depends(member)):
    r = _recipe_or_404(model.db(ctx), rid)
    text = export.markdown(r, request.query_params.get("s"), views.lang(ctx))
    name = export.filename(r["title"], "md")
    return Response(text, media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename=\"{name}\"; filename*=UTF-8''{quote(name)}"})


@router.get("/r/{rid}/text")
def recipe_text(rid: int, request: Request, ctx: AppContext = Depends(member)):
    r = _recipe_or_404(model.db(ctx), rid)
    text = export.plain(r, request.query_params.get("s"), views.lang(ctx))
    if _fetch(request):
        return {"title": r["title"], "text": text}
    return PlainTextResponse(text)


@router.get("/r/{rid}/edit")
def edit_page(rid: int, ctx: AppContext = Depends(context)):
    if not allowed(ctx):
        return _not_member(ctx)
    conn = model.db(ctx)
    r = _recipe_or_404(conn, rid)
    draft = {**r, "ingredients_text": model.ingredients_text(r["ingredients"]), "steps_text": model.steps_text(r["steps"])}
    return _page(ctx, "edit.html", "recipes", recipe=r, draft=draft, tags=_tags(ctx), mine=model.tag_ids(conn, ctx.user.id, rid),
                 import_error="", mode="manual", page_title=r["title"])


@router.post("/r/{rid}/edit")
async def edit(rid: int, request: Request, ctx: AppContext = Depends(member)):
    conn = model.db(ctx)
    _recipe_or_404(conn, rid)
    data, photo, remove = await _form_recipe(request)
    if "title" in data and not data["title"].strip():
        return _answer(request, ctx, data, f"/r/{rid}/edit", "meals.edit.need_title", kind="err")
    if photo:
        try:
            model.set_photo(conn, rid, images.reencode(photo)[0])
        except images.BadImage:
            return _answer(request, ctx, data, f"/r/{rid}/edit", "meals.edit.bad_photo", kind="err")
    elif remove:
        model.set_photo(conn, rid, None)
    model.update(conn, ctx.user.id, rid, {k: v for k, v in data.items() if not k.startswith("_")})
    if "_tags" in data:
        _apply_tags(ctx, conn, rid, data)
    return _answer(request, ctx, data, f"/r/{rid}", "meals.edit.saved", redirect=f"/r/{rid}")


@router.post("/r/{rid}/duplicate")
async def duplicate(rid: int, request: Request, ctx: AppContext = Depends(member)):
    data = await _data(request)
    conn = model.db(ctx)
    _recipe_or_404(conn, rid)
    new = model.duplicate(conn, ctx.user.id, rid, ctx.t("meals.copy_suffix"))
    token = model.created_undo(conn, ctx.user.id, new, "recipe_copy")
    return _answer(request, ctx, data, f"/r/{new}", "meals.recipe.duplicated", undo=token, redirect=f"/r/{new}", id=new)


@router.post("/r/{rid}/delete")
async def delete(rid: int, request: Request, ctx: AppContext = Depends(member)):
    data = await _data(request)
    conn = model.db(ctx)
    _recipe_or_404(conn, rid)
    token = model.delete(conn, ctx.user.id, rid)
    return _answer(request, ctx, data, "/", "meals.recipe.deleted", undo=token, redirect="/")


@router.post("/r/{rid}/favourite")
async def favourite(rid: int, request: Request, ctx: AppContext = Depends(member)):
    data = await _data(request)
    conn = model.db(ctx)
    _recipe_or_404(conn, rid)
    on = str(data.get("on", "1")) in ("1", "true", "on")
    model.set_favourite(conn, ctx.user.id, rid, on)
    return _answer(request, ctx, data, f"/r/{rid}", "meals.recipe.fav_on" if on else "meals.recipe.fav_off", fav=on)


@router.post("/r/{rid}/tags")
async def recipe_tags(rid: int, request: Request, ctx: AppContext = Depends(member)):
    data = await _data(request)
    conn = model.db(ctx)
    _recipe_or_404(conn, rid)
    tags = data.get("tags") or []
    _apply_tags(ctx, conn, rid, {"_tags": [tags] if isinstance(tags, str) else tags, "_new_tag": data.get("new_tag") or ""})
    return _answer(request, ctx, data, f"/r/{rid}", "meals.recipe.tags_saved")


@router.post("/r/{rid}/plan")
async def recipe_to_plan(rid: int, request: Request, ctx: AppContext = Depends(member)):
    data = await _data(request)
    conn = model.db(ctx)
    r = _recipe_or_404(conn, rid)
    try:
        _, token = model.set_meal(conn, ctx.user.id, data.get("day"), data.get("slot") or "dinner", recipe_id=rid, servings=data.get("servings"))
    except ValueError:
        return _answer(request, ctx, data, f"/r/{rid}", "meals.plan.bad", kind="err")
    d = model.parse_day(data.get("day"))
    return _answer(request, ctx, data, f"/r/{rid}", "meals.plan.set_done", undo=token,
                   kw={"title": r["title"], "day": views.day_label(d, views.lang(ctx)), "slot": views.slot_label(ctx, data.get("slot") or "dinner")})


@router.post("/r/{rid}/shopping")
async def recipe_to_shopping(rid: int, request: Request, ctx: AppContext = Depends(member)):
    data = await _data(request)
    conn = model.db(ctx)
    _recipe_or_404(conn, rid)
    _, token = model.add_to_list(conn, ctx.user.id, model.recipe_items(conn, rid, data.get("servings")))
    return _answer(request, ctx, data, f"/r/{rid}", "meals.shop.added_recipe", undo=token)


@router.post("/undo/{token}")
async def undo(token: str, request: Request, ctx: AppContext = Depends(member)):
    data = await _data(request)
    kind = model.apply_undo(model.db(ctx), ctx.user.id, token)
    if not kind:
        return _answer(request, ctx, data, "/", "meals.undo.gone", kind="err")
    default = {"recipe_delete": "/", "recipe_copy": "/", "recipe_import": "/", "recipe_ai": "/", "plan": "/plan",
               "shopping": "/shopping"}.get(kind, "/")
    target = _next(data, default)
    if kind in ("recipe_copy", "recipe_import", "recipe_ai") and target.startswith("/r/"):
        target = "/"
    return _answer(request, ctx, data, target, "meals.undo.done", reload=True, redirect=target if kind.startswith("recipe") else None)


# --- Menu ---------------------------------------------------------------------------------------------------------------------------

@router.get("/plan")
def plan_page(request: Request, ctx: AppContext = Depends(context)):
    if not allowed(ctx):
        return _not_member(ctx)
    conn = model.db(ctx)
    start = model.monday(model.parse_day(request.query_params.get("w")) or ctx.now().date())
    rows = model.recipes(conn, ctx.user.id, limit=300)
    add = request.query_params.get("add", "")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}\|(?:breakfast|lunch|snack|dinner)", add):
        add = ""
    return _page(ctx, "plan.html", "plan", week=views.week(ctx, conn, start), recipes=rows, add=add)


@router.post("/plan/set")
async def plan_set(request: Request, ctx: AppContext = Depends(member)):
    data = await _data(request)
    conn = model.db(ctx)
    d = model.parse_day(data.get("day"))
    back = f"/plan?w={model.monday(d).isoformat()}" if d else "/plan"
    slot = data.get("slot") or "dinner"
    try:
        if data.get("from_day") and data.get("from_slot"):
            token = model.move_meal(conn, ctx.user.id, data.get("from_day"), data.get("from_slot"), data.get("day"), slot)
            return _answer(request, ctx, data, back, "meals.plan.moved", undo=token, reload=True)
        _, token = model.set_meal(conn, ctx.user.id, data.get("day"), slot, recipe_id=data.get("recipe_id") or None,
                                  title=data.get("title") or "", servings=data.get("servings"))
    except model.NotFound:
        raise HTTPException(404)
    except ValueError:
        return _answer(request, ctx, data, back, "meals.plan.bad", kind="err")
    m = next((x for x in model.plan_between(conn, d, d + timedelta(days=1)) if x["slot"] == slot), None)
    return _answer(request, ctx, data, back, "meals.plan.set_done", undo=token, reload=True,
                   kw={"title": m["name"] if m else "", "day": views.day_label(d, views.lang(ctx)), "slot": views.slot_label(ctx, slot)})


@router.post("/plan/clear")
async def plan_clear(request: Request, ctx: AppContext = Depends(member)):
    data = await _data(request)
    conn = model.db(ctx)
    d = model.parse_day(data.get("day"))
    back = f"/plan?w={model.monday(d).isoformat()}" if d else "/plan"
    try:
        token = model.clear_meal(conn, ctx.user.id, data.get("day"), data.get("slot"))
    except (ValueError, model.NotFound):
        return _answer(request, ctx, data, back, "meals.plan.bad", kind="err")
    return _answer(request, ctx, data, back, "meals.plan.cleared", undo=token, reload=True)


# --- Shopping list ------------------------------------------------------------------------------------------------------------------

@router.get("/shopping")
def shopping_page(request: Request, ctx: AppContext = Depends(context)):
    if not allowed(ctx):
        return _not_member(ctx)
    conn = model.db(ctx)
    start = model.monday(ctx.now().date())
    weeks = [{"iso": (start + timedelta(days=7 * i)).isoformat(), "label": views.week_label(start + timedelta(days=7 * i), views.lang(ctx)),
              "n": len([m for m in model.plan_between(conn, start + timedelta(days=7 * i), start + timedelta(days=7 * i + 7)) if m["live"]])}
             for i in (0, 1)]
    return _page(ctx, "shopping.html", "shopping", data=views.shopping(ctx, conn), recipes=model.recipes(conn, ctx.user.id, limit=300),
                 weeks=weeks, can_notes="notes__create_note" in ctx.actions())


@router.post("/shopping/add")
async def shopping_add(request: Request, ctx: AppContext = Depends(member)):
    data = await _data(request)
    from .hooks import split_items
    lines = [x for x in re.split(r"\n", str(data.get("text") or "")) if x.strip()]
    items = [i for line in lines for i in (split_items(line) if "," in line or " et " in line else [line.strip()])]
    if not items:
        return _answer(request, ctx, data, "/shopping", "meals.shop.empty_add", kind="err")
    _, token = model.add_to_list(model.db(ctx), ctx.user.id, [(ing_mod.parse(i, lang=views.lang(ctx)), "") for i in items[:60]], manual=True)
    return _answer(request, ctx, data, "/shopping", "meals.shop.added", undo=token, reload=True, kw={"n": len(items)})


@router.post("/shopping/from-recipes")
async def shopping_from_recipes(request: Request, ctx: AppContext = Depends(member)):
    data = await _data(request)
    conn = model.db(ctx)
    ids = data.get("recipes") or []
    ids = [ids] if isinstance(ids, str) else ids
    batch = []
    for rid in ids[:30]:
        if model.exists(conn, rid):
            batch += model.recipe_items(conn, int(rid), data.get(f"servings_{rid}") or None)
    if not batch:
        return _answer(request, ctx, data, "/shopping", "meals.shop.none_chosen", kind="err")
    _, token = model.add_to_list(conn, ctx.user.id, batch)
    return _answer(request, ctx, data, "/shopping", "meals.shop.added_recipes", undo=token, reload=True, kw={"n": len(ids)})


@router.post("/shopping/from-plan")
async def shopping_from_plan(request: Request, ctx: AppContext = Depends(member)):
    data = await _data(request)
    conn = model.db(ctx)
    start = model.monday(model.parse_day(data.get("w")) or ctx.now().date())
    if not model.plan_items(conn, start, start + timedelta(days=7)):
        return _answer(request, ctx, data, "/shopping", "meals.shop.plan_empty", kind="err")
    stats, token = model.add_plan_to_list(conn, ctx.user.id, start)
    go = "/shopping" if data.get("next") == "/shopping" else None          # from the menu: show the list
    key = "meals.shop.added_plan" if stats["added"] else "meals.shop.updated_plan" if stats["updated"] or stats["removed"] \
        else "meals.shop.plan_already"
    return _answer(request, ctx, data, "/shopping", key, undo=token, reload=go is None, redirect=go,
                   kw={"week": views.week_label(start, views.lang(ctx))})


@router.post("/shopping/{item_id}/check")
async def shopping_check(item_id: int, request: Request, ctx: AppContext = Depends(member)):
    data = await _data(request)
    try:
        model.check_item(model.db(ctx), item_id, str(data.get("checked", "1")) in ("1", "true", "on"))
    except model.NotFound:
        raise HTTPException(404)
    return _answer(request, ctx, data, "/shopping")


@router.post("/shopping/{item_id}/aisle")
async def shopping_aisle(item_id: int, request: Request, ctx: AppContext = Depends(member)):
    data = await _data(request)
    try:
        food = model.set_aisle(model.db(ctx), ctx.user.id, item_id, data.get("aisle"))
    except model.NotFound:
        raise HTTPException(404)
    except ValueError:
        return _answer(request, ctx, data, "/shopping", "meals.shop.bad_aisle", kind="err")
    return _answer(request, ctx, data, "/shopping", "meals.shop.aisle_saved", reload=True,
                   kw={"food": food, "aisle": ctx.t(f"meals.aisle.{data.get('aisle')}")})


@router.post("/shopping/{item_id}/delete")
async def shopping_delete(item_id: int, request: Request, ctx: AppContext = Depends(member)):
    data = await _data(request)
    try:
        token = model.delete_items(model.db(ctx), ctx.user.id, [item_id])
    except model.NotFound:
        raise HTTPException(404)
    return _answer(request, ctx, data, "/shopping", "meals.shop.deleted", undo=token, reload=True)


@router.post("/shopping/clear-checked")
async def shopping_clear(request: Request, ctx: AppContext = Depends(member)):
    data = await _data(request)
    n, token = model.clear_checked(model.db(ctx), ctx.user.id)
    if not n:
        return _answer(request, ctx, data, "/shopping", "meals.shop.none_checked", kind="err")
    return _answer(request, ctx, data, "/shopping", "meals.shop.cleared", undo=token, reload=True, kw={"n": n})


@router.post("/shopping/to-notes")
async def shopping_to_notes(request: Request, ctx: AppContext = Depends(member)):
    """The unticked items, in aisle order, to the household's checklist note in Notes, updated each time whoever sends
    (Meals 1.3.0, ``sharednote``: one note shared with every Meals member, instead of one note per person). Ticks made
    in the note stay on the lines that did not change. With a Notes older than 1.4 (no ``set_items``), a new note each
    time, as before."""
    data = await _data(request)
    conn = model.db(ctx)
    if "notes__create_note" not in ctx.actions():
        return _answer(request, ctx, data, "/shopping", "meals.shop.no_notes", kind="err")
    groups = views.shopping(ctx, conn)["groups"]
    items = [i["text"] for g in groups for i in g["items"] if not i["checked"]]
    if not items:
        return _answer(request, ctx, data, "/shopping", "meals.shop.nothing_to_send", kind="err")
    title = ctx.t("meals.shop.note_title", day=views.day_label(ctx.now().date(), views.lang(ctx)))
    got, updated = sharednote.send(ctx, items, title)
    if got is None:
        return _answer(request, ctx, data, "/shopping", "meals.shop.no_notes", kind="err")
    link = f"/apps/notes/n/{got.get('id')}" if isinstance(got, dict) and got.get("id") else "/apps/notes/"
    return _answer(request, ctx, data, "/shopping", "meals.shop.sent_again" if updated else "meals.shop.sent",
                   link=link, kw={"n": len(items)})


# --- Settings: slots, aisle table, local network ------------------------------------------------------------------------------

@router.get("/settings")
def settings_page(request: Request, ctx: AppContext = Depends(context)):
    if not allowed(ctx):
        return _not_member(ctx)
    conn = model.db(ctx)
    over = model.overrides(conn)
    q = ing_mod.fold(request.query_params.get("q") or "").strip()
    rows = [r for r in aisles_mod.table_rows(over) if not q or q in r["key"]]
    return _page(ctx, "settings.html", "settings", slots=model.slots(conn), all_slots=[(s, views.slot_label(ctx, s)) for s in model.SLOTS],
                 rows=rows, own=[r for r in rows if r["own"]], q=request.query_params.get("q") or "",
                 aisles=[(a, ctx.t(f"meals.aisle.{a}")) for a in aisles_mod.AISLES], allow_private=model.allow_private(conn))


@router.post("/settings/slots")
async def settings_slots(request: Request, ctx: AppContext = Depends(member)):
    data = await _data(request)
    chosen = data.get("slots") or []
    model.set_slots(model.db(ctx), [chosen] if isinstance(chosen, str) else chosen)
    return _answer(request, ctx, data, "/settings", "meals.settings.saved")


@router.post("/settings/aisles")
async def settings_aisle(request: Request, ctx: AppContext = Depends(member)):
    data = await _data(request)
    try:
        model.set_aisle_rule(model.db(ctx), ctx.user.id, data.get("food"), data.get("aisle"))
    except ValueError:
        return _answer(request, ctx, data, "/settings#aisles", "meals.settings.bad_aisle", kind="err")
    return _answer(request, ctx, data, "/settings#aisles", "meals.settings.aisle_saved")


@router.post("/settings/aisles/delete")
async def settings_aisle_delete(request: Request, ctx: AppContext = Depends(member)):
    data = await _data(request)
    model.delete_aisle_rule(model.db(ctx), data.get("key"))
    return _answer(request, ctx, data, "/settings#aisles", "meals.settings.aisle_reset")


@router.post("/settings/network")
async def settings_network(request: Request, ctx: AppContext = Depends(member)):
    data = await _data(request)
    if not ctx.user.is_admin:
        raise HTTPException(403)
    model.set_setting(model.db(ctx), "allow_private", str(data.get("allow_private", "0")) in ("1", "on", "true"))
    return _answer(request, ctx, data, "/settings", "meals.settings.saved")


# --- Old address of "Que faire avec ce que j'ai ?" ---------------------------------------------------------------------------
# Since 1.2.0 the question is asked in the core's Ask AI panel (a prompt of the Recipes page); a bookmark lands on Recipes.

@router.get("/ai")
def ai_page(request: Request, ctx: AppContext = Depends(context)):
    return RedirectResponse(ctx.url("/"), status_code=303)
