"""What the Calendar gives the core: Today (Schedule and Coming up cards, "Next at …", summary line, morning summary),
"Needs you", recents, palette search and commands in French and English, AI actions for the assistant (lot 5), and the
periodic sync job of the core scheduler."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from oustal import morning

from cal_kit import APP, cal  # noqa: F401


def today(cal):
    with cal.ctx() as ctx:
        return ctx.now()


def at(cal, dt):
    return dt.strftime("%Y-%m-%d"), dt.strftime("%H:%M")


def test_today_cards_agenda_and_morning_summary(cal):
    now = today(cal)
    d = now.date()
    later = (now + timedelta(hours=3)).replace(minute=0)
    if later.date() != d:                         # late in the evening: keep the test on one day
        later = now.replace(hour=23, minute=30)
    cal.create(title="Kiné", start_date=d.isoformat(), start_time=later.strftime("%H:%M"), end_date=d.isoformat(),
               end_time=(later + timedelta(minutes=29)).strftime("%H:%M"), location="Cabinet")
    cal.create(title="Fête des voisins", all_day="1", start_date=d.isoformat(), end_date=d.isoformat())
    tomorrow = d + timedelta(days=1)
    cal.create(title="Dentiste", start_date=tomorrow.isoformat(), start_time="10:00", end_date=tomorrow.isoformat(), end_time="11:00")
    data = cal.client.get("/api/today").json()
    cards = {c["key"]: c for c in data["cards"]}
    sched = cards["calendar.schedule"]
    assert [l["text"] for l in sched["lines"]] == ["Fête des voisins", "Kiné"]
    assert "Cabinet" in sched["lines"][1]["detail"] and sched["lines"][1]["detail"].startswith(later.strftime("%H:%M"))
    assert cards["calendar.coming"]["lines"][0]["text"] == "Dentiste" and cards["calendar.coming"]["lines"][0]["detail"].startswith("Demain")
    assert "2 événements" in data["summary"]
    assert data["next"]["title"] == "Kiné"
    # The sections are named in Customise, in the reference's order (Schedule first, Coming up later).
    with cal.core.db.tx() as conn:
        from oustal import accounts
        user = accounts.get(conn, cal.user["id"])
    keys = [s["key"] for s in cal.core.host.today_sections(user)]
    assert keys[:1] == ["calendar.schedule"] and "calendar.coming" in keys
    title, body = morning.compose(cal.core, user, now=now.replace(hour=7, minute=0) if now.hour >= 7 else now)
    assert "2 événements" in title and ("Kiné" in body or "Fête des voisins" in body)


def test_needs_you_for_an_event_starting_soon_and_a_stay_starting_tomorrow(cal):
    now = today(cal)
    soon = now + timedelta(minutes=20)
    cal.create(title="Visio", start_date=soon.date().isoformat(), start_time=soon.strftime("%H:%M"),
               end_date=(soon + timedelta(hours=1)).date().isoformat(), end_time=(soon + timedelta(hours=1)).strftime("%H:%M"))
    t = now.date() + timedelta(days=1)
    cal.create(title="Séjour à Biarritz", all_day="1", start_date=t.isoformat(), end_date=(t + timedelta(days=3)).isoformat())
    pills = cal.client.get("/api/today").json()["attention"]
    visio = next(p for p in pills if p["title"] == "Visio")
    assert visio["level"] == "warn" and visio["detail"].startswith("Dans ")
    stay = next(p for p in pills if "Biarritz" in p["title"])
    assert stay["level"] == "info" and stay["title"] == "Séjour à Biarritz commence Demain" and stay["detail"] == "3 nuits"


def test_recents_search_and_palette_commands_fr_en(cal):
    eid = cal.create(title="Contrôle technique", start_date="2026-12-10", start_time="09:00", end_date="2026-12-10", end_time="10:00")
    cal.client.get(APP + f"/e/{eid}")
    rec = cal.client.get("/api/today").json()["recents"]
    assert rec[0]["title"] == "Contrôle technique" and rec[0]["link"] == f"{APP}/e/{eid}"
    found = cal.client.get("/api/palette", params={"q": "contrôle"}).json()
    sec = next(s for s in found["sections"] if s["id"] == "app:calendar")
    assert sec["rows"][0]["title"] == "Contrôle technique" and "10 déc." in sec["rows"][0]["detail"]
    create = next(s for s in cal.client.get("/api/palette", params={"q": ""}).json()["sections"] if s["id"] == "create")
    assert any(r["command"] == "calendar:new_event" for r in create["rows"])
    h = cal.headers()
    now = today(cal)
    for text, title in (("rdv dentiste jeudi 10h", "dentiste"), ("événement dîner chez Paul samedi 20h-23h", "dîner chez Paul"),
                        ("event lunch with Sam fri 1pm", "lunch with Sam"), ("new event yoga every tuesday 18:30", "yoga")):
        found = cal.client.get("/api/palette", params={"q": text}).json()
        do = found["sections"][0]
        assert do["id"] == "do" and do["rows"][0]["command"] == "calendar:new_event", (text, found)
        assert title in do["rows"][0]["title"]
        res = cal.client.post("/api/palette/run", json={"command": "calendar:new_event", "text": do["rows"][0]["text"]}, headers=h)
        assert res.status_code == 200, res.text
        assert res.json()["link"].startswith(f"{APP}/e/")
    with cal.ctx() as ctx:
        dinner = cal.mod("model").search(ctx, "dîner")[0]
        yoga = cal.mod("model").search(ctx, "yoga")[0]
    tz = cal.tz()
    s = dinner["start"].astimezone(tz)
    assert s.weekday() == 5 and s.strftime("%H:%M") == "20:00" and dinner["end"].astimezone(tz).strftime("%H:%M") == "23:00"
    assert yoga["rrule"] == "FREQ=WEEKLY;BYDAY=TU"
    # Free text with a day and a time is only suggested (never preselected).
    found = cal.client.get("/api/palette", params={"q": "coiffeur mardi 15h"}).json()
    assert found["sections"][0]["id"] != "do" or found["sections"][0]["rows"][0]["command"] != "calendar:new_event" or \
        not found["sections"][0]["rows"][0].get("sure")


def test_ai_actions(cal):
    h = cal.headers()
    tools = {t["name"] for t in cal.client.get("/api/ai/tools").json()["tools"]}
    assert {"calendar__list_events", "calendar__find_free_slots", "calendar__create_event", "calendar__move_event",
            "calendar__delete_event", "calendar__update_event", "calendar__calendars"} <= tools
    r = cal.client.post("/api/ai/tools/calendar__create_event", json={"title": "Réunion parents", "start": "2026-12-08T18:00",
                                                                     "end": "2026-12-08T19:30", "location": "École"}, headers=h)
    assert r.status_code == 200, r.text
    created = r.json()["result"]["created"] if "result" in r.json() else r.json()["created"]
    assert created["start"] == "2026-12-08T18:00+01:00" and created["location"] == "École"
    cal.client.post("/api/ai/tools/calendar__create_event", json={"title": "Footing", "start": "2026-12-07T07:00", "repeat": "FREQ=DAILY;COUNT=5"}, headers=h)
    got = cal.client.post("/api/ai/tools/calendar__list_events", json={"start": "2026-12-07", "end": "2026-12-08"}, headers=h).json()
    events = got.get("result", got)["events"]
    assert [e["title"] for e in events] == ["Footing", "Footing", "Réunion parents"]
    slots = cal.client.post("/api/ai/tools/calendar__find_free_slots", json={"start": "2026-12-08", "end": "2026-12-08", "duration_minutes": 60,
                                                                            "day_start": "07:00", "day_end": "20:00"}, headers=h).json()
    slots = slots.get("result", slots)["slots"]
    assert slots == [{"start": "2026-12-08T08:00+01:00", "end": "2026-12-08T18:00+01:00"}]          # 07:00 Footing, 18:00 meeting
    footing = events[1]
    r = cal.client.post("/api/ai/tools/calendar__move_event", json={"id": footing["id"], "occurrence": footing["occurrence"],
                                                                   "start": "2026-12-08T12:00", "scope": "this"}, headers=h)
    assert r.status_code == 200, r.text
    r = cal.client.post("/api/ai/tools/calendar__delete_event", json={"id": created["id"]}, headers=h)
    assert r.status_code == 200
    got = cal.client.post("/api/ai/tools/calendar__list_events", json={"start": "2026-12-08", "end": "2026-12-08"}, headers=h).json()
    assert [(e["title"], e["start"][11:16]) for e in got.get("result", got)["events"]] == [("Footing", "12:00")]
    bad = cal.client.post("/api/ai/tools/calendar__list_events", json={"start": "2026-12-08"}, headers=h)
    assert bad.status_code >= 400


def test_sync_job_runs_from_the_core_scheduler(cal):
    names = cal.core.host.run_jobs(wait=True)
    assert "calendar.sync" in names
    state = cal.core.host.job_state[("calendar", "sync")]
    assert state["runs"] == 1 and state["last_error"] == "" and not state["running"]
    assert cal.core.host.run_jobs(wait=True) == []           # not due again before its interval
