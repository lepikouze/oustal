"""``/mcp``: Oustal's MCP endpoint (streamable HTTP) for Hermes, authenticated by a personal bearer token, and the
token management of the account page (create, revoke). See ``oustal.ai.mcp`` and ``docs/hermes.md``."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from .. import web
from ..ai import mcp
from ..auth import Redirect, core_of, signed_in

router = APIRouter()


def _bearer(request):
    value = request.headers.get("authorization") or ""
    return value[7:].strip() if value.lower().startswith("bearer ") else ""


def _unauthorized():
    return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32001, "message": "Unauthorized"}}, status_code=401,
                        headers={"WWW-Authenticate": 'Bearer realm="oustal-mcp"'})


@router.post("/mcp")
async def mcp_post(request: Request):
    core = core_of(request)
    user = mcp.user_for(core, _bearer(request))
    if user is None:
        return _unauthorized()
    try:
        body = json.loads(await request.body() or b"null")
    except ValueError:
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, status_code=400)
    import asyncio
    if isinstance(body, list):
        answers = [a for a in [await asyncio.to_thread(mcp.handle, core, user, m) for m in body] if a is not None]
        return JSONResponse(answers) if answers else Response(status_code=202)
    answer = await asyncio.to_thread(mcp.handle, core, user, body)
    if answer is None:
        return Response(status_code=202)
    headers = {}
    if isinstance(body, dict) and body.get("method") == "initialize" and "result" in answer:
        headers["MCP-Protocol-Version"] = answer["result"]["protocolVersion"]
    return JSONResponse(answer, headers=headers)


@router.get("/mcp")
async def mcp_get(request: Request):
    core = core_of(request)
    if mcp.user_for(core, _bearer(request)) is None:
        return _unauthorized()
    return Response(status_code=405, headers={"Allow": "POST"})


@router.delete("/mcp")
async def mcp_delete(request: Request):
    return Response(status_code=405, headers={"Allow": "POST"})


# --- Tokens (account page) -------------------------------------------------------------------------------------------

@router.post("/account/mcp")
async def tokens_form(request: Request, user=Depends(signed_in)):
    core = core_of(request)
    data = await web.form(request)
    action = str(data.get("action") or "create")
    if action == "create":
        try:
            with core.db.tx() as conn:
                token, _ = mcp.create_token(conn, user["id"], str(data.get("name") or "Hermes"))
        except ValueError:
            web.flash(request, "mcp.err.too_many", "err")
            raise Redirect("/account#hermes")
        request.session["mcp_new_token"] = token
        web.flash(request, "mcp.flash.created")
    elif action.startswith("revoke:"):
        try:
            tid = int(action.split(":", 1)[1])
        except ValueError:
            raise HTTPException(400)
        with core.db.tx() as conn:
            if not mcp.revoke(conn, user["id"], tid):
                raise HTTPException(404)
        web.flash(request, "mcp.flash.revoked")
    raise Redirect("/account#hermes")
