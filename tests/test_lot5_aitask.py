"""Lot 5, AI Task: the schedule maths, once per slot (even with two passes and after a restart), runs through the
queue with read-only tools of the chosen apps, reports, notifications in the inbox, retention, the library of prompts
and commands (phrases, duplicates, confirmation, sharing, history), "Follow up in chat"."""
from __future__ import annotations

import json
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from ai_kit import ai, events, last, llm_server, post_json, send  # noqa: F401
from conftest import token
from oustal.ai import aitasks as A

PARIS = ZoneInfo("Europe/Paris")


def ts(*args):
    return datetime(*args, tzinfo=PARIS).timestamp()


def local(t):
    return datetime.fromtimestamp(t, PARIS).strftime("%Y-%m-%d %H:%M")


def task(**kw):
    base = {"frequency": "daily", "hour": 7, "minute": 0, "weekdays": "[0]", "day_of_month": 1, "interval_minutes": 30,
            "timezone": "Europe/Paris"}
    base.update(kw)
    return base


def test_schedule_maths():
    now = ts(2026, 11, 28, 6, 59)                                   # a Saturday
    assert local(A.compute_next(task(), now)) == "2026-11-28 07:00"
    assert local(A.compute_next(task(), ts(2026, 11, 28, 7, 0))) == "2026-11-29 07:00"
    assert local(A.compute_next(task(frequency="hourly", minute=15), ts(2026, 11, 28, 9, 20))) == "2026-11-28 10:15"
    assert local(A.compute_next(task(frequency="minutes", interval_minutes=45), ts(2026, 11, 28, 9, 20))) == "2026-11-28 09:45"
    assert local(A.compute_next(task(frequency="minutes", interval_minutes=720), ts(2026, 11, 28, 13, 0))) == "2026-11-29 00:00"
    assert local(A.compute_next(task(frequency="weekly", weekdays="[0, 2]", hour=18), now)) == "2026-11-30 18:00"
    assert local(A.compute_next(task(frequency="monthly", day_of_month=28, hour=8), ts(2026, 11, 28, 9, 0))) == "2026-12-28 08:00"
    # Daylight saving: 07:00 stays 07:00 local on both sides of the change (Paris, 29 March 2026).
    assert local(A.compute_next(task(), ts(2026, 3, 28, 8, 0))) == "2026-03-29 07:00"
    assert local(A.compute_next(task(hour=2, minute=30), ts(2026, 3, 28, 8, 0))) == "2026-03-29 03:30"  # the gap moves forward
    from oustal import i18n
    t = i18n.Translator("fr")
    assert A.describe(task(frequency="weekly", weekdays="[0, 2]", hour=7), t) == "Chaque semaine · Lun/Mer 07:00 (Europe/Paris)"
    assert A.describe(task(frequency="minutes", interval_minutes=120), t) == "Toutes les 2 h (Europe/Paris)"


def form(**kw):
    data = {"title": "Revue matinale", "prompt": "Fais le point de ma journée.", "model": "gemma-4-26b-a4b", "frequency": "daily",
            "time": "07:00", "timezone": "Europe/Paris", "enabled": "1", "notify_mode": "every", "concurrency": "allow"}
    data.update(kw)
    return data


def create(client, **kw):
    data = form(**kw)
    data["_csrf"] = token(client)
    r = client.post("/ai-task/tasks", data=data, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/ai-task/"), r.headers.get("location")
    return int(r.headers["location"].rsplit("/", 1)[1])


def test_create_run_now_report_and_inbox(ai):
    ai.core.host.run_ai_action(ai.admin, "tasks__add_tasks", {"tasks": [{"title": "Appeler la banque"}]})
    plan = [{"tool_calls": [{"name": "tasks__agenda", "arguments": {}}]},
            {"chunks": ["# Votre journée\n\n", "Une tâche : **Appeler la banque**."]}]
    ai.fake.script += plan
    tid = create(ai.client, apps=["tasks", "notes"])
    page = ai.client.get("/ai-task").text
    assert "Revue matinale" in page and "Chaque jour · 07:00 (Europe/Paris)" in page and "Pas encore exécutée" in page
    r = ai.client.post(f"/ai-task/{tid}/action", data={"_csrf": token(ai.client), "action": "run"}, follow_redirects=False)
    assert r.status_code == 303 and "?run=" in r.headers["location"]
    detail = ai.client.get(r.headers["location"]).text
    assert "Votre journée" in detail and "<strong>Appeler la banque</strong>" in detail and "Terminé" in detail
    run = ai.core.aitasks.runs(tid)[0]
    assert run["status"] == "success" and run["title"] == "Votre journée" and run["trigger"] == "manual"
    assert [r["name"] for r in run["tools"]] == ["tasks__agenda"]
    # The run only had read-only tools of the chosen apps.
    sent = [rq for rq in ai.fake.requests if rq.get("tools")][0]
    names = {t["function"]["name"] for t in sent["tools"]}
    assert "tasks__agenda" in names and "notes__find_notes" in names
    assert not names & {"tasks__add_tasks", "tasks__delete_tasks", "notes__create_note"} and not any(n.startswith("calendar") for n in names)
    assert "no person is watching" in sent["messages"][0]["content"]
    # The result lands in the inbox (and Telegram when set up), with a link to the run.
    inbox = ai.client.get("/api/notifications").json()["items"]
    assert inbox[0]["title"] == "Rapport prêt : Revue matinale" and inbox[0]["link"].startswith(f"/ai-task/{tid}?run=")
    # .md download and "Follow up in chat"
    md = ai.client.get(f"/ai-task/runs/{run['id']}.md")
    assert md.status_code == 200 and md.text.startswith("# Votre journée") and "attachment" in md.headers["content-disposition"]
    r = ai.client.post(f"/ai-task/runs/{run['id']}/follow-up", data={"_csrf": token(ai.client)}, follow_redirects=False)
    chat = ai.client.get(r.headers["location"]).text
    assert "Fais le point de ma journée." in chat and "Votre journée" in chat


def test_scheduler_runs_each_slot_once_and_survives_restarts(ai):
    ai.fake.script += [{"chunks": ["# Rapport\n\nun texte assez long pour ne pas être suspect, " * 2]}] * 3
    tid = create(ai.client, notify_mode="never")
    a = ai.core.aitasks
    t0 = a.get(ai.admin["id"], tid)
    due = t0["next_run_at"]
    a.wait = False                                            # claim without running, like two overlapping passes
    a._submit = lambda rid: None
    first = a.tick(now=due + 5)
    second = a.tick(now=due + 30)
    assert len(first) == 1 and second == []                   # one slot, one run
    with ai.core.db.tx() as conn:
        conn.execute("UPDATE ai_tasks SET next_run_at = ? WHERE id = ?", (due, tid))   # a racing pass re-reads the old time
        try:
            conn.execute("INSERT INTO ai_task_runs(task_id, status, trigger, slot, created_at) VALUES (?, 'pending', 'schedule', ?, ?)",
                         (tid, due, time.time()))
            dup = True
        except Exception:
            dup = False
    assert not dup                                            # the unique slot index refuses a second run of a slot
    # Down for three days: one run, not one per missed slot.
    with ai.core.db.tx() as conn:
        conn.execute("UPDATE ai_tasks SET next_run_at = ? WHERE id = ?", (due + 86400, tid))
    later = a.tick(now=due + 4 * 86400)
    assert len(later) == 1
    nxt = a.get(ai.admin["id"], tid)["next_run_at"]
    assert nxt > due + 4 * 86400 and local(nxt).endswith("07:00")
    # Restart: a running run is failed (never replayed); a pending one is started.
    ids = [r["id"] for r in a.runs(tid)]
    with ai.core.db.tx() as conn:
        conn.execute("UPDATE ai_task_runs SET status = 'running' WHERE id = ?", (ids[0],))
    restarted = A.AITasks(ai.core)
    restarted.wait = True
    restarted.tick(now=due + 4 * 86400 + 60)
    runs = {r["id"]: r for r in restarted.runs(tid)}
    assert runs[ids[0]]["status"] == "failed" and "redémarrage" in runs[ids[0]]["error"]
    assert runs[ids[1]]["status"] == "success"


def test_skip_mode_and_pause(ai):
    tid = create(ai.client, concurrency="skip", notify_mode="never")
    a = ai.core.aitasks
    a.recover()                                               # the start of the process is behind us
    with ai.core.db.tx() as conn:
        conn.execute("INSERT INTO ai_task_runs(task_id, status, trigger, created_at) VALUES (?, 'running', 'manual', ?)", (tid, time.time()))
    due = a.get(ai.admin["id"], tid)["next_run_at"]
    assert a.tick(now=due + 1) == []                          # still going: this slot is skipped
    assert a.get(ai.admin["id"], tid)["next_run_at"] > due
    ai.client.post(f"/ai-task/{tid}/action", data={"_csrf": token(ai.client), "action": "pause"})
    assert "En pause" in ai.client.get("/ai-task").text
    assert a.tick(now=due + 3 * 86400) == []


def test_notification_modes_failures_and_retention(ai):
    tid = create(ai.client, notify_mode="failures")
    a = ai.core.aitasks
    long = "# Bilan\n\n" + "Tout va bien aujourd'hui, rien à signaler de particulier. " * 3
    ai.fake.script += [{"chunks": [long]}, {"chunks": [long]}, {"status": 500}, {"status": 500}, {"status": 500}, {"chunks": [long]},
                       {"chunks": ["Je n'ai pas accès à ces données."]}]
    titles = []
    for _ in range(7):
        a.run_now(ai.admin["id"], tid)
        items = ai.client.get("/api/notifications").json()["items"]
        titles.append(items[0]["title"] if items else "")
    # first success, (second success: nothing), failure, failure, 3rd failure in a row (one alert), recovery, warning
    assert titles[0] == "Rapport prêt : Revue matinale"
    assert titles[1] == titles[0]
    assert titles[2] == "Tâche IA en échec" and titles[4] == "Tâche IA en échec à répétition"
    assert titles[5] == "Rapport prêt : Revue matinale" and titles[6] == "Tâche IA à vérifier"
    statuses = [r["status"] for r in a.runs(tid)]
    assert statuses[0] == "warning" and statuses.count("failed") == 3
    with ai.core.db.tx() as conn:
        conn.execute("UPDATE ai_tasks SET retention_runs = 3 WHERE id = ?", (tid,))
    ai.fake.script.append({"chunks": [long]})
    a.run_now(ai.admin["id"], tid)
    assert len(a.runs(tid)) == 3


def test_validation_limits_duplicate_delete_and_privacy(ai):
    r = ai.client.post("/ai-task/tasks", data={**form(title=""), "_csrf": token(ai.client)}, follow_redirects=False)
    assert r.headers["location"] == "/ai-task"
    r = ai.client.post("/ai-task/tasks", data={**form(model="unknown"), "_csrf": token(ai.client)}, follow_redirects=False)
    assert r.headers["location"] == "/ai-task"
    tid = create(ai.client, frequency="weekly", weekdays=["0", "4"])
    t = ai.core.aitasks.get(ai.admin["id"], tid)
    assert json.loads(t["weekdays"]) == [0, 4]
    ai.client.post(f"/ai-task/{tid}/action", data={"_csrf": token(ai.client), "action": "duplicate"})
    copies = ai.core.aitasks.list(ai.admin["id"])
    assert len(copies) == 2 and any(c["title"].endswith("(copie)") and not c["enabled"] for c in copies)
    # Claire sees none of it.
    assert ai.member.get(f"/ai-task/{tid}").status_code == 404
    assert ai.member.post(f"/ai-task/{tid}/action", data={"_csrf": token(ai.member), "action": "run"}).status_code == 404
    assert "Revue matinale" not in ai.member.get("/ai-task").text
    run = ai.core.aitasks.run_now(ai.admin["id"], tid)
    assert ai.member.get(f"/ai-task/runs/{run}.md").status_code == 404
    ai.client.post(f"/ai-task/{tid}/action", data={"_csrf": token(ai.client), "action": "delete"})
    assert ai.client.get(f"/ai-task/{tid}").status_code == 404
    with ai.core.db.tx() as conn:
        for i in range(30):
            conn.execute("INSERT INTO ai_tasks(user_id, title, prompt, created_at, updated_at) VALUES (?,?,?,?,?)",
                         (ai.claire["id"], f"t{i}", "p", time.time(), time.time()))
    with pytest.raises(A.TaskError):
        ai.core.aitasks.create(ai.claire, form(), __import__("oustal.i18n", fromlist=["Translator"]).Translator("fr"))


def test_hermes_task_and_model_gone(ai):
    tid = create(ai.client, model="qwen3.8-27b", notify_mode="never")
    from oustal.ai import providers
    with ai.core.db.tx() as conn:
        providers.update(ai.core, conn, 1, selected=["gemma-4-26b-a4b"])
    rid = ai.core.aitasks.run_now(ai.admin["id"], tid)
    run = ai.core.aitasks.run(ai.admin["id"], rid)
    assert run["status"] == "failed" and "plus disponible" in run["error"]


def test_library_prompts_commands_phrases_and_history(ai):
    c = ai.client

    def save(**kw):
        r = c.post("/ai-task/library", data={"_csrf": token(c), **kw}, follow_redirects=False)
        assert r.status_code == 303
    save(name="Courses", kind="prompt", body="Fais ma liste de courses pour {jours} jours.", phrases="")
    save(name="Pain", kind="tool", target_tool="tasks__add_tasks", args='{"tasks": [{"title": "Acheter du pain"}]}',
         phrases="ajoute du pain\nil faut du pain", reply="C'est noté.")
    save(name="Tâche libre", kind="tool", target_tool="tasks__find_tasks", args="{}", phrases="cherche {query}")
    save(name="Ménage", kind="tool", target_tool="tasks__delete_tasks", args='{"ids": [1]}', phrases="efface tout")
    items = {i["name"]: i for i in ai.core.aitasks.items(ai.admin["id"])}
    assert items["Ménage"]["confirm"] == 1                     # a destructive tool always asks first
    # The "/" menu
    menu = c.get("/api/ai-task/library?q=cour").json()
    assert [i["name"] for i in menu["items"]] == ["Courses"] and menu["items"][0]["body"].startswith("Fais ma liste")
    assert c.get("/api/ai-task/library?q=pain").json()["items"][0]["kind"] == "tool"
    # A phrase typed as a whole message runs its command (polite words and punctuation ignored).
    res, evs = send(c, "S'il te plaît, ajoute du pain !")
    assert res["turn_id"] is None and res["command"]["message"] == "C'est noté."
    titles = [t["title"] for t in ai.core.host.run_ai_action(ai.admin, "tasks__find_tasks", {})["tasks"]]
    assert titles == ["Acheter du pain"]
    chat = c.get(res["url"]).text
    assert "C&#39;est noté." in chat and "o-tools" in chat
    # Variables fill the argument of the same name.
    res, _ = send(c, "cherche pain")
    assert "Acheter du pain" in res["command"]["message"]
    # A command that asks first never runs from a typed phrase; the menu needs "confirmed".
    res, _ = send(c, "efface tout")
    assert "confirmation" in res["command"]["message"]
    r = post_json(c, f"/api/ai-task/library/{items['Ménage']['id']}/run", {"source": "menu"})
    assert r.status_code == 409
    # Duplicate phrases: saying it runs nothing, and the list warns.
    save(name="Pain bis", kind="tool", target_tool="tasks__find_tasks", args="{}", phrases="ajoute du pain")
    res, evs = send(c, "ajoute du pain")
    assert res["turn_id"] is not None                          # went to the model instead
    assert "Une autre commande utilise" in c.get("/ai-task?tab=commands").text
    hist = c.get("/ai-task?tab=history").text
    assert "Pain" in hist and "tapée" in hist
    # Sharing shares the phrasing, not access: Claire runs Louis's shared command as herself.
    pid = items["Pain"]["id"]
    c.post(f"/ai-task/library/{pid}", data={"_csrf": token(c), "name": "Pain", "kind": "tool", "target_tool": "tasks__add_tasks",
                                            "args": '{"tasks": [{"title": "Pain de Claire"}]}', "phrases": "pain partagé",
                                            "shared": "1", "enabled": "1"})
    r = post_json(ai.member, f"/api/ai-task/library/{pid}/run", {"source": "library"})
    assert r.status_code == 200
    assert [t["title"] for t in ai.core.host.run_ai_action(ai.claire, "tasks__find_tasks", {})["tasks"]] == ["Pain de Claire"]
    assert "Pain de Claire" not in json.dumps(ai.core.host.run_ai_action(ai.admin, "tasks__find_tasks", {}))
    # Only the owner edits or deletes.
    r = ai.member.post(f"/ai-task/library/{pid}", data={"_csrf": token(ai.member), "action": "delete"}, follow_redirects=False)
    assert r.status_code == 404
    assert "de louis" in ai.member.get("/ai-task?tab=commands").text


def test_ai_task_pages_render(ai):
    for tab in ("tasks", "commands", "prompts", "history"):
        page = ai.client.get(f"/ai-task?tab={tab}")
        assert page.status_code == 200
    page = ai.client.get("/ai-task").text
    assert "Ma semaine à venir" in page and "Aucune tâche IA" in page and 'id="task-starter-week"' in page
    assert "<script>" not in page and " style=" not in page
