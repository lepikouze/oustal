"""Meals and the local model (the fake model server of the core's tests), since 1.2.0 through the core's Ask AI panel:
each page's prompts, a recipe from what is at hand (kept with Undo), the week filled from the household's recipes
(Undo), the shopping list completed from the week and cleared of what is ticked (asked first, Undo), and the chat and
Hermes using Meals' actions with "Undo these changes"."""
from __future__ import annotations

import json
from datetime import date, timedelta
from html import unescape

from meals_kit import APP, llm, ml  # noqa: F401


def monday_paris():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    d = datetime.now(ZoneInfo("Europe/Paris")).date()
    return d, d - timedelta(days=d.weekday())


def prompts(m, path):
    r = m.client.get("/api/ask/prompts", params={"scope": "app:meals", "path": APP + path})
    assert r.status_code == 200
    return r.json()["prompts"]


def ask(m, text, path):
    from ai_kit import events, post_json
    r = post_json(m.client, "/api/ask", {"scope": "app:meals", "text": text, "path": APP + path})
    assert r.status_code == 200, r.text
    return events(m.client, r.json()["turn_id"])


def done_tools(evs, llm=None):
    """``[(name, result)]`` of the calls that ran; the results are read where the model got them (its next request)."""
    names = [d["name"] for k, d in evs if k == "tool" and d.get("status") == "done"]
    results = []
    if llm is not None:
        with_tools = [q for q in llm.requests if any(m.get("role") == "tool" for m in q.get("messages", []))]
        for m in (with_tools[-1]["messages"] if with_tools else []):
            if m.get("role") == "tool":
                results.append(json.loads(m["content"]))
        results = results[-len(names):] if names else []
    return list(zip(names, results + [None] * (len(names) - len(results))))


def test_what_can_i_make_with_what_i_have_from_the_panel_and_keep_it(ml, llm):
    """1.2.0: "Que faire avec ce que j'ai ?" left the Recipes page for the Ask AI panel: the prompt fills the message box
    (the person adds what they have); the model looks in the household's recipes first (by code), then keeps the recipe
    it wrote, with Undo."""
    from ai_kit import last, post_json
    page = ml.client.get(APP + "/").text
    assert "/ai\"" not in page and "ml-toolbar-ai" not in page                     # the button left the page
    first = prompts(ml, "/")[0]
    assert first == {"label": "Que faire avec ce que j'ai ?", "text": "Que faire avec ce que j'ai ? J'ai : ", "fill": True}
    assert ml.client.get(APP + "/ai", follow_redirects=False).headers["location"] == APP + "/"   # old bookmark
    ml.setup_ai(llm)
    old = ml.recipe("Clafoutis aux courgettes", "3 courgettes\n3 œufs\n20 cl de lait")
    llm.script += [
        {"tool_calls": [{"name": "meals__recipes_with", "arguments": {"have": "courgettes, œufs, chèvre"}}]},
        {"tool_calls": [{"name": "meals__save_recipe", "arguments": {
            "title": "Poêlée de courgettes au chèvre", "servings": 2, "prep_min": 10, "cook_min": 15,
            "ingredients": ["300 g de courgettes", "2 œufs", "100 g de chèvre"], "steps": ["Couper les courgettes.", "Cuire."]}}]},
        {"chunks": ["Vous avez déjà le clafoutis ; j'ai aussi gardé une poêlée de courgettes au chèvre."]},
    ]
    evs = ask(ml, first["text"] + "courgettes, œufs, chèvre", "/")
    tools = done_tools(evs, llm)
    assert [n for n, _ in tools] == ["meals__recipes_with", "meals__save_recipe"]
    assert tools[0][1]["recipes"][0]["id"] == old and tools[0][1]["recipes"][0]["used"] == 2
    rid = tools[1][1]["saved"]["id"]
    page = unescape(ml.client.get(APP + f"/r/{rid}").text)
    assert "Poêlée de courgettes au chèvre" in page and "Proposée par l'IA" in page and "vérifiez les quantités" in page
    req = [q for q in llm.requests if "courgettes, œufs, chèvre" in json.dumps(q, ensure_ascii=False)][0]
    assert "meals__save_recipe" in json.dumps(req) and "web" not in [t["function"]["name"] for t in req.get("tools", [])]
    done = last(evs, "done")
    assert 'data-act="undo"' in done["html"]
    assert post_json(ml.client, f"/api/chat/messages/{done['message_id']}/undo").json()["undone"] == 1
    assert ml.client.get(APP + f"/r/{rid}").status_code == 404 and ml.client.get(APP + f"/r/{old}").status_code == 200


def test_propose_the_week_from_the_panel_fills_only_empty_meals_with_undo(ml, llm):
    """1.2.0: "Proposer le menu" left the Menu page: the panel's first prompt there asks for it, and the model fills the
    empty meals with the household's recipes in one call (never a planned meal, never a past day), with Undo."""
    from ai_kit import last, post_json
    today, _ = monday_paris()
    # Next week, so that every day used is in the future whatever today's weekday (it failed on weekends).
    wk = today - timedelta(days=today.weekday()) + timedelta(days=7)
    day = wk                                      # the taken meal
    page = ml.client.get(APP + "/plan").text
    assert "/plan/ai" not in page and "Proposer le menu" not in page
    first = prompts(ml, f"/plan?w={wk.isoformat()}")[0]
    assert first["label"] == "Propose le menu de la semaine" and not first["fill"] and "Ne remplace rien" in first["text"]
    ml.setup_ai(llm)
    ids = [ml.recipe(t) for t in ("Gratin", "Dal", "Soupe")]
    ml.post("/plan/set", {"day": day.isoformat(), "slot": "dinner", "title": "Resto"})         # taken: kept
    later = [(day + timedelta(days=i)).isoformat() for i in (1, 2)]
    entries = [{"date": day.isoformat(), "slot": "dinner", "recipe_id": ids[0]},                # taken
               {"date": (today - timedelta(days=1)).isoformat(), "slot": "dinner", "recipe_id": ids[0]},  # past
               {"date": later[0], "slot": "dinner", "recipe_id": ids[1]},
               {"date": later[1], "slot": "lunch", "recipe_id": ids[2]},
               {"date": later[1], "slot": "dinner", "recipe_id": 999}]                             # unknown recipe
    llm.script += [
        {"tool_calls": [{"name": "meals__week_menu", "arguments": {"start": wk.isoformat()}}]},
        {"tool_calls": [{"name": "meals__fill_week", "arguments": {"entries": entries}}]},
        {"chunks": ["Deux repas ajoutés au menu."]},
    ]
    evs = ask(ml, first["text"], f"/plan?w={wk.isoformat()}")
    tools = done_tools(evs, llm)
    assert [n for n, _ in tools] == ["meals__week_menu", "meals__fill_week"]
    week = tools[0][1]
    assert {"date": day.isoformat(), "slot": "dinner"} not in week["empty"] and {"date": later[0], "slot": "dinner"} in week["empty"]
    assert tools[1][1]["planned"] == 2 and len(tools[1][1]["skipped"]) == 1
    rows = [tuple(x) for x in ml.conn().execute("SELECT day, slot, recipe_id, title FROM plan ORDER BY day, slot")]
    assert (day.isoformat(), "dinner", None, "Resto") in rows
    assert (later[0], "dinner", ids[1], "Dal") in rows and (later[1], "lunch", ids[2], "Soupe") in rows and len(rows) == 3
    system = [q for q in llm.requests if "looking at" in q["messages"][0]["content"]][-1]["messages"][0]["content"]
    assert f"Menu of the week from {wk.isoformat()}" in system and "Resto" in system           # the week on screen
    done = last(evs, "done")
    assert post_json(ml.client, f"/api/chat/messages/{done['message_id']}/undo").json()["undone"] == 1
    assert [tuple(x) for x in ml.conn().execute("SELECT day, slot, recipe_id, title FROM plan")] == [(day.isoformat(), "dinner", None, "Resto")]


def test_shopping_prompts_add_the_week_and_clear_what_is_ticked(ml, llm):
    """The shopping list's prompts: what the week's menu still needs (never counted twice), and "Enlève ce qui est
    coché", which the chat asks before running (a "clear" action), both with Undo."""
    from ai_kit import events, last, post_json
    today, wk = monday_paris()
    labels = [p["label"] for p in prompts(ml, "/shopping")]
    assert labels[:2] == ["Qu'est-ce que j'oublie pour le menu de la semaine ?", "Range ma liste"] and "Enlève ce qui est coché" in labels
    ml.setup_ai(llm)
    rid = ml.recipe("Gratin dauphinois", "1 kg de pommes de terre\n50 cl de crème", servings=4)
    ml.post("/plan/set", {"day": today.isoformat(), "slot": "dinner", "recipe_id": str(rid)})
    ml.post("/shopping/add", {"text": "pain"})
    bread = ml.conn().execute("SELECT id FROM shopping WHERE food = 'pain'").fetchone()[0]
    ml.post(f"/shopping/{bread}/check", {"checked": "1"})
    llm.script += [
        {"tool_calls": [{"name": "meals__add_week_to_shopping_list", "arguments": {}}]},
        {"chunks": ["Il manquait les pommes de terre et la crème : c'est ajouté."]},
    ]
    evs = ask(ml, prompts(ml, "/shopping")[0]["text"], "/shopping")
    assert done_tools(evs, llm)[0][1]["added"] == 2
    foods = {x["food"] for x in ml.conn().execute("SELECT food FROM shopping")}
    assert foods == {"pain", "pommes de terre", "crème"}
    # "Enlève ce qui est coché": the chat asks first.
    seen = []
    holder = {}

    def on_event(kind, data):
        if kind == "tool" and data["status"] == "confirm":
            seen.append(data["name"])
            assert post_json(ml.client, f"/api/chat/turns/{holder['turn']}/confirm", {"call_id": data["id"], "approve": True}).status_code == 200
    llm.script += [
        {"tool_calls": [{"name": "meals__clear_ticked_items", "arguments": {}}]},
        {"chunks": ["J'ai enlevé le pain, déjà acheté."]},
    ]
    text = next(p["text"] for p in prompts(ml, "/shopping") if p["label"] == "Enlève ce qui est coché")
    r = post_json(ml.client, "/api/ask", {"scope": "app:meals", "text": text, "path": APP + "/shopping"})
    holder["turn"] = r.json()["turn_id"]
    evs = events(ml.client, holder["turn"], on_event)
    assert seen == ["meals__clear_ticked_items"] and done_tools(evs, llm)[0][1]["removed"] == 1
    assert {x["food"] for x in ml.conn().execute("SELECT food FROM shopping")} == {"pommes de terre", "crème"}
    done = last(evs, "done")
    assert post_json(ml.client, f"/api/chat/messages/{done['message_id']}/undo").json()["undone"] == 1
    assert "pain" in {x["food"] for x in ml.conn().execute("SELECT food FROM shopping")}


def test_prompts_follow_the_page_and_the_language(ml):
    """Each page of Meals has its own prompts (6 at most), from the app's locales, in French and in English."""
    rid = ml.recipe("Soupe", "1 poireau")
    expect = {"/": "Que faire avec ce que j'ai ?", "/?fav=1": "Que faire avec ce que j'ai ?", f"/r/{rid}": "Adapte-la pour 2 personnes",
              f"/r/{rid}/cook": "Par quoi remplacer… ?", "/plan": "Propose le menu de la semaine",
              "/shopping": "Qu'est-ce que j'oublie pour le menu de la semaine ?", "/settings": "Que faire avec ce que j'ai ?"}
    for path, label in expect.items():
        got = prompts(ml, path)
        assert got[0]["label"] == label and 1 <= len(got) <= 6, path
    page = ml.client.get(APP + "/shopping").text
    assert 'data-text="Compare la liste de courses avec le menu de cette semaine' in page                  # drawn with the page
    with ml.core.db.tx() as conn:
        conn.execute("UPDATE users SET lang = 'en'")
    assert prompts(ml, "/shopping")[0]["label"] == "What am I missing for this week's menu?"


def test_chat_uses_meals_actions_and_undoes_them(tmp_path, llm):
    """The assistant (and Hermes through the same actions) finds a recipe, plans it and fills the list; "Undo these
    changes" takes both back."""
    from meals_kit import Meals
    from ai_kit import events, last, post_json
    m = Meals(tmp_path)
    try:
        m.setup_ai(llm)
        rid = m.recipe("Gratin dauphinois", "1 kg de pommes de terre\n50 cl de crème", servings=4)
        day = (monday_paris()[0] + timedelta(days=1)).isoformat()
        llm.script += [
            {"tool_calls": [{"name": "meals__find_recipes", "arguments": {"query": "gratin"}}]},
            {"tool_calls": [{"name": "meals__add_to_plan", "arguments": {"date": day, "slot": "dinner", "recipe_id": rid, "servings": 8}}]},
            {"tool_calls": [{"name": "meals__add_to_shopping_list", "arguments": {"recipe_id": rid, "servings": 8}}]},
            {"chunks": ["C'est prévu pour demain soir, et les courses sont faites."]},
        ]
        r = post_json(m.client, "/api/chat/send", {"text": "Mets le gratin au menu demain soir pour 8 et fais les courses"})
        evs = events(m.client, r.json()["turn_id"])
        tools = [d["name"] for k, d in evs if k == "tool" and d.get("status") == "done"]
        assert tools == ["meals__find_recipes", "meals__add_to_plan", "meals__add_to_shopping_list"]
        assert tuple(m.conn().execute("SELECT day, recipe_id, servings FROM plan").fetchone()) == (day, rid, 8)
        got = {(x["food"], x["unit"]): x["qty"] for x in m.conn().execute("SELECT * FROM shopping")}
        assert got == {("pommes de terre", "kg"): 2, ("crème", "l"): 1}
        done = last(evs, "done")
        assert 'data-act="undo"' in done["html"]
        r = post_json(m.client, f"/api/chat/messages/{done['message_id']}/undo")
        assert r.status_code == 200 and r.json()["undone"] == 2
        assert m.conn().execute("SELECT COUNT(*) FROM plan").fetchone()[0] == 0
        assert m.conn().execute("SELECT COUNT(*) FROM shopping").fetchone()[0] == 0
    finally:
        m.core.close()
