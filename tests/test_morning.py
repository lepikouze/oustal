"""Morning summary (decision 3): setting in the account and on Today, the in-process scheduler (fake clock): once per
person per day, 3-hour catch-up, robust to restarts; content built without AI from what apps contribute; delivery
through notify() (inbox + Telegram)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
import pytest

from conftest import admin_user, make_member, token, write_app
from oustal import accounts, morning, notify

PARIS = ZoneInfo("Europe/Paris")
DAY_APP = (
    "from datetime import datetime\n"
    "from oustal_sdk import AppSpec, Day, AgendaItem\n"
    "def day(ctx):\n"
    "    n = ctx.now()\n"
    "    at = n.replace(hour=9, minute=30, second=0, microsecond=0)\n"
    "    return Day(summary=['3 events', '2 tasks due'], agenda=[AgendaItem('Dentist', at), AgendaItem('Holiday')],\n"
    "               highlights=['Buy bread'])\n"
    "APP = AppSpec(day=day)\n")


def at(hour, minute=0, days=0, tz=PARIS):
    """A fake clock: today (in Paris) at hour:minute, as UTC."""
    base = datetime.now(tz).replace(hour=hour, minute=minute, second=0, microsecond=0) + timedelta(days=days)
    return base.astimezone(timezone.utc)


def setup_day_app(core, tmp_path):
    folder = write_app(tmp_path / "dayapp", "dayapp", init_py=DAY_APP)
    core.store.install_from_folder(folder, actor=admin_user(core))


def turn_on(core, user_id, when="08:00"):
    morning.set_prefs(core, user_id, True, when)


def inbox(core, user_id):
    return notify.inbox(core, user_id, limit=50)[0]


# --- Setting ------------------------------------------------------------------------------------------------------------

def test_off_by_default_and_set_in_the_account(client, core):
    assert morning.prefs(admin_user(core)) == {"on": False, "time": "08:00"}
    assert 'id="morning"' in client.get("/account").text
    r = client.post("/account/morning", data={"_csrf": token(client), "on": "1", "time": "07:15"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/account#morning"
    assert morning.prefs(admin_user(core)) == {"on": True, "time": "07:15"}
    client.post("/account/morning", data={"_csrf": token(client), "time": "07:15"})            # switch left off
    assert morning.prefs(admin_user(core))["on"] is False
    client.post("/account/morning", data={"_csrf": token(client), "on": "1", "time": "25:00"})
    assert morning.prefs(admin_user(core)) == {"on": False, "time": "07:15"}                   # refused, unchanged


def test_set_from_the_today_card(client, core):
    hdr = {"X-CSRF-Token": token(client)}
    assert client.put("/api/today/morning", json={"on": True, "time": "06:45"}, headers=hdr).json() == {"on": True, "time": "06:45"}
    assert client.get("/api/today").json()["morning"] == {"on": True, "time": "06:45"}
    assert client.put("/api/today/morning", json={"on": True, "time": "6h"}, headers=hdr).status_code == 422
    assert client.put("/api/today/morning", json={"on": False}, headers=hdr).json() == {"on": False, "time": "06:45"}
    assert client.put("/api/today/morning", json={"on": True}).status_code == 403
    r = client.post("/today/morning", data={"_csrf": token(client), "on": "1", "time": "09:00"}, follow_redirects=False)
    assert r.status_code == 303 and morning.prefs(admin_user(core)) == {"on": True, "time": "09:00"}
    page = client.get("/today").text
    assert 'name="on" value="1" role="switch"' in page and 'value="09:00"' in page


# --- Scheduler ------------------------------------------------------------------------------------------------------------

def test_sent_once_at_the_time_with_a_three_hour_catch_up(core, tmp_path):
    setup_day_app(core, tmp_path)
    me = admin_user(core)
    turn_on(core, me["id"], "08:00")
    assert morning.send_due(core, at(7, 59)) == 0
    assert morning.send_due(core, at(8, 0)) == 1
    assert morning.send_due(core, at(8, 1)) == 0            # once a day
    assert morning.send_due(core, at(10, 30)) == 0
    items = inbox(core, me["id"])
    assert len(items) == 1 and items[0]["title"] == "3 events · 2 tasks due" and items[0]["link"] == "/today"
    assert morning.send_due(core, at(8, 0, days=1)) == 1    # the next day again


@pytest.mark.parametrize("minutes_late,sent", [(0, 1), (60, 1), (179, 1), (180, 0), (300, 0)])
def test_catch_up_after_downtime(core, tmp_path, minutes_late, sent):
    setup_day_app(core, tmp_path)
    turn_on(core, admin_user(core)["id"], "06:00")
    assert morning.send_due(core, at(6) + timedelta(minutes=minutes_late)) == sent


def test_a_restart_never_sends_twice(make_app, tmp_path):
    data = tmp_path / "shared"
    first = make_app(data=data)
    core = first.state.core
    setup_day_app(core, tmp_path)
    turn_on(core, admin_user(core)["id"], "08:00")
    assert morning.send_due(core, at(8, 5)) == 1
    second = make_app(data=data).state.core                  # same data folder, new process
    assert morning.send_due(second, at(8, 6)) == 0
    assert len(inbox(second, admin_user(second)["id"])) == 1


def test_claim_is_atomic_per_person_and_day(core):
    me = admin_user(core)
    assert morning.claim(core, me["id"], "2026-11-28") is True
    assert morning.claim(core, me["id"], "2026-11-28") is False
    assert morning.claim(core, me["id"], "2026-11-29") is True


def test_each_person_has_their_own_time_and_time_zone(core, tmp_path):
    setup_day_app(core, tmp_path)
    me = admin_user(core)
    claire = make_member(core)
    with core.db.tx() as conn:
        accounts.set_pref(conn, claire["id"], "timezone", "America/New_York")
    core.store  # noqa: B018
    from oustal.appsys.store import add_for_user
    with core.db.tx() as conn:
        add_for_user(conn, claire["id"], "dayapp")
    turn_on(core, me["id"], "08:00")
    turn_on(core, claire["id"], "08:00")
    ny = ZoneInfo("America/New_York")
    assert morning.send_due(core, at(8, 0)) == 1                     # 08:00 in Paris: only Louis
    assert morning.send_due(core, at(8, 0, tz=ny)) == 1              # 08:00 in New York: Claire
    assert len(inbox(core, claire["id"])) == 1


def test_off_or_empty_day_sends_nothing(core, tmp_path):
    me = admin_user(core)
    turn_on(core, me["id"], "08:00")
    assert morning.send_due(core, at(8)) == 0                        # no app contributes: empty day
    assert inbox(core, me["id"]) == []
    setup_day_app(core, tmp_path)
    morning.set_prefs(core, me["id"], False, "08:00")
    assert morning.send_due(core, at(8, 0, days=1)) == 0


# --- Content and delivery ----------------------------------------------------------------------------------------------------

def test_content_first_up_all_day_and_highlights(core, tmp_path):
    setup_day_app(core, tmp_path)
    me = admin_user(core)
    assert morning.compose(core, me, at(8)) == ("3 events · 2 tasks due", "En premier : 09:30 Dentist")
    # After the dentist, the timed item is still the one named (nothing later); all-day only when nothing is timed.
    assert morning.compose(core, me, at(11))[1] == "En premier : 09:30 Dentist"
    with core.db.tx() as conn:
        accounts.update(conn, me["id"], lang="en")
    assert morning.compose(core, admin_user(core), at(8))[1] == "First up: 09:30 Dentist"


def test_content_from_hello(client, core):
    core.store.install("hello", "1.2.0", actor=admin_user(core))
    hdr = {"X-CSRF-Token": token(client)}
    for text in ("appeler mamie hier", "écrire à Paul aujourd'hui", "remercier Claire aujourd'hui", "arroser aujourd'hui"):
        client.post("/api/palette/run", json={"command": "hello:new_greeting", "text": text}, headers=hdr)
    title, body = morning.compose(core, admin_user(core), at(8))
    assert title == "4 mots à dire" and body == "appeler mamie, écrire à Paul, remercier Claire et 1 de plus"


def test_delivery_goes_through_notify_with_telegram(core, tmp_path):
    setup_day_app(core, tmp_path)
    sent = []

    def handler(request):
        sent.append(request.read().decode())
        return httpx.Response(200, json={"ok": True})
    core.http_transport = httpx.MockTransport(handler)
    core.settings.save("telegram", {"bot_token": "111:SERVER"})
    me = admin_user(core)
    with core.db.tx() as conn:
        accounts.set_integration(conn, core.sealer, me["id"], "telegram", {"chat_id": "4242"})
        from oustal.db import set_setting
        set_setting(conn, "public_url", "https://oustal.example")
    turn_on(core, me["id"], "08:00")
    assert morning.send_due(core, at(8, 2)) == 1
    assert len(sent) == 1 and "3 events · 2 tasks due" in sent[0] and "https://oustal.example/today" in sent[0]
    assert inbox(core, me["id"])[0]["telegram"] == "sent"


def test_send_now_from_the_account_and_admin_trigger(client, core, tmp_path):
    r = client.post("/account/morning", data={"_csrf": token(client), "on": "1", "time": "08:00", "test": "1"})
    assert "Rien de prévu" in r.text
    setup_day_app(core, tmp_path)
    r = client.post("/account/morning", data={"_csrf": token(client), "on": "1", "time": "08:00", "test": "1"})
    assert "Résumé envoyé" in r.text and inbox(core, admin_user(core)["id"])[0]["title"] == "3 events · 2 tasks due"
    # The admin trigger runs one scheduler pass now (sends only when the time has come).
    hour = datetime.now(PARIS).strftime("%H:%M")
    client.post("/account/morning", data={"_csrf": token(client), "on": "1", "time": hour})
    assert client.post("/api/morning/deliver", headers={"X-CSRF-Token": token(client)}).json() == {"sent": 1}
    assert client.post("/api/morning/deliver", headers={"X-CSRF-Token": token(client)}).json() == {"sent": 0}


def test_background_loop_runs_both_jobs(core, monkeypatch):
    import asyncio
    from oustal import main
    calls = []
    monkeypatch.setattr(core.host, "deliver_due_reminders", lambda: calls.append("reminders"))
    monkeypatch.setattr(morning, "send_due", lambda c, now=None: calls.append("morning"))

    async def run():
        task = asyncio.create_task(main._background_loop(core, every=0.01))
        await asyncio.sleep(0.05)
        task.cancel()
    asyncio.run(run())
    assert "reminders" in calls and "morning" in calls
