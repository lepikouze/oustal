"""Trips and the other apps, through their public actions only: the trip (and its flights and trains) in a chosen
calendar, kept up to date by the job and removed with the trip, also when someone the trip is shared with changes it;
"Envoyer en tâches" (one list, no copies, ticked off when no longer needed); the note of the trip, made once."""
from __future__ import annotations

import re
from datetime import date, timedelta

from trips_kit import APP, Trips, tpx  # noqa: F401


def d(n):
    return (date.today() + timedelta(days=n)).isoformat()


def events(tp, user=None, start=-5, end=120):
    got = tp.call("calendar__list_events", user=user, start=d(start), end=d(end))
    return got["events"] if isinstance(got, dict) else got


def link_calendar(tp, tid, journeys=True, client=None, user=None):
    cals = tp.call("calendar__calendars", user=user)["calendars"]
    cal = next(c for c in cals if c["can_edit"])
    r = tp.post(f"/t/{tid}/calendar", {"calendar_id": str(cal["id"]), "journeys": "1" if journeys else ""}, client=client)
    assert r.status_code == 200, r.text
    tp.run_jobs()
    return cal


def test_calendar_events_follow_the_trip(tpx):
    tp = tpx
    tid = tp.trip(where="Lisbonne", start=d(20), end=d(24))
    tp.booking(tid, type="flight", number="TP437", from_code="ORY", to_code="LIS", start_date=d(20), start_time="09:05",
               end_date=d(20), end_time="10:40", confirmation="XK7Q2P", seat="14C")
    tp.booking(tid, type="stay", title="Hôtel", start_date=d(20), end_date=d(24))
    assert "Calendrier" in tp.client.get(APP + f"/t/{tid}/settings").text
    link_calendar(tp, tid)
    evs = events(tp)
    titles = sorted(e["title"] for e in evs)
    assert any("Lisbonne" in t for t in titles) and any("TP437" in t for t in titles) and len(evs) == 2
    flight = next(e for e in evs if "TP437" in e["title"])
    # 09:05 in Paris is 08:05 UTC in winter or 07:05 in summer: compare instants, not texts
    from datetime import datetime
    from zoneinfo import ZoneInfo
    want = datetime.fromisoformat(f"{d(20)}T09:05").replace(tzinfo=ZoneInfo("Europe/Paris"))
    assert datetime.fromisoformat(flight["start"]).astimezone(ZoneInfo("UTC")) == want.astimezone(ZoneInfo("UTC"))
    # a change moves the events; running the job again changes nothing more
    tp.post(f"/t/{tid}/settings", {"start": d(21), "end": d(25)})
    tp.run_jobs()
    trip_ev = next(e for e in events(tp) if "Lisbonne" in e["title"])
    assert trip_ev["start"].startswith(d(21))
    assert len(events(tp)) == 2
    # deleting the trip removes its events
    tp.post(f"/t/{tid}/delete")
    tp.run_jobs()
    assert events(tp) == []


def test_calendar_off_and_shared_changes(tpx):
    tp = tpx
    bea, cb = tp.add_user("bea")
    tid = tp.trip(start=d(30), end=d(33), **{"accounts[]": [str(bea["id"])]})
    link_calendar(tp, tid, journeys=False)
    assert len(events(tp)) == 1
    # Bea changes the dates: the owner's calendar follows (the job acts as the calendar's owner)
    tp.post(f"/t/{tid}/settings", {"start": d(31), "end": d(34)}, client=cb)
    tp.run_jobs()
    assert events(tp)[0]["start"].startswith(d(31))
    # the calendar switched off: the event goes
    tp.post(f"/t/{tid}/calendar", {"calendar_id": ""})
    tp.run_jobs()
    assert events(tp) == []
    # an event deleted in the Calendar is made again at the next change
    link_calendar(tp, tid, journeys=False)
    ev = events(tp)[0]
    tp.call("calendar__delete_event", id=ev["id"])
    tp.post(f"/t/{tid}/settings", {"title": "Rome"})
    tp.run_jobs()
    assert [e["title"] for e in events(tp)] == ["✈️ Rome"]


def test_send_to_tasks_updates_one_list(tpx):
    tp = tpx
    tid = tp.trip(where="Tokyo", start=d(40), end=d(50))
    me = None
    m = tp.mod("model")
    with tp.ctx() as ctx:
        me = m.load(ctx.db, m.trip_for(ctx.db, tp.user["id"], tid))["travellers"][0]["id"]
    tp.post(f"/t/{tid}/documents", {"type": "eta", "traveller_id": str(me), "status": "todo"})
    tp.post(f"/t/{tid}/items", {"title": "TeamLab", "day": "", "book_ahead_sent": "1", "book_ahead": "1"})
    r = tp.post(f"/t/{tid}/tasks", {})
    assert r.status_code == 200 and "Voyage — Tokyo" in r.json()["message"] and r.json()["link"].startswith("/apps/tasks/t/")
    found = tp.call("tasks__find_tasks", query="Tokyo")["tasks"] or tp.call("tasks__find_tasks", query="TeamLab")["tasks"]
    titles = sorted(t["title"] for t in tp.call("tasks__find_tasks", query="")["tasks"])
    assert any("TeamLab" in t for t in titles) and any("Autorisation" in t for t in titles), titles
    assert found
    # sending again adds nothing
    r = tp.post(f"/t/{tid}/tasks", {})
    assert len(tp.call("tasks__find_tasks", query="")["tasks"]) == len(titles)
    # a document now sorted: its task is ticked off
    with tp.ctx() as ctx:
        doc = m.load(ctx.db, m.trip_for(ctx.db, tp.user["id"], tid))["documents"][0]
    tp.post(f"/t/{tid}/documents/{doc['id']}", {"status": "done"})
    tp.post(f"/t/{tid}/tasks", {})
    open_titles = [t["title"] for t in tp.call("tasks__find_tasks", query="")["tasks"]]
    assert not any("Autorisation" in t for t in open_titles) and any("TeamLab" in t for t in open_titles)
    # with the packing: one task with the steps
    tp.post(f"/t/{tid}/packing", {"template": "essentials"})
    tp.post(f"/t/{tid}/tasks", {"packing": "1"})
    assert any(t["title"] == "Faire la valise" for t in tp.call("tasks__find_tasks", query="")["tasks"])


def test_trip_note_is_made_once_and_reused(tpx):
    tp = tpx
    tid = tp.trip(where="Porto", start=d(10), end=d(12))
    r = tp.form(f"/t/{tid}/note")
    assert r.status_code == 303 and r.headers["location"].startswith("/apps/notes/n/")
    nid = r.headers["location"].rsplit("/", 1)[-1]
    note = tp.call("notes__read_note", id=nid)
    assert "Porto" in note["title"] and "Porto" in note["text"]
    assert f'/apps/notes/n/{nid}' in tp.client.get(APP + f"/t/{tid}/plan").text
    r2 = tp.form(f"/t/{tid}/note")
    assert r2.headers["location"].endswith(nid)


def test_links_without_the_other_apps(tmp_path):
    tp = Trips(tmp_path)
    try:
        tid = tp.trip()
        page = tp.client.get(APP + f"/t/{tid}/settings").text
        assert "Ajoutez l'app Calendrier" in page.replace("&#39;", "'")
        r = tp.post(f"/t/{tid}/tasks", {})
        assert r.status_code == 400 and "Tâches" in r.json()["message"]
        assert tp.post(f"/t/{tid}/calendar", {"calendar_id": "1"}).status_code == 400
        assert re.search(r"cal_dirty", "cal_dirty")
        tp.run_jobs()
    finally:
        tp.core.close()


def note_tags(tp, nid, user=None):
    hit = [n for n in tp.call("notes__find_notes", user=user, query="")["notes"] if n["id"] == nid]
    assert hit, nid
    return hit[0]["tags"]


def my_tags(tp, user=None):
    with tp.ctx(user) as ctx:
        return {t.name: t.id for t in ctx.tags()}


def test_trip_note_is_labelled_with_the_trips_name(tpx):
    """Trips 1.0.1 (Notes 1.7.0): the note carries a label named after the trip, the person's own core tag, made
    when missing and reused when it exists (any case); a rename of the trip later leaves the note and its label as
    they are (the label is the person's to rename)."""
    tp = tpx
    tid = tp.trip(where="Porto", start=d(10), end=d(12))
    nid = tp.form(f"/t/{tid}/note").headers["location"].rsplit("/", 1)[-1]
    assert note_tags(tp, nid) == ["Porto"] and list(my_tags(tp)) == ["Porto"]
    # an existing label of that name (other case) is reused, not copied
    with tp.ctx() as ctx:
        rome = ctx.tag_create("ROME")
    tid2 = tp.trip(where="Rome", start=d(30), end=d(32))
    nid2 = tp.form(f"/t/{tid2}/note").headers["location"].rsplit("/", 1)[-1]
    assert note_tags(tp, nid2) == ["ROME"] and my_tags(tp) == {"Porto": my_tags(tp)["Porto"], "ROME": rome.id}
    # renaming the trip: the note made before keeps its label; clicking again opens the same note
    tp.post(f"/t/{tid}/settings", {"title": "Porto et Douro"})
    assert tp.form(f"/t/{tid}/note").headers["location"].endswith(nid)
    assert note_tags(tp, nid) == ["Porto"] and "Porto et Douro" not in my_tags(tp)


def test_trip_note_of_a_shared_trip_belongs_to_who_clicks(tpx):
    tp = tpx
    bea, cb = tp.add_user("bea", apps=("notes",))
    with tp.ctx() as ctx:
        ctx.tag_create("Lisbonne")
    tid = tp.trip(where="Lisbonne", start=d(20), end=d(24), **{"accounts[]": [str(bea["id"])]})
    r = tp.form(f"/t/{tid}/note", client=cb)
    assert r.status_code == 303
    nid = r.headers["location"].rsplit("/", 1)[-1]
    got = [n for n in tp.call("notes__find_notes", user=bea, query="")["notes"] if n["id"] == nid][0]
    assert got["mine"] and got["tags"] == ["Lisbonne"]
    assert my_tags(tp, bea)["Lisbonne"] != my_tags(tp)["Lisbonne"]             # her own tag, made for her
    assert nid not in [n["id"] for n in tp.call("notes__find_notes", query="")["notes"]]   # not the owner's note


def test_trip_note_with_a_notes_that_takes_no_labels(tpx, monkeypatch):
    """Notes before 1.7.0 refuses the unknown ``tags`` argument: the note is made without a label, as in Trips 1.0.0."""
    from oustal.appsys import host as host_mod
    real = host_mod.validate_args

    def old_notes(schema, args):
        if "tags" in args:
            raise ValueError("unknown argument: tags")
        return real(schema, args)

    monkeypatch.setattr(host_mod, "validate_args", old_notes)
    tp = tpx
    tid = tp.trip(where="Porto", start=d(10), end=d(12))
    r = tp.form(f"/t/{tid}/note")
    assert r.status_code == 303 and r.headers["location"].startswith("/apps/notes/n/")
    assert note_tags(tp, r.headers["location"].rsplit("/", 1)[-1]) == [] and my_tags(tp) == {}
