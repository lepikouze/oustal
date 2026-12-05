"""The app through its pages and actions: quick add, editor, ticking (repeats included), undo, moving, steps, lists,
settings, pages without errors, no inline script or style (CSP), complete translations, the database schema."""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path

from tasks_kit import tk  # noqa: F401  (fixture)


APP = "/apps/tasks"


def get(tk, tid, user=None):
    with tk.ctx(user) as ctx:
        return model_of(tk).get_task(ctx, tid)


def model_of(tk):
    import importlib
    return importlib.import_module(tk.core.host.loaded["tasks"].module_name + ".model")


def today(tk):
    with tk.ctx() as ctx:
        return ctx.now().date()


def test_starting_lists_and_pages(tk):
    for path in ("/", "/upcoming", "/lists", "/lists/high", "/lists/done", "/settings", "/lists?q=x", "/export.json"):
        r = tk.client.get(APP + path)
        assert r.status_code == 200, (path, r.text[:300])
    with tk.ctx() as ctx:
        names = [(l["name"], l["emoji"], l["is_inbox"]) for l in model_of(tk).lists(ctx)]
    assert names[0] == ("Boîte de réception", "📥", True)
    assert [n for n, _, _ in names] == ["Boîte de réception", "Perso", "Maison", "Travail", "Courses"]


def test_quick_add_defaults_by_place(tk):
    t0 = today(tk)
    a = get(tk, tk.add("appeler Paul", today="1"))
    assert a["due"] == t0.isoformat() and a["list_inbox"] and a["alerts"] == []
    with tk.ctx() as ctx:
        shopping = [l for l in model_of(tk).lists(ctx) if l["name"] == "Courses"][0]
    b = get(tk, tk.add("lait", list_id=str(shopping["id"])))
    assert b["list_id"] == shopping["id"] and b["due"] is None
    c = get(tk, tk.add("dentiste", day=(t0 + timedelta(days=3)).isoformat()))
    assert c["due"] == (t0 + timedelta(days=3)).isoformat()
    d = get(tk, tk.add("rapport demain 15h #travail !!!"))
    assert d["time"] == "15:00" and d["alerts"] == [0] and d["priority"] == 3 and d["list_name"] == "Travail"
    r = tk.client.post(APP + "/add", data={"text": "   "}, headers=tk.headers())
    assert r.status_code == 400
    # Without JavaScript: a form post redirects back.
    r = tk.client.post(APP + "/add", data={"_csrf": tk.headers()["X-CSRF-Token"], "text": "sans js", "next": "/upcoming"},
                       follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == APP + "/upcoming"


def test_parse_preview(tk):
    r = tk.client.get(APP + "/api/parse", params={"text": "lait #courses demain 9h !!"}).json()
    kinds = [c["kind"] for c in r["chips"]]
    assert r["title"] == "lait" and kinds == ["when", "list", "priority p2"]
    r = tk.client.get(APP + "/api/parse", params={"text": "sport tous les lundis"}).json()
    assert [c["kind"] for c in r["chips"]] == ["when", "repeat"] and r["chips"][1]["text"] == "chaque semaine le lun."


def test_toggle_and_undo_and_repeat(tk):
    h = tk.headers()
    t0 = today(tk)
    tid = tk.add("plain", today="1")
    r = tk.client.post(f"{APP}/t/{tid}/toggle", headers=h).json()
    assert r["done"] and r["undo"] and "plain" in r["message"]
    assert tk.client.post(f"{APP}/undo/{r['undo']}", headers=h).status_code == 200
    assert not get(tk, tid)["done"]
    assert tk.client.post(f"{APP}/undo/{r['undo']}", headers=h).status_code == 404        # once only
    # A daily repeat stays open, moves to tomorrow and has its steps unticked; the log keeps the completion.
    rid = tk.add("vitamines tous les jours")
    s = tk.client.post(f"{APP}/t/{rid}/steps", data={"title": "une"}, headers=h).json()
    tk.client.post(f"{APP}/t/{rid}/steps/{s['id']}", data={"done": "1"}, headers=h)
    r = tk.client.post(f"{APP}/t/{rid}/toggle", headers=h).json()
    t = get(tk, rid)
    assert not t["done"] and t["due"] == (t0 + timedelta(days=1)).isoformat() and t["steps_done"] == 0
    assert "demain" in r["message"]
    page = tk.client.get(APP + "/").text
    assert "Fait aujourd&#39;hui (1)" in page or "Fait aujourd'hui (1)" in page
    tk.client.post(f"{APP}/undo/{r['undo']}", headers=h)
    t = get(tk, rid)
    assert t["due"] == t0.isoformat() and t["steps_done"] == 1
    # Reopening a done task removes its log entry.
    tk.client.post(f"{APP}/t/{tid}/toggle", headers=h)
    tk.client.post(f"{APP}/t/{tid}/toggle", headers=h)
    with tk.ctx() as ctx:
        assert model_of(tk).log_count(ctx) == 0


def test_editor_saves_fields(tk):
    h = tk.headers()
    t0 = today(tk)
    tid = tk.add("éditer moi")
    assert tk.client.get(f"{APP}/t/{tid}?panel=1").status_code == 200
    with tk.ctx() as ctx:
        work = [l for l in model_of(tk).lists(ctx) if l["name"] == "Travail"][0]
    form = {"form": "editor", "title": "édité", "notes": "des notes", "due": (t0 + timedelta(days=2)).isoformat(),
            "time": "10:30", "alerts[]": ["0", "1440"], "freq": "weekly", "interval": "2", "weekdays[]": ["1", "3"],
            "priority": "2", "list_id": str(work["id"]), "tags": "appels, @courses"}
    assert tk.client.post(f"{APP}/t/{tid}", data=form, headers=h).status_code == 200
    t = get(tk, tid)
    assert (t["title"], t["notes"], t["time"], t["alerts"], t["priority"], t["list_id"], t["tags"]) == \
        ("édité", "des notes", "10:30", [0, 1440], 2, work["id"], ["appels", "courses"])
    assert t["repeat"]["freq"] == "weekly" and t["repeat"]["interval"] == 2 and t["repeat"]["weekdays"] == [1, 3]
    # Presets and "make it all day".
    tk.client.post(f"{APP}/t/{tid}", data={"preset": "tomorrow"}, headers=h)
    assert get(tk, tid)["due"] == (t0 + timedelta(days=1)).isoformat()
    tk.client.post(f"{APP}/t/{tid}", data={"clear_time": "1"}, headers=h)
    assert get(tk, tid)["time"] is None
    # "No date" clears the time, the reminders and the repeat.
    tk.client.post(f"{APP}/t/{tid}", data={"preset": "none"}, headers=h)
    t = get(tk, tid)
    assert t["due"] is None and t["alerts"] == [] and t["repeat"] is None
    # Choosing "Weekly" without days picks the due day's weekday; a repeat without a day gets its first occurrence.
    tk.client.post(f"{APP}/t/{tid}", data={"freq": "weekly"}, headers=h)
    t = get(tk, tid)
    assert t["due"] == t0.isoformat() and t["repeat"]["weekdays"] == [t0.weekday()]
    assert tk.client.post(f"{APP}/t/{tid}", data={"due": "not-a-date"}, headers=h).status_code == 400
    assert tk.client.post(f"{APP}/t/{tid}", data={"time": "25:00"}, headers=h).status_code == 400


def test_move_delete_and_overdue(tk):
    h = tk.headers()
    t0 = today(tk)
    a = tk.add("vieux", day=(t0 - timedelta(days=3)).isoformat())
    b = tk.add("vieux aussi", day=(t0 - timedelta(days=1)).isoformat())
    page = tk.client.get(APP + "/").text
    assert "En retard · 2" in page
    r = tk.client.post(APP + "/overdue/today", headers=h).json()
    assert get(tk, a)["due"] == t0.isoformat() and get(tk, b)["due"] == t0.isoformat() and "2" in r["message"]
    tk.client.post(f"{APP}/undo/{r['undo']}", headers=h)
    assert get(tk, a)["due"] == (t0 - timedelta(days=3)).isoformat()
    r = tk.client.post(f"{APP}/t/{a}/move", data={"day": "tomorrow"}, headers=h).json()
    assert get(tk, a)["due"] == (t0 + timedelta(days=1)).isoformat() and "demain" in r["message"]
    r = tk.client.post(f"{APP}/t/{a}/move", data={"day": "next_week"}, headers=h)
    assert date.fromisoformat(get(tk, a)["due"]).weekday() == 0
    r = tk.client.post(f"{APP}/t/{a}/delete", headers=h).json()
    assert tk.client.get(f"{APP}/t/{a}").status_code == 404
    tk.client.post(f"{APP}/undo/{r['undo']}", headers=h)
    assert get(tk, a)["title"] == "vieux"


def test_steps(tk):
    h = tk.headers()
    tid = tk.add("projet")
    ids = [tk.client.post(f"{APP}/t/{tid}/steps", data={"title": n}, headers=h).json()["id"] for n in ("a", "b", "c")]
    tk.client.post(f"{APP}/t/{tid}/steps/order", json={"order": [ids[2], ids[0], ids[1]]}, headers=h)
    tk.client.post(f"{APP}/t/{tid}/steps/{ids[0]}", data={"title": "A!"}, headers=h)
    r = tk.client.post(f"{APP}/t/{tid}/steps/{ids[1]}/delete", headers=h).json()
    with tk.ctx() as ctx:
        assert [s["title"] for s in model_of(tk).steps(ctx, tid)] == ["c", "A!"]
    tk.client.post(f"{APP}/undo/{r['undo']}", headers=h)
    with tk.ctx() as ctx:
        assert [s["title"] for s in model_of(tk).steps(ctx, tid)] == ["c", "A!", "b"]
    assert "1/3" not in tk.client.get(APP + "/upcoming").text      # no step ticked: 0/3
    assert "0/3" in tk.client.get(APP + "/upcoming").text


def test_lists_create_edit_reorder_delete(tk):
    h = tk.headers()
    r = tk.client.post(APP + "/lists/new", data={"name": "Vacances", "emoji": "🏖️", "color": "#2C9CC8"}, headers=h).json()
    lid = r["id"]
    page = tk.client.get(f"{APP}/lists/{lid}").text
    assert "Vacances" in page
    tk.add("valise", list_id=str(lid))
    tk.add("passeport", list_id=str(lid))
    with tk.ctx() as ctx:
        ids = [t["id"] for t in model_of(tk).tasks(ctx, "t.list_id = :l", {"l": lid}, order="t.position")]
    tk.client.post(f"{APP}/lists/{lid}/order", json={"order": list(reversed(ids))}, headers=h)
    with tk.ctx() as ctx:
        assert [t["id"] for t in model_of(tk).tasks(ctx, "t.list_id = :l", {"l": lid}, order="t.position")] == list(reversed(ids))
    tk.client.post(f"{APP}/lists/{lid}", data={"name": "Vacances d'été", "emoji": "nope", "color": "#000000"}, headers=h)
    with tk.ctx() as ctx:
        lst = model_of(tk).get_list(ctx, lid)
    assert lst["name"] == "Vacances d'été" and lst["emoji"] == "" and lst["color"] == "#2C9CC8"
    with tk.ctx() as ctx:
        all_ids = [l["id"] for l in model_of(tk).lists(ctx)]
    tk.client.post(APP + "/lists/order", json={"order": [lid] + all_ids[1:-1]}, headers=h)
    with tk.ctx() as ctx:
        order = [l["id"] for l in model_of(tk).lists(ctx)]
    assert order[0] == all_ids[0] and order[1] == lid           # the Inbox stays first
    r = tk.client.post(f"{APP}/lists/{lid}/delete", headers=h).json()
    with tk.ctx() as ctx:
        box = model_of(tk).inbox(ctx)
        assert {t["title"] for t in model_of(tk).tasks(ctx, "t.list_id = :l", {"l": box["id"]})} == {"valise", "passeport"}
    tk.client.post(f"{APP}/undo/{r['undo']}", headers=h)
    with tk.ctx() as ctx:
        assert {t["title"] for t in model_of(tk).tasks(ctx, "t.list_id = :l", {"l": lid})} == {"valise", "passeport"}
    assert tk.client.post(f"{APP}/lists/{box['id']}/delete", headers=h).status_code == 400   # the Inbox stays
    assert tk.client.post(APP + "/lists/new", data={"name": ""}, headers=h).status_code == 400


def test_clear_completed_and_completed_view(tk):
    h = tk.headers()
    tid = tk.add("fini")
    tk.client.post(f"{APP}/t/{tid}/toggle", headers=h)
    page = tk.client.get(APP + "/lists/done").text
    assert "fini" in page and "1 ces 7 derniers jours · 1 en tout" in page
    with tk.ctx() as ctx:
        box = model_of(tk).inbox(ctx)["id"]
    r = tk.client.post(f"{APP}/lists/{box}/clear", headers=h).json()
    assert tk.client.get(f"{APP}/t/{tid}").status_code == 404 and "1" in r["message"]


def test_settings(tk):
    h = tk.headers()
    r = tk.client.post(APP + "/settings", data={"form": "reminders", "default_time": "07:45", "week_start": "6"}, headers=h).json()
    assert r["prefs"] == {"default_time": "07:45", "alert_timed": False, "week_start": 6}
    r = tk.client.post(APP + "/settings", data={"form": "reminders", "alert_timed": "1", "default_time": "nope"}, headers=h)
    assert r.status_code == 400
    tid = tk.add("x demain 10h")
    assert get(tk, tid)["alerts"] == []                  # "remind me at the time" is off since the first post


def test_no_inline_script_or_style(tk):
    tid = tk.add("csp demain 9h")
    for path in ("/", "/upcoming", "/lists", "/settings", f"/t/{tid}", f"/t/{tid}?panel=1"):
        html = tk.client.get(APP + path).text
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), path
        assert " style=" not in html and "<style" not in html, path
        assert not re.search(r"\son[a-z]+=", html), path
    csp = tk.client.get(APP + "/").headers["content-security-policy"]
    assert "'unsafe-inline'" not in csp.split("script-src")[1].split(";")[0]
    assert tk.client.get(APP + f"/static/{_manifest_version()}/tasks.js").status_code == 200
    assert tk.client.get(APP + f"/static/{_manifest_version()}/tasks.css").status_code == 200


def test_translations_complete_and_used():
    root = Path(__file__).parent.parent
    fr = json.loads((root / "locales" / "fr.json").read_text())
    en = json.loads((root / "locales" / "en.json").read_text())
    assert set(fr) == set(en)
    for key in fr:
        kinds = {type(fr[key]), type(en[key])}
        assert kinds <= {str, dict} or len(kinds) == 1, key          # a plural in one language may be plain in the other
        for v in (fr[key], en[key]):
            if isinstance(v, dict):
                assert set(v) == {"one", "other"}, key
    text = "\n".join(p.read_text() for p in list((root / "templates").glob("*.html")) + list((root / "tasks").glob("*.py")))
    used = set(re.findall(r"""['"](tasks\.[a-z_.0-9]+[a-z0-9])['"]""", text))
    dynamic = ("tasks.list.", "tasks.colour.", "tasks.freq.", "tasks.priority.", "tasks.unit.", "tasks.rep.every.")
    missing = sorted(k for k in used if k not in fr and not k.startswith(dynamic) and not k.endswith(".json"))
    assert missing == []
    for prefix, names in (("tasks.list.", ("inbox", "personal", "home", "work", "shopping")),
                          ("tasks.freq.", ("none", "daily", "weekly", "monthly", "yearly")),
                          ("tasks.priority.", ("0", "1", "2", "3")), ("tasks.unit.", ("daily", "weekly", "monthly", "yearly")),
                          ("tasks.rep.every.", ("daily", "weekly", "monthly", "yearly")),
                          ("tasks.colour.", ("blue", "terracotta", "green", "purple", "amber", "berry", "sky", "brown"))):
        for n in names:
            assert prefix + n in fr, prefix + n


def test_english_interface(tk):
    from oustal import accounts
    with tk.core.db.tx() as conn:
        accounts.update(conn, tk.user["id"], lang="en")
    page = tk.client.get(APP + "/").text
    assert "Add a task for today" in page and "Today" in page
    tid = tk.add("call mum tomorrow 6pm")
    assert "Tomorrow 18:00" in tk.client.get(APP + "/upcoming").text or "18:00" in tk.client.get(APP + "/upcoming").text
    assert tk.client.post(f"{APP}/t/{tid}/toggle", headers=tk.headers()).json()["message"] == 'Completed "call mum"'


def test_schema(tk):
    import sqlite3
    db = sqlite3.connect(tk.core.host.db_path("tasks"))
    assert db.execute("PRAGMA user_version").fetchone()[0] == 2
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"lists", "list_members", "tasks", "steps", "log", "prefs", "undo"} <= tables


def _manifest_version():
    import re
    from pathlib import Path
    toml = Path(__file__).resolve().parent.parent / "oustal-app.toml"
    return re.search(r'^version = "([^"]+)"', toml.read_text(), re.M).group(1)
