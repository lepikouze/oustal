"""The chat page ("Nouvelle discussion", decision 5), Ask AI threads of pages and apps, and their JSON / SSE APIs.

A conversation is the person's own: every route loads it with the signed-in account (``store.get`` answers 404
otherwise). Sending stores the person's message and starts a turn (``oustal.ai.service``); the page follows it with
``GET /api/chat/turns/<id>/events`` (Server-Sent Events) and can stop it, confirm a destructive tool call, regenerate
an answer, edit and resend a message, or undo the changes an answer made.
"""
from __future__ import annotations

import asyncio
import json
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from .. import web
from ..ai import markdown, store
from ..ai import prompts as prompts_mod
from ..ai.service import AIUnavailable
from ..auth import Redirect, core_of, signed_in
from ..db import one

router = APIRouter()
MAX_TEXT = 20000


async def _json(request):
    web.check_csrf_header(request)
    try:
        data = await request.json()
    except (ValueError, json.JSONDecodeError):
        raise HTTPException(400, "invalid JSON")
    if not isinstance(data, dict):
        raise HTTPException(400, "invalid JSON")
    return data


def _t(core, request, user):
    return web.translator_for(core, request, user)


def _conv(core, user, conv_id):
    try:
        with core.db.tx() as conn:
            return store.get(conn, user["id"], conv_id)
    except store.NotFound:
        raise HTTPException(404, "not found")


def _err(t, key, status=409):
    return JSONResponse({"error": t(key), "code": key}, status_code=status)


def _start(core, request, user, conv_id, context="", t=None):
    t = t or _t(core, request, user)
    try:
        turn = core.ai.start_turn(user, conv_id, t, context=context)
    except AIUnavailable as exc:
        return _err(t, exc.args[0], 409)
    except RuntimeError:
        return _err(t, "chat.err.busy", 409)
    return {"conversation_id": conv_id, "turn_id": turn.id, "url": f"/chat/{conv_id}"}


def _models(core, user, t):
    choices, default = core.ai.choices(user)
    out = []
    for c in choices:
        label = t("chat.model.hermes") if c["kind"] == "hermes" else c["label"]
        out.append({**c, "label": label})
    return out, default


def _want(core, data, models):
    """The model asked for (a reference, or a bare model id of older clients), if it is offered, else ""."""
    from ..ai import providers
    value = str(data.get("model") or "")
    if value and value not in [m["value"] for m in models]:
        with core.db.tx() as conn:
            value = providers.canonical(core, conn, value)
    return value if value in [m["value"] for m in models] else ""


def model_groups(models, t):
    """The selector's sections: one per provider (in Settings order), then custom models, then the agent."""
    groups = []
    for m in models:
        key = m.get("group") or m["kind"]
        if not groups or groups[-1]["key"] != key:
            title = m.get("group_label") or (t("chat.model.custom") if key == "custom" else t("chat.model.agent") if key == "hermes" else "")
            groups.append({"key": key, "label": title, "kind": m["kind"], "models": []})
        groups[-1]["models"].append(m)
    return groups


# --- Pages -------------------------------------------------------------------------------------------------------------

def _page(request, user, conv=None, temporary=False, ask_text=""):
    core = core_of(request)
    t = _t(core, request, user)
    models, default = _models(core, user, t)
    msgs, turn = [], None
    if conv is not None:
        with core.db.tx() as conn:
            msgs = store.messages(conn, conv["id"])
        turn = core.ai.active_turn(conv["id"])
    current = (conv or {}).get("model") or default
    if current and current not in [m["value"] for m in models]:
        from ..ai import providers
        with core.db.tx() as conn:
            current = providers.canonical(core, conn, current)
    if current not in [m["value"] for m in models]:
        current = default
    label = next((m["label"] for m in models if m["value"] == current), "")
    return web.render(core, request, "pages/chat.html", user, t=t, active="chat" if conv is None else f"chat:{conv['id']}",
                      conv=conv, msgs=msgs, models=models, groups=model_groups(models, t), model=current, model_label=label,
                      turn=turn,
                      temporary=bool(temporary or (conv or {}).get("temporary")), ask_text=ask_text[:2000], md=markdown.render)


@router.get("/chat")
def chat_new(request: Request, temporary: int = 0, q: str = "", user=Depends(signed_in)):
    return _page(request, user, None, temporary=bool(temporary), ask_text=q)


@router.get("/chat/{conv_id}")
def chat_page(request: Request, conv_id: int, user=Depends(signed_in)):
    core = core_of(request)
    conv = _conv(core, user, conv_id)
    if conv["kind"] != "chat":
        with core.db.tx() as conn:
            store.to_chat(conn, user["id"], conv_id)
        conv = _conv(core, user, conv_id)
    return _page(request, user, conv)


@router.post("/chat/{conv_id}/rename")
async def chat_rename_form(request: Request, conv_id: int, user=Depends(signed_in)):
    core = core_of(request)
    data = await web.form(request)
    try:
        with core.db.tx() as conn:
            store.rename(conn, user["id"], conv_id, str(data.get("title", "")))
    except store.NotFound:
        raise HTTPException(404)
    back = str(data.get("back") or f"/chat/{conv_id}")
    raise Redirect(back if back.startswith("/") and not back.startswith("//") else "/today")


@router.post("/chat/{conv_id}/delete")
async def chat_delete_form(request: Request, conv_id: int, user=Depends(signed_in)):
    core = core_of(request)
    data = await web.form(request)
    try:
        with core.db.tx() as conn:
            store.delete(conn, user["id"], conv_id)
    except store.NotFound:
        raise HTTPException(404)
    web.flash(request, "chat.flash.deleted")
    back = str(data.get("back") or "/chat")
    if back.startswith(f"/chat/{conv_id}"):
        back = "/chat"
    raise Redirect(back if back.startswith("/") and not back.startswith("//") else "/chat")


# --- Sending -----------------------------------------------------------------------------------------------------------

@router.post("/api/chat/send")
async def api_send(request: Request, user=Depends(signed_in)):
    """``{"conversation_id"?, "text", "model"?, "temporary"?}`` → ``{"conversation_id", "turn_id", "url"}``."""
    core = core_of(request)
    t = _t(core, request, user)
    data = await _json(request)
    text = str(data.get("text") or "").strip()
    if not text:
        return JSONResponse({"error": "empty"}, status_code=422)
    text = text[:MAX_TEXT]
    conv_id = data.get("conversation_id")
    models, default = _models(core, user, t)
    wanted = _want(core, data, models)
    with core.db.tx() as conn:
        if conv_id:
            try:
                conv = store.get(conn, user["id"], int(conv_id))
            except (store.NotFound, ValueError, TypeError):
                raise HTTPException(404, "not found")
            if wanted and wanted != conv["model"]:
                conn.execute("UPDATE conversations SET model = ? WHERE id = ?", (wanted, conv["id"]))
        else:
            cid = store.create(conn, user["id"], "chat", model=wanted or default, temporary=bool(data.get("temporary")),
                               title=store.provisional_title(text))
            conv = store.get(conn, user["id"], cid)
    if core.ai.active_turn(conv["id"]):
        return _err(t, "chat.err.busy")
    command = core.aitasks.match_phrase(user, text, t) if hasattr(core, "aitasks") else None
    with core.db.tx() as conn:
        store.add_message(conn, conv["id"], "user", text)
    if command is not None:
        result = core.aitasks.run_from_chat(user, command, text, conv["id"], t)
        return {"conversation_id": conv["id"], "turn_id": None, "url": f"/chat/{conv['id']}", "command": result}
    return _start(core, request, user, conv["id"], t=t)


@router.get("/api/chat/turns/{turn_id}/events")
async def api_events(request: Request, turn_id: str, after: int = 0, user=Depends(signed_in)):
    core = core_of(request)
    turn = core.ai.get_turn(user["id"], turn_id)
    if turn is None:
        raise HTTPException(404, "not found")
    start = max(0, int(request.headers.get("last-event-id") or after or 0))

    async def stream():
        n = start
        yield "retry: 2000\n\n"
        while True:
            events, finished = await asyncio.to_thread(turn.wait, n, 10.0)
            if not events:
                if finished:
                    break
                if await request.is_disconnected():
                    break
                yield ": keepalive\n\n"
                continue
            for ev in events:
                n = ev["n"] + 1
                yield f"id: {n}\nevent: {ev['type']}\ndata: {json.dumps(ev['data'], ensure_ascii=False)}\n\n"
                if ev["type"] == "end":
                    return
    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/api/chat/turns/{turn_id}/cancel")
async def api_cancel(request: Request, turn_id: str, user=Depends(signed_in)):
    core = core_of(request)
    web.check_csrf_header(request)
    turn = core.ai.get_turn(user["id"], turn_id)
    if turn is None:
        raise HTTPException(404, "not found")
    turn.stop()
    return {"ok": True}


@router.post("/api/chat/turns/{turn_id}/confirm")
async def api_confirm(request: Request, turn_id: str, user=Depends(signed_in)):
    core = core_of(request)
    data = await _json(request)
    turn = core.ai.get_turn(user["id"], turn_id)
    if turn is None:
        raise HTTPException(404, "not found")
    if not turn.answer(str(data.get("call_id") or ""), bool(data.get("approve"))):
        return JSONResponse({"error": "nothing to confirm"}, status_code=409)
    return {"ok": True}


# --- Conversation ------------------------------------------------------------------------------------------------------

@router.post("/api/chat/{conv_id}/model")
async def api_model(request: Request, conv_id: int, user=Depends(signed_in)):
    core = core_of(request)
    t = _t(core, request, user)
    data = await _json(request)
    _conv(core, user, conv_id)
    models, _ = _models(core, user, t)
    value = _want(core, data, models)
    if not value:
        return JSONResponse({"error": "unknown model"}, status_code=422)
    with core.db.tx() as conn:
        conn.execute("UPDATE conversations SET model = ? WHERE id = ? AND user_id = ?", (value, conv_id, user["id"]))
    return {"model": value}


@router.post("/api/chat/{conv_id}/rename")
async def api_rename(request: Request, conv_id: int, user=Depends(signed_in)):
    core = core_of(request)
    data = await _json(request)
    try:
        with core.db.tx() as conn:
            title = store.rename(conn, user["id"], conv_id, str(data.get("title") or ""))
    except store.NotFound:
        raise HTTPException(404, "not found")
    return {"title": title}


@router.delete("/api/chat/{conv_id}")
async def api_delete(request: Request, conv_id: int, user=Depends(signed_in)):
    core = core_of(request)
    web.check_csrf_header(request)
    turn = core.ai.active_turn(conv_id)
    try:
        with core.db.tx() as conn:
            store.delete(conn, user["id"], conv_id)
    except store.NotFound:
        raise HTTPException(404, "not found")
    if turn is not None:
        turn.stop()
    return {"ok": True}


@router.post("/api/chat/{conv_id}/leave")
async def api_leave(request: Request, conv_id: int, user=Depends(signed_in)):
    """A temporary chat is deleted when its page is left (``navigator.sendBeacon``, decision 17)."""
    core = core_of(request)
    data = await web.form(request) if not request.headers.get("content-type", "").startswith("application/json") else await _json(request)
    with core.db.tx() as conn:
        row = one(conn, "SELECT temporary FROM conversations WHERE id = ? AND user_id = ?", conv_id, user["id"])
        if row and row["temporary"]:
            store.delete(conn, user["id"], conv_id)
    turn = core.ai.active_turn(conv_id)
    if turn is not None and row and row["temporary"]:
        turn.stop()
    return {"ok": True, "_": bool(data)}


@router.post("/api/chat/{conv_id}/keep")
async def api_keep(request: Request, conv_id: int, user=Depends(signed_in)):
    core = core_of(request)
    web.check_csrf_header(request)
    try:
        with core.db.tx() as conn:
            store.keep(conn, user["id"], conv_id)
    except store.NotFound:
        raise HTTPException(404, "not found")
    return {"ok": True}


@router.post("/api/chat/{conv_id}/to-chat")
async def api_to_chat(request: Request, conv_id: int, user=Depends(signed_in)):
    core = core_of(request)
    web.check_csrf_header(request)
    try:
        with core.db.tx() as conn:
            store.to_chat(conn, user["id"], conv_id)
    except store.NotFound:
        raise HTTPException(404, "not found")
    return {"url": f"/chat/{conv_id}"}


@router.get("/api/chat/{conv_id}")
def api_conversation(request: Request, conv_id: int, user=Depends(signed_in)):
    core = core_of(request)
    conv = _conv(core, user, conv_id)
    with core.db.tx() as conn:
        msgs = store.messages(conn, conv_id)
    turn = core.ai.active_turn(conv_id)
    return {"id": conv["id"], "title": conv["title"], "model": conv["model"], "kind": conv["kind"],
            "turn_id": turn.id if turn else None,
            "messages": [{"id": m["id"], "role": m["role"], "content": m["content"], "status": m["status"],
                          "tools": [{k: r.get(k) for k in ("name", "label", "status", "summary", "error")} for r in m["tools"]]}
                         for m in msgs]}


# --- Messages ----------------------------------------------------------------------------------------------------------

def _message(core, user, mid):
    try:
        with core.db.tx() as conn:
            return store.message(conn, user["id"], mid)
    except store.NotFound:
        raise HTTPException(404, "not found")


@router.post("/api/chat/messages/{mid}/regenerate")
async def api_regenerate(request: Request, mid: int, user=Depends(signed_in)):
    """Write the answer ``mid`` again (it and what follows are replaced). ``{"model"?}`` picks another model."""
    core = core_of(request)
    t = _t(core, request, user)
    data = await _json(request)
    msg = _message(core, user, mid)
    if msg["role"] != "assistant":
        return JSONResponse({"error": "not an answer"}, status_code=422)
    if core.ai.active_turn(msg["conversation_id"]):
        return _err(t, "chat.err.busy")
    models, _ = _models(core, user, t)
    picked = _want(core, data, models)
    with core.db.tx() as conn:
        if picked:
            conn.execute("UPDATE conversations SET model = ? WHERE id = ?", (picked, msg["conversation_id"]))
        store.delete_from(conn, msg["conversation_id"], mid)
    return _start(core, request, user, msg["conversation_id"], t=t)


@router.post("/api/chat/messages/{mid}/edit")
async def api_edit(request: Request, mid: int, user=Depends(signed_in)):
    """Edit one of the person's messages and send it again (the answers after it are replaced)."""
    core = core_of(request)
    t = _t(core, request, user)
    data = await _json(request)
    text = str(data.get("text") or "").strip()[:MAX_TEXT]
    if not text:
        return JSONResponse({"error": "empty"}, status_code=422)
    msg = _message(core, user, mid)
    if msg["role"] != "user":
        return JSONResponse({"error": "not a question"}, status_code=422)
    if core.ai.active_turn(msg["conversation_id"]):
        return _err(t, "chat.err.busy")
    with core.db.tx() as conn:
        store.delete_from(conn, msg["conversation_id"], mid)
        store.add_message(conn, msg["conversation_id"], "user", text)
    return _start(core, request, user, msg["conversation_id"], t=t)


@router.post("/api/chat/messages/{mid}/undo")
async def api_undo(request: Request, mid: int, user=Depends(signed_in)):
    core = core_of(request)
    t = _t(core, request, user)
    web.check_csrf_header(request)
    _message(core, user, mid)
    try:
        n = core.ai.undo_message(user, mid)
    except ValueError:
        return _err(t, "chat.err.undo", 409)
    return {"undone": n, "message": t("chat.undo.done")}


# --- Ask AI ------------------------------------------------------------------------------------------------------------

SCOPE = re.compile(r"^(app:[a-z][a-z0-9_]{1,30}|page:[a-z][a-z0-9_-]{1,30})$")


def _scope(value):
    value = str(value or "")
    if not SCOPE.match(value):
        raise HTTPException(422, "invalid scope")
    return value


def ask_context(core, user, t, scope, path, title):
    """What the person is looking at, in a few lines for the model."""
    kind, _, name = scope.partition(":")
    parts = []
    if kind == "app":
        loaded = core.host.loaded.get(name)
        if loaded is None or name not in core.host.user_app_ids(user):
            raise HTTPException(404, "not found")
        app_name = loaded.info(t.lang)["name"]
        rel = path[len(f"/apps/{name}"):] if path.startswith(f"/apps/{name}") else "/"
        parts.append(f"the app {app_name} ({name}), page {rel or '/'}" + (f" titled \"{title[:120]}\"" if title else "") + ".")
        item = core.host.ai_context(user, name, rel or "/")
        if item:
            parts.append("Item on screen:\n" + item)
        text = core.host.to_text(user, name)
        if text:
            parts.append(f"What {app_name} holds now:\n" + text[:4000])
    else:
        parts.append(f"the Oustal page {name}" + (f" titled \"{title[:120]}\"" if title else "") + ".")
        extra = prompts_mod.page_context(core, user, t, path)
        if extra:
            parts.append(extra)
    return "\n".join(parts)


@router.get("/api/ask/prompts")
def api_ask_prompts(request: Request, scope: str, path: str = "/", user=Depends(signed_in)):
    """The suggestions of the panel for a place and the page shown (core API 1.10): ``{"prompts": [{label, text,
    fill}]}``. The panel asks again when the page changes without a reload (a note or a story opened…)."""
    core = core_of(request)
    t = _t(core, request, user)
    scope = _scope(scope)
    kind, _, name = scope.partition(":")
    if kind == "app" and name not in core.host.user_app_ids(user):
        raise HTTPException(404, "not found")
    return {"scope": scope, "prompts": prompts_mod.for_place(core, user, t, scope, str(path or "/")[:300])}


@router.get("/api/ask")
def api_ask_thread(request: Request, scope: str, user=Depends(signed_in)):
    """The Ask AI thread of a place: rendered messages and the turn in progress."""
    core = core_of(request)
    t = _t(core, request, user)
    scope = _scope(scope)
    with core.db.tx() as conn:
        conv = store.ask_thread(conn, user["id"], scope)
        msgs = store.messages(conn, conv["id"], limit=40) if conv else []
    turn = core.ai.active_turn(conv["id"]) if conv else None
    html = "".join(core.ai.render_message(m, t) for m in msgs)
    return {"conversation_id": conv["id"] if conv else None, "html": html, "turn_id": turn.id if turn else None}


@router.post("/api/ask")
async def api_ask(request: Request, user=Depends(signed_in)):
    """``{"scope", "text", "path", "title"}``: a question about the page; the answer may use the apps' tools."""
    core = core_of(request)
    t = _t(core, request, user)
    data = await _json(request)
    scope = _scope(data.get("scope"))
    text = str(data.get("text") or "").strip()[:MAX_TEXT]
    if not text:
        return JSONResponse({"error": "empty"}, status_code=422)
    path = str(data.get("path") or "/")[:300]
    context = ask_context(core, user, t, scope, path, str(data.get("title") or ""))
    _, default = core.ai.choices(user)
    with core.db.tx() as conn:
        conv = store.ask_thread(conn, user["id"], scope)
        if conv is None:
            cid = store.create(conn, user["id"], "ask", scope=scope, model=default, title=store.provisional_title(text))
            conv = store.get(conn, user["id"], cid)
    if core.ai.active_turn(conv["id"]):
        return _err(t, "chat.err.busy")
    with core.db.tx() as conn:
        store.add_message(conn, conv["id"], "user", text)
    return _start(core, request, user, conv["id"], context=context, t=t)


@router.delete("/api/ask")
async def api_ask_clear(request: Request, scope: str, user=Depends(signed_in)):
    """"New conversation": the place's thread is forgotten."""
    core = core_of(request)
    web.check_csrf_header(request)
    scope = _scope(scope)
    with core.db.tx() as conn:
        conv = store.ask_thread(conn, user["id"], scope)
        if conv:
            store.delete(conn, user["id"], conv["id"])
    return {"ok": True}
