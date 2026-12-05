"""Lot 5: Oustal's MCP server for Hermes, through the protocol with the official client library (initialize,
tools/list, tools/call, authentication, revocation, last use), and "Mon Hermes" in the chat against a fake Hermes."""
from __future__ import annotations

import asyncio
import json
import socket
import threading
import time

import pytest
import uvicorn

from ai_kit import ai, events, hermes_server, kinds, last, llm_server, post_json, send  # noqa: F401
from conftest import token
from oustal.ai import mcp as mcp_mod


@pytest.fixture
def live(ai):
    """The same Oustal served on a real port (the MCP client speaks HTTP over a socket)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(ai.app, host="127.0.0.1", port=port, log_level="warning", lifespan="off"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    ai.url = f"http://127.0.0.1:{port}"
    yield ai
    server.should_exit = True
    th.join(5)


def new_token(client, name="Hermes"):
    r = client.post("/account/mcp", data={"_csrf": token(client), "action": "create", "name": name}, follow_redirects=False)
    assert r.status_code == 303
    page = client.get("/account").text
    import re
    m = re.search(r'data-new-token>(oustal_mcp_[\w-]+)<', page)
    assert m, "the new token is shown once on the account page"
    assert "oustal_mcp_" not in client.get("/account").text.split("data-mcp-tokens")[0].split("data-mcp-url")[1]  # shown once
    return m.group(1)


async def _session(url, tok, fn):
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {tok}"}, timeout=10) as http:
        async with streamable_http_client(url + "/mcp", http_client=http) as (read, write):
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                return await fn(session, init)


def run(url, tok, fn):
    return asyncio.run(_session(url, tok, fn))


def test_mcp_with_the_official_client(live):
    ai = live
    tok = new_token(ai.client)
    ai.core.host.run_ai_action(ai.admin, "tasks__add_tasks", {"tasks": [{"title": "Réparer le vélo"}]})

    async def scenario(session, init):
        assert init.server_info.name == "oustal"
        listed = await session.list_tools()
        names = {t.name for t in listed.tools}
        assert {"tasks__add_tasks", "tasks__find_tasks", "notes__create_note", "calendar__list_events"} <= names
        delete = next(t for t in listed.tools if t.name == "tasks__delete_tasks")
        assert delete.annotations.destructive_hint is True and delete.annotations.read_only_hint is False
        find = next(t for t in listed.tools if t.name == "tasks__find_tasks")
        assert find.annotations.read_only_hint is True and find.input_schema["type"] == "object"
        found = await session.call_tool("tasks__find_tasks", {"query": "vélo"})
        assert not found.is_error
        data = json.loads(found.content[0].text)
        assert [t["title"] for t in data["tasks"]] == ["Réparer le vélo"]
        added = await session.call_tool("tasks__add_tasks", {"tasks": [{"title": "Écrit par Hermes"}]})
        assert not added.is_error
        bad = await session.call_tool("tasks__add_tasks", {"nope": 1})
        assert bad.is_error
        missing = await session.call_tool("tasks__update_task", {"id": 999999, "title": "x"})
        assert missing.is_error
        return True
    assert run(ai.url, tok, scenario)
    titles = [t["title"] for t in ai.core.host.run_ai_action(ai.admin, "tasks__find_tasks", {})["tasks"]]
    assert "Écrit par Hermes" in titles
    page = ai.client.get("/account").text
    assert "utilisé" in page                                         # last use is shown


def test_mcp_auth_and_revocation(live):
    import httpx
    ai = live
    url = ai.url + "/mcp"
    init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                                                          "clientInfo": {"name": "t", "version": "1"}}}
    assert httpx.post(url, json=init).status_code == 401
    assert httpx.post(url, json=init, headers={"Authorization": "Bearer oustal_mcp_wrong"}).status_code == 401
    assert httpx.post(url, json=init, headers={"Authorization": "Bearer something"}).status_code == 401
    tok = new_token(ai.client)
    h = {"Authorization": f"Bearer {tok}"}
    r = httpx.post(url, json=init, headers=h)
    assert r.status_code == 200 and r.json()["result"]["protocolVersion"] == "2025-06-18"
    assert r.headers["mcp-protocol-version"] == "2025-06-18"
    assert httpx.post(url, json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=h).status_code == 202
    assert httpx.get(url, headers=h).status_code == 405
    r = httpx.post(url, json={"jsonrpc": "2.0", "id": 2, "method": "nope"}, headers=h)
    assert r.json()["error"]["code"] == -32601
    batch = httpx.post(url, json=[{"jsonrpc": "2.0", "id": 3, "method": "ping"}, {"jsonrpc": "2.0", "id": 4, "method": "tools/list"}], headers=h)
    assert [a["id"] for a in batch.json()] == [3, 4]
    assert httpx.post(url, content=b"{not json", headers=h).status_code == 400
    # Revoked: refused at once, also by the official client.
    with ai.core.db.tx() as conn:
        tid = mcp_mod.list_tokens(conn, ai.admin["id"])[0]["id"]
    r = ai.client.post("/account/mcp", data={"_csrf": token(ai.client), "action": f"revoke:{tid}"}, follow_redirects=False)
    assert r.status_code == 303
    assert httpx.post(url, json=init, headers=h).status_code == 401
    with pytest.raises(Exception):
        run(ai.url, tok, lambda s, i: asyncio.sleep(0))
    # Someone else cannot revoke your token.
    other = new_token(ai.client, "second")
    with ai.core.db.tx() as conn:
        tid2 = [t for t in mcp_mod.list_tokens(conn, ai.admin["id"]) if not t["revoked_at"]][0]["id"]
    r = ai.member.post("/account/mcp", data={"_csrf": token(ai.member), "action": f"revoke:{tid2}"}, follow_redirects=False)
    assert r.status_code == 404
    assert httpx.post(url, json=init, headers={"Authorization": f"Bearer {other}"}).status_code == 200
    # A deactivated account's tokens stop working.
    from oustal import accounts
    with ai.core.db.tx() as conn:
        accounts.update(conn, ai.admin["id"], active=0)
    assert httpx.post(url, json=init, headers={"Authorization": f"Bearer {other}"}).status_code == 401


def test_mcp_tools_are_the_owners_only(live):
    import httpx
    ai = live
    louis = ai.core.host.run_ai_action(ai.admin, "tasks__add_tasks", {"tasks": [{"title": "Secret de Louis"}]})["added"][0]["id"]
    tok = new_token(ai.member)                                        # Claire's token
    h = {"Authorization": f"Bearer {tok}"}

    def call(name, args):
        r = httpx.post(ai.url + "/mcp", json={"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": name, "arguments": args}}, headers=h)
        return r.json()["result"]
    assert "Secret" not in json.dumps(call("tasks__find_tasks", {"query": "Secret"}))
    assert call("tasks__update_task", {"id": louis, "title": "pirate"})["isError"]
    assert call("tasks__delete_tasks", {"ids": [louis]})["isError"]
    assert call("tasks__complete_tasks", {"ids": [louis]})["isError"]
    assert [t["title"] for t in ai.core.host.run_ai_action(ai.admin, "tasks__find_tasks", {})["tasks"]] == ["Secret de Louis"]
    # A tool of an app not on Claire's page does not exist for her.
    from oustal.appsys.store import add_for_user  # noqa: F401
    with ai.core.db.tx() as conn:
        conn.execute("DELETE FROM user_apps WHERE user_id = ? AND app_id = 'notes'", (ai.claire["id"],))
    r = httpx.post(ai.url + "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=h).json()
    assert not any(t["name"].startswith("notes__") for t in r["result"]["tools"])
    r = httpx.post(ai.url + "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "notes__find_notes", "arguments": {}}}, headers=h).json()
    assert r["error"]["code"] == -32602


# --- Mon Hermes ----------------------------------------------------------------------------------------------------------

def test_hermes_admin_settings_and_chat(ai, hermes_server):
    # The administrator sets Claire's Hermes (address + token, decision 6).
    page = ai.client.get("/admin?tab=hermes").text
    r = ai.client.post(f"/admin/hermes/{ai.claire['id']}", data={"_csrf": token(ai.client), "url": hermes_server.url,
                                                                 "token": "hermes-secret", "action": "test"}, follow_redirects=False)
    assert r.status_code == 303 and "hermes" in page.lower()
    assert ai.member.get("/chat").text.count('data-model-value="hermes"') == 1
    assert 'data-model-value="hermes"' not in ai.client.get("/chat").text     # Louis has none
    res, evs = send(ai.member, "Liste mes tâches", model="hermes")
    done = last(evs, "done")
    assert done["status"] == "done" and "Hermes ici" in done["html"]
    tools = [d for k, d in evs if k == "tool"]
    assert tools and tools[-1]["label"].startswith("Hermes") and tools[-1]["status"] == "done"
    req = hermes_server.requests[-1]
    assert "tools" not in req                                             # Hermes uses its own tools (MCP)
    assert req["messages"][0]["role"] == "system" and req["messages"][-1]["content"] == "Liste mes tâches"
    # Hermes is not queued with the local model; nothing went to the local server for that chat.
    assert all(r.get("model") != "hermes-agent" for r in ai.fake.requests)
    # Wrong token: a clear error.
    hermes_server.token = "changed"
    _, evs = send(ai.member, "Encore", conversation_id=res["conversation_id"])
    assert last(evs, "done")["status"] == "error"
    # Louis cannot pick Hermes.
    r = post_json(ai.client, "/api/chat/send", {"text": "x", "model": "hermes"})
    evs = events(ai.client, r.json()["turn_id"])
    assert "Réponse de gemma" in last(evs, "done")["html"]
