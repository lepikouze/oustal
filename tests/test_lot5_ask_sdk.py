"""Lot 5: Ask AI from a page or an app (its context, its thread, hand-off to a chat), SDK 1.5 (ctx.ai through the
queue, AIAction.destructive / undo, ai_context), the pending items of earlier lots (Notes "Suggest a title", Tasks
"Plan my day", the palette's Date filter and chat commands, the Calendar's first hour label), and the page rules
(strict CSP: no inline script or style)."""
from __future__ import annotations

import json
import os
import re

import pytest

import oustal_sdk
from ai_kit import ai, events, last, llm_server, post_json, send  # noqa: F401
from conftest import ROOT, token


def test_sdk_1_5():
    assert tuple(int(x) for x in oustal_sdk.API_VERSION.split(".")) >= (1, 5, 0)            # 1.6.0 since lot 5.1 (additive)
    assert "AIError" in oustal_sdk.__all__
    a = oustal_sdk.AIAction(name="x", description="d", run=lambda ctx: 1, destructive=True, undo=lambda ctx, a, r: None)
    assert a.destructive and a.undo
    assert oustal_sdk.AppSpec().ai_context is None
    from oustal.appsys import manifest
    for app in ("tasks", "notes", "calendar"):
        assert manifest.load(ROOT / "apps" / app).core_api in (">=1.5,<2", ">=1.6,<2", ">=1.7,<2", ">=1.10,<2", ">=1.11,<2")   # 1.10: Ask AI prompts (0.5.6); 1.11: @container main (0.5.7)


def test_ask_ai_from_a_note(ai):
    note = ai.core.host.run_ai_action(ai.admin, "notes__create_note", {"title": "Vacances", "text": "Réserver le gîte en Ardèche"})
    page = ai.client.get(f"/apps/notes/n/{note['id']}").text
    assert 'data-askai' in page and 'data-scope="app:notes"' in page and "Demander à Notes" in page
    r = post_json(ai.client, "/api/ask", {"scope": "app:notes", "text": "De quoi parle cette note ?", "path": f"/apps/notes/n/{note['id']}", "title": "Vacances"})
    assert r.status_code == 200
    evs = events(ai.client, r.json()["turn_id"])
    assert last(evs, "done")["status"] == "done"
    system = [rq for rq in ai.fake.requests if "looking at" in rq["messages"][0]["content"]][-1]["messages"][0]["content"]
    assert "Réserver le gîte en Ardèche" in system and "app Notes (notes)" in system
    # The thread of the place comes back, it is not in the sidebar, and it can continue as a chat.
    thread = ai.client.get("/api/ask?scope=app:notes").json()
    assert thread["conversation_id"] and "De quoi parle cette note" in thread["html"]
    assert f'/chat/{thread["conversation_id"]}"' not in ai.client.get("/today").text
    r = post_json(ai.client, f"/api/chat/{thread['conversation_id']}/to-chat")
    assert r.json()["url"] == f"/chat/{thread['conversation_id']}"
    assert f'href="/chat/{thread["conversation_id"]}"' in ai.client.get("/today").text
    assert ai.client.get("/api/ask?scope=app:notes").json()["conversation_id"] is None
    # "New conversation" forgets the place's thread.
    r = post_json(ai.client, "/api/ask", {"scope": "page:today", "text": "Bonjour", "path": "/today"})
    events(ai.client, r.json()["turn_id"])
    assert post_json(ai.client, "/api/ask?scope=page:today", method="DELETE").status_code == 200
    assert ai.client.get("/api/ask?scope=page:today").json()["conversation_id"] is None
    # Bad scopes and apps someone does not have are refused.
    assert post_json(ai.client, "/api/ask", {"scope": "app:../x", "text": "x"}).status_code == 422
    assert post_json(ai.client, "/api/ask", {"scope": "app:hello", "text": "x"}).status_code == 404
    # Ask AI uses the same tools (here it creates a task from the Tasks app).
    r = post_json(ai.client, "/api/ask", {"scope": "app:tasks", "text": "Crée une tâche : Arroser les plantes", "path": "/apps/tasks/"})
    evs = events(ai.client, r.json()["turn_id"])
    assert any(d["name"] == "tasks__add_tasks" and d["status"] == "done" for k, d in evs if k == "tool")


def test_ask_ai_is_on_every_page(ai):
    for url in ("/today", "/apps", "/ai-task", "/apps/tasks/", "/apps/calendar/", "/notifications"):
        page = ai.client.get(url).text
        assert 'data-askai' in page and 'id="o-askai"' in page, url
    assert 'data-askai' not in ai.client.get("/chat").text.split('id="o-askai"')[0].split("</header>")[0]


def test_ctx_ai_goes_through_the_queue(ai):
    with ai.core.host.context("notes", ai.admin) as ctx:
        assert ctx.ai_available()
        ai.fake.script.append({"chunks": ["  Une idée  "]})
        assert ctx.ai("Dis une idée", system="Sois bref") == "Une idée"
        assert ai.fake.requests[-1]["messages"][0] == {"role": "system", "content": "Sois bref"}
        assert ai.core.ai.queue.status()["served"] >= 1
        blocker = ai.core.ai.queue.ticket("blocker")
        blocker.wait(1)
        try:
            with pytest.raises(oustal_sdk.AIError):
                ctx.ai("x", timeout=0.3)
        finally:
            blocker.release()
    from oustal.ai import providers
    with ai.core.db.tx() as conn:
        providers.update(ai.core, conn, 1, enabled=False)
    with ai.core.host.context("notes", ai.admin) as ctx:
        assert not ctx.ai_available()
        with pytest.raises(oustal_sdk.AIError):
            ctx.ai("x")


def test_notes_suggest_a_title(ai):
    note = ai.core.host.run_ai_action(ai.admin, "notes__create_note", {"text": "Lait, œufs, farine pour les crêpes de dimanche"})
    page = ai.client.get(f"/apps/notes/n/{note['id']}").text
    assert "data-ed-suggest" in page and 'id="nt-title-dlg"' in page
    ai.fake.script.append({"chunks": ["« Crêpes du dimanche. »"]})
    r = post_json(ai.client, f"/apps/notes/n/{note['id']}/suggest-title")
    assert r.status_code == 200 and r.json()["title"] == "Crêpes du dimanche"
    assert "crêpes" in ai.fake.requests[-1]["messages"][-1]["content"]
    ai.fake.script.append({"status": 500})
    r = post_json(ai.client, f"/apps/notes/n/{note['id']}/suggest-title")
    assert r.status_code == 503 and r.json()["error"]
    assert post_json(ai.member, f"/apps/notes/n/{note['id']}/suggest-title").status_code == 404
    from oustal.ai import providers
    with ai.core.db.tx() as conn:
        providers.update(ai.core, conn, 1, enabled=False)
    assert "data-ed-suggest" not in ai.client.get(f"/apps/notes/n/{note['id']}").text


def test_tasks_plan_my_day(ai):
    """0.5.6 (Tasks 1.5.0): "Planifier ma journée" left the Today page for the Ask AI panel, whatever the number of
    tasks: it is the first prompt of Tasks' Today and sends the full request."""
    run = ai.core.host.run_ai_action
    from datetime import datetime
    from oustal.web import user_tz
    today = datetime.now(user_tz(ai.admin)).strftime("%Y-%m-%d")         # the person's day (Paris), as Tasks counts it
    run(ai.admin, "tasks__add_tasks", {"tasks": [{"title": t, "due": today} for t in ("Un", "Deux", "Trois")]})
    page = ai.client.get("/apps/tasks/").text
    assert "data-plan-day" not in page
    first = ai.client.get("/api/ask/prompts", params={"scope": "app:tasks", "path": "/apps/tasks/"}).json()["prompts"][0]
    assert first["label"] == "Planifier ma journée" and "mets les tâches du jour" in first["text"] and not first["fill"]
    assert 'data-text="Planifie ma journée : mets les tâches du jour' in page                    # drawn in the panel


def test_palette_chats_commands_and_date_filter(ai):
    res, _ = send(ai.client, "Recette de la tarte aux pommes")
    cid = res["conversation_id"]
    data = ai.client.get("/api/palette?q=tarte").json()
    chats = next(s for s in data["sections"] if s["id"] == "chats")
    assert chats["rows"][0]["link"] == f"/chat/{cid}" and "tarte aux pommes" in chats["rows"][0]["detail"]
    # "demande …" / "ask …" opens a new chat with the question; "New chat" and "Ask AI…" are Create entries.
    do = ai.client.get("/api/palette?q=demande quel temps fait-il").json()["sections"][0]
    assert do["id"] == "do" and do["rows"][0]["link"].startswith("/chat?q=quel%20temps")
    assert ai.client.get("/api/palette?q=ask what is up").json()["sections"][0]["rows"][0]["link"] == "/chat?q=what%20is%20up"
    create = next(s for s in ai.client.get("/api/palette?q=discussion").json()["sections"] if s["id"] == "create")
    assert create["rows"][-1]["title"] == "Nouvelle discussion" and create["rows"][-1]["link"] == "/chat"
    create = next(s for s in ai.client.get("/api/palette?q=demander").json()["sections"] if s["id"] == "create")
    assert create["rows"][-1]["title"] == "Demander à l'IA…" and create["rows"][-1]["prefill"] == "demande "
    page = ai.client.get("/chat?q=quel%20temps").text
    assert 'data-ask="quel temps"' in page
    # Date filter: chats only, browsed by period without words.
    d = ai.client.get("/api/palette?when=today").json()
    assert d["dated"] and d["sections"][0]["rows"][0]["link"] == f"/chat/{cid}"
    assert ai.client.get("/api/palette?when=yesterday").json()["sections"] == []
    assert ai.client.get("/api/palette?when=7d&q=pommes").json()["count"] == 1
    assert ai.client.get("/api/palette?when=7d&q=poires").json()["count"] == 0
    # The person's day, in their time zone (Europe/Paris), not the test machine's: between 23:00 and 00:00 UTC the
    # dates differ (this compared with the UTC date and failed every evening).
    from datetime import datetime
    from oustal.web import user_tz
    today = datetime.now(user_tz(ai.admin)).strftime("%Y-%m-%d")
    assert ai.client.get(f"/api/palette?when=custom&frm={today}&to={today}").json()["count"] == 1
    assert ai.client.get("/api/palette?when=custom&frm=2020-01-01&to=2020-01-31").json()["count"] == 0
    assert ai.member.get("/api/palette?when=today").json()["count"] == 0
    assert 'data-pal-date' in ai.client.get("/today").text


def test_calendar_first_hour_label_has_room():
    css = (ROOT / "apps" / "calendar" / "static" / "calendar.css").read_text()
    rule = re.search(r"\.cal-tg-body \{ grid-template-rows[^}]*\}", css).group(0)
    assert "padding-top: 8px" in rule
    assert re.search(r"\.cal-tg-hour \{[^}]*translateY\(-7px\)", css)


def test_new_pages_follow_the_strict_csp(ai):
    res, _ = send(ai.client, "Un tableau stp")
    for url in ("/chat", f"/chat/{res['conversation_id']}", "/ai-task", "/ai-task?tab=commands", "/ai-task?tab=prompts",
                "/ai-task?tab=history", "/account", "/admin?tab=usage", "/admin?tab=models", "/today"):
        r = ai.client.get(url)
        assert r.status_code == 200, url
        assert "script-src 'self'" in r.headers["content-security-policy"]
        body = r.text
        assert not re.search(r"<script(?![^>]*\bsrc=)", body), url          # no inline script
        assert not re.search(r"\sstyle=", body), url                          # no inline style
        assert not re.search(r"\son[a-z]+=", body), url                       # no inline handler
    for name in ("chat_message.html", "chat_templates.html", "askai.html", "composer.html", "aitask_forms.html"):
        text = (ROOT / "oustal" / "templates" / "partials" / name).read_text()
        assert "style=" not in text and "<script" not in text


@pytest.mark.skipif(not os.environ.get("OUSTAL_REAL_LLM"), reason="opt-in: OUSTAL_REAL_LLM=http://host:port/v1")
def test_real_model_server_smoke(make_app):
    """One short request to the real local inference server (shared: kept tiny). Set OUSTAL_REAL_LLM to its /v1 URL."""
    from fastapi.testclient import TestClient
    from ai_kit import add_provider, setup_ai
    from conftest import ADMIN, admin_user, login
    from oustal.ai import providers
    app = make_app()
    core = app.state.core
    setup_ai(core, None, apps=("tasks",))
    pid = add_provider(core, os.environ["OUSTAL_REAL_LLM"].rstrip("/"))
    ids = [m["id"] for m in providers.all_providers(core)[0]["catalogue"]]
    model = os.environ.get("OUSTAL_REAL_MODEL") or ("gemma-4-26b-a4b" if "gemma-4-26b-a4b" in ids else ids[0])
    with core.db.tx() as conn:
        providers.set_defaults(conn, {"chat": providers.ref_for(pid, model)})
    core.ai.timeouts = {"connect": 10.0, "idle": 300.0, "total": 600.0, "busy": 300.0}
    c = TestClient(app)
    login(c, *ADMIN)
    res, evs = send(c, "Réponds juste par le mot : bonjour")
    done = last(evs, "done")
    print(f"\nreal server: model={model} status={done['status']} kinds={sorted(set(k for k, _ in evs))}")
    assert done["status"] == "done", evs
    assert "bonjour" in done["html"].lower() and "title" in [k for k, _ in evs]
    # One tool call: the model adds a task through the Tasks app's action, as this person.
    res, evs = send(c, "Ajoute une tâche « Acheter du lait » pour demain.", conversation_id=res["conversation_id"])
    tools = [d for k, d in evs if k == "tool"]
    print(f"real server tools: {[(d['name'], d['status']) for d in tools]}")
    assert any(d["name"] == "tasks__add_tasks" and d["status"] == "done" for d in tools), evs
    titles = [t["title"] for t in core.host.run_ai_action(admin_user(core), "tasks__find_tasks", {})["tasks"]]
    assert any("lait" in x.lower() for x in titles), titles
