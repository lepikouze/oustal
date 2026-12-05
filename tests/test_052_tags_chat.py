"""0.5.2, through the chat's tool layer with the fake model: "les événements avec l'étiquette anniversaire" makes the
model call ``calendar__list_events`` with ``tag`` and get only the events with that label (and their label); the same
for tasks (``tasks__find_tasks``) and notes (``notes__find_notes``). The actions' descriptions tell the model about
``tag``."""
from __future__ import annotations

import importlib
import json
from datetime import date, timedelta

from ai_kit import ai, last, llm_server, send  # noqa: F401


def app_module(core, app, name):
    return importlib.import_module(core.host.loaded[app].module_name + "." + name)


def seed(core, user):
    day = date.today() + timedelta(days=3)
    run = core.host.run_ai_action
    fete = run(user, "calendar__create_event", {"title": "Fête de Léa", "start": f"{day.isoformat()}T18:00"})["created"]
    run(user, "calendar__create_event", {"title": "Dentiste", "start": f"{day.isoformat()}T09:00"})
    run(user, "tasks__add_tasks", {"tasks": [{"title": "Acheter le cadeau", "tags": ["Anniversaire"]},
                                             {"title": "Sortir les poubelles"}]})
    with core.host.context("calendar", user) as ctx:
        tag = ctx.tag_create("Anniversaire")
        app_module(core, "calendar", "model").set_label(ctx, fete["id"], tag.id)
    with core.host.context("notes", user) as ctx:
        notes = app_module(core, "notes", "model")
        notes.create_note(ctx, title="Idées de cadeaux", text="un livre", labels=[tag.id])
        notes.create_note(ctx, title="Code du portail", text="1234")


def tool_exchange(fake, name):
    """The call the model made and the result the core sent back to it."""
    for body in reversed(fake.requests):
        msgs = body.get("messages") or []
        calls = [m for m in msgs if m.get("role") == "assistant" and m.get("tool_calls")]
        if calls and calls[-1]["tool_calls"][0]["function"]["name"] == name and msgs[-1].get("role") == "tool":
            args = calls[-1]["tool_calls"][0]["function"]["arguments"]
            return (json.loads(args) if isinstance(args, str) else args), json.loads(msgs[-1]["content"])
    raise AssertionError(f"no {name} call")


def test_events_with_a_label_through_the_chat(ai):
    seed(ai.core, ai.admin)
    _res, evs = send(ai.client, "Quels sont les événements avec l'étiquette anniversaire ?")
    tools = [d for k, d in evs if k == "tool"]
    assert tools and tools[-1]["name"] == "calendar__list_events" and tools[-1]["status"] == "done"
    args, result = tool_exchange(ai.fake, "calendar__list_events")
    assert args["tag"] == "anniversaire"
    assert [(e["title"], e["label"]) for e in result["events"]] == [("Fête de Léa", "Anniversaire")]
    html = last(evs, "done")["html"]
    assert "Fête de Léa" in html and "Dentiste" not in html


def test_tasks_with_a_tag_through_the_chat(ai):
    seed(ai.core, ai.admin)
    _res, evs = send(ai.client, "Montre-moi les tâches avec l'étiquette Anniversaire")
    args, result = tool_exchange(ai.fake, "tasks__find_tasks")
    assert args == {"tag": "Anniversaire"}
    assert [(t["title"], t["tags"]) for t in result["tasks"]] == [("Acheter le cadeau", ["Anniversaire"])]
    html = last(evs, "done")["html"]
    assert "Acheter le cadeau" in html and "poubelles" not in html


def test_notes_with_a_label_through_the_chat(ai):
    seed(ai.core, ai.admin)
    _res, evs = send(ai.client, "les notes avec l'étiquette anniversaire")
    args, result = tool_exchange(ai.fake, "notes__find_notes")
    assert args == {"tag": "anniversaire"}
    assert [(n["title"], n["tags"]) for n in result["notes"]] == [("Idées de cadeaux", ["Anniversaire"])]
    assert "Idées de cadeaux" in last(evs, "done")["html"]


def test_another_persons_label_finds_nothing_of_mine(ai):
    seed(ai.core, ai.admin)
    _res, evs = send(ai.member, "les événements avec l'étiquette anniversaire")
    _args, result = tool_exchange(ai.fake, "calendar__list_events")
    assert result["events"] == [] and result["unknown_tag"] == "anniversaire"
    assert "Je ne trouve rien" in last(evs, "done")["html"]


def test_the_model_is_told_about_tag(ai):
    send(ai.client, "Bonjour")
    tools = {t["function"]["name"]: t["function"] for t in ai.fake.requests[0]["tools"]}
    for name in ("calendar__list_events", "tasks__find_tasks", "notes__find_notes"):
        assert "tag" in tools[name]["parameters"]["properties"], name
        assert "tag" in tools[name]["description"], name
