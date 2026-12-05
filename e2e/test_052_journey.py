"""0.5.2 in a real browser, on its own server started like a fresh image (bundled apps) with the background loop OFF,
so that what reaches the CalDAV server can only come from the immediate push: a calendar label unticked in the side
panel hides an event and a dated task carrying it; the palette finds both by the label's name; an event created in
Oustal reaches Radicale without "Synchroniser"; the sync button next to the calendar brings a change made on the
server, with a toast. Screenshots light/dark, desktop and mobile, in $E2E_SHOTS/0.5.2. Every wait is on a response,
an element or a condition, never a fixed delay.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
import pytest
from playwright.sync_api import expect

from conftest import free_port
from test_journey import MOBILE, Journey
from test_lot3_journey import set_theme
from test_lot4_journey import dav, editor, grid_event, save, server_event
from oustal_sdk.testing import password_for

ROOT = Path(__file__).resolve().parent.parent
APP = "/apps/calendar"
PARIS = ZoneInfo("Europe/Paris")
ADMIN = {"username": "louis", "display_name": "Louis", "email": "louis@example.org", "password": password_for("louis")}


@pytest.fixture(scope="module")
def fresh052(tmp_path_factory):
    from oustal.appsys.store import publish_local
    base = tmp_path_factory.mktemp("oustal-e2e-052")
    bundled, data = base / "bundled", base / "data"
    for app in ("tasks", "notes", "calendar"):
        publish_local(ROOT / "apps" / app, bundled)
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    env = {**os.environ, "OUSTAL_DATA": str(data), "OUSTAL_BUNDLED_DIR": str(bundled), "PUBLIC_URL": url,
           "OUSTAL_REMINDERS_LOOP": "0", "PYTHONPATH": str(ROOT)}
    for name in ("OUSTAL_BOOTSTRAP_ADMIN", "OUSTAL_STORE_DIR", "OUSTAL_STORE_URL"):
        env.pop(name, None)
    log = open(base / "server.log", "w")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "--factory", "oustal.main:factory", "--host", "127.0.0.1",
                             "--port", str(port)], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    for _ in range(150):
        try:
            urllib.request.urlopen(url + "/health", timeout=1)
            break
        except OSError:
            time.sleep(0.1)
    else:
        proc.kill()
        raise RuntimeError("the server did not start: " + (base / "server.log").read_text())
    yield {"url": url, "data": data, "log": base / "server.log"}
    proc.terminate()
    proc.wait(10)
    log.close()


def settle(page):
    page.wait_for_load_state("networkidle")


def shot(folder, name, page):
    settle(page)
    page.screenshot(path=str(folder / f"{name}.png"), animations="disabled")


def server_titles(caldav, url):
    """The SUMMARY of every event in a CalDAV collection (a REPORT with the calendar data)."""
    body = (b'<?xml version="1.0"?><c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop>'
            b'<c:calendar-data/></d:prop><c:filter><c:comp-filter name="VCALENDAR"/></c:filter></c:calendar-query>')
    r = dav("REPORT", url, caldav["user"], caldav["password"], body, {"Depth": "1", "Content-Type": "application/xml"})
    return sorted(set(re.findall(r"SUMMARY:([^\r\n<]+)", r.text)))


def wait_until(check, timeout=15):
    """Waits for a condition (polled), never a fixed delay; returns the last value."""
    end = time.monotonic() + timeout
    value = check()
    while not value and time.monotonic() < end:
        time.sleep(0.1)
        value = check()
    return value


def side_label(page, name):
    return page.locator(f'.cal-calrow:has(.cal-calname:text-is("{name}")) form[action*="/labels/"] button')


def test_052_journey(browser, fresh052, shots, caldav_server):
    folder = shots / "0.5.2"
    folder.mkdir(parents=True, exist_ok=True)
    j = Journey(browser, fresh052, folder)
    page = j.page
    url = fresh052["url"]
    today = datetime.now(PARIS).date()
    d0 = today - timedelta(days=today.weekday()) + timedelta(days=8)              # Tuesday next week

    # 1. A fresh install: the administrator, the apps already there.
    j.go("/")
    expect(page).to_have_url(re.compile(r"/setup$"))
    for name in ("username", "display_name", "email", "password"):
        page.fill(f'input[name="{name}"]', ADMIN[name])
    page.fill('input[name="confirm"]', ADMIN["password"])
    page.click('button[type="submit"]')
    expect(page).to_have_url(re.compile(r"/today$"))
    set_theme(page, "light")

    # 2. A CalDAV account on Radicale with its calendar "Famille" chosen.
    cal_url = caldav_server["url"] + "alice/famille052/"
    dav("MKCALENDAR", cal_url, caldav_server["user"], caldav_server["password"],
        b'<?xml version="1.0"?><c:mkcalendar xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:set><d:prop>'
        b'<d:displayname>Famille</d:displayname></d:prop></d:set></c:mkcalendar>', {"Content-Type": "application/xml"})
    page.goto(url + APP + "/settings")
    expect(page.locator("[data-sync-desc]")).to_contain_text("part aussitôt sur le serveur")
    expect(page.locator("[data-sync-desc]")).to_contain_text("toutes les 5 minutes (Google)")
    page.locator("#add-caldav > summary").click()
    add = page.locator("#add-caldav form")
    add.locator('input[name="url"]').fill(caldav_server["url"])
    add.locator('input[name="username"]').fill(caldav_server["user"])
    add.locator('input[name="password"]').fill(caldav_server["password"])
    add.locator('button[type="submit"]').click()
    settle(page)
    account = page.locator(".cal-account", has_text="alice").first
    account.locator('label:has-text("Famille") input[type="checkbox"]').check()
    account.locator('.cal-account-cals button[type="submit"]').first.click()
    settle(page)
    expect(page.locator(".cal-account").first.locator("[data-sync-status]")).to_contain_text("Synchronisé")
    for theme in ("light", "dark"):
        set_theme(page, theme)
        page.reload()
        shot(folder, f"01-settings-sync-{theme}-desktop", page)
    set_theme(page, "light")

    # 3. A label, a dated task carrying it (and one without), through the Tasks app's action.
    page.goto(url + APP + f"/?view=week&d={d0.isoformat()}")
    page.locator(".cal-newlabel > summary").click()
    page.locator('.cal-newlabel input[name="name"]').fill("Anniversaire")
    page.locator('.cal-newlabel button[type="submit"]').click()
    settle(page)
    expect(side_label(page, "Anniversaire")).to_be_visible()
    for task in ({"title": "Acheter le cadeau", "due": d0.isoformat(), "time": "17:00", "tags": ["anniversaire"]},
                 {"title": "Sortir les poubelles", "due": d0.isoformat(), "time": "07:30"}):
        got = j.api("POST", "/api/ai/tools/tasks__add_tasks", {"tasks": [task]})
        assert got["result"]["added"], got

    # 4. An event created in Oustal, in the synced calendar, with the label: it reaches Radicale without "Synchroniser".
    page.goto(url + APP + f"/?view=week&d={d0.isoformat()}")
    page.locator(".cal-toolbar [data-new-event]").click()
    form = editor(page)
    form.locator('input[name="title"]').fill("Fête de Léa")
    form.locator('input[name="start_date"]').fill(d0.isoformat())
    form.locator('input[name="start_time"]').fill("18:00")
    form.locator('input[name="end_date"]').fill(d0.isoformat())
    form.locator('input[name="end_time"]').fill("20:00")
    form.locator('select[name="calendar_id"]').select_option(label="Famille")
    form.locator('label.o-choice:has-text("Anniversaire")').click()
    sync_calls = []
    page.on("request", lambda r: sync_calls.append(r.url) if re.search(r"/sync$", r.url) else None)
    save(page, form)
    page.wait_for_load_state("load")
    assert wait_until(lambda: "Fête de Léa" in server_titles(caldav_server, cal_url)), server_titles(caldav_server, cal_url)
    assert sync_calls == []                                                       # nobody clicked "Synchroniser"
    page.reload()
    for title in ("Fête de Léa", "Acheter le cadeau", "Sortir les poubelles"):
        expect(grid_event(page, title)).to_be_visible()
    shot(folder, "02-week-label-shown-light-desktop", page)

    # 5. Unticking the label hides the event AND the dated task carrying it; the other task stays.
    with page.expect_navigation():
        side_label(page, "Anniversaire").click()
    expect(side_label(page, "Anniversaire")).to_have_attribute("aria-pressed", "false")
    expect(grid_event(page, "Fête de Léa")).to_have_count(0)
    expect(grid_event(page, "Acheter le cadeau")).to_have_count(0)
    expect(grid_event(page, "Sortir les poubelles")).to_be_visible()
    for theme in ("light", "dark"):
        set_theme(page, theme)
        page.reload()
        expect(grid_event(page, "Acheter le cadeau")).to_have_count(0)
        shot(folder, f"03-week-label-hidden-{theme}-desktop", page)
    set_theme(page, "light")
    for view in ("month", "schedule", "day"):
        page.goto(url + APP + f"/?view={view}&d={d0.isoformat()}")
        expect(page.locator(".cal-view")).to_contain_text("Sortir les poubelles")
        expect(page.locator(".cal-view")).not_to_contain_text("Acheter le cadeau")
        expect(page.locator(".cal-view")).not_to_contain_text("Fête de Léa")
    page.goto(url + APP + f"/?view=week&d={d0.isoformat()}")
    with page.expect_navigation():
        side_label(page, "Anniversaire").click()
    expect(grid_event(page, "Acheter le cadeau")).to_be_visible()

    # 6. The palette finds the event and the task by the label's name.
    page.keyboard.press("Control+k")
    pal = page.locator("#o-search")
    expect(pal).to_be_visible()
    text = "anniversaire"
    with page.expect_response(lambda r: "/api/palette" in r.url and r.url.endswith("q=" + quote(text, safe=""))):
        pal.locator("input[name=q]").fill(text)
    expect(pal.locator(".o-pal-row", has_text="Fête de Léa")).to_be_visible()
    expect(pal.locator(".o-pal-row", has_text="Acheter le cadeau")).to_be_visible()
    expect(pal.locator(".o-pal-row", has_text="Fête de Léa")).to_contain_text("#Anniversaire")
    expect(pal.locator(".o-pal-row", has_text="Sortir les poubelles")).to_have_count(0)
    for theme in ("light", "dark"):
        if theme == "dark":
            page.keyboard.press("Escape")
            set_theme(page, "dark")
            page.reload()
            page.keyboard.press("Control+k")
            with page.expect_response(lambda r: "/api/palette" in r.url and r.url.endswith("q=" + quote(text, safe=""))):
                pal.locator("input[name=q]").fill(text)
            expect(pal.locator(".o-pal-row", has_text="Fête de Léa")).to_be_visible()
        shot(folder, f"04-palette-tag-{theme}-desktop", page)
    page.keyboard.press("Escape")
    set_theme(page, "light")

    # 7. The sync button next to the calendar: a change made on the server comes in, the icon spun, a toast says so.
    start = datetime.combine(d0 + timedelta(days=1), datetime.min.time()).replace(hour=12)
    server_event(caldav_server, cal_url, "phone-052", "Ajouté depuis le téléphone", start, start + timedelta(hours=1))
    page.goto(url + APP + f"/?view=week&d={d0.isoformat()}")
    expect(grid_event(page, "Ajouté depuis le téléphone")).to_have_count(0)
    button = page.locator('.cal-calrow:has(.cal-calname:text-is("Famille")) form[data-cal-sync] button')
    expect(button).to_have_attribute("title", re.compile(r"Synchronisé \(CalDAV\) · .+ · cliquer pour synchroniser"))
    with page.expect_response(lambda r: re.search(r"/c/\d+/sync$", r.url) is not None) as synced:
        button.click()
        expect(button).to_have_attribute("aria-busy", "true")
    assert synced.value.ok, synced.value.text()
    page.wait_for_load_state("load")
    expect(page.locator(".o-toast").last).to_contain_text("Synchronisé")
    expect(grid_event(page, "Ajouté depuis le téléphone")).to_be_visible()
    shot(folder, "05-sync-button-toast-light-desktop", page)
    set_theme(page, "dark")
    page.reload()
    button.hover()
    shot(folder, "05-sync-button-dark-desktop", page)
    set_theme(page, "light")

    # 8. "Ask AI": while its panel is open the header button is hidden, on this page and the next ones of the same place
    #    (restored before the first paint); Escape or the close button bring it back, with the focus on it.
    page.goto(url + APP + f"/?view=week&d={d0.isoformat()}")
    ask = page.locator(".o-appbar [data-askai]").first
    expect(ask).to_be_visible()
    ask.click()
    panel = page.locator("#o-askai")
    expect(panel).to_be_visible()
    expect(ask).to_be_hidden()
    assert page.evaluate("document.getElementById('o-askai').contains(document.activeElement)")
    for theme in ("light", "dark"):
        set_theme(page, theme)
        page.reload()
        expect(panel).to_be_visible()
        expect(ask).to_be_hidden()
        shot(folder, f"09-askai-open-{theme}-desktop", page)
    set_theme(page, "light")
    page.goto(url + APP + "/settings")                                    # another page of the same place
    assert page.evaluate("document.documentElement.classList.contains('askai-open')")
    expect(panel).to_be_visible()
    expect(page.locator("[data-askai]").first).to_be_hidden()
    page.locator("#o-askai textarea, #o-askai [data-input]").first.focus()
    page.keyboard.press("Escape")
    expect(panel).to_be_hidden()
    back = page.locator("[data-askai]").first
    expect(back).to_be_visible()
    expect(back).to_be_focused()
    back.click()
    expect(back).to_be_hidden()
    page.locator("#o-askai [data-ask-close]").click()
    expect(panel).to_be_hidden()
    expect(back).to_be_visible()
    expect(back).to_be_focused()
    page.reload()
    expect(page.locator("[data-askai]").first).to_be_visible()             # closed stays closed
    set_theme(page, "system")

    # 9. The phone, light and dark: the side panel with the sync button, the week with the label unticked.
    storage = j.context.storage_state()
    for theme in ("light", "dark"):
        m_ctx = j.new_context(MOBILE, storage=storage, scheme=theme, mobile=True)
        m = m_ctx.new_page()
        j.watch(m)
        m.goto(url + APP + f"/?view=week&d={d0.isoformat()}")
        settle(m)
        m.locator("[data-side-toggle]").click()
        expect(m.locator(".cal-app.side-open")).to_have_count(1)
        expect(m.locator('.cal-calrow:has(.cal-calname:text-is("Famille")) form[data-cal-sync] button')).to_be_visible()
        shot(folder, f"06-side-sync-{theme}-mobile", m)
        m.goto(url + APP + f"/?view=schedule&d={d0.isoformat()}")
        expect(m.locator(".cal-view")).to_contain_text("Acheter le cadeau")
        shot(folder, f"07-schedule-{theme}-mobile", m)
        m.goto(url + APP + "/settings")
        expect(m.locator("[data-sync-desc]")).to_be_visible()
        shot(folder, f"08-settings-{theme}-mobile", m)
        icon_only = m.locator("[data-askai]").first                       # the icon-only button of the phone
        expect(icon_only).to_be_visible()
        icon_only.click()
        expect(m.locator("#o-askai")).to_be_visible()
        expect(icon_only).to_be_hidden()
        shot(folder, f"10-askai-open-{theme}-mobile", m)
        m.locator("#o-askai [data-ask-close]").click()
        expect(icon_only).to_be_visible()
        m_ctx.close()
    assert not [e for e in j.errors if "favicon" not in e], j.errors
    log = fresh052["log"].read_text()
    assert "Traceback" not in log, log[-3000:]
