"""Lot 5, the chat page against a fake OpenAI-compatible server: streaming, titles, Markdown, tool calls with the
person's rights, confirmation of destructive calls, undo, stop, busy and failing servers, regenerate, edit and resend,
switching model, temporary chats, rename / delete, sidebar recents."""
from __future__ import annotations

import json
import threading
import time

from ai_kit import ai, events, kinds, last, llm_server, post_json, send  # noqa: F401
from oustal.ai import store


def tasks_of(core, user, query=""):
    return core.host.run_ai_action(user, "tasks__find_tasks", {"query": query} if query else {})["tasks"]


def test_chat_streams_saves_and_titles(ai):
    res, evs = send(ai.client, "Bonjour, comment ça va ?")
    k = kinds(evs)
    assert k[0] == "queue" and "start" in k and "text" in k and k[-1] == "end"
    assert k.index("done") < k.index("title") < k.index("end")
    done = last(evs, "done")
    assert done["status"] == "done" and "Réponse de gemma-4-26b-a4b" in done["html"]
    assert last(evs, "title")["title"] == "Titre de test"
    with ai.core.db.tx() as conn:
        conv = store.get(conn, ai.admin["id"], res["conversation_id"])
        msgs = store.messages(conn, conv["id"])
    assert conv["title"] == "Titre de test" and [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[1]["prompt_tokens"] == 42 and msgs[1]["completion_tokens"] == 7
    page = ai.client.get(f"/chat/{conv['id']}")
    assert page.status_code == 200 and "Titre de test" in page.text and "Réponse de gemma" in page.text
    # The conversation is in the sidebar recents (today) of every page.
    today = ai.client.get("/today").text
    assert f'href="/chat/{conv["id"]}"' in today and "Aujourd&#39;hui" in today
    # Usage is counted per person and model (decision 22).
    usage = ai.client.get("/admin?tab=usage").text
    assert "gemma-4-26b-a4b" in usage


def test_markdown_table_and_code_are_rendered(ai):
    _, evs = send(ai.client, "Montre-moi un tableau")
    html = last(evs, "done")["html"]
    assert "<table>" in html and "<th>Jour</th>" in html and "<td>Soupe</td>" in html
    assert '<code class="language-python">print(&quot;bonjour&quot;)' in html


def test_tool_call_creates_a_task_with_the_persons_rights(ai):
    res, evs = send(ai.client, "Crée une tâche : Acheter du pain")
    tools = [d for k, d in evs if k == "tool"]
    assert tools and tools[-1]["name"] == "tasks__add_tasks" and tools[-1]["status"] == "done"
    assert "result" not in tools[-1]                                     # raw results are never sent to the page
    assert [t["title"] for t in tasks_of(ai.core, ai.admin)] == ["Acheter du pain"]
    assert tasks_of(ai.core, ai.claire) == []                            # not Claire's
    html = last(evs, "done")["html"]
    assert "C&#39;est fait" in html and "o-tools" in html and 'data-act="undo"' in html
    # "Undo these changes" (decision 4)
    mid = last(evs, "done")["message_id"]
    r = post_json(ai.client, f"/api/chat/messages/{mid}/undo")
    assert r.status_code == 200 and r.json()["undone"] == 1
    assert tasks_of(ai.core, ai.admin) == []
    assert post_json(ai.client, f"/api/chat/messages/{mid}/undo").status_code == 409
    # The tool call went to the model with the app's schema, as <app>__<action>.
    first = ai.fake.requests[0]
    names = {t["function"]["name"] for t in first["tools"]}
    assert {"tasks__add_tasks", "notes__create_note", "calendar__create_event"} <= names


def _confirm_flow(ai, approve):
    ai.core.host.run_ai_action(ai.admin, "tasks__add_tasks", {"tasks": [{"title": "Tondre la pelouse"}]})
    seen = []

    def on_event(kind, data):
        if kind == "tool" and data["status"] == "confirm":
            seen.append(data)
            assert tasks_of(ai.core, ai.admin, "Tondre")                   # nothing done before the answer
            turn = res_holder["turn"]
            r = post_json(ai.client, f"/api/chat/turns/{turn}/confirm", {"call_id": data["id"], "approve": approve})
            assert r.status_code == 200
    res_holder = {}
    r = post_json(ai.client, "/api/chat/send", {"text": "Supprime la tâche Tondre"})
    res_holder["turn"] = r.json()["turn_id"]
    evs = events(ai.client, res_holder["turn"], on_event)
    assert seen and seen[0]["name"] == "tasks__delete_tasks" and seen[0]["question"]
    assert seen[0]["args"]["ids"]
    return evs


def test_destructive_call_waits_for_confirmation_yes(ai):
    evs = _confirm_flow(ai, True)
    statuses = [d["status"] for k, d in evs if k == "tool" and d["name"] == "tasks__delete_tasks"]
    assert statuses == ["confirm", "running", "done"]
    assert tasks_of(ai.core, ai.admin, "Tondre") == []
    assert "supprimée" in last(evs, "done")["html"]


def test_destructive_call_refused_does_nothing(ai):
    evs = _confirm_flow(ai, False)
    statuses = [d["status"] for k, d in evs if k == "tool" and d["name"] == "tasks__delete_tasks"]
    assert statuses == ["confirm", "denied"]
    assert tasks_of(ai.core, ai.admin, "Tondre")
    assert "rien fait" in last(evs, "done")["html"]
    # The model was told the person said no.
    req = [r for r in ai.fake.requests if any(m["role"] == "tool" for m in r["messages"])][-1]
    tool_msgs = [m for m in req["messages"] if m["role"] == "tool"]
    assert "said no" in tool_msgs[-1]["content"]


def test_bulk_change_needs_confirmation():
    from oustal.ai import tools
    tool = {"name": "tasks__complete_tasks", "writes": True}
    assert not tools.needs_confirmation(tool, {"ids": [1, 2, 3]})
    assert tools.needs_confirmation(tool, {"ids": list(range(6))})
    assert tools.needs_confirmation({"name": "tasks__postpone_tasks", "writes": True}, {"overdue": True})
    assert tools.needs_confirmation({"name": "x__remove_all", "writes": True}, {})
    assert tools.needs_confirmation({"name": "x__anything", "writes": True, "destructive": True}, {})
    assert not tools.needs_confirmation({"name": "tasks__find_tasks", "writes": False}, {"ids": list(range(9))})


def test_stop_keeps_what_was_written(ai):
    stopped = {}

    def on_event(kind, data):
        if kind == "text" and "turn" in stopped and not stopped.get("sent"):
            stopped["sent"] = True
            assert post_json(ai.client, f"/api/chat/turns/{stopped['turn']}/cancel").status_code == 200
    r = post_json(ai.client, "/api/chat/send", {"text": "Réponds lentement s'il te plaît"})
    stopped["turn"] = r.json()["turn_id"]
    started = time.monotonic()
    evs = events(ai.client, stopped["turn"], on_event)
    assert time.monotonic() - started < 4                               # 30 words × 0.2 s were not all waited for
    done = last(evs, "done")
    assert done["status"] == "stopped" and "Réponse arrêtée" in done["html"]
    with ai.core.db.tx() as conn:
        msg = store.message(conn, ai.admin["id"], done["message_id"])
    assert msg["status"] == "stopped" and msg["content"].startswith("mot0")


def test_busy_server_is_waited_for(ai):
    _, evs = send(ai.client, "Le serveur est occupé ?")
    assert "waiting" in kinds(evs)
    assert "me voici" in last(evs, "done")["html"]


def test_failing_server_shows_an_error(ai):
    _, evs = send(ai.client, "Provoque une panne")
    assert last(evs, "fail")["message"]
    done = last(evs, "done")
    assert done["status"] == "error" and "o-msg-error" in done["html"]


def test_unreachable_server_and_no_model(ai):
    from oustal.ai import providers
    with ai.core.db.tx() as conn:
        providers.update(ai.core, conn, 1, base_url="http://127.0.0.1:9/v1")
    _, evs = send(ai.client, "Bonjour")
    assert last(evs, "done")["status"] == "error"
    with ai.core.db.tx() as conn:
        providers.update(ai.core, conn, 1, enabled=False)
    r = post_json(ai.client, "/api/chat/send", {"text": "Bonjour"})
    assert r.status_code == 409 and "Réglages" in r.json()["error"]


def test_idle_timeout(ai):
    ai.core.ai.timeouts = {**ai.core.ai.timeouts, "idle": 0.5}
    ai.fake.script.append({"chunks": ["a", "b", "c"], "delay": 1.5})
    _, evs = send(ai.client, "Bonjour")
    assert last(evs, "done")["status"] == "error"
    assert "à temps" in last(evs, "fail")["message"]


def test_regenerate_edit_and_switch_model(ai):
    res, evs = send(ai.client, "Première question")
    cid = res["conversation_id"]
    mid = last(evs, "done")["message_id"]
    r = post_json(ai.client, f"/api/chat/messages/{mid}/regenerate", {"model": "qwen3.8-27b"})
    assert r.status_code == 200
    evs = events(ai.client, r.json()["turn_id"])
    assert "Réponse de qwen3.8-27b" in last(evs, "done")["html"]
    with ai.core.db.tx() as conn:
        msgs = store.messages(conn, cid)
    assert [m["role"] for m in msgs] == ["user", "assistant"] and msgs[1]["model"] == "qwen3.8-27b"
    # Edit the question and send it again: the old answer is replaced.
    r = post_json(ai.client, f"/api/chat/messages/{msgs[0]['id']}/edit", {"text": "Question corrigée"})
    evs = events(ai.client, r.json()["turn_id"])
    with ai.core.db.tx() as conn:
        msgs = store.messages(conn, cid)
    assert [m["content"] for m in msgs][0] == "Question corrigée" and len(msgs) == 2
    assert "Question corrigée" in msgs[1]["content"]
    # Switch the conversation's model from the header.
    assert post_json(ai.client, f"/api/chat/{cid}/model", {"model": "qwen3.8-flash-next"}).status_code == 200
    assert post_json(ai.client, f"/api/chat/{cid}/model", {"model": "nope"}).status_code == 422
    _, evs = send(ai.client, "Et maintenant ?", conversation_id=cid)
    assert "Réponse de qwen3.8-flash-next" in last(evs, "done")["html"]
    # The history went to the model.
    sent = [r for r in ai.fake.requests if "chat titles" not in r["messages"][0]["content"]][-1]["messages"]
    assert [m["role"] for m in sent] == ["system", "user", "assistant", "user"]


def test_default_model_per_person(ai):
    from oustal import accounts
    with ai.core.db.tx() as conn:
        accounts.set_pref(conn, ai.claire["id"], "default_model", "qwen3.8-27b")
    _, evs = send(ai.member, "Salut")
    assert "Réponse de qwen3.8-27b" in last(evs, "done")["html"]
    _, evs = send(ai.client, "Salut")
    assert "Réponse de gemma-4-26b-a4b" in last(evs, "done")["html"]


def test_one_turn_at_a_time_per_conversation(ai):
    ai.fake.script.append({"chunks": ["x"] * 5, "delay": 0.3})
    r = post_json(ai.client, "/api/chat/send", {"text": "Un"})
    cid, turn = r.json()["conversation_id"], r.json()["turn_id"]
    again = post_json(ai.client, "/api/chat/send", {"text": "Deux", "conversation_id": cid})
    assert again.status_code == 409
    events(ai.client, turn)


def test_conversations_are_private(ai):
    res, evs = send(ai.client, "Secret de Louis")
    cid, mid = res["conversation_id"], last(evs, "done")["message_id"]
    m = ai.member
    assert m.get(f"/chat/{cid}").status_code == 404
    assert m.get(f"/api/chat/{cid}").status_code == 404
    assert post_json(m, "/api/chat/send", {"text": "x", "conversation_id": cid}).status_code == 404
    assert post_json(m, f"/api/chat/{cid}/rename", {"title": "pirate"}).status_code == 404
    assert post_json(m, f"/api/chat/{cid}", method="DELETE").status_code == 404
    assert post_json(m, f"/api/chat/messages/{mid}/regenerate").status_code == 404
    assert post_json(m, f"/api/chat/messages/{mid}/undo").status_code == 404
    r = post_json(ai.client, "/api/chat/send", {"text": "lent", "conversation_id": cid})
    turn = r.json()["turn_id"]
    assert m.get(f"/api/chat/turns/{turn}/events").status_code == 404
    assert post_json(m, f"/api/chat/turns/{turn}/cancel").status_code == 404
    events(ai.client, turn)
    assert "Secret de Louis" not in m.get("/today").text
    assert m.get("/api/palette?q=Secret").json()["sections"] == []
    assert ai.client.get("/api/palette?q=Secret").json()["sections"][0]["id"] == "chats"


def test_rename_delete_and_recents(ai):
    res, _ = send(ai.client, "À renommer")
    cid = res["conversation_id"]
    assert post_json(ai.client, f"/api/chat/{cid}/rename", {"title": "  Mon   titre  "}).json()["title"] == "Mon titre"
    with ai.core.db.tx() as conn:
        assert store.get(conn, ai.admin["id"], cid)["title_auto"] == 0
    # A renamed chat keeps its title (no automatic title any more).
    send(ai.client, "Encore", conversation_id=cid)
    assert "Mon titre" in ai.client.get("/today").text
    # The sidebar form (no JavaScript) renames and deletes too.
    from conftest import token
    r = ai.client.post(f"/chat/{cid}/rename", data={"_csrf": token(ai.client), "title": "Autre", "back": "/today"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/today"
    r = ai.client.post(f"/chat/{cid}/delete", data={"_csrf": token(ai.client), "back": f"/chat/{cid}"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/chat"
    assert ai.client.get(f"/chat/{cid}").status_code == 404


def test_temporary_chat_is_deleted_when_left(ai):
    res, _ = send(ai.client, "Chut", temporary=True)
    cid = res["conversation_id"]
    assert f'href="/chat/{cid}"' not in ai.client.get("/today").text      # never in the recents
    page = ai.client.get(f"/chat/{cid}").text
    assert "Discussion temporaire" in page and "data-keep" in page
    from conftest import token
    r = ai.client.post(f"/api/chat/{cid}/leave", data={"_csrf": token(ai.client)})
    assert r.status_code == 200
    assert ai.client.get(f"/chat/{cid}").status_code == 404
    # "Keep this chat" makes it a normal one; the 24 h safety net purges forgotten ones.
    res, _ = send(ai.client, "Chut 2", temporary=True)
    keep = res["conversation_id"]
    assert post_json(ai.client, f"/api/chat/{keep}/keep").status_code == 200
    res, _ = send(ai.client, "Chut 3", temporary=True)
    forgotten = res["conversation_id"]
    ai.core.ai.tick(now=time.time() + 25 * 3600)
    assert ai.client.get(f"/chat/{forgotten}").status_code == 404
    assert ai.client.get(f"/chat/{keep}").status_code == 200


def test_chat_page_renders_models_and_reattaches(ai):
    page = ai.client.get("/chat").text
    assert 'data-model-value="p1:gemma-4-26b-a4b"' in page and 'data-model-value="p1:qwen3.8-27b"' in page
    assert 'data-model-group="p1">Serveur local<' in page
    assert "Que puis-je faire pour vous" in page
    ai.fake.script.append({"chunks": ["x"] * 4, "delay": 0.3})
    r = post_json(ai.client, "/api/chat/send", {"text": "long"})
    cid, turn = r.json()["conversation_id"], r.json()["turn_id"]
    page = ai.client.get(f"/chat/{cid}").text
    assert f'data-turn="{turn}"' in page                                 # a reload follows the answer in progress
    evs = events(ai.client, turn)
    # Following again from an offset replays only what is left.
    evs2 = events(ai.client, turn, after=len(evs) - 1)
    assert kinds(evs2) == ["end"]


def test_title_falls_back_to_the_first_words(ai):
    def no_title(body):
        return {"status": 500} if "chat titles" in body["messages"][0]["content"] else {"chunks": ["ok"]}
    ai.fake.script += [no_title, no_title]
    res, evs = send(ai.client, "Organiser l'anniversaire de Léa samedi prochain à la maison")
    assert "title" not in kinds(evs)
    with ai.core.db.tx() as conn:
        assert store.get(conn, ai.admin["id"], res["conversation_id"])["title"] == "Organiser l'anniversaire de Léa samedi…"
