"""Lot 5.1 — model providers: CRUD and encrypted keys, the three protocol families (OpenAI-compatible, Anthropic,
Gemini) streaming and calling tools against fakes, the queue only for local providers, custom models, defaults, Ollama's
local models, and the migration of the single local server setting of lot 5."""
from __future__ import annotations

import json
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from ai_kit import add_provider, events, kinds, last, post_json, send, setup_ai
from conftest import ADMIN, login, token
from fake_llm import FakeLLM
from oustal.ai import providers
from oustal_sdk.testing import password_for


@pytest.fixture
def fakes():
    made = {}

    def make(protocol="openai", token_=""):
        fake = FakeLLM(protocol=protocol, token=token_).start()
        made[len(made)] = fake
        return fake
    yield make
    for fake in made.values():
        fake.stop()


@pytest.fixture
def house(make_app):
    """Oustal with the apps for the admin and Claire, no provider yet; an admin client."""
    app = make_app()
    core = app.state.core
    admin, claire = setup_ai(core, None)
    c = TestClient(app)
    assert login(c, *ADMIN).status_code == 303
    return type("House", (), {"app": app, "core": core, "client": c, "admin": admin, "claire": claire})


def rows(core):
    with core.db.tx() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM ai_providers ORDER BY id").fetchall()]


def add(client, **form):
    return client.post("/admin/providers", data={"_csrf": token(client), **form}, follow_redirects=False)


# --- CRUD and keys ------------------------------------------------------------------------------------------------------

def test_provider_crud_and_encrypted_key(house, fakes):
    fake = fakes("anthropic", token_="sk-ant-secret-key-1234")
    c, core = house.client, house.core
    page = c.get("/admin?tab=models").text
    assert "data-providers-empty" in page and 'data-dialog="o-add-provider"' in page
    for kind in providers.KINDS:
        assert f'name="kind" value="{kind}"' in page
    # A key is needed for a cloud provider
    r = add(c, kind="anthropic", name="Claude", base_url=fake.url)
    assert r.status_code == 303 and rows(core) == []
    r = add(c, kind="anthropic", name="Claude", base_url=fake.url, api_key="sk-ant-secret-key-1234")
    assert r.status_code == 303 and r.headers["location"].endswith("#provider-1")
    stored = rows(core)[0]
    assert stored["kind"] == "anthropic" and stored["local"] == 0 and stored["enabled"] == 1
    assert "sk-ant-secret-key-1234" not in json.dumps(stored)                    # sealed at rest
    p = providers.all_providers(core)[0]
    assert providers.api_key(core, p) == "sk-ant-secret-key-1234"
    assert [m["id"] for m in p["catalogue"]] == ["claude-haiku-4-5", "claude-sonnet-4-5"]
    page = c.get("/admin?tab=models").text
    assert "sk-ant-secret-key-1234" not in page and "sk-ant…1234" in page
    assert "2 modèles au catalogue" in page and "tous proposés dans la discussion" in page
    assert "Tester la connexion" in page and "Choisir les modèles" in page and "Actualiser les modèles" in page
    # Test, select models, disable, edit, delete
    c.post("/admin/providers/1", data={"_csrf": token(c), "action": "test"})
    assert "Connecté · 2 modèles disponibles." in c.get("/admin?tab=models").text or providers.all_providers(core)[0]["last_error"] == ""
    c.post("/admin/providers/1", data={"_csrf": token(c), "action": "models", "models": ["claude-sonnet-4-5", "not-a-model"]})
    assert providers.all_providers(core)[0]["selected"] == ["claude-sonnet-4-5"]
    assert "1 sélectionné pour la discussion" in c.get("/admin?tab=models").text
    c.post("/admin/providers/1", data={"_csrf": token(c), "action": "toggle"})
    assert providers.all_providers(core)[0]["enabled"] is False
    with core.db.tx() as conn:
        assert providers.choices(core, conn) == []
    c.post("/admin/providers/1", data={"_csrf": token(c), "action": "toggle", "enabled": "1"})
    c.post("/admin/providers/1", data={"_csrf": token(c), "action": "edit", "name": "Anthropic maison", "base_url": fake.url, "api_key": ""})
    p = providers.all_providers(core)[0]
    assert p["name"] == "Anthropic maison" and providers.api_key(core, p) == "sk-ant-secret-key-1234"   # empty keeps the key
    # A member cannot touch providers
    m = TestClient(house.app)
    login(m, "claire", password_for("member"))
    assert m.post("/admin/providers/1", data={"_csrf": token(m), "action": "delete"}).status_code == 403
    r = c.post("/admin/providers/1", data={"_csrf": token(c), "action": "delete"}, follow_redirects=False)
    assert r.status_code == 303, r.text
    assert rows(core) == []


def test_add_provider_rules(house):
    c, core = house.client, house.core
    add(c, kind="openai_compatible", name="", base_url="")
    assert rows(core) == []                                         # an OpenAI-compatible server needs its address
    add(c, kind="martian", api_key="x")
    assert rows(core) == []
    add(c, kind="ollama", base_url="http://127.0.0.1:9/v1")          # no key needed; unreachable is reported, still added
    p = providers.all_providers(core)[0]
    assert p["name"] == "Ollama" and p["local"] and p["last_error"] == "llm.err.unreachable"
    add(c, kind="openai_compatible", base_url="http://127.0.0.1:9/v1")      # "on the home network" unticked: cloud
    assert providers.all_providers(core)[1]["local"] is False
    add(c, kind="mistral", api_key="m-key")
    p = providers.all_providers(core)[2]
    assert p["url"] == "https://api.mistral.ai/v1" and p["base_url"] == ""   # the kind's default address


# --- Protocol families --------------------------------------------------------------------------------------------------

def _chat_and_tool(house, fake, kind, key):
    c, core = house.client, house.core
    add(c, kind=kind, name=kind.title(), base_url=fake.url, api_key=key)
    p = providers.all_providers(core)[-1]
    model = p["catalogue"][0]["id"]
    res, evs = send(c, "Bonjour, ça va ?", model=providers.ref_for(p["id"], model))
    done = last(evs, "done")
    assert done["status"] == "done", evs
    assert f"Réponse de {model}" in done["html"]
    first = fake.raw[-2] if fake.raw[-1]["body"].get("system", "").find("chat titles") >= 0 else fake.raw[-1]
    # A tool call, run as the person, then the answer
    res, evs = send(c, "Crée une tâche : Arroser les tomates", conversation_id=res["conversation_id"])
    tools = [d for k, d in evs if k == "tool"]
    assert any(d["name"] == "tasks__add_tasks" and d["status"] == "done" for d in tools), evs
    assert "la tâche est ajoutée" in last(evs, "done")["html"]
    titles = [t["title"] for t in core.host.run_ai_action(house.admin, "tasks__find_tasks", {})["tasks"]]
    assert "Arroser les tomates" in titles
    return first


def test_openai_compatible_cloud_streams_and_calls_tools(house, fakes):
    fake = fakes("openai", token_="sk-or-cloud-9999")
    _chat_and_tool(house, fake, "openrouter", "sk-or-cloud-9999")
    bodies = [r["body"] for r in fake.raw if r["path"].endswith("/chat/completions")]
    assert all(b["stream"] is True and b.get("max_tokens") for b in bodies)
    assert any(b.get("tools") and b["tools"][0]["type"] == "function" for b in bodies)
    tool_turn = next(b for b in bodies if any(m.get("role") == "tool" for m in b["messages"]))
    assert all("signature" not in tc for m in tool_turn["messages"] for tc in m.get("tool_calls") or [])
    assert all("chat_template_kwargs" not in b for b in bodies)        # only the house's servers get llama.cpp fields


def test_openai_kind_uses_max_completion_tokens(house, fakes):
    fake = fakes("openai", token_="sk-openai")
    add(house.client, kind="openai", base_url=fake.url, api_key="sk-openai")
    send(house.client, "Bonjour")
    body = next(r["body"] for r in fake.raw if r["path"].endswith("/chat/completions"))
    assert "max_completion_tokens" in body and "max_tokens" not in body


def test_anthropic_messages_streaming_and_tools(house, fakes):
    fake = fakes("anthropic", token_="sk-ant-key-0001")
    _chat_and_tool(house, fake, "anthropic", "sk-ant-key-0001")
    posts = [r for r in fake.raw if r["path"].endswith("/messages")]
    assert all(r["headers"].get("x-api-key") == "sk-ant-key-0001" and r["headers"].get("anthropic-version") == "2023-06-01"
               for r in posts)
    assert all(r["body"]["stream"] is True and r["body"]["max_tokens"] > 0 for r in posts)
    chat = next(r["body"] for r in posts if r["body"].get("tools"))
    assert chat["system"].startswith("You are the assistant of Oustal")
    assert all(m["role"] in ("user", "assistant") for m in chat["messages"])
    assert {"name", "description", "input_schema"} <= set(chat["tools"][0])
    follow = next(r["body"] for r in posts if any(isinstance(m["content"], list) and any(b.get("type") == "tool_result"
                                                                                            for b in m["content"]) for m in r["body"]["messages"]))
    uses = [b for m in follow["messages"] if m["role"] == "assistant" for b in m["content"] if b["type"] == "tool_use"]
    results = [b for m in follow["messages"] if m["role"] == "user" for b in m["content"] if b["type"] == "tool_result"]
    assert uses and results and results[0]["tool_use_id"] == uses[0]["id"]
    assert uses[0]["input"] == {"tasks": [{"title": "Arroser les tomates"}]}
    with house.core.db.tx() as conn:
        usage = conn.execute("SELECT SUM(prompt_tokens), SUM(completion_tokens) FROM ai_usage").fetchone()
    assert usage[0] >= 42 and usage[1] >= 7


def test_gemini_streaming_tools_and_thought_signature(house, fakes):
    fake = fakes("gemini", token_="AIza-test-key")
    _chat_and_tool(house, fake, "gemini", "AIza-test-key")
    posts = [r for r in fake.raw if ":streamGenerateContent" in r["path"]]
    assert all(r["headers"].get("x-goog-api-key") == "AIza-test-key" and "alt=sse" in r["path"] for r in posts)
    chat = next(r["body"] for r in posts if r["body"].get("tools"))
    assert chat["systemInstruction"]["parts"][0]["text"].startswith("You are the assistant of Oustal")
    decl = chat["tools"][0]["functionDeclarations"][0]
    assert {"name", "description", "parameters"} <= set(decl)
    follow = next(r["body"] for r in posts if any(p.get("functionResponse") for c in r["body"]["contents"] for p in c["parts"]))
    call = next(p for c in follow["contents"] if c["role"] == "model" for p in c["parts"] if p.get("functionCall"))
    answer = next(p for c in follow["contents"] if c["role"] == "user" for p in c["parts"] if p.get("functionResponse"))
    assert call["thoughtSignature"] == "sig-0"                       # sent back with the call
    assert answer["functionResponse"]["name"] == "tasks__add_tasks" and isinstance(answer["functionResponse"]["response"], dict)
    assert [c["role"] for c in follow["contents"]][-2:] == ["model", "user"]
    # A title (small job) turns thinking off
    titles = [r["body"] for r in posts if "chat titles" in json.dumps(r["body"].get("systemInstruction", {}))]
    assert titles and titles[0]["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 0}


def test_gemini_schema_is_cut_down():
    from oustal.ai.protocols import gemini_schema
    s = gemini_schema({"type": "object", "additionalProperties": False, "$schema": "x",
                       "properties": {"a": {"type": ["string", "null"], "default": "x"}, "b": {"type": "array"}}})
    assert s == {"type": "object", "properties": {"a": {"type": "string", "nullable": True}, "b": {"type": "array", "items": {"type": "string"}}}}


def test_anthropic_overloaded_and_auth_errors(house, fakes):
    fake = fakes("anthropic", token_="good")
    add(house.client, kind="anthropic", base_url=fake.url, api_key="good")
    with house.core.db.tx() as conn:
        providers.update(house.core, conn, 1, api_key="bad")
    _, evs = send(house.client, "Bonjour")
    assert last(evs, "done")["status"] == "error" and "refuse la clé" in last(evs, "fail")["message"]


# --- The queue is for local providers only ---------------------------------------------------------------------------

def test_queue_only_for_local_providers(house, fakes):
    local, cloud = fakes("openai"), fakes("anthropic", token_="k")
    core = house.core
    lp = add_provider(core, local.url)                              # "Compatible OpenAI", local
    add(house.client, kind="anthropic", base_url=cloud.url, api_key="k")
    cp = providers.all_providers(core)[1]["id"]
    core.ai.queue_timeout = 1.0
    blocker = core.ai.queue_for(local.url).ticket("blocker")
    blocker.wait(1)
    try:
        assert core.ai.queue is core.ai.queue_for(local.url)
        res, evs = send(house.client, "Bonjour le cloud", model=f"p{cp}:claude-haiku-4-5")
        assert last(evs, "done")["status"] == "done"                # not blocked by the house's queue
        assert "queue" not in [k for k, d in evs if d.get("position", 0) > 0]
        res, evs = send(house.client, "Bonjour la maison", model=f"p{lp}:gemma-4-26b-a4b")
        assert last(evs, "done")["status"] == "error"               # waited for the house's server, gave up
        assert any(k == "queue" and d.get("position") == 1 for k, d in evs)
    finally:
        blocker.release()
    assert core.ai.queue_for(cloud.url).status()["served"] == 0
    # Two local providers have two queues
    other = fakes("openai")
    add_provider(core, other.url, name="Autre")
    assert core.ai.queue_for(other.url) is not core.ai.queue_for(local.url)


def test_cloud_concurrency_is_limited(house, fakes):
    cloud = fakes("openai", token_="k")
    cloud.delay = 0.3
    add(house.client, kind="deepseek", base_url=cloud.url, api_key="k")
    target = house.core.ai.resolve(house.admin, "")
    assert not target.local
    results = []

    def one():
        results.append(house.core.ai.complete(house.admin, "Bonjour", timeout=20))
    threads = [threading.Thread(target=one) for _ in range(providers.CLOUD_CONCURRENCY + 2)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert len(results) == providers.CLOUD_CONCURRENCY + 2
    assert 1 < cloud.max_active <= providers.CLOUD_CONCURRENCY


# --- Defaults, custom models, selector ------------------------------------------------------------------------------------

def test_defaults_small_model_and_tasks_default(house, fakes):
    fake = fakes("openai")
    pid = add_provider(house.core, fake.url)
    c = house.client
    page = c.get("/admin?tab=models&sub=defaults").text
    assert 'name="chat"' in page and 'name="small"' in page and 'name="tasks"' in page and "embedding" not in page.lower()
    c.post("/admin/models/defaults", data={"_csrf": token(c), "chat": f"p{pid}:qwen3.8-27b", "small": f"p{pid}:qwen3.8-flash-next",
                                           "tasks": f"p{pid}:gemma-4-26b-a4b"})
    res, evs = send(c, "Bonjour")
    assert "Réponse de qwen3.8-27b" in last(evs, "done")["html"]                 # household chat default
    title_req = next(b for b in fake.requests if "chat titles" in json.dumps(b["messages"]))
    assert title_req["model"] == "qwen3.8-flash-next"                           # small jobs
    assert title_req.get("chat_template_kwargs") == {"enable_thinking": False}  # a house server: no thinking
    form = c.get("/ai-task").text
    assert f'<option value="p{pid}:gemma-4-26b-a4b" selected>' in form            # AI tasks default
    # A person's own default still wins for the chat
    c.post("/account/preferences", data={"_csrf": token(c), "lang": "", "theme": "system", "default_model": f"p{pid}:gemma-4-26b-a4b"})
    res, evs = send(c, "Encore")
    assert "Réponse de gemma-4-26b-a4b" in last(evs, "done")["html"]


def test_custom_model_adds_its_instructions(house, fakes):
    fake = fakes("openai")
    pid = add_provider(house.core, fake.url, name="Maison")
    c = house.client
    assert "data-custom-empty" in c.get("/admin?tab=models&sub=custom").text
    r = c.post("/admin/custom-models", data={"_csrf": token(c), "name": "Cuisinier", "description": "Recettes",
                                             "base": f"p{pid}:qwen3.8-27b", "system_prompt": "Tu proposes des recettes de saison."},
               follow_redirects=False)
    assert r.status_code == 303
    c.post("/admin/custom-models", data={"_csrf": token(c), "name": "cuisinier", "base": f"p{pid}:qwen3.8-27b"})
    c.post("/admin/custom-models", data={"_csrf": token(c), "name": "Bidon", "base": "p9:nope"})
    with house.core.db.tx() as conn:
        assert [cm["name"] for cm in providers.custom_models(conn)] == ["Cuisinier"]
    chat = c.get("/chat").text
    assert 'data-model-value="c1"' in chat and 'data-model-group="custom"' in chat and "Modèles personnalisés" in chat
    assert chat.index('data-model-group="p1"') < chat.index('data-model-group="custom"')
    res, evs = send(c, "Une idée de dîner ?", model="c1")
    body = next(b for b in reversed(fake.requests) if "chat titles" not in json.dumps(b["messages"]))
    assert body["model"] == "qwen3.8-27b" and "Tu proposes des recettes de saison." in body["messages"][0]["content"]
    assert "Cuisinier" in last(evs, "done")["html"]                              # the answer names the custom model
    # The base model unselected: the custom model is no longer offered
    with house.core.db.tx() as conn:
        providers.update(house.core, conn, pid, selected=["gemma-4-26b-a4b"])
        assert "c1" not in [x["value"] for x in providers.choices(house.core, conn)]
    assert "Modèle de base indisponible" in c.get("/admin?tab=models&sub=custom").text
    c.post("/admin/custom-models/1", data={"_csrf": token(c), "action": "delete"})
    with house.core.db.tx() as conn:
        assert providers.custom_models(conn) == []


def test_chat_selector_groups_models_by_provider(house, fakes):
    a, b = fakes("openai"), fakes("anthropic", token_="k")
    add_provider(house.core, a.url, name="Maison")
    add(house.client, kind="anthropic", name="Claude", base_url=b.url, api_key="k")
    page = house.client.get("/chat").text
    assert page.index('data-model-group="p1">Maison<') < page.index('data-model-group="p2">Claude<')
    assert 'data-model-value="p2:claude-sonnet-4-5"' in page and "Claude Sonnet 4 5" in page


# --- Local models (Ollama) --------------------------------------------------------------------------------------------

def test_ollama_local_models(house):
    calls = []

    def handler(request):
        calls.append((request.method, request.url.path, request.content.decode() if request.content else ""))
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "qwen3:8b"}]})
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3:8b", "size": 5_200_000_000,
                                                         "details": {"parameter_size": "8.2B", "quantization_level": "Q4_K_M"}}]})
        if request.url.path == "/api/delete":
            return httpx.Response(200)
        if request.url.path == "/api/pull":
            lines = [{"status": "pulling manifest"}, {"status": "downloading", "total": 100, "completed": 50},
                     {"status": "success"}]
            return httpx.Response(200, content="\n".join(json.dumps(x) for x in lines).encode())
        return httpx.Response(404)
    core, c = house.core, house.client
    assert "data-local-empty" in c.get("/admin?tab=models&sub=local").text
    core.http_transport = httpx.MockTransport(handler)
    add(c, kind="ollama", base_url="http://ollama.lan:11434/v1")
    page = c.get("/admin?tab=models&sub=local").text
    assert 'data-local-model="qwen3:8b"' in page and "8.2B · Q4_K_M · 5.2 Go" in page
    c.post("/admin/local-models/1", data={"_csrf": token(c), "action": "pull", "name": "llama3.2:3b"})
    assert ("POST", "/api/pull", '{"model":"llama3.2:3b","stream":true}') in calls
    assert core.ai.pulls.get(1)[0]["done"] and core.ai.pulls.get(1)[0]["status"] == "success"
    c.post("/admin/local-models/1", data={"_csrf": token(c), "action": "pull", "name": "../etc; rm"})
    assert not any("rm" in body for _, _, body in calls)
    c.post("/admin/local-models/1", data={"_csrf": token(c), "action": "delete", "name": "qwen3:8b"})
    assert ("DELETE", "/api/delete", '{"model":"qwen3:8b"}') in calls
    # Another local server: explained, not managed here
    add(c, kind="openai_compatible", base_url="http://llama.lan:8080/v1", local="1")
    with core.db.tx() as conn:
        conn.execute("DELETE FROM ai_providers WHERE kind = 'ollama'")
    page = c.get("/admin?tab=models&sub=local").text
    assert "data-local-empty" in page and "llama.cpp, vLLM et LM Studio" in page


# --- Migration of lot 5's single server -------------------------------------------------------------------------------

def test_migration_of_the_single_local_server(make_app, tmp_path):
    from oustal import db as dbmod
    from oustal.config import Config
    from oustal.security import Sealer
    data = tmp_path / "old"
    app = make_app(data=data)
    core = app.state.core
    admin = setup_ai(core, None, apps=())[0]
    sealed = core.sealer.seal("old-key")
    with core.db.tx() as conn:
        conn.execute("DELETE FROM settings WHERE key IN ('llm_migrated', 'ai_defaults')")
        dbmod.set_setting(conn, "llm", {"base_url": "http://192.168.1.20:8080/v1", "api_key": sealed,
                                        "catalogue": ["gemma-4-26b-a4b", "qwen3.8-27b"], "enabled": ["qwen3.8-27b"],
                                        "default_model": "qwen3.8-27b", "checked_at": 12.0, "last_error": ""})
        conn.execute("UPDATE users SET settings = ? WHERE id = ?", (json.dumps({"default_model": "qwen3.8-27b"}), admin["id"]))
        conn.execute("INSERT INTO conversations(user_id, kind, model, created_at, updated_at) VALUES (?, 'chat', 'qwen3.8-27b', 1, 1)",
                     (admin["id"],))
        conn.execute("INSERT INTO conversations(user_id, kind, model, created_at, updated_at) VALUES (?, 'chat', 'hermes', 1, 1)",
                     (admin["id"],))
        conn.execute("INSERT INTO ai_tasks(user_id, title, prompt, model, created_at, updated_at) VALUES (?, 't', 'p', 'gemma-4-26b-a4b', 1, 1)",
                     (admin["id"],))
    app.state.core.close()
    app2 = make_app(data=data)                                        # a restart runs the migration
    core2 = app2.state.core
    p = providers.all_providers(core2)
    assert len(p) == 1
    p = p[0]
    assert (p["kind"], p["name"], p["url"], p["local"], p["enabled"]) == ("openai_compatible", "Serveur local", "http://192.168.1.20:8080/v1", True, True)
    assert providers.api_key(core2, p) == "old-key" and p["selected"] == ["qwen3.8-27b"] and p["checked_at"] == 12.0
    with core2.db.tx() as conn:
        assert providers.defaults(conn)["chat"] == "p1:qwen3.8-27b"
        assert json.loads(conn.execute("SELECT settings FROM users WHERE id = ?", (admin["id"],)).fetchone()[0])["default_model"] == "p1:qwen3.8-27b"
        assert [r[0] for r in conn.execute("SELECT model FROM conversations ORDER BY id")] == ["p1:qwen3.8-27b", "hermes"]
        assert conn.execute("SELECT model FROM ai_tasks").fetchone()[0] == "p1:gemma-4-26b-a4b"
    app2.state.core.close()
    app3 = make_app(data=data)                                        # once only
    assert len(providers.all_providers(app3.state.core)) == 1


def test_bare_model_ids_still_resolve(house, fakes):
    fake = fakes("openai")
    add_provider(house.core, fake.url)
    with house.core.db.tx() as conn:
        assert providers.canonical(house.core, conn, "qwen3.8-27b") == "p1:qwen3.8-27b"
        assert providers.canonical(house.core, conn, "unknown") == "unknown"
        assert providers.parse_ref("p3:llama3.1:8b") == ("provider", 3, "llama3.1:8b")
        assert providers.parse_ref("p2:anthropic/claude-sonnet-4.5") == ("provider", 2, "anthropic/claude-sonnet-4.5")
    res, evs = send(house.client, "Bonjour", model="qwen3.8-27b")         # an older client sending a bare id
    assert "Réponse de qwen3.8-27b" in last(evs, "done")["html"]
