"""Lot 1 in a real browser: Today fed by an installed app, the "Add anything" palette (Ctrl K) with commands in French
and English, Customise (hide / show / reorder / reset), "Pick up where you left off", ticking a card line, the morning
summary setting and its delivery to the inbox. Screenshots light/dark, desktop 1440×900 and mobile 390×844, in
$E2E_SHOTS/lot1.

Runs after the lot 0 journey (same server) or on its own (it then does the first-run setup itself).
"""
from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from playwright.sync_api import expect

from test_journey import ADMIN, MOBILE, Journey


def sign_in(j):
    page = j.page
    j.go("/")
    if page.url.endswith("/setup"):
        for name in ("username", "display_name", "email", "password"):
            page.fill(f'input[name="{name}"]', ADMIN[name])
        page.fill('input[name="confirm"]', ADMIN["password"])
        page.click('button[type="submit"]')
    elif "/auth/login" in page.url:
        page.fill('input[name="username"]', ADMIN["username"])
        page.fill('input[name="password"]', ADMIN["password"])
        page.click('button[type="submit"]')
    expect(page).to_have_url(re.compile(r"/today$"))


def palette(page):
    return page.locator("#o-search")


def open_palette(page):
    page.keyboard.press("Control+k")
    expect(palette(page)).to_be_visible()
    return palette(page)


def type_in_palette(page, text):
    """Types in the palette and waits for the answer to THIS query (a fixed delay raced the debounce: flaky)."""
    from urllib.parse import quote
    box = palette(page).locator("input[name=q]")
    if not text:
        box.fill(text)
        page.wait_for_timeout(300)
        return
    with page.expect_response(lambda r: "/api/palette" in r.url and r.url.endswith("q=" + quote(text, safe="")), timeout=10000):
        box.fill(text)
    page.wait_for_timeout(150)          # the list is drawn right after the answer


def test_lot1_journey(browser, server, shots, models_server):
    folder = shots / "lot1"
    folder.mkdir(parents=True, exist_ok=True)
    j = Journey(browser, server, folder)
    page = j.page
    sign_in(j)
    j.set_theme("light")

    # 0. Hello (latest) installed and on my page, a fresh start for its data and my Today layout.
    j.go("/apps/store")
    card = page.locator('article[data-app="hello"]')
    if card.locator('[data-action="install"]').count():
        card.locator('[data-action="install"]').click()
        page.wait_for_load_state("networkidle")
    elif card.locator('[data-action="update"]').count():
        card.locator('[data-action="update"]').click()
        page.wait_for_load_state("networkidle")
    expect(card.locator("[data-installed]")).to_have_attribute("data-installed", "1.2.0")
    page.request.post(j.url + "/today/recents/clear", form={"_csrf": j.csrf()})
    page.request.put(j.url + "/api/today/layout", data={"hidden": [], "order": []}, headers={"X-CSRF-Token": j.csrf()})

    # 1. The palette, empty: "Create" entries come from the installed apps.
    j.go("/today")
    expect(page.locator(".o-today-head h2.o-h-greet")).to_contain_text("Louis")
    pal = open_palette(page)
    expect(pal.locator(".o-pal-group").first).to_contain_text("Créer")
    expect(pal.locator(".o-pal-row").first).to_contain_text("Nouveau mot")
    expect(pal.locator(".o-palette-help")).to_be_visible()
    j.shot("01-palette-empty-light-desktop")

    # 2. An explicit French command is preselected: Enter does it, a toast offers to open the result.
    type_in_palette(page, "mot appeler mamie hier")
    do_row = pal.locator(".o-pal-row.is-active")
    expect(do_row).to_contain_text("Ajouter le mot « appeler mamie »")
    expect(do_row).to_contain_text("Pour hier")
    expect(pal.locator(".o-pal-group").first).to_contain_text("Faire")
    j.shot("02-palette-command-fr-light-desktop")
    page.keyboard.press("Enter")
    expect(pal).to_be_hidden()
    expect(page.locator(".o-toast").last).to_contain_text("Mot ajouté : « appeler mamie »")
    expect(page.locator('[data-card="hello"]')).to_contain_text("appeler mamie")      # Today refreshed without reload

    # 3. English works too (decision 1); a click on the row runs it.
    open_palette(page)
    type_in_palette(page, "greeting say thanks today 00:00")
    expect(pal.locator(".o-pal-row.is-active")).to_contain_text("say thanks")
    pal.locator(".o-pal-row.is-active").click()
    expect(page.locator(".o-toast").last).to_contain_text("say thanks")

    # 4. A guess is only suggested: nothing is preselected.
    open_palette(page)
    type_in_palette(page, "appeler papa demain")
    expect(pal.locator(".o-pal-group").first).to_contain_text("Suggestion")
    expect(pal.locator(".o-pal-row")).to_have_count(1)
    expect(pal.locator(".o-pal-row.is-active")).to_have_count(0)
    j.shot("03-palette-suggestion-light-desktop")

    # 5. The "Create" entry fills the box with its trigger; then type the rest.
    type_in_palette(page, "")
    pal.locator(".o-pal-row", has_text="Nouveau mot").click()
    expect(pal.locator("input[name=q]")).to_have_value("mot ")
    page.keyboard.type("écrire à Paul aujourd'hui")
    page.wait_for_timeout(450)
    page.keyboard.press("Enter")
    expect(page.locator(".o-toast").last).to_contain_text("écrire à Paul")

    # 6. Keyword search across apps, keyboard navigation, opening a result records it for "Pick up where you left off".
    open_palette(page)
    type_in_palette(page, "mamie")
    expect(pal.locator(".o-pal-row.is-active")).to_contain_text("appeler mamie")
    j.shot("04-palette-search-light-desktop")
    page.keyboard.press("Enter")
    expect(page).to_have_url(re.compile(r"/apps/hello/g/\d+$"))

    # 7. "Go to" in plain words, from the sidebar search box.
    j.go("/today")
    page.locator(".o-side-search").click()
    expect(pal).to_be_visible()
    type_in_palette(page, "va à apps")
    expect(pal.locator(".o-pal-row.is-active")).to_contain_text("Aller à Apps")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowUp")
    page.keyboard.press("Enter")
    expect(page).to_have_url(re.compile(r"/apps$"))

    # 8. Today: head (ring, summary, next), Needs you, a glance tile, recents, the card with tick boxes.
    j.go("/today")
    expect(page.locator(".o-ring")).to_be_visible()
    expect(page.locator(".o-today-sub")).to_contain_text("3 mots à dire")
    expect(page.locator(".o-today-next")).to_contain_text("À faire maintenant : say thanks")
    expect(page.locator(".o-attn--danger")).to_contain_text("1 mot en retard")
    # Hello's own "say it now" pill. (Between 00:00 and 01:00 the core adds a second "say thanks" pill, its reminder
    # rule for the last hour — "today 00:00" is then less than an hour ago — so the locator names the app's pill.)
    expect(page.locator('.o-attn--warn[data-card-target="today-card-hello"]')).to_contain_text("À dire maintenant : say thanks")
    expect(page.locator(".o-tile")).to_contain_text("1 en retard")
    expect(page.locator(".o-recent-item").first).to_contain_text("appeler mamie")
    expect(page.locator('[data-card="hello"] .o-tick')).to_have_count(3)
    j.shot("05-today-light-desktop")
    page.locator(".o-attn--danger").click()                               # scrolls to the card (it is on the page)
    expect(page).to_have_url(re.compile(r"/today$"))
    page.locator('[data-card="hello"] .o-tick[data-title="écrire à Paul"]').click()
    expect(page.locator(".o-toast").last).to_contain_text("Dit : écrire à Paul")
    expect(page.locator('[data-card="hello"] .o-tick')).to_have_count(2)
    expect(page.locator(".o-ring-pct")).to_have_text("33%")

    # 9. Customise: hide and show a card, hide a top section, reorder the grid, reset.
    custom = page.locator("#today-customise")
    page.locator("[data-customise]").click()
    expect(custom).to_be_visible()
    expect(custom.locator(".o-custom-row")).to_have_count(6)
    j.shot("06-customise-light-desktop")
    custom.locator('.o-custom-row[data-key="hello"] input').uncheck()
    expect(page.locator('[data-card="hello"]')).to_have_count(0)
    expect(custom).to_be_visible()                                          # the menu stays open
    custom.locator('.o-custom-row[data-key="hello"] input').check()
    expect(page.locator('[data-card="hello"]')).to_have_count(1)
    custom.locator('.o-custom-row[data-key="recent"] input').uncheck()
    expect(page.locator(".o-recent")).to_have_count(0)
    custom.locator('.o-custom-row[data-key="hello"] [data-move="down"]').click()
    expect(custom.locator(".o-custom-row[data-key]").nth(3)).to_have_attribute("data-key", "discover")
    expect(custom.locator('.o-custom-row[data-key="hello"] [data-move="down"]')).to_be_disabled()
    layout = j.api("GET", "/api/today")["layout"]
    assert layout == {"hidden": ["recent"], "order": ["discover", "hello"]}
    j.shot("07-customise-reordered-light-desktop")
    custom.locator("[data-reset]").click()
    expect(page.locator(".o-recent")).to_have_count(1)
    expect(custom.locator(".o-custom-row[data-key]").nth(3)).to_have_attribute("data-key", "hello")
    assert j.api("GET", "/api/today")["layout"] == {"hidden": [], "order": ["hello", "discover"]}
    page.keyboard.press("Escape")
    expect(custom).to_be_hidden()

    # 10. Morning summary: switch on the Today card (time field appears), then set in the account.
    morning_card = page.locator("#today-morning")
    expect(morning_card.locator('input[type="time"]')).to_be_hidden()
    morning_card.locator(".o-switch").check()
    expect(morning_card.locator('input[type="time"]')).to_be_visible()
    page.wait_for_timeout(300)
    assert j.api("GET", "/api/today")["morning"]["on"] is True
    j.shot("08-today-morning-on-light-desktop")
    now = datetime.now(ZoneInfo("Europe/Paris")).strftime("%H:%M")
    j.go("/account#morning")
    panel = page.locator("#morning")
    expect(panel.locator(".o-switch")).to_be_checked()
    panel.locator('input[name="time"]').fill(now)
    panel.locator('button[type="submit"]:not([name])').click()
    expect(page.locator(".o-toast")).to_contain_text("Enregistré")
    page.locator("#morning").scroll_into_view_if_needed()
    j.shot("09-account-morning-light-desktop")

    # 11. The scheduler pass (what the background loop does every minute) sends it once; the inbox shows it.
    before = j.api("GET", "/api/notifications")["unread"]
    assert j.api("POST", "/api/morning/deliver") == {"sent": 1}
    assert j.api("POST", "/api/morning/deliver") == {"sent": 0}
    j.go("/today")
    expect(page.locator("[data-unread]")).to_have_text(str(before + 1))
    page.locator(".o-bell").click()
    expect(page.locator("#o-inbox .o-inbox-item").first).to_contain_text("2 mots à dire")
    expect(page.locator("#o-inbox .o-inbox-item").first).to_contain_text("En premier :")
    j.shot("10-inbox-morning-summary-light-desktop")
    page.keyboard.press("Escape")

    # 12. Dark theme, desktop.
    j.set_theme("dark")
    j.go("/today")
    expect(page.locator("html")).to_have_class(re.compile(r"\bdark\b"))
    j.shot("11-today-dark-desktop")
    page.locator("[data-customise]").click()
    j.shot("12-customise-dark-desktop")
    page.keyboard.press("Escape")
    open_palette(page)
    j.shot("13-palette-empty-dark-desktop")
    type_in_palette(page, "greeting call grandma tomorrow 3pm")
    expect(pal.locator(".o-pal-row.is-active")).to_contain_text("call grandma")
    j.shot("14-palette-command-en-dark-desktop")
    page.keyboard.press("Escape")
    j.go("/account#morning")
    j.shot("15-account-morning-dark-desktop")
    j.set_theme("light")

    # 13. Mobile 390×844, light then dark: Today, Customise, palette; no horizontal scroll.
    for scheme in ("light", "dark"):
        if scheme == "dark":
            j.set_theme("dark")
        mobile = j.new_context(MOBILE, j.context.storage_state(), scheme=scheme, mobile=True)
        m = mobile.new_page()
        j.watch(m)
        j.go("/today", m)
        expect(m.locator(".o-today-head")).to_be_visible()
        expect(m.locator(".o-quickadd kbd")).to_be_hidden()
        j.shot(f"20-today-{scheme}-mobile", m)
        j.shot(f"21-today-full-{scheme}-mobile", m, full=True)
        m.locator("[data-customise]").click()
        expect(m.locator("#today-customise")).to_be_visible()
        j.shot(f"22-customise-{scheme}-mobile", m)
        m.keyboard.press("Escape")
        m.locator(".o-quickadd").click()
        expect(m.locator("#o-search")).to_be_visible()
        m.locator("#o-search input[name=q]").fill("mot appeler papa demain 9h")
        m.wait_for_timeout(500)
        expect(m.locator("#o-search .o-pal-row.is-active")).to_contain_text("appeler papa")
        j.shot(f"23-palette-{scheme}-mobile", m)
        m.keyboard.press("Escape")
        width = m.evaluate("document.documentElement.scrollWidth")
        assert width <= MOBILE["width"], f"horizontal scroll on mobile ({width}px)"
        mobile.close()
    j.set_theme("system")

    # No JavaScript error and no CSP violation anywhere in the journey.
    assert j.errors == [], "\n".join(j.errors)
