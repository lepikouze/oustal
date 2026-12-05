"""Trips 1.0.0 in a real browser, on a server of its own (fresh data, Trips published to the local registry next to
Tasks, Notes and the Calendar).

A trip to Lisbon in three weeks, for the person and a friend: a flight Paris-Orly → Lisbon (the zones come from the
airport codes) and a hotel for the first two nights; the trip check and the programme show the nights without a place
to sleep; an activity to book ahead on a day, an idea placed on a day from the phone with "Placer le…"; the packing
list from a template; a shared dinner, split equally, then settled; "Envoyer en tâches" makes the booking task; the
trip linked to the Calendar gets its events; Today shows the trip's card; with less room (1260 px, sidebar and Ask
AI open) the layout follows the page's width. Screenshots, desktop 1440×900 and phone
390×844, in $E2E_TRIPS_SHOTS (default ~/oustal-wt/shots/trips). Every wait is on a response or an element.
"""
from __future__ import annotations

import os
import re
from datetime import date, timedelta
from pathlib import Path

import pytest
from playwright.sync_api import expect

from conftest import ROOT, oustal_server
from test_journey import MOBILE, Journey
from test_lot1_journey import sign_in
from test_lot3_journey import set_theme
from test_lot5_journey import ensure_added, ensure_installed

APPS = ("tasks", "notes", "calendar")
DESKTOP = {"width": 1440, "height": 900}


@pytest.fixture(scope="module")
def server_trips(tmp_path_factory):
    with oustal_server(tmp_path_factory.mktemp("oustal-trips"), apps=APPS) as srv:
        from oustal.appsys.store import publish_local
        publish_local(ROOT / "apps" / "trips", srv["registry"])
        yield srv


@pytest.fixture(scope="module")
def trip_shots():
    folder = Path(os.environ.get("E2E_TRIPS_SHOTS", Path.home() / "oustal-wt" / "shots" / "trips"))
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def settle(page):
    page.wait_for_load_state("networkidle")


def go(page, url):
    page.goto(url)
    settle(page)


def shot(folder, name, page):
    settle(page)
    page.screenshot(path=str(folder / f"{name}.png"), animations="disabled", full_page=True)


def submit(page, button, path):
    """Clicks a submit button of a data-fetch form and waits for its answer and the page that follows."""
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.split("?")[0].endswith(path)) as got:
        button.click()
    assert got.value.status < 400, got.value.text()
    settle(page)
    return got.value


def text_of(locator):
    return locator.inner_text().replace(" ", " ").replace("\xa0", " ")


def test_trips_journey(browser, server_trips, trip_shots):
    folder = trip_shots
    j = Journey(browser, server_trips, folder)
    page, url = j.page, j.url
    sign_in(j)
    set_theme(page, "light")
    for app in APPS + ("trips",):
        ensure_installed(page, url, app)
        ensure_added(page, url, app)
    go(page, url + "/apps/calendar/")                                           # the person's default calendar

    start = date.today() + timedelta(days=20)
    end = start + timedelta(days=4)
    d = [(start + timedelta(days=i)).isoformat() for i in range(5)]

    # 1. A new trip from the dialog: Lisbon, the dates, a friend who has no account.
    go(page, url + "/apps/trips/")
    shot(folder, "00-home-empty-desktop", page)
    page.locator('button[data-dialog="tp-new"]:visible').first.click()
    dialog = page.locator("#tp-new")
    expect(dialog).to_be_visible()
    dialog.locator('[data-testid="new-where"]').fill("Lisbonne")
    dialog.locator('[data-testid="new-start"]').fill(d[0])
    dialog.locator('[data-testid="new-end"]').fill(end.isoformat())
    dialog.locator('input[name="names"]').fill("Bo")
    shot(folder, "01-new-trip-dialog-desktop", page)
    submit(page, dialog.locator('button[type="submit"]'), "/apps/trips/new")
    expect(page).to_have_url(re.compile(r"/apps/trips/t/\d+/plan"))
    tid = int(re.search(r"/t/(\d+)/", page.url).group(1))
    base = f"{url}/apps/trips/t/{tid}"
    expect(page.locator(".tp-title")).to_have_text("Lisbonne")
    expect(page.locator(".tp-people .tp-av")).to_have_count(2)

    # 2. The flight: the zones come from the airport codes (Paris, then Lisbon: one hour back).
    go(page, base + "/bookings?add=1")                                          # the bar's primary action
    add = page.locator("#tp-bk-add")
    expect(add).to_be_visible()
    add.locator('select[name="type"]').select_option("flight")
    add.locator('[data-testid="bk-number"]').fill("TP437")
    add.locator('[data-testid="bk-from"]').fill("ORY")
    add.locator('[data-testid="bk-to"]').fill("LIS")
    add.locator('[data-testid="bk-start-date"]').fill(d[0])
    add.locator('[data-testid="bk-start-time"]').fill("09:05")
    add.locator('[data-testid="bk-end-date"]').fill(d[0])
    add.locator('[data-testid="bk-end-time"]').fill("10:35")
    add.locator('[data-testid="bk-cost"]').fill("180")
    expect(add.locator('select[data-zone="start"]')).to_have_value("Europe/Paris")
    expect(add.locator('select[data-zone="end"]')).to_have_value("Europe/Lisbon")
    submit(page, add.locator('[data-testid="bk-save"]'), f"/t/{tid}/bookings")
    expect(page.locator(".tp-page")).to_contain_text("TP437")
    expect(page.locator(".tp-page")).to_contain_text("2 h 30")              # 9:05 Paris → 10:35 Lisbon

    # 3. The hotel for the first two nights only.
    page.locator("a.o-appbar-primary").click()                                 # the bar's primary action
    add = page.locator("#tp-bk-add")
    expect(add).to_be_visible()
    add.locator('select[name="type"]').select_option("stay")
    add.locator('[data-testid="bk-title"]').fill("Hôtel do Chiado")
    add.locator('[data-testid="bk-start-date"]').fill(d[0])
    add.locator('[data-testid="bk-start-time"]').fill("15:00")
    add.locator('[data-testid="bk-end-date"]').fill(d[2])
    add.locator('[data-testid="bk-end-time"]').fill("11:00")
    submit(page, add.locator('[data-testid="bk-save"]'), f"/t/{tid}/bookings")
    expect(page.locator(".tp-page")).to_contain_text("Hôtel do Chiado")
    shot(folder, "02-bookings-desktop", page)

    # 4. The check: the nights of the 3rd and 4th day have no place to sleep; the programme says so on those days.
    expect(page.locator('.tp-head-meta a[href$="/check"]')).to_be_visible()
    go(page, base + "/check")
    rows = page.locator('[data-testid="checks"]')
    expect(rows).to_be_visible()
    no_stay = rows.locator('[data-kind="no_stays"], [data-kind="no_stay"]')
    expect(no_stay).to_have_count(1)
    expect(no_stay).to_contain_text("Pas de logement")
    shot(folder, "03-check-desktop", page)
    go(page, base + f"/plan?d={d[2]}")
    expect(page.locator(".tp-night")).to_contain_text("Pas de logement prévu pour cette nuit")
    go(page, base + f"/plan?d={d[1]}")
    expect(page.locator(".tp-night")).to_contain_text("Hôtel do Chiado")

    # 5. An activity on the second day, to book ahead; an idea kept for later.
    page.locator('[data-testid="add-activity"]').click()
    act = page.locator("#tp-add")
    expect(act).to_be_visible()
    act.locator('input[name="title"]').fill("Tramway 28")
    act.locator('input[name="time"]').fill("10:00")
    act.locator('input[name="book_ahead"]').check()
    submit(page, act.locator('[data-testid="add-save"]'), f"/t/{tid}/items")
    expect(page.locator(".tp-page")).to_contain_text("Tramway 28")
    shot(folder, "04-plan-day-desktop", page)
    go(page, base + "/plan?d=ideas")
    page.locator('button[data-dialog="tp-add"]:visible').first.click()
    idea = page.locator("#tp-add")
    idea.locator('input[name="title"]').fill("Pastéis de Belém")
    submit(page, idea.locator('[data-testid="add-save"]'), f"/t/{tid}/items")
    expect(page.locator(".tp-page")).to_contain_text("Pastéis de Belém")

    # 6. Packing from a template (the first one, for both travellers).
    go(page, base + "/packing")
    page.locator('[data-testid="pk-template"]').click()
    settle(page)
    expect(page.locator(".tp-pk-toggle").first).to_be_visible()
    n_items = page.locator(".tp-pk-toggle").count()
    assert n_items >= 10, n_items
    first = page.locator(".tp-pk-toggle").first
    with page.expect_response(lambda r: "/packing/" in r.url and r.url.endswith("/toggle")):
        first.locator('button, input[type="checkbox"]').first.click()
    shot(folder, "05-packing-desktop", page)

    # 7. Money: a dinner of 60 € paid by the person, split equally: Bo owes 30 €, then it is settled.
    go(page, base + "/money")
    page.locator('[data-testid="exp-add"]').click()
    exp = page.locator("#tp-exp-add")
    expect(exp).to_be_visible()
    exp.locator('[data-testid="exp-label"]').fill("Dîner à Alfama")
    exp.locator('[data-testid="exp-amount"]').fill("60")
    submit(page, exp.locator('button[type="submit"]').last, f"/t/{tid}/expenses")
    transfers = page.locator('[data-testid="transfers"]')
    expect(transfers).to_be_visible()
    assert "Bo doit 30,00 € à Louis" in text_of(transfers), text_of(transfers)
    shot(folder, "06-money-desktop", page)
    submit(page, page.locator('[data-testid="settle-btn"]').first, f"/t/{tid}/settle")
    expect(page.locator(".tp-ok-text")).to_contain_text("Tout le monde est quitte")

    # 8. "Envoyer en tâches": the activity to book becomes a task in the trip's list.
    go(page, base + "/plan")
    submit(page, page.locator('[data-testid="to-tasks"]'), f"/t/{tid}/tasks")
    got = j.api("POST", "/api/ai/tools/tasks__find_tasks", {"query": "Tramway"})
    assert "Réserver : Tramway 28" in str(got), got
    task_id = next(t["id"] for t in got["result"]["tasks"] if t["title"] == "Réserver : Tramway 28")
    go(page, url + f"/apps/tasks/t/{task_id}")
    expect(page.locator("body")).to_contain_text("Réserver : Tramway 28")

    # 9. The Calendar: the trip linked to the default calendar gets its events (the trip, the flight, the hotel).
    go(page, base + "/settings")
    pick = page.locator('[data-testid="cal-pick"]')
    value = pick.locator("option").nth(1).get_attribute("value")
    pick.select_option(value)
    submit(page, page.locator('[data-testid="cal-save"]'), f"/t/{tid}/calendar")
    shot(folder, "07-settings-desktop", page)
    page.wait_for_function("""async ([u, a, b, csrf]) => {
        const r = await fetch(u, {method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': csrf},
                                  body: JSON.stringify({start: a, end: b})});
        const t = await r.text();
        return t.includes('TP437') && t.includes('Lisbonne') && t.includes('Chiado');
    }""", arg=[url + "/api/ai/tools/calendar__list_events", d[0], end.isoformat(), j.csrf()], timeout=20000, polling=300)
    go(page, url + f"/apps/calendar/?view=week&d={d[0]}")
    expect(page.locator("body")).to_contain_text("TP437")
    shot(folder, "08-calendar-week-desktop", page)

    # 10. Today: the trip's card in the coming days.
    go(page, url + "/today")
    card = page.locator(f'a[href$="/apps/trips/t/{tid}/plan"]').first
    expect(card).to_be_visible()
    expect(page.locator("body")).to_contain_text("Lisbonne")
    shot(folder, "09-today-desktop", page)

    # 11. The home page with the trip.
    go(page, url + "/apps/trips/")
    expect(page.locator(".tp-page")).to_contain_text("Lisbonne")
    shot(folder, "10-home-desktop", page)

    # 12. The phone: the same pages fit; the idea is placed on a day with "Placer le…" (no dragging).
    storage = j.context.storage_state()
    phone_ctx = j.new_context(MOBILE, storage=storage, mobile=True)
    phone = phone_ctx.new_page()
    j.watch(phone)
    go(phone, base + "/plan?d=ideas")
    place = phone.locator(".tp-place select").first
    expect(place).to_be_visible()
    shot(folder, "11-plan-ideas-phone", phone)
    with phone.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/place")):
        place.select_option(d[3])
    settle(phone)
    go(phone, base + f"/plan?d={d[3]}")
    expect(phone.locator(".tp-page")).to_contain_text("Pastéis de Belém")
    assert phone.evaluate("document.documentElement.scrollWidth") <= MOBILE["width"] + 1
    shot(folder, "12-plan-day-phone", phone)
    for name, path in (("13-home-phone", "/apps/trips/"), ("14-bookings-phone", f"/apps/trips/t/{tid}/bookings"),
                       ("15-check-phone", f"/apps/trips/t/{tid}/check"), ("16-packing-phone", f"/apps/trips/t/{tid}/packing"),
                       ("17-money-phone", f"/apps/trips/t/{tid}/money"), ("18-settings-phone", f"/apps/trips/t/{tid}/settings"),
                       ("19-today-phone", "/today")):
        go(phone, url + path)
        assert phone.evaluate("document.documentElement.scrollWidth") <= MOBILE["width"] + 1, path
        shot(folder, name, phone)
    phone_ctx.close()

    # 13. Less room: a 1260 px window with the sidebar and Ask AI open; the programme follows the page's width (the
    #     days become a strip before the day column gets narrower than 440 px) and nothing wraps one word per line.
    page.set_viewport_size({"width": 1260, "height": 860})
    go(page, base + f"/plan?d={d[1]}")
    page.locator("[data-askai]:visible").first.click()
    expect(page.locator("#o-askai")).to_be_visible()
    page.wait_for_function("() => { const p = document.querySelector('#o-askai'); return p && p.getBoundingClientRect().width > 200; }")
    view = page.locator(".tp-dayview").bounding_box()
    assert view["width"] >= 400, view
    for sel in (".tp-item-body", ".tp-title", ".tp-night"):
        box = page.locator(sel).first.bounding_box()
        assert box["width"] >= 200, (sel, box)
    shot(folder, "21-plan-askai-1260", page)
    go(page, base + "/money")
    assert page.locator(".tp-tiles > *").first.bounding_box()["width"] >= 150
    shot(folder, "22-money-askai-1260", page)
    page.locator("#o-askai [data-ask-close]").click()
    page.set_viewport_size(DESKTOP)

    # 14. A dark look at the programme.
    set_theme(page, "dark")
    go(page, base + f"/plan?d={d[1]}")
    shot(folder, "20-plan-day-dark-desktop", page)
    set_theme(page, "light")

    assert not j.errors, j.errors
