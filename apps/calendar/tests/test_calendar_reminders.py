"""Event reminders through the core (notify: inbox + Telegram), once per occurrence with a fake clock, after a restart,
after downtime, for each occurrence of a repeat, all-day events at 09:00, never for a time already past when the event
was written, and only to the people whose calendar it is."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from oustal import notify
from oustal.config import Config
from oustal.main import create_app

from cal_kit import APP, cal  # noqa: F401


def inbox(cal, user=None):
    items, _ = notify.inbox(cal.core, (user or cal.user)["id"], limit=100)
    return items


def future(cal, days=2):
    with cal.ctx() as ctx:
        return ctx.now().date() + timedelta(days=days)


def test_once_per_occurrence_even_after_a_restart(cal):
    d = future(cal)
    eid = cal.create(title="Dentiste", start_date=d.isoformat(), start_time="10:00", end_date=d.isoformat(), end_time="11:00",
                     location="Cabinet", **{"reminders[]": ["10"]})
    at = cal.local(d.year, d.month, d.day, 9, 50)
    assert cal.core.host.deliver_due_reminders(now=at - timedelta(minutes=1)) == 0
    assert cal.core.host.deliver_due_reminders(now=at + timedelta(seconds=20)) == 1
    assert cal.core.host.deliver_due_reminders(now=at + timedelta(minutes=1)) == 0
    got = [i for i in inbox(cal) if i["title"] == "Dentiste"]
    assert len(got) == 1 and got[0]["body"].startswith("Dans 10 min") and "Cabinet" in got[0]["body"]
    assert got[0]["link"] == f"{APP}/e/{eid}"
    again = create_app(Config.from_env(data=cal.core.config.data, reminders_loop=False))
    again.state.core.sync_notifications = True
    assert again.state.core.host.deliver_due_reminders(now=at + timedelta(minutes=2)) == 0
    again.state.core.close()


def test_catch_up_after_downtime_and_several_reminders(cal):
    d = future(cal)
    cal.create(title="Train", start_date=d.isoformat(), start_time="08:00", end_date=d.isoformat(), end_time="09:00",
               **{"reminders[]": ["0", "60"]})
    seven = cal.local(d.year, d.month, d.day, 7, 0)
    assert cal.core.host.deliver_due_reminders(now=seven + timedelta(hours=2)) == 2          # the loop was down for 2 h
    bodies = sorted(i["body"].split(" · ")[0] for i in inbox(cal) if i["title"] == "Train")
    assert bodies == ["Dans 1 h", "Maintenant"]


def test_each_occurrence_of_a_repeat_and_deleted_ones(cal):
    d = future(cal)
    eid = cal.create(title="Yoga", start_date=d.isoformat(), start_time="18:00", end_date=d.isoformat(), end_time="19:00",
                     repeat="daily", **{"reminders[]": ["30"]})
    for i in range(3):
        day = d + timedelta(days=i)
        assert cal.core.host.deliver_due_reminders(now=cal.local(day.year, day.month, day.day, 17, 31)) == 1
    # Delete the next occurrence: no reminder for it.
    stamp = cal.mod("recur").stamp_of(cal.local((d + timedelta(days=3)).year, (d + timedelta(days=3)).month, (d + timedelta(days=3)).day, 18), False)
    cal.client.post(APP + f"/e/{eid}/delete", data={"scope": "this", "occ": stamp}, headers=cal.headers())
    day = d + timedelta(days=3)
    assert cal.core.host.deliver_due_reminders(now=cal.local(day.year, day.month, day.day, 17, 31)) == 0
    assert len([i for i in inbox(cal) if i["title"] == "Yoga"]) == 3


def test_all_day_reminders_at_nine_and_moved_events_remind_again(cal):
    d = future(cal, 3)
    cal.create(title="Anniversaire", all_day="1", start_date=d.isoformat(), end_date=d.isoformat(), **{"reminders[]": ["1440"]})
    eve = d - timedelta(days=1)
    assert cal.core.host.deliver_due_reminders(now=cal.local(eve.year, eve.month, eve.day, 9, 0, )) == 1
    got = [i for i in inbox(cal) if i["title"] == "Anniversaire"]
    assert got[0]["body"] == "Demain"
    eid = cal.create(title="Réunion", start_date=d.isoformat(), start_time="14:00", end_date=d.isoformat(), end_time="15:00", **{"reminders[]": ["10"]})
    assert cal.core.host.deliver_due_reminders(now=cal.local(d.year, d.month, d.day, 13, 51)) == 1
    # Moved later: a new reminder for the new time (a new key), still once.
    cal.client.post(APP + f"/e/{eid}/move", json={"start": f"{d.isoformat()}T16:00", "end": f"{d.isoformat()}T17:00"}, headers=cal.headers())
    assert cal.core.host.deliver_due_reminders(now=cal.local(d.year, d.month, d.day, 15, 51)) == 1
    assert cal.core.host.deliver_due_reminders(now=cal.local(d.year, d.month, d.day, 15, 55)) == 0


def test_a_reminder_already_past_when_written_never_rings(cal):
    with cal.ctx() as ctx:
        now = ctx.now()
    soon = now + timedelta(minutes=5)
    cal.create(title="Tout de suite", start_date=soon.date().isoformat(), start_time=soon.strftime("%H:%M"),
               end_date=(soon + timedelta(hours=1)).date().isoformat(), end_time=(soon + timedelta(hours=1)).strftime("%H:%M"),
               **{"reminders[]": ["30"]})                                   # 30 min before was already 25 min ago
    assert cal.core.host.deliver_due_reminders(now=now + timedelta(seconds=30)) == 0


def test_shared_calendar_reminders_go_to_members_of_a_shared_calendar_only(cal):
    lea, lc = cal.add_user("lea")
    marc, mc = cal.add_user("marc")
    h = cal.headers()
    fam = cal.client.post(APP + "/c/new", data={"name": "Famille", "group": "1", "share[]": [str(lea["id"])]}, headers=h).json()["id"]
    d = future(cal)
    cal.create(title="Dîner famille", calendar_id=str(fam), start_date=d.isoformat(), start_time="20:00", end_date=d.isoformat(),
               end_time="22:00", **{"reminders[]": ["60"]})
    # My own calendar shared with Marc (details): he sees it but does not get its reminders.
    with cal.ctx() as ctx:
        mine = cal.mod("model").ensure_default(ctx)
    cal.client.post(APP + f"/c/{mine}/share", data={"role_" + str(marc["id"]): "read"}, headers=h)
    cal.create(title="Kiné", start_date=d.isoformat(), start_time="12:00", end_date=d.isoformat(), end_time="13:00", **{"reminders[]": ["10"]})
    sent = cal.core.host.deliver_due_reminders(now=cal.local(d.year, d.month, d.day, 19, 0, ) + timedelta(seconds=10))
    sent += cal.core.host.deliver_due_reminders(now=cal.local(d.year, d.month, d.day, 11, 50) + timedelta(seconds=10))
    assert sent == 3                                     # Dîner: me and Léa; Kiné: me only
    titles = lambda u: sorted(i["title"] for i in inbox(cal, u) if i["title"] in ("Dîner famille", "Kiné"))
    assert titles(cal.user) == ["Dîner famille", "Kiné"] and titles(lea) == ["Dîner famille"] and titles(marc) == []
