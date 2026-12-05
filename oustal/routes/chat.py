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
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from .. import integrations, web
from ..ai import files as files_mod, markdown, store, websearch
from ..ai import prompts as prompts_mod
from ..ai.service import AIUnavailable
from ..auth import Redirect, core_of, signed_in
from ..db import one

router = APIRouter()
MAX_TEXT = 20000
MAX_AUDIO_BYTES = 10 * 1024 * 1024        # a dictation (the page stops recording after two minutes)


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
    with core.db.tx() as conn:
        offered = integrations.enabled(core, conn)
    return web.render(core, request, "pages/chat.html", user, t=t, active="chat" if conv is None else f"chat:{conv['id']}",
                      conv=conv, msgs=msgs, models=models, groups=model_groups(models, t), model=current, model_label=label,
                      turn=turn, web_mode=websearch.mode_of(conv, offered["search"]), max_files=files_mod.MAX_FILES,
                      max_file_mb=files_mod.MAX_FILE_BYTES // (1024 * 1024),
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
    _delete_chat(core, user, conv_id)
    web.flash(request, "chat.flash.deleted")
    back = str(data.get("back") or "/chat")
    if back.startswith(f"/chat/{conv_id}"):
        back = "/chat"
    raise Redirect(back if back.startswith("/") and not back.startswith("//") else "/chat")


def _delete_chat(core, user, conv_id):
    """Delete a conversation and the files attached to it. Raises 404."""
    try:
        with core.db.tx() as conn:
            store.get(conn, user["id"], conv_id)
            paths = files_mod.paths_of_conversation(conn, conv_id)
            store.delete(conn, user["id"], conv_id)
    except store.NotFound:
        raise HTTPException(404)
    files_mod.unlink(core, paths)


# --- Sending -----------------------------------------------------------------------------------------------------------

def _file_ids(data):
    raw = data.get("files") or []
    if not isinstance(raw, list):
        raise HTTPException(422, "invalid files")
    try:
        return [int(x) for x in raw]
    except (TypeError, ValueError):
        raise HTTPException(422, "invalid files")


def _check_files(core, user, t, ids, model_ref):
    """The pending files of a message (at most MAX_FILES), and whether the model reads its pictures. Returns (rows,
    error response)."""
    if len(ids) > files_mod.MAX_FILES:
        return [], JSONResponse({"error": t("chat.files.err.too_many", n=files_mod.MAX_FILES), "code": "chat.files.err.too_many"},
                                status_code=422)
    with core.db.tx() as conn:
        rows = files_mod.pending(conn, user["id"], ids)
    if len(rows) != len(set(ids)):
        return [], JSONResponse({"error": t("chat.files.err.gone"), "code": "chat.files.err.gone"}, status_code=422)
    if any(r["kind"] == "image" for r in rows):
        try:
            target = core.ai.resolve(user, model_ref)
        except AIUnavailable as exc:
            return [], _err(t, exc.args[0], 409)
        if not target.vision:
            name = t("chat.model.hermes") if target.kind == "hermes" else target.label
            return [], JSONResponse({"error": t("chat.files.err.no_vision", model=name), "code": "chat.files.err.no_vision"},
                                    status_code=422)
    return rows, None


@router.post("/api/chat/send")
async def api_send(request: Request, user=Depends(signed_in)):
    """``{"conversation_id"?, "text", "model"?, "temporary"?}`` → ``{"conversation_id", "turn_id", "url"}``."""
    core = core_of(request)
    t = _t(core, request, user)
    data = await _json(request)
    text = str(data.get("text") or "").strip()
    ids = _file_ids(data)
    if not text and not ids:
        return JSONResponse({"error": "empty"}, status_code=422)
    text = text[:MAX_TEXT]
    conv_id = data.get("conversation_id")
    models, default = _models(core, user, t)
    wanted = _want(core, data, models)
    if ids:
        ref = wanted
        if not ref and conv_id:
            ref = _conv(core, user, int(conv_id) if str(conv_id).isdigit() else 0)["model"]
        rows, error = _check_files(core, user, t, ids, ref or default)
        if error is not None:
            return error
    mode = str(data.get("web") or "")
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
                               title=store.provisional_title(text or (rows[0]["name"] if ids else "")))
            if mode in websearch.MODES:
                store.set_web_mode(conn, user["id"], cid, mode)
            conv = store.get(conn, user["id"], cid)
    if core.ai.active_turn(conv["id"]):
        return _err(t, "chat.err.busy")
    command = core.aitasks.match_phrase(user, text, t) if hasattr(core, "aitasks") and text and not ids else None
    with core.db.tx() as conn:
        mid = store.add_message(conn, conv["id"], "user", text)
        files_mod.attach(conn, ids, conv["id"], mid)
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
    _delete_chat(core, user, conv_id)
    if turn is not None:
        turn.stop()
    return {"ok": True}


@router.post("/api/chat/{conv_id}/leave")
async def api_leave(request: Request, conv_id: int, user=Depends(signed_in)):
    """A temporary chat is deleted when its page is left (``navigator.sendBeacon``, decision 17)."""
    core = core_of(request)
    data = await web.form(request) if not request.headers.get("content-type", "").startswith("application/json") else await _json(request)
    paths = []
    with core.db.tx() as conn:
        row = one(conn, "SELECT temporary FROM conversations WHERE id = ? AND user_id = ?", conv_id, user["id"])
        if row and row["temporary"]:
            paths = files_mod.paths_of_conversation(conn, conv_id)
            store.delete(conn, user["id"], conv_id)
    files_mod.unlink(core, paths)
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
            "web_mode": conv["web_mode"] or "",
            "messages": [{"id": m["id"], "role": m["role"], "content": m["content"], "status": m["status"],
                          "tools": [{k: r.get(k) for k in ("name", "label", "status", "summary", "error")} for r in m["tools"]],
                          "files": [files_mod.public(f) for f in m["files"]], "sources": m["sources"]}
                         for m in msgs]}


@router.post("/api/chat/{conv_id}/web")
async def api_web_mode(request: Request, conv_id: int, user=Depends(signed_in)):
    """``{"mode": "off" | "auto" | "always"}``: web search for this conversation."""
    core = core_of(request)
    data = await _json(request)
    mode = str(data.get("mode") or "")
    if mode not in websearch.MODES:
        return JSONResponse({"error": "unknown mode"}, status_code=422)
    try:
        with core.db.tx() as conn:
            store.set_web_mode(conn, user["id"], conv_id, mode)
    except store.NotFound:
        raise HTTPException(404, "not found")
    return {"mode": mode}


# --- Attached files and dictation -----------------------------------------------------------------------------------------

def _too_big(request, limit):
    """Refuse a body larger than ``limit`` (plus the form's own bytes) before reading it."""
    length = request.headers.get("content-length", "")
    if not length.isdigit():
        raise HTTPException(411, "length required")
    if int(length) > limit + 64 * 1024:
        return True
    return False


async def _upload(request, field, limit):
    """(name, bytes, content type) of the one file of a multipart body; None when it is larger than ``limit``."""
    form = await request.form(max_files=1, max_fields=4)
    item = form.get(field)
    if item is None or not hasattr(item, "read"):
        raise HTTPException(422, "no file")
    data = await item.read(limit + 1)
    await form.close()
    if len(data) > limit:
        return None
    return item.filename or "", data, item.content_type or ""


@router.post("/api/chat/files")
async def api_file_upload(request: Request, user=Depends(signed_in)):
    """A file for the next message (multipart, field ``file``) → ``{"id", "name", "kind", "size", "truncated",
    "empty"}``. Its text is read now: an error is shown on its chip at once."""
    core = core_of(request)
    t = _t(core, request, user)
    web.check_csrf_header(request)
    mb = files_mod.MAX_FILE_BYTES // (1024 * 1024)
    if _too_big(request, files_mod.MAX_FILE_BYTES):
        return JSONResponse({"error": t("chat.files.err.too_big_any", mb=mb), "code": "chat.files.err.too_big"},
                            status_code=413)
    got = await _upload(request, "file", files_mod.MAX_FILE_BYTES)
    if got is None:
        return JSONResponse({"error": t("chat.files.err.too_big_any", mb=mb), "code": "chat.files.err.too_big"},
                            status_code=413)
    name, data, mime = got
    try:
        return await asyncio.to_thread(files_mod.save_upload, core, user, name, data, mime)
    except files_mod.FileError as exc:
        kw = dict(exc.kw)
        if "why" in kw:
            kw["why"] = t(kw["why"])
        return JSONResponse({"error": t(exc.key, **kw), "code": exc.key}, status_code=422)


@router.delete("/api/chat/files/{file_id}")
async def api_file_remove(request: Request, file_id: int, user=Depends(signed_in)):
    """Take back a file not sent yet (its chip's ✕)."""
    core = core_of(request)
    web.check_csrf_header(request)
    if not files_mod.remove_pending(core, user, file_id):
        raise HTTPException(404, "not found")
    return {"ok": True}


@router.get("/api/chat/files/{file_id}")
def api_file_get(request: Request, file_id: int, user=Depends(signed_in)):
    """One of the person's files: pictures shown in the page, other files downloaded."""
    core = core_of(request)
    with core.db.tx() as conn:
        row = files_mod.get(conn, user["id"], file_id)
    if row is None:
        raise HTTPException(404, "not found")
    path = (files_mod.root(core) / row["path"]).resolve()
    if files_mod.root(core).resolve() not in path.parents or not path.is_file():
        raise HTTPException(404, "not found")
    if row["kind"] == "image":
        return FileResponse(path, media_type=row["mime"], headers={"Cache-Control": "private, max-age=3600"})
    return FileResponse(path, media_type="application/octet-stream",
                        headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(row["name"]),
                                 "Cache-Control": "private, no-store"})


@router.post("/api/transcribe")
async def api_transcribe(request: Request, user=Depends(signed_in)):
    """Dictation: a short recording (multipart, field ``audio``) → ``{"text"}``, said in the person's language and read
    by the Whisper server of Settings → Assistant. The text is only put in the message box, never sent."""
    core = core_of(request)
    t = _t(core, request, user)
    web.check_csrf_header(request)
    if not integrations.enabled(core)["whisper"]:
        raise HTTPException(404, "not found")
    if _too_big(request, MAX_AUDIO_BYTES):
        return JSONResponse({"error": t("dictation.err.too_long")}, status_code=413)
    got = await _upload(request, "audio", MAX_AUDIO_BYTES)
    if got is None:
        return JSONResponse({"error": t("dictation.err.too_long")}, status_code=413)
    _, data, mime = got
    if not data:
        return JSONResponse({"error": t("dictation.err.empty")}, status_code=422)
    if not mime.startswith(("audio/", "video/webm")):
        return JSONResponse({"error": t("dictation.err.format")}, status_code=422)
    try:
        text = await asyncio.to_thread(integrations.transcribe, core, data, mime.replace("video/", "audio/"), t.lang)
    except integrations.IntegrationError as exc:
        return JSONResponse({"error": t("dictation.err.failed", why=t(exc.args[0]))}, status_code=502)
    return {"text": text[:MAX_TEXT]}


@router.post("/api/transcribe/warmup")
def api_transcribe_warmup(request: Request, user=Depends(signed_in)):
    """The microphone was pressed: wake the Whisper server up (it unloads its model when idle) while the person speaks.
    Answers at once; the warm-up runs in the background, at most once a minute per server, its errors ignored."""
    core = core_of(request)
    web.check_csrf_header(request)
    if not integrations.enabled(core)["whisper"]:
        raise HTTPException(404, "not found")
    started = integrations.warm_up(core, _t(core, request, user).lang)
    return JSONResponse({"ok": True, "started": started}, status_code=202 if started else 200)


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
    msg = _message(core, user, mid)
    if not text and not msg.get("files"):
        return JSONResponse({"error": "empty"}, status_code=422)
    if msg["role"] != "user":
        return JSONResponse({"error": "not a question"}, status_code=422)
    if core.ai.active_turn(msg["conversation_id"]):
        return _err(t, "chat.err.busy")
    with core.db.tx() as conn:
        kept = [f["id"] for f in msg["files"]]             # the files stay with the edited question
        conn.execute("UPDATE chat_files SET message_id = NULL WHERE message_id = ?", (mid,))
        store.delete_from(conn, msg["conversation_id"], mid)
        new = store.add_message(conn, msg["conversation_id"], "user", text)
        files_mod.attach(conn, kept, msg["conversation_id"], new)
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
