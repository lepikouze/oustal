"""AI Task pages (decision 16): scheduled AI tasks with their runs, and the library of saved prompts and commands.
Forms post normally (they work without JavaScript); a few JSON routes serve the chat's "/" menu and live refresh."""
from __future__ import annotations

import json
import re
import time
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from .. import web
from ..ai import markdown
from ..ai import tools as tools_mod
from ..ai.aitasks import INTERVALS, MAX_TASKS, TIMEZONES, TaskError, describe, normalise
from ..auth import Redirect, core_of, signed_in

router = APIRouter()
TABS = ("tasks", "commands", "prompts", "history")


def _t(core, request, user):
    return web.translator_for(core, request, user)


def until(ts, t):
    if not ts:
        return ""
    delta = max(0, ts - time.time())
    if delta < 3600:
        return t("aitask.next.min", n=max(1, int(delta // 60)))
    if delta < 86400:
        return t("aitask.next.hour", n=int(delta // 3600))
    return t("aitask.next.day", n=int(delta // 86400))


def _starters(t, user):
    tz = (user.get("settings") or {}).get("timezone") or "Europe/Paris"
    return [
        {"key": "week", "title": t("aitask.starter.week"), "sub": t("aitask.starter.weekly"), "prompt": t("aitask.starter.week.prompt"),
         "frequency": "weekly", "hour": 18, "minute": 0, "weekdays": "[6]", "apps": '["calendar", "tasks"]', "timezone": tz},
        {"key": "morning", "title": t("aitask.starter.morning"), "sub": t("aitask.starter.daily"), "prompt": t("aitask.starter.morning.prompt"),
         "frequency": "daily", "hour": 7, "minute": 0, "weekdays": "[0]", "apps": '["calendar", "tasks", "notes"]', "timezone": tz},
        {"key": "review", "title": t("aitask.starter.review"), "sub": t("aitask.starter.weekly"), "prompt": t("aitask.starter.review.prompt"),
         "frequency": "weekly", "hour": 18, "minute": 0, "weekdays": "[4]", "apps": '["tasks"]', "timezone": tz},
    ]


def _form_context(core, user, t):
    models, default = core.aitasks.models(user, t)
    tz = (user.get("settings") or {}).get("timezone") or "Europe/Paris"
    zones = list(TIMEZONES) if tz in TIMEZONES else [tz] + list(TIMEZONES)
    return {"models": models, "default_model": default, "apps": core.aitasks.apps(user, t), "zones": zones,
            "intervals": INTERVALS, "user_tz": tz, "days": t("aitask.days.short")}


@router.get("/ai-task")
def page(request: Request, tab: str = "", user=Depends(signed_in)):
    core = core_of(request)
    t = _t(core, request, user)
    tab = tab if tab in TABS else "tasks"
    a = core.aitasks
    tasks = a.list(user["id"])
    for task in tasks:
        task["schedule"] = describe(task, t)
        task["apps_list"] = json.loads(task["apps"] or "[]")
        task["next_in"] = until(task["next_run_at"], t) if task["enabled"] else ""
    items = a.items(user["id"])
    dup = a.duplicates(user["id"])
    for it in items:
        it["dups"] = [p for p in it["phrases"] if normalise(p) in dup]
    tools = tools_mod.tools_for(core, user)
    tool_labels = {tl["name"]: tools_mod.label(core, user, tl["name"], t) for tl in tools}
    return web.render(core, request, "pages/ai_task.html", user, t=t, active="ai-task", tab=tab, tasks=tasks,
                      commands=[i for i in items if i["kind"] != "prompt"], prompts=[i for i in items if i["kind"] == "prompt"],
                      history=a.history(user["id"]) if tab == "history" else [], starters=_starters(t, user),
                      tools=tools, tool_labels=tool_labels, max_tasks=MAX_TASKS, **_form_context(core, user, t))


async def _task_data(request):
    data = await web.form(request)
    out = {k: data.get(k) for k in ("title", "prompt", "model", "frequency", "time", "minute", "interval_minutes", "day_of_month",
                                     "timezone", "notify_mode", "concurrency")}
    out["weekdays"] = data.getlist("weekdays")
    out["apps"] = data.getlist("apps")
    out["enabled"] = data.get("enabled") == "1"
    return out, data


@router.post("/ai-task/tasks")
async def task_create(request: Request, user=Depends(signed_in)):
    core = core_of(request)
    t = _t(core, request, user)
    values, _ = await _task_data(request)
    try:
        tid = core.aitasks.create(user, values, t)
    except TaskError as exc:
        web.flash(request, exc.args[0], "err")
        raise Redirect("/ai-task")
    web.flash(request, "aitask.flash.created")
    raise Redirect(f"/ai-task/{tid}")


def _task_or_404(core, user, tid):
    try:
        return core.aitasks.get(user["id"], tid)
    except KeyError:
        raise HTTPException(404)


@router.post("/ai-task/{tid}/edit")
async def task_edit(request: Request, tid: int, user=Depends(signed_in)):
    core = core_of(request)
    t = _t(core, request, user)
    _task_or_404(core, user, tid)
    values, data = await _task_data(request)
    try:
        core.aitasks.update(user, tid, values, t)
        web.flash(request, "flash.saved")
    except TaskError as exc:
        web.flash(request, exc.args[0], "err")
    back = str(data.get("back") or f"/ai-task/{tid}")
    raise Redirect(back if back.startswith("/ai-task") else "/ai-task")


@router.post("/ai-task/{tid}/action")
async def task_action(request: Request, tid: int, user=Depends(signed_in)):
    core = core_of(request)
    t = _t(core, request, user)
    data = await web.form(request)
    task = _task_or_404(core, user, tid)
    what = str(data.get("action") or "")
    back = str(data.get("back") or "/ai-task")
    back = back if back.startswith("/ai-task") else "/ai-task"
    if what == "run":
        rid = core.aitasks.run_now(user["id"], tid)
        raise Redirect(f"/ai-task/{tid}?run={rid}")
    if what in ("pause", "resume"):
        core.aitasks.set_enabled(user["id"], tid, what == "resume")
        raise Redirect(back)
    if what == "duplicate":
        try:
            core.aitasks.duplicate(user, tid, t)
            web.flash(request, "aitask.flash.duplicated")
        except TaskError as exc:
            web.flash(request, exc.args[0], "err")
        raise Redirect("/ai-task")
    if what == "delete":
        core.aitasks.delete(user["id"], tid)
        web.flash(request, "aitask.flash.deleted", title=task["title"])
        raise Redirect("/ai-task")
    raise HTTPException(400)


@router.get("/ai-task/{tid}")
def task_page(request: Request, tid: int, run: int = 0, user=Depends(signed_in)):
    core = core_of(request)
    t = _t(core, request, user)
    task = _task_or_404(core, user, tid)
    task["schedule"] = describe(task, t)
    task["apps_list"] = json.loads(task["apps"] or "[]")
    runs = core.aitasks.runs(tid)
    current = next((r for r in runs if r["id"] == run), None) if run else (runs[0] if runs else None)
    live = any(r["status"] in ("pending", "running") for r in runs)
    return web.render(core, request, "pages/ai_task_detail.html", user, t=t, active="ai-task", task=task, runs=runs,
                      current=current, live=live, md=markdown.render, **_form_context(core, user, t))


@router.get("/api/ai-task/{tid}/state")
def task_state(request: Request, tid: int, user=Depends(signed_in)):
    core = core_of(request)
    _task_or_404(core, user, tid)
    runs = core.aitasks.runs(tid, limit=10)
    return {"live": any(r["status"] in ("pending", "running") for r in runs),
            "runs": [{"id": r["id"], "status": r["status"]} for r in runs]}


@router.get("/ai-task/runs/{rid}.md")
def run_markdown(request: Request, rid: int, user=Depends(signed_in)):
    core = core_of(request)
    try:
        run = core.aitasks.run(user["id"], rid)
    except KeyError:
        raise HTTPException(404)
    name = re.sub(r"[^\w.-]+", "-", run["title"] or f"report-{rid}").strip("-")[:80] or f"report-{rid}"
    return Response(run["output"], media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}.md"})


@router.post("/ai-task/runs/{rid}/follow-up")
async def run_follow_up(request: Request, rid: int, user=Depends(signed_in)):
    core = core_of(request)
    t = _t(core, request, user)
    await web.form(request)
    try:
        cid = core.aitasks.follow_up(user, rid, t)
    except KeyError:
        raise HTTPException(404)
    except TaskError as exc:
        web.flash(request, exc.args[0], "err")
        raise Redirect("/ai-task")
    raise Redirect(f"/chat/{cid}")


@router.post("/ai-task/runs/{rid}/delete")
async def run_delete(request: Request, rid: int, user=Depends(signed_in)):
    core = core_of(request)
    await web.form(request)
    try:
        run = core.aitasks.run(user["id"], rid)
        core.aitasks.delete_run(user["id"], rid)
    except KeyError:
        raise HTTPException(404)
    raise Redirect(f"/ai-task/{run['task_id']}")


# --- Library -------------------------------------------------------------------------------------------------------------

async def _item_data(request):
    data = await web.form(request)
    out = {k: data.get(k) for k in ("name", "kind", "body", "args", "reply", "phrases")}
    out["target"] = data.get("target_tool") if data.get("kind") == "tool" else data.get("target_automation")
    out["confirm"] = data.get("confirm") == "1"
    out["shared"] = data.get("shared") == "1"
    out["enabled"] = data.get("enabled", "1") == "1"
    return out, data


@router.post("/ai-task/library")
async def item_create(request: Request, user=Depends(signed_in)):
    core = core_of(request)
    values, _ = await _item_data(request)
    tab = "prompts" if values.get("kind") == "prompt" else "commands"
    try:
        core.aitasks.save_item(user, values)
        web.flash(request, "flash.saved")
    except TaskError as exc:
        web.flash(request, exc.args[0], "err")
    raise Redirect(f"/ai-task?tab={tab}")


@router.post("/ai-task/library/{iid}")
async def item_edit(request: Request, iid: int, user=Depends(signed_in)):
    core = core_of(request)
    values, data = await _item_data(request)
    try:
        item = core.aitasks.item(user["id"], iid, own=True)
    except KeyError:
        raise HTTPException(404)
    tab = "prompts" if item["kind"] == "prompt" else "commands"
    if data.get("action") == "delete":
        core.aitasks.delete_item(user["id"], iid)
        web.flash(request, "library.flash.deleted")
        raise Redirect(f"/ai-task?tab={tab}")
    try:
        core.aitasks.save_item(user, values, iid)
        web.flash(request, "flash.saved")
    except TaskError as exc:
        web.flash(request, exc.args[0], "err")
    raise Redirect(f"/ai-task?tab={tab}")


@router.get("/api/ai-task/library")
def library_api(request: Request, q: str = "", user=Depends(signed_in)):
    """The chat's "/" menu: enabled prompts and commands whose name or a phrase contains the text (8 at most)."""
    core = core_of(request)
    t = _t(core, request, user)
    items = [i for i in core.aitasks.items(user["id"]) if i["enabled"]]
    needle = q.strip().lower()
    found = [i for i in items if not needle or needle in i["name"].lower() or any(needle in p.lower() for p in i["phrases"])]
    out = []
    for i in found[:8]:
        preview = markdown.plain(i["body"], 90) if i["kind"] == "prompt" else (
            t("library.kind.automation_run") if i["kind"] == "automation" else t("library.kind.tool_run"))
        out.append({"id": i["id"], "name": i["name"], "kind": i["kind"], "preview": preview, "confirm": bool(i["confirm"]),
                    "body": i["body"] if i["kind"] == "prompt" else ""})
    return {"items": out, "total": len(items)}


@router.post("/api/ai-task/library/{iid}/run")
async def library_run(request: Request, iid: int, user=Depends(signed_in)):
    core = core_of(request)
    t = _t(core, request, user)
    web.check_csrf_header(request)
    try:
        data = await request.json()
    except ValueError:
        data = {}
    data = data if isinstance(data, dict) else {}
    try:
        item = core.aitasks.item(user["id"], iid)
    except KeyError:
        raise HTTPException(404)
    source = str(data.get("source") or "library")
    source = source if source in ("library", "menu") else "library"
    try:
        res = core.aitasks.run_item(user, item, t, source=source, confirmed=bool(data.get("confirmed")))
    except TaskError as exc:
        key = exc.args[0]
        status = 409 if key == "library.err.confirm" else 422
        return JSONResponse({"error": t(key) if "." in key and " " not in key else key, "code": key}, status_code=status)
    return {"message": res["message"], "link": res.get("link", ""), "body": res.get("body", "")}
