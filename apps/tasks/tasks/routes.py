"""Pages and actions of Tasks & reminders, mounted by the core under /apps/tasks (sign-in and CSRF checked before).

Every action works as a plain form post (redirect back, no JavaScript needed) and as a fetch call answering JSON
(``X-Requested-With: fetch``): ``{"message", "undo"}`` for the toast and its Undo button. Access is checked by
``model`` for every id received (another person's task or list answers 404, exactly like a missing one).
"""
from __future__ import annotations

import json
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from oustal_sdk import AppContext, context

from . import model, quick, recur, views

router = APIRouter()


# --- Plumbing ------------------------------------------------------------------------------------------------------------

def _fetch(request: Request) -> bool:
    return request.headers.get("x-requested-with") == "fetch" or "application/json" in request.headers.get("accept", "")


async def _data(request: Request) -> dict:
    """The posted fields, from JSON or a form (lists for repeated form fields ending in ``[]``)."""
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


def _back(request: Request, ctx, data, default="/"):
    target = str(data.get("next") or default)
    if not target.startswith("/") or target.startswith("//"):
        target = default
    return RedirectResponse(ctx.url(target), status_code=303)


def _answer(request, ctx, data, payload, default="/"):
    return JSONResponse(payload) if _fetch(request) else _back(request, ctx, data, default)


def _guard(fn):
    """Turn model errors into HTTP answers (404 for anything not visible, 403 for owner-only actions)."""
    try:
        return fn()
    except model.NotFound:
        raise HTTPException(404)
    except model.Forbidden:
        raise HTTPException(403)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


def _render(ctx, template, tab, **kw):
    p = model.prefs(ctx)
    today = model.today(ctx)
    nw = views.next_week_day(today, p["week_start"])
    move = {"today": views.short_day(ctx, today), "today_iso": today.isoformat(),
            "tomorrow": views.short_day(ctx, today + timedelta(days=1)), "tomorrow_iso": (today + timedelta(days=1)).isoformat(),
            "next_week": views.short_day(ctx, nw), "next_week_iso": nw.isoformat()}
    here = ctx.request.url.path[len(ctx.url("/")) - 1:] or "/"
    kw.setdefault("ctx_today", tab == "today")
    kw.setdefault("page_title", None)
    return ctx.render(template, current_tab=tab, save_state=ctx.t("app.saved"), prefs=p, move=move, here=here, **kw)


def _day_choice(ctx, value):
    """"today" | "tomorrow" | "next_week" | "none" | YYYY-MM-DD → ISO date or None."""
    today = model.today(ctx)
    if value == "today":
        return today.isoformat()
    if value == "tomorrow":
        return (today + timedelta(days=1)).isoformat()
    if value == "next_week":
        return views.next_week_day(today, model.prefs(ctx)["week_start"]).isoformat()
    if value in ("none", "", None):
        return None
    return model._iso_day(value)


# --- Tabs ---------------------------------------------------------------------------------------------------------------------

@router.get("/")
def today_tab(ctx: AppContext = Depends(context)):
    return _render(ctx, "today.html", "today", view=views.today_view(ctx))


@router.get("/upcoming")
def upcoming_tab(ctx: AppContext = Depends(context)):
    return _render(ctx, "upcoming.html", "upcoming", view=views.upcoming_view(ctx))


@router.get("/lists")
def lists_tab(request: Request, q: str = "", ctx: AppContext = Depends(context)):
    """The index of lists (on a phone), with the Inbox open next to it on wide screens, or search results."""
    index = views.list_index(ctx)
    if q.strip():
        return _render(ctx, "lists.html", "lists", index=index, mode="search", view=views.search_view(ctx, q.strip()[:200]),
                       **_list_dialog_vars(ctx))
    v = views.list_view(ctx, index["lists"][0]["id"])
    return _render(ctx, "lists.html", "lists", index=index, mode="list", view=v, index_only=True, ctx_list=v["list"]["id"],
                   **_list_dialog_vars(ctx))


def _list_dialog_vars(ctx):
    return {"people": ctx.people(), "colors": list(zip(model.LIST_COLORS, model.COLOR_NAMES)), "emojis": model.LIST_EMOJIS}


@router.get("/lists/high")
def high_tab(ctx: AppContext = Depends(context)):
    return _render(ctx, "lists.html", "lists", index=views.list_index(ctx), mode="high", view=views.high_view(ctx), **_list_dialog_vars(ctx))


@router.get("/lists/done")
def done_tab(ctx: AppContext = Depends(context)):
    return _render(ctx, "lists.html", "lists", index=views.list_index(ctx), mode="done", view=views.completed_view(ctx), **_list_dialog_vars(ctx))


@router.get("/lists/{list_id}")
def list_tab(list_id: int, ctx: AppContext = Depends(context)):
    v = _guard(lambda: views.list_view(ctx, list_id))
    ctx.record_open("list", str(list_id), f"{v['list']['emoji']} {v['list']['name']}".strip(), f"/lists/{list_id}",
                    ctx.t("tasks.recent.list"))
    return _render(ctx, "lists.html", "lists", index=views.list_index(ctx), mode="list", view=v, ctx_list=v["list"]["id"],
                   **_list_dialog_vars(ctx))


@router.get("/settings")
def settings_tab(ctx: AppContext = Depends(context)):
    return _render(ctx, "settings.html", "settings")


@router.post("/settings")
async def settings_save(request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    changes = {}
    if "default_time" in data:
        changes["default_time"] = data["default_time"]
    if "week_start" in data:
        changes["week_start"] = data["week_start"]
    if "alert_timed" in data or data.get("form") == "reminders":
        changes["alert_timed"] = str(data.get("alert_timed", "")).lower() in ("1", "on", "true")
    p = _guard(lambda: model.save_prefs(ctx, **changes))
    return _answer(request, ctx, data, {"prefs": p, "message": ctx.t("app.saved")}, "/settings")


@router.get("/export.json")
def export(ctx: AppContext = Depends(context)):
    """Everything this person can see, as JSON (the ⋯ menu's "Download")."""
    data = {"lists": model.lists(ctx), "tasks": model.tasks(ctx, "1"), "prefs": model.prefs(ctx)}
    for t in data["tasks"]:
        t["steps"] = model.steps(ctx, t["id"])
    return Response(json.dumps(data, ensure_ascii=False, indent=1, default=str), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="tasks.json"'})


# --- Quick add -------------------------------------------------------------------------------------------------------------------

def _lists_for_parse(ctx):
    return [(lst["id"], lst["name"]) for lst in model.lists(ctx) if lst["can_edit"]]     # "#list" never picks a read-only one


def _plan(ctx, text, list_id=None, day=None, default_today=False):
    """Fields of a quick add typed in a given place (Today: today; a list: that list; a day of Upcoming: that day)."""
    p = model.prefs(ctx)
    today = model.today(ctx)
    parsed = quick.parse_quick(text, today, _lists_for_parse(ctx), p["week_start"])
    due = parsed.due
    if due is None and day:
        due = date.fromisoformat(model._iso_day(day))
    if due is None and default_today:
        due = today
    target = parsed.list_id or (int(list_id) if str(list_id or "").isdigit() else None)
    return parsed, due, target


def chips(ctx, parsed, due, target_list):
    """The live preview under a quick add box: when, repeat, list, priority, tags."""
    out = []
    today = model.today(ctx)
    if due:
        out.append({"kind": "when", "icon": "calendar", "text": views.day_word(ctx, due, today) + (f" {parsed.time}" if parsed.time else "")})
    elif parsed.time:
        out.append({"kind": "when", "icon": "clock", "text": parsed.time})
    if parsed.repeat:
        out.append({"kind": "repeat", "icon": "repeat", "text": recur.describe(parsed.repeat, ctx.t, ctx.lang)})
    if parsed.list_id:
        lst = model.get_list(ctx, parsed.list_id)
        out.append({"kind": "list", "icon": "", "emoji": lst["emoji"], "color": lst["color"], "text": lst["name"]})
    if parsed.priority:
        out.append({"kind": f"priority p{parsed.priority}", "icon": "flag", "text": ctx.t(f"tasks.priority.{parsed.priority}")})
    for tag in parsed.tags:
        out.append({"kind": "tag", "icon": "hash", "text": tag})
    return out


@router.get("/api/parse")
def api_parse(text: str = "", list: str = "", day: str = "", today: int = 0, ctx: AppContext = Depends(context)):
    parsed, due, target = _guard(lambda: _plan(ctx, text[:500], list or None, day or None, bool(today)))
    return {"title": parsed.title, "chips": chips(ctx, parsed, due, target) if text.strip() else []}


def add_from_text(ctx, text, list_id=None, day=None, default_today=False, alerts=None):
    parsed, due, target = _plan(ctx, text, list_id, day, default_today)
    if not parsed.title:
        raise ValueError("title")
    return model.create_task(ctx, parsed.title, list_id=target, due=due, time_=parsed.time, repeat=parsed.repeat,
                             priority=parsed.priority or 0, tags=parsed.tags, alerts=alerts)


@router.post("/add")
async def add(request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    text = str(data.get("text") or "")[:500]
    t = _guard(lambda: add_from_text(ctx, text, data.get("list_id") or None, data.get("day") or None,
                                     str(data.get("today") or "") in ("1", "true", "on")))
    return _answer(request, ctx, data, {"id": t["id"], "title": t["title"], "message": ctx.t("tasks.toast.added", title=t["title"])})


# --- One task --------------------------------------------------------------------------------------------------------------------

@router.get("/t/{task_id}")
def task_page(task_id: int, request: Request, panel: int = 0, ctx: AppContext = Depends(context)):
    e = _guard(lambda: views.editor(ctx, task_id))
    ctx.record_open("task", str(task_id), e["task"]["title"], f"/?task={task_id}", e["task"]["list_name"])
    p = model.prefs(ctx)
    if panel:
        return ctx.render("_editor.html", e=e, prefs=p, panel=True)
    return _render(ctx, "task.html", "", e=e, page_title=e["task"]["title"], panel=False, ctx_list=e["task"]["list_id"])


def _form_repeat(data, due):
    freq = data.get("freq") or ""
    if freq not in recur.FREQS:
        return None
    return {"freq": freq, "interval": data.get("interval") or 1, "weekdays": data.get("weekdays") or [],
            "month_day": data.get("month_day") or (date.fromisoformat(due).day if due else None),
            "from_completion": str(data.get("from_completion") or "") in ("1", "on", "true"), "until": data.get("until") or None}


@router.post("/t/{task_id}")
async def task_save(task_id: int, request: Request, ctx: AppContext = Depends(context)):
    """Save the editor: every field present in the post is applied (the editor posts the whole form; the API may
    post only some fields). ``preset`` (Today / Tomorrow / Next week / No date) and ``clear_time`` are buttons."""
    data = await _data(request)
    t = _guard(lambda: model.get_task(ctx, task_id))
    fields = {}
    for key in ("title", "notes", "priority", "list_id"):
        if key in data:
            fields[key] = data[key]
    if "tags" in data:
        raw = data["tags"]
        fields["tags"] = raw if isinstance(raw, list) else [x for x in str(raw).replace("#", " ").replace(",", " ").split() if x]
    if data.get("tag_ids_sent") or "tag_ids" in data:            # the editor's tag picker: the person's core tags
        raw = data.get("tag_ids") or []
        fields["tag_ids"] = raw if isinstance(raw, list) else [raw]
        new = [x for x in str(data.get("new_tags") or "").replace("#", " ").replace(",", " ").split() if x]
        fields["tags"] = new + list(fields.get("tags") or [])
    if "due" in data:
        fields["due"] = data["due"] or None
    if "time" in data:
        fields["time"] = data["time"] or None
    if data.get("clear_time"):
        fields["time"] = None
    if data.get("preset"):
        fields["due"] = _guard(lambda: _day_choice(ctx, data["preset"]))
    if "alerts" in data or data.get("form") == "editor":
        fields["alerts"] = data.get("alerts") or []
    if "freq" in data:
        due = fields.get("due", t["due"])
        old = t["repeat"] or {}
        rep = _form_repeat(data, due)
        if rep and rep["freq"] == "weekly" and not rep["weekdays"]:
            # Choosing "Weekly" picks the due day's weekday (like the reference); at least one day stays ticked.
            rep["weekdays"] = old.get("weekdays") if old.get("freq") == "weekly" and old.get("weekdays") else \
                [date.fromisoformat(due).weekday()] if due else [model.today(ctx).weekday()]
        fields["repeat"] = rep
    if isinstance(data.get("repeat"), dict) or ("repeat" in data and data["repeat"] is None):
        fields["repeat"] = data["repeat"]
    t = _guard(lambda: model.update_task(ctx, task_id, **fields))
    return _answer(request, ctx, data, {"ok": True, "id": t["id"], "due": t["due"], "time": t["time"]}, f"/t/{task_id}")


@router.post("/t/{task_id}/toggle")
async def task_toggle(task_id: int, request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request) if request.headers.get("content-length") not in (None, "0") else {}
    t = _guard(lambda: model.get_task(ctx, task_id))
    if t["done"]:
        r = _guard(lambda: model.reopen(ctx, task_id))
        msg = ctx.t("tasks.toast.back", title=t["title"])
    else:
        r = _guard(lambda: model.complete(ctx, task_id))
        if r["next"]:
            nd = date.fromisoformat(r["next"])
            msg = ctx.t("tasks.toast.done_next", title=t["title"], when=views.day_word(ctx, nd, model.today(ctx)).lower()
                        if ctx.lang == "fr" else views.day_word(ctx, nd, model.today(ctx)))
        else:
            msg = ctx.t("tasks.toast.done", title=t["title"])
    return _answer(request, ctx, data, {"message": msg, "undo": r["undo"], "done": r["task"]["done"], "due": r["task"]["due"]})


@router.post("/t/{task_id}/move")
async def task_move(task_id: int, request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    t = _guard(lambda: model.get_task(ctx, task_id))
    day = _guard(lambda: _day_choice(ctx, data.get("day")))
    r = _guard(lambda: model.move(ctx, [task_id], day))
    today = model.today(ctx)
    when = views.day_word(ctx, date.fromisoformat(day), today) if day else ctx.t("tasks.no_date")
    return _answer(request, ctx, data, {"message": ctx.t("tasks.toast.moved", title=t["title"], when=when.lower() if ctx.lang == "fr" else when),
                                        "undo": r["undo"]})


@router.post("/t/{task_id}/delete")
async def task_delete(task_id: int, request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    r = _guard(lambda: model.delete_tasks(ctx, [task_id]))
    return _answer(request, ctx, data, {"message": ctx.t("tasks.toast.deleted", title=r["tasks"][0]["title"]), "undo": r["undo"]})


@router.post("/overdue/today")
async def overdue_today(request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    today = model.today(ctx)
    ids = [t["id"] for t in model.tasks(ctx, "t.done = 0 AND t.due < :d", {"d": today.isoformat()}) if t["can_edit"]]
    r = model.move(ctx, ids, today)
    return _answer(request, ctx, data, {"message": ctx.t("tasks.toast.moved_all", n=r["count"]), "undo": r["undo"]})


# --- Steps -------------------------------------------------------------------------------------------------------------------------

@router.post("/t/{task_id}/steps")
async def step_add(task_id: int, request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    s = _guard(lambda: model.add_step(ctx, task_id, data.get("title")))
    return _answer(request, ctx, data, s, f"/t/{task_id}")


@router.post("/t/{task_id}/steps/order")
async def step_order(task_id: int, request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    _guard(lambda: model.reorder_steps(ctx, task_id, data.get("order") or []))
    return _answer(request, ctx, data, {"ok": True}, f"/t/{task_id}")


@router.post("/t/{task_id}/steps/{step_id}")
async def step_update(task_id: int, step_id: int, request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    done = None
    if "done" in data:
        done = str(data["done"]).lower() in ("1", "true", "on")
    s = _guard(lambda: model.update_step(ctx, task_id, step_id, data.get("title"), done))
    return _answer(request, ctx, data, s, f"/t/{task_id}")


@router.post("/t/{task_id}/steps/{step_id}/delete")
async def step_delete(task_id: int, step_id: int, request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    r = _guard(lambda: model.delete_step(ctx, task_id, step_id))
    return _answer(request, ctx, data, {"message": ctx.t("tasks.toast.step_removed", title=r["step"]["title"]), "undo": r["undo"]},
                   f"/t/{task_id}")


# --- Lists ---------------------------------------------------------------------------------------------------------------------------

def _share_ids(data):
    raw = data.get("share") or []
    return raw if isinstance(raw, list) else [raw]


def _share_roles(data):
    """``{user id: "read" | "write"}`` from ``role_<id>`` fields (forms) or a ``roles`` object (JSON)."""
    roles = dict(data.get("roles") or {}) if isinstance(data.get("roles"), dict) else {}
    for key, value in data.items():
        if key.startswith("role_") and key[5:].isdigit():
            roles[key[5:]] = value
    return {k: v for k, v in roles.items() if v in model.ROLES}


@router.post("/lists/new")
async def list_new(request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    lst = _guard(lambda: model.create_list(ctx, data.get("name"), data.get("emoji") or "", data.get("color") or None, _share_ids(data),
                                           _share_roles(data)))
    payload = {"id": lst["id"], "message": ctx.t("tasks.toast.list_created", name=lst["name"]), "link": ctx.url(f"/lists/{lst['id']}")}
    return JSONResponse(payload) if _fetch(request) else RedirectResponse(ctx.url(f"/lists/{lst['id']}"), status_code=303)


@router.post("/lists/order")
async def list_order(request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    model.reorder_lists(ctx, data.get("order") or [])
    return _answer(request, ctx, data, {"ok": True}, "/lists")


@router.post("/lists/{list_id}")
async def list_save(list_id: int, request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    lst = _guard(lambda: model.update_list(ctx, list_id, data.get("name"), data.get("emoji") or "", data.get("color") or None))
    if not lst["is_inbox"] and ("share" in data or data.get("form") == "list"):
        _guard(lambda: model.set_members(ctx, list_id, _share_ids(data), _share_roles(data)))
    return _answer(request, ctx, data, {"id": lst["id"], "message": ctx.t("app.saved")}, f"/lists/{list_id}")


@router.post("/lists/{list_id}/delete")
async def list_delete(list_id: int, request: Request, ctx: AppContext = Depends(context)):
    r = _guard(lambda: model.delete_list(ctx, list_id))
    payload = {"message": ctx.t("tasks.toast.list_deleted", name=r["list"]["name"]), "undo": r["undo"], "link": ctx.url("/lists")}
    return JSONResponse(payload) if _fetch(request) else RedirectResponse(ctx.url("/lists"), status_code=303)


@router.post("/lists/{list_id}/leave")
async def list_leave(list_id: int, request: Request, ctx: AppContext = Depends(context)):
    lst = _guard(lambda: model.get_list(ctx, list_id))
    _guard(lambda: model.leave_list(ctx, list_id))
    payload = {"message": ctx.t("tasks.toast.left", name=lst["name"]), "link": ctx.url("/lists")}
    return JSONResponse(payload) if _fetch(request) else RedirectResponse(ctx.url("/lists"), status_code=303)


@router.post("/lists/{list_id}/order")
async def list_task_order(list_id: int, request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    _guard(lambda: model.reorder_tasks(ctx, list_id, data.get("order") or []))
    return _answer(request, ctx, data, {"ok": True}, f"/lists/{list_id}")


@router.post("/lists/{list_id}/clear")
async def list_clear(list_id: int, request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    r = _guard(lambda: model.clear_completed(ctx, list_id))
    return _answer(request, ctx, data, {"message": ctx.t("tasks.toast.cleared", n=r["count"]), "undo": r["undo"]}, f"/lists/{list_id}")


@router.post("/undo/{token}")
async def undo(token: str, request: Request, ctx: AppContext = Depends(context)):
    data = await _data(request)
    _guard(lambda: model.undo(ctx, token))
    return _answer(request, ctx, data, {"message": ctx.t("tasks.toast.undone")})
