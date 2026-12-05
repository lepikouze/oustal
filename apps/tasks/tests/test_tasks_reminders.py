"""Reminders through the core (inbox + Telegram via notify): once per occurrence with a fake clock, after a restart,
after downtime, all-day tasks at the person's time, repeats moving to their next occurrence, never for a time that
was already past when the task was scheduled, never for a done task."""
from __future__ import annotations

import importlib
from datetime import datetime, timedelta

from oustal import notify
from oustal.config import Config
from oustal.main import create_app

from tasks_kit import tk  # noqa: F401  (fixture)

APP = "/apps/tasks"


def model_of(tk):
    return importlib.import_module(tk.core.host.loaded["tasks"].module_name + ".model")


def local(tk, day, clock):
    with tk.ctx() as ctx:
        h, m = (int(x) for x in clock.split(":"))
        return datetime(day.year, day.month, day.day, h, m, tzinfo=ctx.now().tzinfo)


def today(tk):
    with tk.ctx() as ctx:
        return ctx.now().date()


def inbox(tk, user=None):
    items, _ = notify.inbox(tk.core, (user or tk.user)["id"], limit=100)
    return items


def test_once_per_occurrence_even_after_a_restart(tk):
    tomorrow = today(tk) + timedelta(days=1)
    tid = tk.add("appeler la banque demain 10h")
    at = local(tk, tomorrow, "10:00")
    assert tk.core.host.deliver_due_reminders(now=at - timedelta(minutes=1)) == 0       # not yet
    assert tk.core.host.deliver_due_reminders(now=at + timedelta(seconds=20)) == 1
    assert tk.core.host.deliver_due_reminders(now=at + timedelta(minutes=1)) == 0       # once
    got = [i for i in inbox(tk) if i["title"] == "appeler la banque"]
    assert len(got) == 1 and got[0]["body"] == "C'est l'heure" and got[0]["link"] == f"{APP}/?task={tid}"
    # A new process on the same data (restart) does not send it again.
    again = create_app(Config.from_env(data=tk.core.config.data, reminders_loop=False))
    again.state.core.sync_notifications = True
    assert again.state.core.host.deliver_due_reminders(now=at + timedelta(minutes=2)) == 0
    again.state.core.close()


def test_catch_up_after_downtime_and_notes_in_the_body(tk):
    tomorrow = today(tk) + timedelta(days=1)
    tid = tk.add("vétérinaire demain 9h")
    tk.client.post(f"{APP}/t/{tid}", data={"notes": "carnet de vaccination", "alerts[]": ["30"], "form": "editor"}, headers=tk.headers())
    at = local(tk, tomorrow, "08:30")
    assert tk.core.host.deliver_due_reminders(now=at + timedelta(hours=2)) == 1         # the loop was down for 2 h
    got = [i for i in inbox(tk) if i["title"] == "vétérinaire"][0]
    assert got["body"] == "Dans 30 min · carnet de vaccination"


def test_all_day_task_reminds_at_the_persons_time(tk):
    h = tk.headers()
    day = today(tk) + timedelta(days=3)
    tid = tk.add("anniversaire Léa", day=day.isoformat())
    tk.client.post(APP + "/settings", data={"form": "reminders", "alert_timed": "1", "default_time": "07:30", "week_start": "0"}, headers=h)
    tk.client.post(f"{APP}/t/{tid}", data={"form": "editor", "alerts[]": ["0", "1440"]}, headers=h)
    eve = local(tk, day - timedelta(days=1), "07:30")
    assert tk.core.host.deliver_due_reminders(now=eve + timedelta(seconds=5)) == 1
    assert [i["body"] for i in inbox(tk) if i["title"] == "anniversaire Léa"] == ["Pour demain"]
    assert tk.core.host.deliver_due_reminders(now=local(tk, day, "07:30") + timedelta(seconds=5)) == 1
    assert sorted(i["body"] for i in inbox(tk) if i["title"] == "anniversaire Léa") == ["Pour demain", "À faire aujourd'hui"]


def test_repeat_reminds_each_occurrence(tk):
    t0 = today(tk)
    tid = tk.add("pilule tous les jours 8h")
    first = model_of(tk)
    with tk.ctx() as ctx:
        due = first.get_task(ctx, tid)["due"]
    assert due in (t0.isoformat(), (t0 + timedelta(days=1)).isoformat())
    from datetime import date
    d = date.fromisoformat(due)
    at = local(tk, d, "08:00")
    if at > datetime.now(at.tzinfo):
        assert tk.core.host.deliver_due_reminders(now=at + timedelta(seconds=10)) == 1
    tk.client.post(f"{APP}/t/{tid}/toggle", headers=tk.headers())
    with tk.ctx() as ctx:
        nxt = date.fromisoformat(first.get_task(ctx, tid)["due"])
    assert nxt > d
    at2 = local(tk, nxt, "08:00")
    assert tk.core.host.deliver_due_reminders(now=at2 + timedelta(seconds=10)) == 1
    assert tk.core.host.deliver_due_reminders(now=at2 + timedelta(minutes=5)) == 0


def test_no_reminder_for_a_time_already_past_or_a_done_task(tk):
    h = tk.headers()
    yesterday = today(tk) - timedelta(days=1)
    tid = tk.add("rattrapage")
    tk.client.post(f"{APP}/t/{tid}", data={"due": yesterday.isoformat(), "time": "10:00", "alerts[]": ["0"], "form": "editor"}, headers=h)
    assert tk.core.host.deliver_due_reminders(now=local(tk, yesterday, "10:00") + timedelta(minutes=1)) == 0
    done = tk.add("déjà fait demain 11h")
    tk.client.post(f"{APP}/t/{done}/toggle", headers=h)
    assert tk.core.host.deliver_due_reminders(now=local(tk, today(tk) + timedelta(days=1), "11:00") + timedelta(seconds=5)) == 0
    # The reminders hook also feeds the sidebar card and "Needs you" (reminders due in the last hour).
    soon = tk.add("bientôt demain 12h")
    with tk.ctx() as ctx:
        hook = tk.core.host.loaded["tasks"].spec.reminders
        at = local(tk, today(tk) + timedelta(days=1), "12:00")
        found = hook(ctx, at - timedelta(minutes=1), at + timedelta(minutes=1))
    assert [r.title for r in found] == ["bientôt"] and found[0].key.startswith(f"t{soon}:")


def test_changing_the_time_gives_a_new_occurrence(tk):
    h = tk.headers()
    tomorrow = today(tk) + timedelta(days=1)
    tid = tk.add("rdv demain 14h")
    assert tk.core.host.deliver_due_reminders(now=local(tk, tomorrow, "14:00") + timedelta(seconds=5)) == 1
    tk.client.post(f"{APP}/t/{tid}", data={"time": "16:00"}, headers=h)
    assert tk.core.host.deliver_due_reminders(now=local(tk, tomorrow, "16:00") + timedelta(seconds=5)) == 1
