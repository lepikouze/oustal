"""The calendar itself: events from the editor (timed, all day, place, notes, reminders, label), the four views, repeating
events edited and deleted "this / following / all", drag and drop, calendars, preferences, holidays, tasks shown through
the Tasks app's public action, the subscribe link (a route without sign-in), CSP, and French / English texts."""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta

from cal_kit import APP, APP_DIR, ROOT, Cal, cal  # noqa: F401


def occ_list(cal, a, b, user=None):
    model = cal.mod("model")
    with cal.ctx(user) as ctx:
        tz = ctx.now().tzinfo
        return model.occurrences(ctx, datetime.combine(a, datetime.min.time(), tzinfo=tz),
                                 datetime.combine(b, datetime.min.time(), tzinfo=tz))


def test_create_timed_and_all_day_events_from_the_editor(cal):
    eid = cal.create(title="Dentiste", location="12 rue Haute", notes="Carte vitale", **{"reminders[]": ["10", "60"]})
    ev = occ_list(cal, date(2026, 12, 3), date(2026, 12, 4))
    assert len(ev) == 1 and ev[0]["title"] == "Dentiste" and ev[0]["location"] == "12 rue Haute" and ev[0]["reminders"] == [10, 60]
    tz = cal.tz()
    assert ev[0]["start"].astimezone(tz).strftime("%H:%M") == "10:00" and ev[0]["start"].utcoffset().total_seconds() == 0
    page = cal.client.get(APP + f"/e/{eid}").text
    assert "Dentiste" in page and "12 rue Haute" in page and "Carte vitale" in page and "1 heure" in page
    cal.create(title="Vacances", all_day="1", start_date="2026-12-21", end_date="2026-12-27")
    got = occ_list(cal, date(2026, 12, 20), date(2026, 12, 30))
    vac = [o for o in got if o["title"] == "Vacances"][0]
    assert vac["all_day"] and vac["start"] == date(2026, 12, 21) and vac["end"] == date(2026, 12, 28)     # end shown inclusive
    week = cal.client.get(APP + "/?view=week&d=2026-12-23").text
    assert week.count('title="Vacances"') == 7                                    # Monday 21 to Sunday 27, a chip each day
    month = cal.client.get(APP + "/?view=month&d=2026-12-01").text
    assert month.count("cont-r") >= 6


def test_views_and_navigation_without_javascript(cal):
    cal.create(title="Revue", start_date="2026-12-02", start_time="14:00", end_date="2026-12-02", end_time="15:30")
    for view, title in (("day", "mercredi 2 décembre 2026"), ("week", "décembre 2026"), ("month", "décembre 2026")):
        page = cal.client.get(APP + f"/?view={view}&d=2026-12-02").text
        assert title in page and "Revue" in page, view
    page = cal.client.get(APP + "/?view=week&d=2026-12-02").text
    # 14:00 is row 57, 15:30 ends at row 63 (15-minute rows, no inline style: classes).
    assert re.search(r'class="cal-ev cc-0[^"]* gs-57 ge-63', page)
    assert "?view=week&d=2026-11-25" in page and "?view=week&d=2026-12-09" in page
    sched = cal.client.get(APP + "/?view=schedule&d=2026-12-01").text
    assert "Revue" in sched and "14:00 – 15:30" in sched
    with cal.ctx() as ctx:
        assert cal.mod("model").prefs(ctx)["view"] == "schedule"           # the last view is remembered
    assert "Revue" in cal.client.get(APP + "/?d=2026-12-01").text


def test_recurring_edit_this_following_all(cal):
    h = cal.headers()
    eid = cal.create(title="Yoga", start_date="2026-12-01", start_time="18:30", end_date="2026-12-01", end_time="19:30", repeat="weekly")
    occs = occ_list(cal, date(2026, 12, 1), date(2027, 1, 1))
    assert [o["start"].astimezone(cal.tz()).day for o in occs] == [1, 8, 15, 22, 29]
    second = occs[1]["stamp"]
    # This event: one occurrence moved to 19:00 with another title.
    r = cal.client.post(APP + f"/e/{eid}", data={"title": "Yoga (salle B)", "start_date": "2026-12-08", "start_time": "19:00",
                                                  "end_date": "2026-12-08", "end_time": "20:00", "scope": "this", "occ": second,
                                                  "repeat": "keep"}, headers=h)
    assert r.status_code == 200, r.text
    occs = occ_list(cal, date(2026, 12, 1), date(2027, 1, 1))
    assert [(o["title"], o["start"].astimezone(cal.tz()).strftime("%d %H:%M")) for o in occs] == [
        ("Yoga", "01 18:30"), ("Yoga (salle B)", "08 19:00"), ("Yoga", "15 18:30"), ("Yoga", "22 18:30"), ("Yoga", "29 18:30")]
    override = occs[1]["id"]
    # All events: a new title for the series; the edited occurrence keeps its time.
    r = cal.client.post(APP + f"/e/{eid}", data={"title": "Yoga doux", "start_date": "2026-12-15", "start_time": "18:30", "end_date": "2026-12-15",
                                                  "end_time": "19:30", "scope": "all", "occ": occs[2]["stamp"], "repeat": "keep"}, headers=h)
    assert r.status_code == 200
    titles = [o["title"] for o in occ_list(cal, date(2026, 12, 1), date(2027, 1, 1))]
    assert titles == ["Yoga doux", "Yoga (salle B)", "Yoga doux", "Yoga doux", "Yoga doux"]
    # All events with a new time: the whole series moves, the edited occurrence stays attached.
    r = cal.client.post(APP + f"/e/{eid}", data={"title": "Yoga doux", "start_date": "2026-12-15", "start_time": "19:30", "end_date": "2026-12-15",
                                                  "end_time": "20:30", "scope": "all", "occ": occs[2]["stamp"], "repeat": "keep"}, headers=h)
    occs = occ_list(cal, date(2026, 12, 1), date(2027, 1, 1))
    assert [o["start"].astimezone(cal.tz()).strftime("%d %H:%M") for o in occs] == ["01 19:30", "08 19:00", "15 19:30", "22 19:30", "29 19:30"]
    # This and following: from the 22nd on, on Thursdays.
    r = cal.client.post(APP + f"/e/{eid}", data={"title": "Yoga jeudi", "start_date": "2026-12-24", "start_time": "19:30", "end_date": "2026-12-24",
                                                  "end_time": "20:30", "scope": "following", "occ": occs[3]["stamp"], "repeat": "weekly"}, headers=h)
    assert r.status_code == 200, r.text
    occs = occ_list(cal, date(2026, 12, 1), date(2027, 1, 15))
    assert [(o["title"], o["start"].astimezone(cal.tz()).strftime("%d")) for o in occs] == [
        ("Yoga doux", "01"), ("Yoga (salle B)", "08"), ("Yoga doux", "15"), ("Yoga jeudi", "24"), ("Yoga jeudi", "31"), ("Yoga jeudi", "07"), ("Yoga jeudi", "14")]
    assert cal.client.get(APP + f"/e/{override}").status_code == 200


def test_recurring_delete_this_following_all(cal):
    h = cal.headers()
    eid = cal.create(title="Piscine", start_date="2026-12-01", start_time="07:00", end_date="2026-12-01", end_time="08:00", repeat="daily")
    occs = occ_list(cal, date(2026, 12, 1), date(2026, 12, 8))
    assert len(occs) == 7
    assert cal.client.post(APP + f"/e/{eid}/delete", data={"scope": "this", "occ": occs[2]["stamp"]}, headers=h).status_code == 200
    occs = occ_list(cal, date(2026, 12, 1), date(2026, 12, 8))
    assert [o["start"].astimezone(cal.tz()).day for o in occs] == [1, 2, 4, 5, 6, 7]
    # An occurrence that no longer exists answers 404 on its page.
    with cal.ctx() as ctx:
        gone = cal.mod("recur").stamp_of(cal.local(2026, 12, 3, 7), False)
    assert cal.client.get(APP + f"/e/{eid}?occ={gone}").status_code == 404
    assert cal.client.post(APP + f"/e/{eid}/delete", data={"scope": "following", "occ": occs[3]["stamp"]}, headers=h).status_code == 200
    assert [o["start"].astimezone(cal.tz()).day for o in occ_list(cal, date(2026, 12, 1), date(2027, 1, 1))] == [1, 2, 4]
    assert cal.client.post(APP + f"/e/{eid}/delete", data={"scope": "all"}, headers=h).status_code == 200
    assert occ_list(cal, date(2026, 12, 1), date(2027, 1, 1)) == []


def test_custom_repeat_from_the_editor(cal):
    eid = cal.create(title="Club", start_date="2026-12-01", start_time="20:00", end_date="2026-12-01", end_time="22:00", repeat="custom",
                     freq="weekly", interval="2", **{"byday[]": ["1", "3"]}, ends="count", count="4")
    model = cal.mod("model")
    with cal.ctx() as ctx:
        ev, _c = model.get_event(ctx, eid)
    assert ev["rrule"] == "FREQ=WEEKLY;INTERVAL=2;BYDAY=TU,TH;COUNT=4"
    assert [o["start"].astimezone(cal.tz()).day for o in occ_list(cal, date(2026, 12, 1), date(2027, 2, 1))] == [1, 3, 15, 17]
    page = cal.client.get(APP + f"/e/{eid}").text
    assert "Toutes les 2 semaines le mar., jeu., 4 fois" in page
    edit = cal.client.get(APP + f"/e/{eid}/edit?panel=1&occ=20261201T190000Z").text
    assert 'value="keep" selected' in edit and 'name="scope" value="this" checked' in edit


def test_drag_and_drop_moves_and_resizes(cal):
    h = cal.headers()
    eid = cal.create(title="Point", start_date="2026-12-02", start_time="10:00", end_date="2026-12-02", end_time="11:00")
    r = cal.client.post(APP + f"/e/{eid}/move", json={"start": "2026-12-03T14:15", "end": "2026-12-03T15:45"}, headers=h)
    assert r.status_code == 200, r.text
    o = occ_list(cal, date(2026, 12, 3), date(2026, 12, 4))[0]
    assert o["start"].astimezone(cal.tz()).strftime("%d %H:%M") == "03 14:15" and o["end"] - o["start"] == timedelta(minutes=90)
    # Month view: to another day, same time.
    r = cal.client.post(APP + f"/e/{eid}/move", json={"start_day": "2026-12-10"}, headers=h)
    o = occ_list(cal, date(2026, 12, 10), date(2026, 12, 11))[0]
    assert o["start"].astimezone(cal.tz()).strftime("%d %H:%M") == "10 14:15"
    # One occurrence of a series.
    sid = cal.create(title="Daily", start_date="2026-12-01", start_time="09:00", end_date="2026-12-01", end_time="09:15", repeat="daily")
    stamp = occ_list(cal, date(2026, 12, 2), date(2026, 12, 3))[0]["stamp"]
    r = cal.client.post(APP + f"/e/{sid}/move", json={"start": "2026-12-02T11:00", "end": "2026-12-02T11:15", "occ": stamp, "scope": "this"}, headers=h)
    assert r.status_code == 200
    days = [(o["title"], o["start"].astimezone(cal.tz()).strftime("%d %H:%M")) for o in occ_list(cal, date(2026, 12, 1), date(2026, 12, 4)) if o["title"] == "Daily"]
    assert days == [("Daily", "01 09:00"), ("Daily", "02 11:00"), ("Daily", "03 09:00")]


def test_calendars_hidden_colours_and_labels(cal):
    h = cal.headers()
    r = cal.client.post(APP + "/c/new", data={"name": "Travail", "color": "#3FA66B"}, headers=h).json()
    work = r["id"]
    cal.create(title="Réunion", calendar_id=str(work))
    page = cal.client.get(APP + "/?view=week&d=2026-12-03").text
    assert "Travail" in page and re.search(r'class="cal-ev cc-2', page)
    cal.client.post(APP + f"/c/{work}/hidden", data={"hidden": "1"}, headers=h)
    assert "Réunion" not in cal.client.get(APP + "/?view=week&d=2026-12-03").text
    cal.client.post(APP + f"/c/{work}/hidden", data={"hidden": "0"}, headers=h)
    tag = cal.client.post(APP + "/labels", data={"name": "Perso"}, headers=h).json()
    eid = cal.create(title="Ciné", label=str(tag["id"]))
    page = cal.client.get(APP + "/?view=week&d=2026-12-03").text
    assert f"o-tagc-{tag['tone']} has-label" in page
    cal.client.post(APP + f"/labels/{tag['id']}/toggle", headers=h)
    page = cal.client.get(APP + "/?view=week&d=2026-12-03").text
    assert "Ciné" not in page and "Réunion" in page
    # The label is the core's tag: renaming it anywhere renames it here.
    with cal.ctx() as ctx:
        ctx.tag_update(tag["id"], name="Loisirs")
    cal.client.post(APP + f"/labels/{tag['id']}/toggle", headers=h)
    assert "Loisirs" in cal.client.get(APP + f"/e/{eid}").text
    # The default calendar cannot be deleted; another one can.
    with cal.ctx() as ctx:
        mine = cal.mod("model").ensure_default(ctx)
    assert cal.client.post(APP + f"/c/{mine}/delete", headers=h).status_code == 403
    assert cal.client.post(APP + f"/c/{work}/delete", headers=h).status_code == 200


def test_holidays_and_second_time_zone(cal):
    h = cal.headers()
    cal.client.post(APP + "/prefs", data={"holidays_on": "1", "holidays": "FR"}, headers=h)
    page = cal.client.get(APP + "/?view=month&d=2026-12-01").text
    assert "Noël" in page and "cal-chip--holiday" in page
    cal.client.post(APP + "/prefs", data={"holidays_on": "0"}, headers=h)
    assert "Noël" not in cal.client.get(APP + "/?view=month&d=2026-12-01").text
    cal.client.post(APP + "/prefs", data={"tz2_on": "1", "tz2": "America/New_York"}, headers=h)
    page = cal.client.get(APP + "/?view=day&d=2026-12-02").text
    assert "New York" in page and "<em>04:00</em>" in page          # 10:00 in Paris is 04:00 in New York


def test_tasks_with_a_due_date_show_through_the_tasks_action(tmp_path):
    c = Cal(tmp_path, extra_apps=[ROOT / "apps" / "tasks"])
    try:
        with c.core.db.tx() as conn:
            conn.execute("INSERT OR IGNORE INTO user_apps(user_id, app_id, position) VALUES (?, 'tasks', 1)", (c.user["id"],))
        with c.ctx() as ctx:
            today = ctx.now().date()
            got = ctx.call_action("tasks__add_tasks", tasks=[{"title": "Acheter du pain", "due": today.isoformat()},
                                                              {"title": "Cantine", "due": today.isoformat(), "time": "08:00"}])
        page = c.client.get(APP + f"/?view=week&d={today.isoformat()}").text
        assert "Acheter du pain" in page and "Cantine" in page and "cal-ev--task" in page
        assert "Acheter du pain" in c.client.get(APP + f"/?view=schedule&d={today.isoformat()}").text
        # Ticking it from the calendar goes through the Tasks app.
        with c.ctx() as ctx:
            tid = ctx.call_action("tasks__tasks_between", start=today.isoformat(), end=(today + timedelta(days=1)).isoformat())["tasks"][0]["id"]
        assert c.client.post(APP + f"/tasks/{tid}/done", headers=c.headers()).status_code == 200
        with c.ctx() as ctx:
            left = ctx.call_action("tasks__tasks_between", start=today.isoformat(), end=(today + timedelta(days=1)).isoformat())["tasks"]
        assert len(left) == 1
        # The switch hides them.
        c.client.post(APP + "/prefs", data={"show_tasks_sent": "1"}, headers=c.headers())
        assert "Cantine" not in c.client.get(APP + f"/?view=week&d={today.isoformat()}").text
    finally:
        c.core.close()


def test_without_the_tasks_app_there_is_no_tasks_switch(cal):
    assert 'name="show_tasks"' not in cal.client.get(APP + "/").text


def test_subscribe_link_is_public_read_only_and_private(cal):
    h = cal.headers()
    cal.create(title="Dentiste", start_date="2026-12-03")
    url = cal.client.post(APP + "/feed", headers=h).json()["url"]
    assert "/apps/calendar/public/feed/" in url and url.endswith(".ics")
    path = url[url.index("/apps/"):]
    from fastapi.testclient import TestClient
    anon = TestClient(cal.app)                                     # no session: a phone's calendar app
    r = anon.get(path)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/calendar") and "SUMMARY:Dentiste" in r.text
    assert anon.get("/apps/calendar/public/feed/nope.ics").status_code == 404
    assert anon.get("/apps/calendar/", follow_redirects=False).status_code == 303          # the rest still needs sign-in
    new = cal.client.post(APP + "/feed", data={"reset": "1"}, headers=h).json()["url"]
    assert new != url and anon.get(path).status_code == 404
    cal.client.post(APP + "/feed/delete", headers=h)
    assert anon.get(new[new.index("/apps/"):]).status_code == 404


def test_no_inline_script_or_style_and_csp(cal):
    eid = cal.create(title="X")
    for path in ("/", "/?view=day", "/?view=month", "/?view=schedule", f"/e/{eid}", f"/e/{eid}/edit", "/new", "/settings", "/search?q=x",
                 f"/e/{eid}?panel=1", f"/e/{eid}/edit?panel=1"):
        r = cal.client.get(APP + path)
        assert r.status_code == 200, path
        html = r.text
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), path
        assert " style=" not in html and "<style" not in html, path
        assert not re.search(r"\son[a-z]+=", html), path
        csp = r.headers["content-security-policy"]
        assert "'unsafe-inline'" not in csp
    assert cal.client.get(APP + f"/static/{_manifest_version()}/calendar.js").status_code == 200
    assert cal.client.get(APP + f"/static/{_manifest_version()}/calendar.css").status_code == 200
    js = (APP_DIR / "static" / "calendar.js").read_text()
    assert "innerHTML = html" in js and "eval(" not in js                 # server fragments only, no eval


def test_texts_exist_in_french_and_english(cal):
    fr = json.loads((APP_DIR / "locales" / "fr.json").read_text())
    en = json.loads((APP_DIR / "locales" / "en.json").read_text())
    assert set(fr) == set(en)
    used = set()
    for f in list((APP_DIR / "templates").glob("*.html")) + list((APP_DIR / "calendar").glob("*.py")):
        used |= set(re.findall(r"t\(['\"](cal\.[a-zA-Z0-9_.]+)['\"]", f.read_text()))
    dynamic = {k for k in used if k.endswith(".")}
    assert not [k for k in used - dynamic if k not in fr]
    for prefix, names in (("cal.view.", ["day", "week", "month", "schedule"]), ("cal.rem.", ["0", "5", "10", "30", "60", "1440", "10080"]),
                          ("cal.role.", ["busy", "read", "edit", "owner", "none"]), ("cal.scope.", ["this", "following", "all"]),
                          ("cal.wd.", [str(i) for i in range(7)]), ("cal.color.", [str(i) for i in range(8)]),
                          ("cal.unit.", ["daily", "weekly", "monthly", "yearly"]), ("cal.kind.", ["caldav", "google", "ics", "local"])):
        for n in names:
            assert prefix + n in fr, prefix + n
    for lang in ("fr", "en"):
        cal.client.post("/account/lang", data={"lang": lang, "_csrf": cal.headers()["X-CSRF-Token"]})
    page = cal.client.get(APP + "/?view=week").text
    assert "New event" in page or "Nouvel événement" in page


def _manifest_version():
    import re
    from pathlib import Path
    toml = Path(__file__).resolve().parent.parent / "oustal-app.toml"
    return re.search(r'^version = "([^"]+)"', toml.read_text(), re.M).group(1)
