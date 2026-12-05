"""Oustal's MCP server (Model Context Protocol, "streamable HTTP" transport), for Hermes (decision 20).

Each person creates a token in their account; Hermes sends it as ``Authorization: Bearer oustal_mcp_…``. The tools
are generated from the AI actions of the apps on **that person's** page and run as that person (the same layer as the
chat), so a token reaches exactly what its owner may read and change. Tokens are stored hashed (SHA-256), can be
revoked, and remember when they were last used.

The server is stateless: every POST carries one JSON-RPC message (or a batch) and gets a JSON answer
(``initialize``, ``ping``, ``tools/list``, ``tools/call``; notifications get 202). GET (a server-to-client stream) is
not offered (405), which the protocol allows.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import time

from .. import accounts, i18n
from ..db import all_, one
from . import tools as tools_mod

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
LATEST = PROTOCOL_VERSIONS[0]
PREFIX = "oustal_mcp_"
MAX_TOKENS = 10


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_token(conn, user_id, name=""):
    """A new token (shown once). Returns (token, row id)."""
    count = one(conn, "SELECT COUNT(*) AS n FROM mcp_tokens WHERE user_id = ? AND revoked_at IS NULL", user_id)["n"]
    if count >= MAX_TOKENS:
        raise ValueError("too many tokens")
    token = PREFIX + secrets.token_urlsafe(32)
    cur = conn.execute("INSERT INTO mcp_tokens(user_id, name, prefix, token_hash, created_at) VALUES (?,?,?,?,?)",
                       (user_id, (name or "Hermes").strip()[:60] or "Hermes", token[:len(PREFIX) + 6], _hash(token), time.time()))
    return token, cur.lastrowid


def list_tokens(conn, user_id):
    return all_(conn, "SELECT id, name, prefix, created_at, last_used_at, revoked_at FROM mcp_tokens WHERE user_id = ? "
                      "ORDER BY revoked_at IS NOT NULL, id DESC", user_id)


def revoke(conn, user_id, token_id) -> bool:
    return conn.execute("UPDATE mcp_tokens SET revoked_at = ? WHERE id = ? AND user_id = ? AND revoked_at IS NULL",
                        (time.time(), token_id, user_id)).rowcount > 0


def user_for(core, token: str):
    """The active account of a token, or None (unknown, revoked, inactive account). Notes when it was used."""
    if not token or not token.startswith(PREFIX):
        return None
    with core.db.tx() as conn:
        row = one(conn, "SELECT id, user_id FROM mcp_tokens WHERE token_hash = ? AND revoked_at IS NULL", _hash(token))
        if not row:
            return None
        user = accounts.get(conn, row["user_id"])
        if not user or not user.get("active"):
            return None
        conn.execute("UPDATE mcp_tokens SET last_used_at = ? WHERE id = ?", (time.time(), row["id"]))
    return user


def _tool_def(core, user, tool, t):
    destructive = tools_mod.is_destructive(tool)
    return {"name": tool["name"], "title": tools_mod.label(core, user, tool["name"], t),
            "description": tool["description"] + (" Changes data." if tool["writes"] else " Read-only."),
            "inputSchema": tool["parameters"] or {"type": "object", "properties": {}},
            "annotations": {"readOnlyHint": not tool["writes"], "destructiveHint": destructive,
                            "idempotentHint": not tool["writes"], "openWorldHint": False}}


def _error(mid, code, message):
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def handle(core, user, message):
    """One JSON-RPC message → the answer (None for a notification)."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _error(None, -32600, "Invalid Request")
    mid = message.get("id")
    method = message.get("method")
    params = message.get("params") or {}
    if method is None:                       # a response from the client: nothing to do
        return None
    is_notification = "id" not in message
    if is_notification:
        return None
    t = i18n.Translator(i18n.pick(user, "", core.config.default_lang))
    if method == "initialize":
        wanted = str(params.get("protocolVersion") or "")
        version = wanted if wanted in PROTOCOL_VERSIONS else LATEST
        from ..config import VERSION
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "oustal", "title": "Oustal", "version": VERSION},
            "instructions": (f"Tools to read and change the Oustal data of {user['name']} (tasks, notes, calendar and the other "
                             "apps of the household app), as that person. Get ids with a find/list tool before changing "
                             "anything. Ask the person before deleting or changing many things at once.")}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        tools = tools_mod.tools_for(core, user)
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": [_tool_def(core, user, tl, t) for tl in tools]}}
    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        tool = next((tl for tl in tools_mod.tools_for(core, user) if tl["name"] == name), None)
        if tool is None:
            return _error(mid, -32602, f"Unknown tool: {name}")
        if not isinstance(args, dict):
            return _error(mid, -32602, "arguments must be an object")
        got = tools_mod.run(core, user, tool, args)
        if got["status"] != "done":
            return {"jsonrpc": "2.0", "id": mid, "result": {"isError": True,
                                                            "content": [{"type": "text", "text": got["error"] or "failed"}]}}
        text = json.dumps(got["result"], ensure_ascii=False, default=str)
        result = {"isError": False, "content": [{"type": "text", "text": text}]}
        if isinstance(got["result"], dict):
            result["structuredContent"] = json.loads(text)
        return {"jsonrpc": "2.0", "id": mid, "result": result}
    return _error(mid, -32601, f"Method not found: {method}")
