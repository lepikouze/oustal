"""What the core gets from the app through the SDK: the Today card with tick boxes, the head of Today and the
morning summary, "Needs you", "At a glance", recents, the sidebar badge, the palette (search, Create entries and
plain-language commands in French and English) and the AI actions."""
from __future__ import annotations

import importlib
from datetime import timedelta

from oustal import morning

from tasks_kit import tk  # noqa: F401  (fixture)

APP = "/apps/tasks"


def model_of(tk):
    return importlib.import_module(tk.core.host.loaded["tasks"].module_name + ".model")


def today(tk):
    with tk.ctx() as ctx:
        return ctx.now().date()


def user_row(tk):
    from oustal import accounts
    with tk.core.db.tx() as conn:
        return accounts.get(conn, tk.user["id"])


def test_today_card_day_attention_and_tile(tk):
    t0 = today(tk)
    late = tk.add("en retard", day=(t0 - timedelta(days=2)).isoformat())
    now_ = tk.add("ranger le salon", today="1")
    tk.add("plus tard", day=(t0 + timedelta(days=5)).isoformat())
    data = tk.client.get("/api/today").json()
    card = next(c for c in data["cards"] if c["key"] == "tasks")
    assert card["title"] == "Tâches · 2 à faire" and card["count"] is None      # the count is in the title, like the reference
    assert [l["text"] for l in card["lines"]] == ["en retard", "ranger le salon"]
    assert card["lines"][0]["level"] == "danger" and card["lines"][0]["detail"].startswith("Pour le ")
    assert card["lines"][1]["check"] == f"{APP}/t/{now_}/toggle" and card["lines"][1]["link"] == f"{APP}/?task={now_}"
    assert "2 tâches à faire" in data["summary"]
    assert data["progress"]["total"] == 2 and data["progress"]["done"] == 0
    pill = next(a for a in data["attention"] if a["key"] == "tasks:overdue")
    assert pill["level"] == "danger" and pill["title"] == "1 tâche en retard" and pill["detail"] == "en retard" and pill["card"] == "tasks"
    tile = next(t for t in data["tiles"] if t["label"] == "Tâches")
    assert tile["value"] == "2" and tile["sub"] == "1 en retard" and tile["over"]
    # Ticking from Today (the core posts with the CSRF header) answers a toast and counts in the ring.
    r = tk.client.post(f"{APP}/t/{late}/toggle", json={}, headers=tk.headers())
    assert r.json()["message"] == "Terminée : « en retard »"
    data = tk.client.get("/api/today").json()
    assert data["progress"]["done"] == 1 and data["progress"]["total"] == 2
    assert not any(a["key"] == "tasks:overdue" for a in data["attention"])


def test_empty_card_and_customise_name(tk):
    data = tk.client.get("/api/today").json()
    card = next(c for c in data["cards"] if c["key"] == "tasks")
    assert card["lines"] == [] and card["empty"] == "Rien à faire aujourd'hui."
    assert any(r["key"] == "tasks" and r["label"] == "Tâches" for r in data["customise"])


def test_badge_and_agenda_and_morning_summary(tk):
    t0 = today(tk)
    tk.add("tôt", day=t0.isoformat())
    tid = tk.add("rendez-vous 23h59")
    assert tk.core.host.badges(user_row(tk), ["tasks"]) == {"tasks": 2}
    title, body = morning.compose(tk.core, user_row(tk))
    assert "2 tâches à faire" in title
    assert body.endswith("rendez-vous") and "23:59" in body
    tk.client.post(f"{APP}/t/{tid}/toggle", headers=tk.headers())
    assert tk.core.host.badges(user_row(tk), ["tasks"]) == {"tasks": 1}


def test_recents(tk):
    tid = tk.add("ouvre-moi")
    tk.client.get(f"{APP}/t/{tid}?panel=1")
    with tk.ctx() as ctx:
        lid = model_of(tk).inbox(ctx)["id"]
    tk.client.get(f"{APP}/lists/{lid}")
    rec = tk.client.get("/api/today").json()["recents"]
    titles = [r["title"] for r in rec]
    assert "ouvre-moi" in titles and any(t.endswith("Boîte de réception") for t in titles)        # the list title has its emoji
    assert any(r["link"] == f"{APP}/?task={tid}" for r in rec)
    tk.client.post(f"{APP}/t/{tid}", data={"title": "renommée"}, headers=tk.headers())
    assert any(r["title"] == "renommée" for r in tk.client.get("/api/today").json()["recents"])
    tk.client.post(f"{APP}/t/{tid}/delete", headers=tk.headers())
    assert not any(r["link"] == f"{APP}/?task={tid}" for r in tk.client.get("/api/today").json()["recents"])


def palette(tk, q):
    return tk.client.get("/api/palette", params={"q": q}).json()


def run(tk, command, text):
    return tk.client.post("/api/palette/run", json={"command": command, "text": text}, headers=tk.headers())


def test_palette_search_and_create_entries(tk):
    tk.add("acheter des ampoules")
    found = palette(tk, "ampoules")
    sec = next(s for s in found["sections"] if s["id"] == "app:tasks")
    assert sec["rows"][0]["title"] == "acheter des ampoules" and sec["rows"][0]["link"].startswith(f"{APP}/?task=")
    create = next(s for s in palette(tk, "")["sections"] if s["id"] == "create")
    assert {r["command"] for r in create["rows"]} >= {"tasks:new_task", "tasks:remind"}
    assert next(r for r in create["rows"] if r["command"] == "tasks:new_task")["prefill"] == "tâche "


def test_palette_commands_in_french_and_english(tk):
    t0 = today(tk)
    cases = [
        ("tâche acheter du pain demain 18h", "tasks:new_task", "acheter du pain", (t0 + timedelta(days=1)).isoformat(), "18:00", [0]),
        ("task buy milk tomorrow #courses", "tasks:new_task", "buy milk", (t0 + timedelta(days=1)).isoformat(), None, []),
        ("rappelle-moi d'appeler maman lundi", "tasks:remind", "appeler maman", None, None, [0]),
        ("remind me to call the plumber tomorrow at 9am", "tasks:remind", "call the plumber", (t0 + timedelta(days=1)).isoformat(), "09:00", [0]),
        ("add task pay rent every month on the 1st", "tasks:new_task", "pay rent", None, None, []),
    ]
    for text, command, title, due, time_, alerts in cases:
        found = palette(tk, text)
        do = found["sections"][0]
        assert do["id"] == "do" and do["rows"][0]["command"] == command, (text, found)
        assert title in do["rows"][0]["title"]
        res = run(tk, command, do["rows"][0]["text"])
        assert res.status_code == 200, res.text
        link = res.json()["link"]
        tid = int(link.split("task=")[1])
        with tk.ctx() as ctx:
            t = model_of(tk).get_task(ctx, tid)
        assert t["title"] == title, text
        if due:
            assert t["due"] == due, text
        if time_:
            assert t["time"] == time_, text
        assert t["alerts"] == alerts, text
    with tk.ctx() as ctx:
        t = model_of(tk).search(ctx, "pay rent")[0]
        assert t["repeat"]["freq"] == "monthly" and t["repeat"]["month_day"] == 1
        assert model_of(tk).search(ctx, "buy milk")[0]["list_name"] == "Courses"
    # Free text with a date is only a suggestion (never preselected).
    found = palette(tk, "dentiste jeudi 10h")
    assert found["preselect"] != 0 or found["sections"][0]["id"] != "do"
    sug = next(s for s in found["sections"] if s["id"] == "suggestion")
    assert sug["rows"][0]["command"] == "tasks:new_task"


def test_ai_actions(tk):
    h = tk.headers()
    tools = {t["name"] for t in tk.client.get("/api/ai/tools").json()["tools"]}
    assert {"tasks__add_tasks", "tasks__complete_tasks", "tasks__find_tasks", "tasks__agenda"} <= tools
    t0 = today(tk)
    r = tk.client.post("/api/ai/tools/tasks__add_tasks", headers=h, json={"tasks": [
        {"title": "Renouveler l'assurance", "due": (t0 + timedelta(days=10)).isoformat(), "alerts": [10080], "list": "Papiers"},
        {"title": "Nettoyer la salle de bain", "repeat": {"freq": "weekly", "weekdays": [5]}, "steps": ["miroir", "douche"]}]}).json()
    added = r["result"]["added"]
    assert added[0]["list"] == "Papiers" and added[1]["due"] is not None
    found = tk.client.post("/api/ai/tools/tasks__find_tasks", headers=h, json={"query": "assurance"}).json()["result"]["tasks"]
    assert found[0]["title"] == "Renouveler l'assurance"
    r = tk.client.post("/api/ai/tools/tasks__complete_tasks", headers=h, json={"ids": [found[0]["id"]]}).json()
    assert r["result"]["tasks"][0]["done"]
    r = tk.client.post("/api/ai/tools/tasks__postpone_tasks", headers=h, json={"ids": [added[1]["id"]], "days": 2}).json()
    assert r["result"]["moved"] == 1
    assert tk.client.post("/api/ai/tools/tasks__complete_tasks", headers=h, json={"ids": [99999]}).status_code == 422
    agenda = tk.client.post("/api/ai/tools/tasks__agenda", headers=h, json={}).json()["result"]
    assert agenda["date"] == t0.isoformat()
    with tk.ctx() as ctx:
        text = tk.core.host.loaded["tasks"].spec.to_text(ctx)
    assert "Nettoyer la salle de bain" in text and "Lists:" in text
