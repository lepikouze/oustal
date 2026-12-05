"""Lot 5, access control of the tool layer: an account never reaches another account's unshared data, whatever the
way in — the chat, Ask AI (its page context), an AI task, or the MCP server. Every AI action of every app is swept with
the other account's ids and words."""
from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from ai_kit import ai, events, last, llm_server, post_json, send  # noqa: F401
from conftest import token
from oustal.ai import mcp as mcp_mod, tools as tools_mod

SECRET = "ZORGLUB"


def louis_data(core, louis):
    """Louis's private task, note (text and list) and event, all carrying the secret word."""
    run = core.host.run_ai_action
    task = run(louis, "tasks__add_tasks", {"tasks": [{"title": f"{SECRET} tâche", "list": f"{SECRET} liste", "notes": SECRET}]})["added"][0]
    note = run(louis, "notes__create_note", {"title": f"{SECRET} note", "text": f"texte {SECRET}"})
    lst = run(louis, "notes__create_note", {"title": f"{SECRET} courses", "items": [f"{SECRET} lait"]})
    day = (date.today() + timedelta(days=1)).isoformat()
    ev = run(louis, "calendar__create_event", {"title": f"{SECRET} rdv", "start": f"{day}T10:00", "location": SECRET})["created"]
    return {"task": task["id"], "note": note["id"], "list": lst["id"], "event": ev["id"], "day": day}


def snapshot(core, louis):
    run = core.host.run_ai_action
    tasks = run(louis, "tasks__find_tasks", {"include_done": True})
    notes = [run(louis, "notes__read_note", {"id": n["id"]}) for n in run(louis, "notes__find_notes", {})["notes"]]
    start = date.today().isoformat()
    events_ = run(louis, "calendar__list_events", {"start": start, "end": (date.today() + timedelta(days=30)).isoformat()})
    return json.dumps([tasks, notes, events_], sort_keys=True, default=str)


def candidate_args(tool, ids):
    """Argument sets aimed at Louis's items for one action (the schema says which fields exist)."""
    props = (tool["parameters"] or {}).get("properties", {})
    sets = []
    for target in ("task", "note", "list", "event"):
        args = {}
        for name, spec in props.items():
            kind = spec.get("type")
            if name in ("id",):
                args[name] = ids[target] if kind == "integer" or isinstance(ids[target], int) else str(ids[target])
                if kind == "integer" and not isinstance(ids[target], int):
                    args[name] = 0
                if kind == "string":
                    args[name] = str(ids[target])
            elif kind == "integer":
                args[name] = ids[target] if isinstance(ids[target], int) else 1
            elif kind == "array":
                item = (spec.get("items") or {}).get("type")
                if name in ("tasks",):
                    args[name] = [{"title": "b-data"}]
                elif name in ("tags",):
                    args[name] = ["b-data"]                     # her own label names, echoed back: not Louis's data
                elif item == "string":
                    args[name] = [str(ids[target]), f"{SECRET} lait"]
                else:
                    args[name] = [ids[target]] if isinstance(ids[target], int) else [1]
            elif kind == "boolean":
                args[name] = True
            elif kind == "string":
                if "enum" in spec:
                    args[name] = spec["enum"][0]
                elif name in ("query", "q"):
                    args[name] = SECRET
                elif name in ("start", "day"):
                    args[name] = date.today().isoformat()
                elif name == "end":
                    args[name] = (date.today() + timedelta(days=30)).isoformat()
                elif name == "occurrence":
                    continue
                else:
                    args[name] = "b-data"
            elif kind == "object":
                continue
        sets.append(args)
    return sets


def test_every_action_with_another_accounts_ids(ai):
    ids = louis_data(ai.core, ai.admin)
    before = snapshot(ai.core, ai.admin)
    tools = tools_mod.tools_for(ai.core, ai.claire)
    assert len(tools) >= 20
    swept = set()
    for tool in tools:
        for args in candidate_args(tool, ids):
            got = tools_mod.run(ai.core, ai.claire, tool, args)
            assert SECRET not in json.dumps(got, default=str), (tool["name"], args, got)
            swept.add(tool["name"])
    assert swept == {t["name"] for t in tools}
    assert snapshot(ai.core, ai.admin) == before                # nothing of Louis's changed


def test_the_chat_cannot_reach_another_account(ai):
    ids = louis_data(ai.core, ai.admin)
    before = snapshot(ai.core, ai.admin)
    calls = [("tasks__find_tasks", {"query": SECRET}), ("tasks__update_task", {"id": ids["task"], "title": "pirate"}),
             ("notes__read_note", {"id": ids["note"]}), ("notes__add_to_note", {"id": ids["note"], "text": "pirate"}),
             ("calendar__list_events", {"start": date.today().isoformat(), "end": ids["day"] + "T23:59", "query": SECRET}),
             ("calendar__move_event", {"id": ids["event"], "start": ids["day"] + "T12:00"})]
    ai.fake.script += [{"tool_calls": [{"name": n, "arguments": a} for n, a in calls]}, {"chunks": ["fini"]}]
    _, evs = send(ai.member, "Fais des choses")
    rows = [d for k, d in evs if k == "tool" and d["status"] in ("done", "error")]
    assert len(rows) == len(calls)
    tool_msgs = [m for m in ai.fake.requests[-2]["messages"] if m["role"] == "tool"] if ai.fake.requests[-1]["messages"][0]["content"].startswith("You write") else \
        [m for m in ai.fake.requests[-1]["messages"] if m["role"] == "tool"]
    assert tool_msgs and SECRET not in json.dumps(tool_msgs)
    assert SECRET not in json.dumps([{k: v for k, v in d.items() if k != "args"} for _, d in evs])
    assert snapshot(ai.core, ai.admin) == before


def test_ask_ai_context_never_shows_another_accounts_item(ai):
    ids = louis_data(ai.core, ai.admin)
    from oustal.routes.chat import ask_context
    from oustal import i18n
    t = i18n.Translator("fr")
    mine = ask_context(ai.core, ai.admin, t, "app:notes", f"/apps/notes/n/{ids['note']}", "Note")
    assert SECRET in mine                                        # Louis sees his own note in the context
    for scope, path in (("app:notes", f"/apps/notes/n/{ids['note']}"), ("app:tasks", f"/apps/tasks/?task={ids['task']}"),
                        ("app:calendar", f"/apps/calendar/e/{ids['event']}")):
        ctx = ask_context(ai.core, ai.claire, t, scope, path, "")
        assert SECRET not in ctx, (scope, ctx)
    # Through the API too, and the model never got it.
    r = post_json(ai.member, "/api/ask", {"scope": "app:notes", "text": "Résume cette note", "path": f"/apps/notes/n/{ids['note']}"})
    evs = events(ai.member, r.json()["turn_id"])
    assert last(evs, "done")["status"] == "done"
    assert SECRET not in json.dumps(ai.fake.requests)


def test_an_ai_task_reads_only_its_owners_data(ai):
    louis_data(ai.core, ai.admin)
    ai.fake.script += [{"tool_calls": [{"name": "tasks__find_tasks", "arguments": {"query": SECRET}},
                                       {"name": "notes__find_notes", "arguments": {"query": SECRET}},
                                       {"name": "tasks__delete_tasks", "arguments": {"ids": [1]}}]},
                       {"chunks": ["# Rien\n\n" + "Rien trouvé du tout dans les données de cette personne aujourd'hui. " * 2]}]
    from oustal import i18n
    tid = ai.core.aitasks.create(ai.claire, {"title": "Fouille", "prompt": "Cherche", "model": "gemma-4-26b-a4b",
                                             "apps": ["tasks", "notes"], "frequency": "daily", "time": "07:00",
                                             "notify_mode": "never"}, i18n.Translator("fr"))
    rid = ai.core.aitasks.run_now(ai.claire["id"], tid)
    run = ai.core.aitasks.run(ai.claire["id"], rid)
    assert SECRET not in run["output"] and SECRET not in json.dumps([r.get("result") for r in run["tools"]], default=str)
    statuses = {r["name"]: r["status"] for r in run["tools"]}
    assert statuses["tasks__delete_tasks"] == "error"           # not offered to a task: read-only tools only
    tool_results = [m["content"] for rq in ai.fake.requests for m in rq["messages"] if m["role"] == "tool"]
    assert tool_results and SECRET not in json.dumps(tool_results)


def test_mcp_token_reaches_only_its_owner(ai):
    ids = louis_data(ai.core, ai.admin)
    before = snapshot(ai.core, ai.admin)
    with ai.core.db.tx() as conn:
        tok, _ = mcp_mod.create_token(conn, ai.claire["id"], "Hermes")
    claire = mcp_mod.user_for(ai.core, tok)
    assert claire["id"] == ai.claire["id"]
    listed = mcp_mod.handle(ai.core, claire, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    for tool in listed:
        spec = {"name": tool["name"], "parameters": tool["inputSchema"]}
        for args in candidate_args(spec, ids):
            out = mcp_mod.handle(ai.core, claire, {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": tool["name"], "arguments": args}})
            assert SECRET not in json.dumps(out), (tool["name"], args)
    assert snapshot(ai.core, ai.admin) == before
