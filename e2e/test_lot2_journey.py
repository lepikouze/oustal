"""Lot 2 in a real browser: Tasks & reminders installed from the store by the administrator and added by a member,
quick add in French and English with the live preview, ticking with Undo, editing in the task dialog (repeat), a list
shared with a second account (who sees it) and refused to a third, a reminder delivered to the inbox, the Today card,
and a Ctrl K command creating a task. Screenshots light/dark, desktop 1440×900 and mobile 390×844, in
$E2E_SHOTS/lot2. Every wait is on a response or an element, never a fixed delay.

Runs after the lot 0 and lot 1 journeys (same server) or on its own (it then does the first-run setup itself).
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from urllib.parse import parse_qs, quote, urlparse
from zoneinfo import ZoneInfo

from playwright.sync_api import expect

from test_journey import DESKTOP, MOBILE, Journey
from test_lot1_journey import open_palette, sign_in
from oustal_sdk.testing import password_for


def app_version(app):
    """The version in the app's manifest (what the store installs from the local registry)."""
    from pathlib import Path
    text = (Path(__file__).resolve().parent.parent / "apps" / app / "oustal-app.toml").read_text()
    return re.search(r'^version = "([^"]+)"', text, re.M).group(1)

APP = "/apps/tasks"
MEMBER = ("lea", "Léa", password_for("lea"))
OTHER = ("hugo", "Hugo", password_for("hugo"))


def quick_add(page, text, box=".tk-quick-wrap form[data-quick]"):
    """Type in a quick add box, wait for the live preview of this text, then add it (Enter) and wait for the answer."""
    form = page.locator(box).first
    field = form.locator(".tk-quick-input")
    with page.expect_response(lambda r: "/api/parse?" in r.url and parse_qs(urlparse(r.url).query).get("text") == [text]):
        field.fill(text)
    with page.expect_response(lambda r: r.url.endswith(f"{APP}/add") and r.request.method == "POST") as resp:
        field.press("Enter")
    assert resp.value.ok, resp.value.text()
    return resp.value.json()


def wait_refresh(page):
    """The page swaps its task regions after an action: wait for that fetch to finish."""
    page.wait_for_load_state("networkidle")


def row(page, title):
    return page.locator(f'#tasks-main .tk-row[data-title="{title}"]')


def create_user(j, username, name, password):
    page = j.page
    j.go("/admin?tab=users")
    r = page.request.post(j.url + "/admin/users/create", form={"_csrf": j.csrf(), "username": username, "display_name": name,
                                                                "email": f"{username}@example.org", "password": password,
                                                                "role": "member"})
    assert r.ok


def login_as(j, username, password, viewport=DESKTOP, scheme="light", watch=True):
    ctx = j.new_context(viewport, scheme=scheme)
    page = ctx.new_page()
    if watch:
        j.watch(page)
    page.goto(j.url + "/auth/login")
    page.fill('input[name="username"]', username)
    page.fill('input[name="password"]', password)
    page.click('button[type="submit"]')
    expect(page).to_have_url(re.compile(r"/today$"))
    return ctx, page


def both_themes(j, name, path, page=None, before=None, full=False):
    """Light then dark desktop screenshots of a page (the account theme is switched, then put back)."""
    page = page or j.page
    for theme in ("light", "dark"):
        j.set_theme(theme)
        j.go(path, page)
        if before:
            before(page)
        j.shot(f"{name}-{theme}-desktop", page, full=full)
        if before:
            page.keyboard.press("Escape")                                    # close what ``before`` opened
            expect(page.locator("dialog[open]")).to_have_count(0)
    j.set_theme("light")


def test_lot2_journey(browser, server, shots, models_server):
    folder = shots / "lot2"
    folder.mkdir(parents=True, exist_ok=True)
    j = Journey(browser, server, folder)
    page = j.page
    sign_in(j)
    j.set_theme("light")
    paris = ZoneInfo("Europe/Paris")
    today = datetime.now(paris).date()

    # 1. The administrator installs Tasks & reminders from the store (it lands on their page) and pins it.
    j.go("/apps/store")
    card = page.locator('article[data-app="tasks"]')
    expect(card).to_be_visible()
    j.shot("01-store-light-desktop")
    if card.locator('[data-action="install"]').count():
        card.locator('[data-action="install"]').click()
        page.wait_for_load_state("networkidle")
    expect(card.locator("[data-installed]")).to_have_attribute("data-installed", app_version("tasks"))
    page.request.post(j.url + "/my-apps/tasks/pin", form={"_csrf": j.csrf(), "pinned": "1"})

    # 2. Today tab, empty, then quick adds in French and English with the live preview.
    j.go(APP + "/")
    expect(page.locator(".tk-h1")).to_have_text("Aujourd'hui")
    expect(page.locator(".tk-empty-title")).to_have_text("Rien à faire aujourd'hui")
    j.shot("02-today-empty-light-desktop")
    field = page.locator(".tk-quick-wrap .tk-quick-input")
    # A weekly task on a day that is never today (it was "tous les mardis": on a Tuesday its first occurrence was
    # today and the ring counted 4 tasks instead of 3).
    other = (today + timedelta(days=2)).weekday()
    day_fr = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"][other]
    with page.expect_response(lambda r: "/api/parse?" in r.url):
        field.fill(f"sortir les poubelles tous les {day_fr}s 19h #maison !!")
    chips = page.locator('[data-chips="main"] .tk-chip')
    expect(chips).to_have_count(4)
    expect(chips.nth(1)).to_contain_text(f"chaque semaine le {day_fr[:3]}.")
    j.shot("03-quick-add-preview-light-desktop")
    with page.expect_response(lambda r: r.url.endswith(f"{APP}/add")):
        field.press("Enter")
    expect(field).to_have_value("")
    expect(field).to_be_focused()                                           # keep typing
    quick_add(page, "appeler le plombier aujourd'hui 17h")
    quick_add(page, "call mum today 9pm")
    quick_add(page, "Dej Levilly")
    wait_refresh(page)
    expect(row(page, "appeler le plombier")).to_be_visible()
    expect(row(page, "call mum").locator(".tk-due")).to_have_text("21:00")
    expect(row(page, "Dej Levilly")).to_be_visible()
    expect(page.locator(".tk-ring-text")).to_have_text("0/3")
    j.shot("04-today-light-desktop")

    # 3. Ticking: the toast offers Undo, which puts the task back.
    with page.expect_response(lambda r: "/toggle" in r.url):
        row(page, "Dej Levilly").locator(".tk-check").click()
    toast = page.locator(".o-toast").last
    expect(toast).to_contain_text("Terminée : « Dej Levilly »")
    with page.expect_response(lambda r: "/undo/" in r.url):
        toast.locator(".o-toast-action").click()
    wait_refresh(page)
    expect(row(page, "Dej Levilly").locator(".tk-check")).to_have_attribute("aria-pressed", "false")
    with page.expect_response(lambda r: "/toggle" in r.url):
        row(page, "call mum").locator(".tk-check").click()
    wait_refresh(page)
    expect(page.locator(".tk-ring-text")).to_have_text("1/3")
    expect(page.locator(".tk-fold summary")).to_contain_text("Fait aujourd'hui (1)")

    # 4. The task dialog: notes, a weekly repeat (the repeat box appears), a step; then completing moves it on.
    row(page, "Dej Levilly").locator(".tk-row-main").click()
    dialog = page.locator("#tk-task")
    expect(dialog.locator(".tk-ed-title")).to_have_value("Dej Levilly")
    expect(page).to_have_url(re.compile(r"\?task=\d+"))
    with page.expect_response(lambda r: re.search(r"/t/\d+$", r.url) and r.request.method == "POST"):
        dialog.locator(".tk-ed-notes").fill("Réserver une table")
        dialog.locator(".tk-ed-title").click()
    with page.expect_response(lambda r: "panel=1" in r.url):
        dialog.locator('select[name="freq"]').select_option("weekly")
    expect(dialog.locator(".tk-repeatbox")).to_be_visible()
    expect(dialog.locator(f'.tk-wday input[value="{today.weekday()}"]')).to_be_checked()
    with page.expect_response(lambda r: "panel=1" in r.url):
        dialog.locator('form[data-step-add] input[name="title"]').fill("Appeler le restaurant")
        dialog.locator('form[data-step-add] input[name="title"]').press("Enter")
    expect(dialog.locator(".tk-step")).to_have_count(1)
    expect(dialog.locator(".tk-ed-kind")).to_contain_text("chaque semaine")
    j.shot("05-task-dialog-light-desktop")
    dialog.locator(".tk-done-btn").click()
    expect(dialog).to_be_hidden()
    wait_refresh(page)
    expect(row(page, "Dej Levilly").locator(".tk-mi").first).to_be_visible()
    with page.expect_response(lambda r: "/toggle" in r.url):
        row(page, "Dej Levilly").locator(".tk-check").click()
    expect(page.locator(".o-toast").last).to_contain_text("prochaine fois")
    wait_refresh(page)
    expect(row(page, "Dej Levilly")).to_have_count(0)
    j.go(APP + "/upcoming")
    nxt = today + timedelta(days=7)
    expect(page.locator(f'[data-day-drop="{nxt.isoformat()}"] .tk-row[data-title="Dej Levilly"]')).to_have_count(0 if (nxt - today).days > 14 else 1)
    expect(page.locator(f'[data-day-drop="{today.isoformat()}"]')).to_contain_text("appeler le plombier")
    j.shot("06-upcoming-light-desktop", full=True)

    # 5. Move to another day from the row menu.
    r_ = row(page, "appeler le plombier")
    r_.hover()
    r_.locator(".tk-move").click()
    menu = page.locator("#tk-move-menu")
    expect(menu).to_be_visible()
    j.shot("07-move-menu-light-desktop")
    with page.expect_response(lambda r: "/move" in r.url):
        menu.locator('[data-move-to="tomorrow"]').click()
    expect(page.locator(".o-toast").last).to_contain_text("déplacée à demain")
    wait_refresh(page)
    tomorrow = (today + timedelta(days=1)).isoformat()
    expect(page.locator(f'[data-day-drop="{tomorrow}"] .tk-row[data-title="appeler le plombier"]')).to_have_count(1)

    # 6. A list shared with Léa (a member), not with Hugo.
    create_user(j, MEMBER[0], MEMBER[1], MEMBER[2])
    create_user(j, OTHER[0], OTHER[1], OTHER[2])
    j.go(APP + "/lists")
    expect(page.locator(".tk-detail .tk-h1")).to_contain_text("Boîte de réception")
    j.shot("08-lists-light-desktop")
    page.locator('[data-dialog="tk-list-new"]').click()
    new_list = page.locator("#tk-list-new")
    expect(new_list).to_be_visible()
    new_list.locator('input[name="name"]').fill("Courses communes")
    new_list.locator('.tk-emoji-opt:has(input[value="🛒"])').click()
    new_list.locator('.tk-color-opt:has(input[value="#4E9F5B"])').click()
    new_list.locator('.tk-person:has-text("Léa") input').check()
    j.shot("09-new-list-light-desktop")
    new_list.locator('button[type="submit"]').click()
    expect(page).to_have_url(re.compile(r"/apps/tasks/lists/\d+$"))
    shared_url = page.url
    expect(page.locator(".tk-sharedline")).to_contain_text("Partagée avec Léa")
    quick_add(page, "pommes", ".tk-detail .tk-quick-wrap form[data-quick]")
    quick_add(page, "lait demain", ".tk-detail .tk-quick-wrap form[data-quick]")
    wait_refresh(page)
    expect(page.locator(".tk-detail .tk-row")).to_have_count(2)
    j.shot("10-shared-list-light-desktop")

    # Léa adds the app from the store and sees the shared list.
    c_ctx, c = login_as(j, MEMBER[0], MEMBER[2])
    c.goto(j.url + "/apps/store")
    c.locator('article[data-app="tasks"] form[action="/my-apps/tasks/add"] button').click()
    c.wait_for_load_state("networkidle")
    c.goto(shared_url)
    expect(c.locator(".tk-detail .tk-h1")).to_contain_text("Courses communes")
    expect(c.locator(".tk-sharedline")).to_contain_text("Partagée par Louis")
    expect(c.locator('.tk-row[data-title="pommes"]')).to_be_visible()
    with c.expect_response(lambda r: "/toggle" in r.url):
        c.locator('.tk-row[data-title="pommes"] .tk-check').click()
    c.wait_for_load_state("networkidle")
    j.shot("11-member-sees-shared-list-light-desktop", c)
    c_ctx.close()
    j.go(shared_url.replace(j.url, ""))
    expect(page.locator('.tk-fold summary')).to_contain_text("Terminées (1)")

    # Hugo has no access: the list answers 404 and search finds nothing.
    m_ctx, m = login_as(j, OTHER[0], OTHER[2], watch=False)           # its 404 is expected
    m.goto(j.url + "/apps/store")
    m.locator('article[data-app="tasks"] form[action="/my-apps/tasks/add"] button').click()
    m.wait_for_load_state("networkidle")
    resp = m.goto(shared_url)
    assert resp.status == 404
    m.goto(j.url + APP + "/lists?q=lait")
    expect(m.locator(".tk-detail .tk-sub")).to_have_text("Aucun résultat")
    j.shot("12-other-account-denied-light-desktop", m)
    m_ctx.close()

    # 7. A reminder fires and lands in the inbox (one delivery pass, as the background loop does every minute).
    now = datetime.now(paris)
    at = (now + timedelta(minutes=1)).replace(second=0, microsecond=0)
    if (at - now).total_seconds() < 8:
        at += timedelta(minutes=1)
    j.go(APP + "/")
    quick_add(page, f"rappel de test aujourd'hui {at:%H}h{at:%M}")
    deadline = datetime.now(paris) + timedelta(seconds=150)

    def mine():
        items = page.request.get(j.url + "/api/notifications").json().get("items", [])
        return [n for n in items if n["title"] == "rappel de test"]
    while not mine() and datetime.now(paris) < deadline:          # poll the condition (no fixed delay)
        if datetime.now(paris) < at:
            page.wait_for_timeout(1000)
        j.api("POST", "/api/reminders/deliver")
    got = mine()
    assert len(got) == 1 and got[0]["body"] == "C'est l'heure", got
    j.api("POST", "/api/reminders/deliver")
    assert len(mine()) == 1                                                  # once only
    j.go("/notifications")
    expect(page.locator(".o-row", has_text="rappel de test")).to_contain_text("C'est l'heure")
    j.shot("13-inbox-reminder-light-desktop")

    # 8. Today (the core page) shows the Tasks card with its tick boxes, and "Needs you" for overdue tasks.
    j.go("/today")
    tasks_card = page.locator('[data-card="tasks"]')
    expect(tasks_card).to_be_visible()
    expect(tasks_card).to_contain_text("rappel de test")
    j.shot("14-core-today-light-desktop")

    # 9. Ctrl K: "tâche …" in French and "remind me …" in English create tasks.
    pal = open_palette(page)
    text = "tâche appeler le garage demain 9h"
    with page.expect_response(lambda r: "/api/palette" in r.url and r.url.endswith("q=" + quote(text, safe=""))):
        pal.locator("input[name=q]").fill(text)
    expect(pal.locator(".o-pal-row.is-active")).to_contain_text("Ajouter la tâche « appeler le garage »")
    j.shot("15-palette-task-fr-light-desktop")
    with page.expect_response(lambda r: r.url.endswith("/api/palette/run")):
        pal.locator("input[name=q]").press("Enter")
    expect(page.locator(".o-toast").last).to_contain_text("Tâche ajoutée : « appeler le garage »")
    pal = open_palette(page)
    text = "remind me to water the plants tomorrow at 8am"
    with page.expect_response(lambda r: "/api/palette" in r.url and r.url.endswith("q=" + quote(text, safe=""))):
        pal.locator("input[name=q]").fill(text)
    expect(pal.locator(".o-pal-row.is-active")).to_contain_text("water the plants")
    with page.expect_response(lambda r: r.url.endswith("/api/palette/run")):
        pal.locator("input[name=q]").press("Enter")
    expect(page.locator(".o-toast").last).to_contain_text("water the plants")
    j.go(APP + "/upcoming")
    day = page.locator(f'[data-day-drop="{tomorrow}"]')
    expect(day.locator('.tk-row[data-title="appeler le garage"] .tk-due')).to_have_text("09:00")
    expect(day.locator('.tk-row[data-title="water the plants"] .tk-due')).to_have_text("08:00")

    # 10. Screenshots: dark desktop, then mobile light and dark.
    both_themes(j, "20-today", APP + "/")
    both_themes(j, "21-upcoming", APP + "/upcoming")
    both_themes(j, "22-lists", shared_url.replace(j.url, ""))
    both_themes(j, "23-settings", APP + "/settings", full=True)

    def open_first_task(p):
        p.locator("#tasks-main .tk-row-main").first.click()
        expect(p.locator("#tk-task .tk-ed-title")).to_be_visible()
    both_themes(j, "24-task-dialog", APP + "/upcoming", before=open_first_task)
    j.set_theme("system")
    for scheme in ("light", "dark"):
        mobile = j.new_context(MOBILE, j.context.storage_state(), scheme=scheme, mobile=True)
        mp = mobile.new_page()
        j.watch(mp)
        j.go(APP + "/", mp)
        expect(mp.locator(".tk-fab")).to_be_visible()
        j.shot(f"30-today-{scheme}-mobile", mp)
        mp.locator(".tk-fab").click()
        sheet = mp.locator("#tk-new")
        expect(sheet).to_be_visible()
        with mp.expect_response(lambda r: "/api/parse?" in r.url):
            sheet.locator(".tk-quick-input").fill("vitamines tous les jours 8h")
        expect(sheet.locator(".tk-chip")).to_have_count(2)
        j.shot(f"31-new-task-sheet-{scheme}-mobile", mp)
        mp.keyboard.press("Escape")
        j.go(APP + "/upcoming", mp)
        j.shot(f"32-upcoming-{scheme}-mobile", mp)
        j.go(APP + "/lists", mp)
        expect(mp.locator(".tk-index")).to_be_visible()
        j.shot(f"33-lists-index-{scheme}-mobile", mp)
        j.go(shared_url.replace(j.url, ""), mp)
        expect(mp.locator(".tk-back")).to_be_visible()
        j.shot(f"34-list-{scheme}-mobile", mp)
        mp.locator("#tasks-main .tk-row-main").first.click()
        expect(mp.locator("#tk-task .tk-ed-title")).to_be_visible()
        j.shot(f"35-task-{scheme}-mobile", mp)
        mobile.close()
    j.set_theme("light")
    assert [e for e in j.errors if "favicon" not in e] == []
