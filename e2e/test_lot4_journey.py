"""Lot 4 in a real browser: the administrator installs the Calendar from the store, a member (Nina) adds it, creates
events in each view (drag on the week grid, the day view, an all-day event from the month view, quick add in French
and English from the schedule), moves one by drag and drop, makes a repeating event and edits one occurrence, connects
a CalDAV account (a real Radicale started by the fixture) and sees an event created on the server side appear, shares
her calendar with Oscar (who sees it) while Ugo is refused, finds her events on Today, gets a reminder in the inbox and
creates an event from Ctrl K. Screenshots light/dark, desktop 1440×900 and mobile 390×844, in $E2E_SHOTS/lot4. Every
wait is on a response or an element, never a fixed delay.

Runs after the earlier journeys (same server) or on its own (it then does the first-run setup itself).
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
from playwright.sync_api import expect

from test_journey import MOBILE, Journey
from test_lot1_journey import open_palette, sign_in
from test_lot2_journey import create_user, login_as
from test_lot3_journey import set_theme
from oustal_sdk.testing import password_for


def app_version(app):
    """The version in the app's manifest (what the store installs from the local registry)."""
    from pathlib import Path
    text = (Path(__file__).resolve().parent.parent / "apps" / app / "oustal-app.toml").read_text()
    return re.search(r'^version = "([^"]+)"', text, re.M).group(1)

APP = "/apps/calendar"
NINA = ("nina", "Nina", password_for("nina"))
OSCAR = ("oscar", "Oscar", password_for("oscar"))
UGO = ("ugo", "Ugo", password_for("ugo"))
PARIS = ZoneInfo("Europe/Paris")


def settle(page):
    page.wait_for_load_state("networkidle")


def shot(folder, name, page):
    settle(page)
    page.screenshot(path=str(folder / f"{name}.png"), animations="disabled")


def add_calendar(page, url):
    page.goto(url + "/apps/store")
    button = page.locator('article[data-app="calendar"] form[action="/my-apps/calendar/add"] button')
    if button.count():
        button.click()
        settle(page)


def editor(page):
    form = page.locator("#cal-panel form[data-editor]")
    expect(form).to_be_visible()
    return form


def save(page, form):
    with page.expect_response(lambda r: r.request.method == "POST" and (r.url.endswith(APP + "/events") or re.search(r"/e/\d+$", r.url))) as resp:
        form.locator('button[type="submit"]').click()
    assert resp.value.ok, resp.value.status          # the page then reloads on the event's day (body gone)
    settle(page)


def grid_event(page, title):
    return page.locator(f'.cal-tg .cal-ev:has(.cal-ev-title:text-is("{title}"))')


def slot_point(page, day, row):
    """Screen point of a 15-minute row (0 = 00:00) of a day column in the day / week grid."""
    col = page.locator(f'[data-col][data-day="{day}"]')
    box = col.bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 96 * row + 2


def dav(method, url, user, password, body=None, headers=None):
    r = httpx.request(method, url, content=body, headers=headers or {}, auth=(user, password), timeout=10)
    assert r.status_code < 300, (method, url, r.status_code, r.text)
    return r


def server_event(caldav, url, uid, title, start, end):
    body = (f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Phone//EN\r\nBEGIN:VEVENT\r\nUID:{uid}\r\nDTSTAMP:20261128T000000Z\r\n"
            f"DTSTART;TZID=Europe/Paris:{start:%Y%m%dT%H%M%S}\r\nDTEND;TZID=Europe/Paris:{end:%Y%m%dT%H%M%S}\r\nSUMMARY:{title}\r\n"
            "END:VEVENT\r\nEND:VCALENDAR\r\n").encode()
    dav("PUT", f"{url}{uid}.ics", caldav["user"], caldav["password"], body, {"Content-Type": "text/calendar"})


def test_lot4_journey(browser, server, shots, models_server, caldav_server):
    folder = shots / "lot4"
    folder.mkdir(parents=True, exist_ok=True)
    j = Journey(browser, server, folder)
    page = j.page
    sign_in(j)
    j.set_theme("light")
    today = datetime.now(PARIS).date()
    monday = today - timedelta(days=today.weekday()) + timedelta(days=7)          # next week: no "now" line in the way
    d0 = monday + timedelta(days=1)                                               # a Tuesday

    # 1. The administrator installs the Calendar from the store; Nina adds it to her page.
    j.go("/apps/store")
    store = page.locator('article[data-app="calendar"]')
    expect(store).to_be_visible()
    if store.locator('[data-action="install"]').count():
        store.locator('[data-action="install"]').click()
        settle(page)
    expect(store.locator("[data-installed]")).to_have_attribute("data-installed", app_version("calendar"))
    shot(folder, "01-store-light-desktop", page)
    for who in (NINA, OSCAR, UGO):
        create_user(j, who[0], who[1], who[2])
    n_ctx, n = login_as(j, NINA[0], NINA[2])
    add_calendar(n, j.url)
    n.goto(j.url + APP + f"/?view=week&d={d0.isoformat()}")
    expect(n.locator(".cal-calrow").first).to_contain_text("Mon agenda")

    # 2a. Week view: drag on the grid from 09:00 to 10:30 opens the editor with those times.
    x, y0 = slot_point(n, d0.isoformat(), 36)
    _x, y1 = slot_point(n, d0.isoformat(), 41)
    n.mouse.move(x, y0)
    n.mouse.down()
    n.mouse.move(x, y1, steps=6)
    n.mouse.up()
    form = editor(n)
    expect(form.locator('input[name="start_time"]')).to_have_value("09:00")
    expect(form.locator('input[name="end_time"]')).to_have_value("10:30")
    form.locator('input[name="title"]').fill("Réunion budget")
    form.locator('input[name="location"]').fill("Salle 2")
    shot(folder, "02-editor-new-light-desktop", n)
    save(n, form)
    ev = grid_event(n, "Réunion budget")
    expect(ev).to_contain_text("09:00 – 10:30")
    # Drag it one hour later (non repeating: no question asked).
    box = ev.bounding_box()
    slot = n.locator(f'[data-col][data-day="{d0.isoformat()}"]').bounding_box()["height"] / 96
    with n.expect_response(lambda r: "/move" in r.url) as moved:
        n.mouse.move(box["x"] + box["width"] / 2, box["y"] + 10)
        n.mouse.down()
        n.mouse.move(box["x"] + box["width"] / 2, box["y"] + 10 + slot * 4, steps=8)
        n.mouse.up()
    assert moved.value.ok, moved.value.text()
    n.wait_for_load_state("load")
    settle(n)
    expect(grid_event(n, "Réunion budget")).to_contain_text("10:00 – 11:30")
    # Click: the detail dialog.
    grid_event(n, "Réunion budget").click()
    detail = n.locator("#cal-panel [data-detail]")
    expect(detail).to_contain_text("Salle 2")
    shot(folder, "03-detail-light-desktop", n)
    n.keyboard.press("Escape")

    # 2b. Day view: "New event" button.
    n.goto(j.url + APP + f"/?view=day&d={(d0 + timedelta(days=1)).isoformat()}")
    n.locator(".cal-toolbar [data-new-event]").click()
    form = editor(n)
    form.locator('input[name="title"]').fill("Kiné")
    form.locator('input[name="start_time"]').fill("17:00")
    form.locator('input[name="end_time"]').fill("17:45")
    save(n, form)
    expect(grid_event(n, "Kiné")).to_contain_text("17:00 – 17:45")

    # 2c. Month view: an all-day event.
    n.goto(j.url + APP + f"/?view=month&d={d0.isoformat()}")
    n.locator(".cal-toolbar [data-new-event]").click()
    form = editor(n)
    form.locator('input[name="title"]').fill("Fête de quartier")
    form.locator("[data-allday]").check()
    expect(form.locator("[data-start-time]")).to_be_hidden()
    form.locator('input[name="start_date"]').fill((d0 + timedelta(days=4)).isoformat())
    form.locator('input[name="end_date"]').fill((d0 + timedelta(days=4)).isoformat())
    save(n, form)
    cell = n.locator(f'.cal-mcell[data-day="{(d0 + timedelta(days=4)).isoformat()}"]')
    expect(cell.locator(".cal-chip--bar")).to_contain_text("Fête de quartier")

    # 2d. Schedule view: quick add in French and English, with the live preview.
    n.goto(j.url + APP + f"/?view=schedule&d={today.isoformat()}")
    for text, title in (("dentiste jeudi 10h", "dentiste"), ("Dinner with Sam fri 7-9pm @ Bistrot", "Dinner with Sam")):
        n.locator(".cal-quickbtn").click()
        box_ = n.locator("[data-quick-input]")
        with n.expect_response(lambda r: "/quick/preview" in r.url and r.url.endswith("text=" + quote(text, safe=""))):
            box_.fill(text)
        expect(n.locator("[data-quick-title]")).to_have_text(title)
        if title == "dentiste":
            expect(n.locator("[data-quick-detail]")).to_contain_text("10:00 – 11:00")
            shot(folder, "04-quickadd-fr-light-desktop", n)
        with n.expect_response(lambda r: r.url.endswith(APP + "/quick") and r.request.method == "POST") as added:
            box_.press("Enter")
        assert added.value.ok
        n.wait_for_load_state("load")
        settle(n)
        expect(n.locator(".cal-sched-title", has_text=title).first).to_be_visible()
    expect(n.locator(".cal-sched-row", has_text="Dinner with Sam").first).to_contain_text("19:00 – 21:00 · Bistrot")

    # 2e. A repeating event, then one occurrence edited ("this event").
    n.goto(j.url + APP + f"/?view=week&d={d0.isoformat()}")
    n.locator(".cal-toolbar [data-new-event]").click()
    form = editor(n)
    form.locator('input[name="title"]').fill("Yoga")
    form.locator('input[name="start_date"]').fill(d0.isoformat())
    form.locator('input[name="start_time"]').fill("18:30")
    form.locator('input[name="end_date"]').fill(d0.isoformat())
    form.locator('input[name="end_time"]').fill("19:30")
    form.locator("[data-repeat]").select_option("weekly")
    save(n, form)
    expect(grid_event(n, "Yoga")).to_contain_text("18:30")
    n.goto(j.url + APP + f"/?view=week&d={(d0 + timedelta(days=7)).isoformat()}")
    grid_event(n, "Yoga").click()
    expect(n.locator("#cal-panel [data-detail]")).to_contain_text("Toutes les semaines le mardi")
    n.locator("#cal-panel [data-edit-event]").click()
    form = editor(n)
    expect(form.locator('input[name="scope"][value="this"]')).to_be_checked()
    form.locator('input[name="title"]').fill("Yoga en plein air")
    form.locator('input[name="start_time"]').fill("10:00")
    form.locator('input[name="end_time"]').fill("11:00")
    shot(folder, "05-editor-occurrence-light-desktop", n)
    save(n, form)
    expect(grid_event(n, "Yoga en plein air")).to_contain_text("10:00 – 11:00")
    expect(grid_event(n, "Yoga")).to_have_count(0)
    n.goto(j.url + APP + f"/?view=week&d={(d0 + timedelta(days=14)).isoformat()}")
    expect(grid_event(n, "Yoga")).to_contain_text("18:30 – 19:30")
    n.goto(j.url + APP + f"/?view=week&d={d0.isoformat()}")
    expect(grid_event(n, "Yoga")).to_contain_text("18:30 – 19:30")
    shot(folder, "06-week-light-desktop", n)

    # 3. CalDAV: an account on the Radicale server, its calendar chosen, an event made on the server side appears.
    cal_url = caldav_server["url"] + "alice/maison/"
    dav("MKCALENDAR", cal_url, caldav_server["user"], caldav_server["password"],
        b'<?xml version="1.0"?><c:mkcalendar xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:set><d:prop>'
        b'<d:displayname>Maison</d:displayname></d:prop></d:set></c:mkcalendar>', {"Content-Type": "application/xml"})
    start = datetime.combine(d0 + timedelta(days=2), datetime.min.time()).replace(hour=12)
    server_event(caldav_server, cal_url, "phone-1", "Créé sur le serveur", start, start + timedelta(hours=1))
    n.goto(j.url + APP + "/settings")
    n.locator("#add-caldav > summary").click()
    add = n.locator("#add-caldav form")
    add.locator('input[name="url"]').fill(caldav_server["url"])
    add.locator('input[name="username"]').fill(caldav_server["user"])
    add.locator('input[name="password"]').fill(caldav_server["password"])
    add.locator('button[type="submit"]').click()
    settle(n)
    account = n.locator(".cal-account").first
    expect(account).to_contain_text("alice")
    account.locator('label:has-text("Maison") input[type="checkbox"]').check()
    account.locator('.cal-account-cals button[type="submit"]').first.click()
    settle(n)
    expect(n.locator(".cal-account").first.locator("[data-sync-status]")).to_contain_text("Synchronisé")
    shot(folder, "07-settings-caldav-light-desktop", n)
    n.goto(j.url + APP + f"/?view=week&d={d0.isoformat()}")
    expect(grid_event(n, "Créé sur le serveur")).to_contain_text("12:00 – 13:00")
    expect(n.locator(".cal-calrow", has_text="Maison")).to_be_visible()
    # Another one made on the server later: "Sync now" brings it.
    later = start + timedelta(days=1, hours=3)
    server_event(caldav_server, cal_url, "phone-2", "Ajouté depuis le téléphone", later, later + timedelta(hours=1))
    n.goto(j.url + APP + "/settings")
    n.locator(".cal-account").first.locator("[data-sync-now] button").click()
    settle(n)
    n.goto(j.url + APP + f"/?view=week&d={d0.isoformat()}")
    expect(grid_event(n, "Ajouté depuis le téléphone")).to_contain_text("15:00 – 16:00")
    shot(folder, "08-week-synced-light-desktop", n)

    # 4. Share "Mon agenda" with Oscar (all details); Ugo is not shared with and is refused.
    n.locator('.cal-side-link:has-text("Partager mon agenda")').click()
    share = n.locator('dialog[open][id^="cal-share-"]')
    expect(share).to_be_visible()
    share.locator('.cal-sharerow:has-text("Oscar") select').select_option("read")
    shot(folder, "09-share-light-desktop", n)
    share.locator('button[type="submit"]').click()
    settle(n)
    o_ctx, o = login_as(j, OSCAR[0], OSCAR[2])
    add_calendar(o, j.url)
    o.goto(j.url + APP + f"/?view=week&d={d0.isoformat()}")
    expect(o.locator(".cal-calrow", has_text="Agenda de Nina")).to_be_visible()
    expect(grid_event(o, "Réunion budget")).to_be_visible()
    expect(grid_event(o, "Créé sur le serveur")).to_have_count(0)                  # her CalDAV calendar is not shared
    shot(folder, "10-shared-oscar-light-desktop", o)
    href = grid_event(n, "Réunion budget").get_attribute("href")
    u_ctx, u = login_as(j, UGO[0], UGO[2], watch=False)          # his 404 is expected
    add_calendar(u, j.url)
    resp = u.goto(j.url + href)
    assert resp.status == 404
    u.goto(j.url + APP + f"/?view=week&d={d0.isoformat()}")
    expect(u.locator(".cal-ev")).to_have_count(0)
    u_ctx.close()

    # 5. Today shows the day's events; a reminder lands in the inbox; Ctrl K creates an event.
    now = datetime.now(PARIS)
    n.goto(j.url + APP + f"/?view=day&d={today.isoformat()}")
    n.locator(".cal-toolbar [data-new-event]").click()
    form = editor(n)
    form.locator('input[name="title"]').fill("Point du jour")
    form.locator('input[name="start_date"]').fill(today.isoformat())
    form.locator('input[name="end_date"]').fill(today.isoformat())
    form.locator('input[name="start_time"]').fill(now.strftime("%H:%M"))
    form.locator('input[name="end_time"]').fill("23:59")
    for value in ("0", "5", "10", "30", "60", "1440", "10080"):
        box_ = form.locator(f'input[name="reminders[]"][value="{value}"]')
        box_.set_checked(value == "0", force=True)
    save(n, form)
    j.api("POST", "/api/reminders/deliver")
    items = n.request.get(j.url + "/api/notifications").json().get("items", [])
    got = [i for i in items if i["title"] == "Point du jour"]
    assert len(got) == 1 and got[0]["body"].startswith("Maintenant"), items
    j.api("POST", "/api/reminders/deliver")
    assert len([i for i in n.request.get(j.url + "/api/notifications").json().get("items", []) if i["title"] == "Point du jour"]) == 1
    n.goto(j.url + "/notifications")
    expect(n.locator(".o-row", has_text="Point du jour")).to_be_visible()
    shot(folder, "11-inbox-reminder-light-desktop", n)
    n.goto(j.url + "/today")
    card = n.locator('[data-card="calendar.schedule"]')
    expect(card).to_contain_text("Point du jour")
    shot(folder, "12-today-light-desktop", n)
    n.goto(j.url + APP + f"/?view=schedule&d={today.isoformat()}")
    pal = open_palette(n)
    text = "rdv coiffeur demain 15h"
    with n.expect_response(lambda r: "/api/palette" in r.url and r.url.endswith("q=" + quote(text, safe=""))):
        pal.locator("input[name=q]").fill(text)
    expect(pal.locator(".o-pal-row.is-active")).to_contain_text("Ajouter l'événement « coiffeur »")
    shot(folder, "13-palette-light-desktop", n)
    with n.expect_response(lambda r: r.url.endswith("/api/palette/run")):
        pal.locator("input[name=q]").press("Enter")
    expect(n.locator(".o-toast").last).to_contain_text("Ajouté : « coiffeur »")
    n.goto(j.url + APP + f"/?view=schedule&d={today.isoformat()}")
    expect(n.locator(".cal-sched-row", has_text="coiffeur")).to_contain_text("15:00 – 16:00")

    # 6. Screenshots: every view light and dark (desktop), then the phone.
    for theme in ("light", "dark"):
        set_theme(n, theme)
        for view in ("week", "month", "day", "schedule"):
            d = d0 if view != "schedule" else today
            n.goto(j.url + APP + f"/?view={view}&d={d.isoformat()}")
            shot(folder, f"20-{view}-{theme}-desktop", n)
        n.goto(j.url + APP + f"/?view=week&d={d0.isoformat()}")
        grid_event(n, "Réunion budget").click()
        expect(n.locator("#cal-panel [data-detail]")).to_be_visible()
        shot(folder, f"21-detail-{theme}-desktop", n)
        n.locator("#cal-panel [data-edit-event]").click()
        editor(n)
        shot(folder, f"22-editor-{theme}-desktop", n)
        n.keyboard.press("Escape")
        n.goto(j.url + APP + "/settings")
        shot(folder, f"23-settings-{theme}-desktop", n)
    set_theme(n, "system")                    # the phone contexts below choose light or dark
    storage = n_ctx.storage_state()
    for theme in ("light", "dark"):
        m_ctx = j.new_context(MOBILE, storage=storage, scheme=theme, mobile=True)
        m = m_ctx.new_page()
        j.watch(m)
        for view in ("week", "schedule", "month", "day"):
            d = d0 if view != "schedule" else today
            m.goto(j.url + APP + f"/?view={view}&d={d.isoformat()}")
            settle(m)
            shot(folder, f"30-{view}-{theme}-mobile", m)
        m.goto(j.url + APP + f"/?view=schedule&d={today.isoformat()}")
        m.locator(".cal-fab").click()
        editor(m)
        shot(folder, f"31-editor-{theme}-mobile", m)
        m.keyboard.press("Escape")
        m.locator("[data-side-toggle]").click()
        expect(m.locator(".cal-app.side-open")).to_have_count(1)
        shot(folder, f"32-side-{theme}-mobile", m)
        m_ctx.close()
    o_ctx.close()
    n_ctx.close()
    assert not [e for e in j.errors if "favicon" not in e], j.errors
