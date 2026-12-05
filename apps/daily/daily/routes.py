"""Pages and actions of Daily, mounted by the core under /apps/daily (sign-in and CSRF checked before).

Every action works as a plain form post (redirect back, no JavaScript needed) and as a fetch call answering JSON
(``X-Requested-With: fetch``). Every id received is checked against the signed-in person: a story they cannot see,
or someone else's source, topic or proposal, answers 404 like a missing one."""
from __future__ import annotations

import re
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from oustal_sdk import AppContext, context

from . import clock, model, opml, views

router = APIRouter()


# --- Plumbing ------------------------------------------------------------------------------------------------------------------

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
            v = values[-1] if values else ""
            out[key] = v if isinstance(v, str) else v
    return out


def _next(data, default="/"):
    target = str(data.get("next") or default)
    if not target.startswith("/") or target.startswith("//") or "\\" in target:
        target = default
    return target


def _back(ctx, data, default="/", flash=""):
    target = _next(data, default)
    if flash and ctx.request is not None:
        kind = "err" if flash.endswith((".bad", ".bad_time", ".reddit_gone")) else "ok"
        ctx.request.session["flash"] = {"key": flash, "kind": kind, "kw": {}}
    return RedirectResponse(ctx.url(target), status_code=303)


def _answer(request, ctx, data, payload, default="/", flash=""):
    if _fetch(request):
        return JSONResponse({**payload, **({"message": ctx.t(flash)} if flash else {})})
    return _back(ctx, data, default, flash)


def _conn(ctx):
    return model.db(ctx)


def _page(ctx, template, tab, **kw):
    conn = _conn(ctx)
    return ctx.render(template, current_tab=tab, started=model.started(conn, ctx.user.id),
                      here=str(ctx.request.url.path).removeprefix(ctx.url("").rstrip("/")) + (("?" + ctx.request.url.query) if ctx.request.url.query else ""),
                      **kw)


def _missing():
    raise HTTPException(404)


# --- À la une ----------------------------------------------------------------------------------------------------------------------

@router.get("/")
def front(request: Request, ctx: AppContext = Depends(context)):
    conn = _conn(ctx)
    return _page(ctx, "front.html", "front", view="front", data=views.front(ctx, conn, ctx.user.id), open_story=None,
                 starter_topics=_starter_topics(ctx))


def _starter_topics(ctx):
    from . import starter
    out = []
    for key, fr, en, _, _ in starter.TOPICS:
        names = [name for url, name, k, _ in starter.SOURCES if k == key]
        out.append({"name": fr if ctx.lang == "fr" else en, "sources": names})
    return out


@router.post("/starter")
async def use_starter(request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    conn = _conn(ctx)
    if model.started(conn, ctx.user.id):
        return _answer(request, ctx, data, {"ok": False}, "/sources")
    n = model.apply_starter(conn, ctx.user.id, ctx.lang)
    model.update_profile(conn, ctx.user.id, refresh_asked=clock.ts())
    ctx.run_job("collect")
    return _answer(request, ctx, data, {"ok": True, "added": n}, "/sources", "daily.starter.done")


# --- Actualiser --------------------------------------------------------------------------------------------------------------------

@router.get("/refresh")
def refresh_page(request: Request, ctx: AppContext = Depends(context)):
    return _page(ctx, "refresh.html", "front", view="refresh")


@router.post("/refresh")
async def refresh(request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    conn = _conn(ctx)
    model.update_profile(conn, ctx.user.id, refresh_asked=clock.ts())
    ctx.run_job("collect")
    return _answer(request, ctx, data, {"ok": True, "pending": model.profile(conn, ctx.user.id)["refresh_asked"] is not None},
                   "/", "daily.refresh.started")


@router.get("/status")
def status(ctx: AppContext = Depends(context)):
    conn = _conn(ctx)
    prof = model.profile(conn, ctx.user.id)
    last = model.get_state(conn, "last_collect", {}) or {}
    return {"pending": prof["refresh_asked"] is not None, "last_collect": last.get("at")}


# --- Tout, À lire plus tard -----------------------------------------------------------------------------------------------------

def _filters(request):
    q = request.query_params
    period = q.get("period", model.DEFAULT_PERIOD)
    if period not in model.PERIODS:
        period = model.DEFAULT_PERIOD
    def num(name):
        v = q.get(name, "")
        return int(v) if v.isdigit() else None
    return {"period": period, "unread": q.get("unread", "") == "1", "topic": num("topic"), "source": num("source"),
            "tag": num("tag"), "query": (q.get("q") or "").strip()[:100], "offset": num("offset") or 0}


def _qs(f, **over):
    f = {**f, **over}
    out = {}
    if f["period"] != model.DEFAULT_PERIOD:
        out["period"] = f["period"]
    if f["unread"]:
        out["unread"] = "1"
    for k in ("topic", "source", "tag"):
        if f[k] is not None:
            out[k] = f[k]
    if f["query"]:
        out["q"] = f["query"]
    if f.get("offset"):
        out["offset"] = f["offset"]
    return ("?" + urlencode(out)) if out else ""


PAGE = 80


def _all_page(ctx, request, open_story=None):
    conn = _conn(ctx)
    f = _filters(request)
    ids = model.list_ids(conn, ctx.user.id, period=f["period"], unread=f["unread"], topic=f["topic"], source=f["source"],
                         tag=f["tag"], query=f["query"], limit=PAGE + 1, offset=f["offset"])
    rows = views.decorate(ctx, model.rows(conn, ctx.user.id, ids[:PAGE]))
    srcs = model.sources(conn, ctx.user.id)
    return _page(ctx, "all.html", "all", view="all", rows=rows, filters=f, qs=_qs(f, offset=0), more=len(ids) > PAGE,
                 more_qs=_qs(f, offset=f["offset"] + PAGE), counts=model.counts(conn, ctx.user.id, f["period"]),
                 topics=model.topics(conn, ctx.user.id), sources=[s for s in srcs if s["active"]], tags=ctx.tags(),
                 open_story=open_story, periods=list(model.PERIODS), qs_for=lambda **kw: _qs(f, offset=0, **kw))


@router.get("/all")
def all_items(request: Request, ctx: AppContext = Depends(context)):
    return _all_page(ctx, request)


@router.get("/saved")
def saved(request: Request, ctx: AppContext = Depends(context)):
    conn = _conn(ctx)
    ids = model.list_ids(conn, ctx.user.id, saved=True, limit=300)
    rows = views.decorate(ctx, model.rows(conn, ctx.user.id, ids))
    return _page(ctx, "saved.html", "saved", view="saved", rows=rows, open_story=None)


# --- A story -----------------------------------------------------------------------------------------------------------------------

@router.get("/s/{sid}")
def story(sid: int, request: Request, ctx: AppContext = Depends(context)):
    conn = _conn(ctx)
    try:
        model.mark(conn, ctx.user.id, sid, read=True)
        r = views.reader(ctx, conn, ctx.user.id, sid)
    except model.NotFound:
        _missing()
    ctx.record_open("story", str(sid), r["title"], f"/s/{sid}", r["source"])
    if request.query_params.get("panel") == "1":
        return ctx.render("_reader_panel.html", r=r, panel=True, back=_next({"next": request.query_params.get("from", "/")}))
    origin = request.query_params.get("from", "")
    if origin.startswith("/all"):
        return _all_page(ctx, request, open_story=r)
    return _page(ctx, "story.html", "all" if origin.startswith("/all") else ("saved" if origin.startswith("/saved") else "front"),
                 view="story", open_story=r, back=_next({"next": origin or "/"}))


def _story_payload(conn, uid, sid):
    m = conn.execute("SELECT read, saved, reaction FROM marks WHERE owner_id = ? AND story_id = ?", (uid, sid)).fetchone()
    return {"id": sid, "read": bool(m and m["read"]), "saved": bool(m and m["saved"]), "reaction": (m["reaction"] if m else 0) or 0}


@router.post("/s/{sid}/act")
async def story_act(sid: int, request: Request, ctx: AppContext = Depends(context)):
    """One form per row: ``act`` = up | down | save | read | unread (up / down / save toggle)."""
    data = await _data(request)
    conn = _conn(ctx)
    act = str(data.get("act") or "")
    try:
        cur = _story_payload(conn, ctx.user.id, model.check(conn, ctx.user.id, sid))
        if act in ("up", "down"):
            want = 1 if act == "up" else -1
            model.mark(conn, ctx.user.id, sid, reaction=0 if cur["reaction"] == want else want)
        elif act == "save":
            model.mark(conn, ctx.user.id, sid, saved=not cur["saved"])
        elif act in ("read", "unread"):
            model.mark(conn, ctx.user.id, sid, read=act == "read")
        else:
            raise HTTPException(400)
    except model.NotFound:
        _missing()
    payload = _story_payload(conn, ctx.user.id, sid)
    flash = ""
    if act == "save":
        flash = "daily.saved.on" if payload["saved"] else "daily.saved.off"
    return _answer(request, ctx, data, payload, f"/s/{sid}", flash)


@router.post("/s/{sid}/tags")
async def story_tags(sid: int, request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    conn = _conn(ctx)
    try:
        model.check(conn, ctx.user.id, sid)
    except model.NotFound:
        _missing()
    current = {t for t, in conn.execute("SELECT tag_id FROM story_tags WHERE owner_id = ? AND story_id = ?", (ctx.user.id, sid))}
    if data.get("remove"):
        current.discard(model._int(data["remove"]))
    name = str(data.get("name") or "").strip()
    if name:
        try:
            current.add(ctx.tag_create(name).id)
        except ValueError:
            pass
    tags = {t.id: t for t in ctx.tags()}                 # only the person's own tags (a rename shows everywhere)
    current &= set(tags)
    model.set_tags(conn, ctx.user.id, sid, current)
    payload = {"tags": [{"id": t, "name": tags[t].name, "tone": tags[t].tone} for t in sorted(current) if t in tags]}
    return _answer(request, ctx, data, payload, f"/s/{sid}")


# --- Sources ---------------------------------------------------------------------------------------------------------------------

@router.get("/sources")
def sources_page(request: Request, ctx: AppContext = Depends(context)):
    conn = _conn(ctx)
    srcs = model.sources(conn, ctx.user.id)
    for s in srcs:
        s["checked"] = views.ago(ctx, s["last_try"]) if s["last_try"] else ""
    topics = model.topics(conn, ctx.user.id)
    groups = [{"topic": t, "sources": [s for s in srcs if s["topic_id"] == t["id"]]} for t in topics]
    loose = [s for s in srcs if s["topic_id"] is None]
    if loose:
        groups.append({"topic": None, "sources": loose})
    last = model.get_state(conn, "last_collect", {}) or {}
    return _page(ctx, "sources.html", "sources", view="sources", groups=groups, topics=topics, n_sources=len(srcs),
                 last_collect=views.ago(ctx, last.get("at")) if last.get("at") else "",
                 down=sum(1 for s in srcs if s["health"] == "down" and s["active"]))


@router.post("/sources")
async def add_source(request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    conn = _conn(ctx)
    tid = model._int(data.get("topic_id")) if data.get("topic_id") else None
    try:
        sid, created = model.add_source(conn, ctx.user.id, str(data.get("url") or ""), str(data.get("name") or ""), tid,
                                        data.get("weight") or 1.0)
    except ValueError as exc:
        key = "daily.sources.reddit_gone" if isinstance(exc, model.RedditGone) else "daily.sources.bad"
        if _fetch(request):
            return JSONResponse({"error": ctx.t(key)}, status_code=400)
        return _back(ctx, data, "/sources", key)
    ctx.run_job("collect")
    return _answer(request, ctx, data, {"id": sid, "created": created}, "/sources",
                   "daily.sources.added" if created else "daily.sources.known")


@router.post("/sources/import")
async def import_opml(request: Request, ctx: AppContext = Depends(context)):
    form = await request.form()
    raw = b""
    up = form.get("file")
    if up is not None and hasattr(up, "read"):
        raw = (await up.read())[:2_000_000]
    if not raw and form.get("text"):
        raw = str(form.get("text")).encode()
    try:
        added, skipped = opml.import_into(_conn(ctx), ctx.user.id, raw)
    except ValueError:
        if _fetch(request):
            return JSONResponse({"error": ctx.t("daily.opml.bad")}, status_code=400)
        return _back(ctx, {}, "/sources", "daily.opml.bad")
    if added:
        ctx.run_job("collect")
    if _fetch(request):
        return JSONResponse({"added": added, "skipped": skipped, "message": ctx.t("daily.opml.done", n=added)})
    return _back(ctx, {}, "/sources", "daily.opml.imported")


@router.post("/sources/{sid}")
async def edit_source(sid: int, request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    conn = _conn(ctx)
    try:
        model.update_source(conn, ctx.user.id, sid, name=data.get("name"),
                            topic_id=data.get("topic_id", "keep") if "topic_id" in data else "keep",
                            weight=data.get("weight"), active=(data.get("active") == "1") if "active_set" in data else None)
    except model.NotFound:
        _missing()
    return _answer(request, ctx, data, {"ok": True}, "/sources", "daily.saved_changes")


@router.post("/sources/{sid}/delete")
async def delete_source(sid: int, request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    try:
        model.delete_source(_conn(ctx), ctx.user.id, sid)
    except model.NotFound:
        _missing()
    return _answer(request, ctx, data, {"ok": True}, "/sources", "daily.sources.deleted")


@router.get("/sources/export.opml")
def export_opml(ctx: AppContext = Depends(context)):
    body = opml.export(_conn(ctx), ctx.user.id, title=f"Daily · {ctx.user.name}")
    return Response(body, media_type="text/x-opml; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="daily.opml"'})


# --- Profile and settings -----------------------------------------------------------------------------------------------------

@router.get("/profile")
def profile_page(request: Request, ctx: AppContext = Depends(context)):
    conn = _conn(ctx)
    prof = model.profile(conn, ctx.user.id)
    return _page(ctx, "profile.html", "profile", view="profile", prof=prof, topics=model.topics(conn, ctx.user.id),
                 proposals=model.proposals(conn, ctx.user.id), ai_ok=ctx.ai_available())


@router.post("/topics")
async def add_topic(request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    try:
        tid = model.add_topic(_conn(ctx), ctx.user.id, str(data.get("name") or ""), data.get("weight") or 1.0, str(data.get("keywords") or ""))
    except ValueError:
        return _answer(request, ctx, data, {"ok": False}, "/profile", "daily.topics.bad")
    return _answer(request, ctx, data, {"id": tid}, "/profile", "daily.topics.added")


@router.post("/topics/{tid}")
async def edit_topic(tid: int, request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    try:
        model.update_topic(_conn(ctx), ctx.user.id, tid, name=data.get("name"), weight=data.get("weight"), keywords=data.get("keywords"))
    except model.NotFound:
        _missing()
    return _answer(request, ctx, data, {"ok": True}, "/profile", "daily.saved_changes")


@router.post("/topics/{tid}/delete")
async def delete_topic(tid: int, request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    try:
        model.delete_topic(_conn(ctx), ctx.user.id, tid)
    except model.NotFound:
        _missing()
    return _answer(request, ctx, data, {"ok": True}, "/profile", "daily.topics.deleted")


@router.post("/profile")
async def save_profile(request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    conn = _conn(ctx)
    fields = {}
    if "excluded" in data:
        fields["excluded"] = ", ".join(model.words(str(data["excluded"])))[:1000]
    for k in ("morning", "evening"):
        if k in data:
            v = str(data[k]).strip()
            if not model.CLOCK_RE.match(v):
                return _answer(request, ctx, data, {"ok": False}, "/profile", "daily.settings.bad_time")
            fields[k] = v
    if "urgent_topic_id" in data:
        fields["urgent_topic_id"] = model._int(data["urgent_topic_id"]) if str(data["urgent_topic_id"]).isdigit() else None
    model.update_profile(conn, ctx.user.id, **fields)
    return _answer(request, ctx, data, {"ok": True}, "/profile", "daily.saved_changes")


@router.post("/proposals/{pid}")
async def decide(pid: int, request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    try:
        model.decide_proposal(_conn(ctx), ctx.user.id, pid, data.get("apply") == "1")
    except model.NotFound:
        _missing()
    return _answer(request, ctx, data, {"ok": True}, "/profile",
                   "daily.proposals.applied" if data.get("apply") == "1" else "daily.proposals.dismissed")

