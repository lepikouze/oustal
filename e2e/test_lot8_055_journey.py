"""Oustal 0.5.5 in a real browser, on a server of its own (fresh data, a local registry with hello 1.0.0 and the current
apps), so that nothing depends on the other journeys.

Louis installs Hello 1.0.0 and reads in the store what 1.2.0 brings before updating; after the update a "Nouveau" dot
marks Hello in the sidebar and in its ⋯ menu until he opens "Nouveautés"; "À propos" gives the versions and Oustal's
own news. The bell opens its notifications with the sidebar folded and unfolded, on the desktop and on a phone. In
Meals, scaling shows whole cloves and rounded litres, adding the week twice leaves one line per food, "Envoyer vers
Notes" twice updates a single note, and a recipe dragged with a finger lands on a day. Screenshots light / dark,
desktop 1440×900 and mobile 390×844, in $E2E_SHOTS/055. Every wait is on a response or an element, never a delay.
"""
from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from playwright.sync_api import expect

from conftest import ROOT, oustal_server
from test_journey import MOBILE, Journey
from test_lot1_journey import sign_in
from test_lot3_journey import set_theme

MEALS = "/apps/meals"


@pytest.fixture(scope="module")
def server055(tmp_path_factory):
    with oustal_server(tmp_path_factory.mktemp("oustal-055"), apps=("hello", "notes", "meals")) as srv:
        yield srv


def settle(page):
    page.wait_for_load_state("networkidle")


def shot(folder, name, page, full=False):
    settle(page)
    page.screenshot(path=str(folder / f"{name}.png"), animations="disabled", full_page=full)


def paris_today():
    return datetime.now(ZoneInfo("Europe/Paris")).date()


def store_post(page, url, path, data=None):
    token = page.locator('meta[name="csrf"]').get_attribute("content")
    r = page.request.post(url + path, data=data or {}, headers={"X-CSRF-Token": token})
    assert r.ok, (path, r.status, r.text()[:300])
    return r


def submit_fetch(page, button, url_part, navigates=False):
    if navigates:
        with page.expect_navigation():
            with page.expect_response(lambda r: url_part in r.url and r.request.method == "POST"):
                button.click()
        settle(page)
    else:
        with page.expect_response(lambda r: url_part in r.url and r.request.method == "POST"):
            button.click()


def open_inbox(page):
    page.locator(".o-bell").click()
    inbox = page.locator("#o-inbox")
    expect(inbox).to_be_visible()
    return inbox


def check_inbox_items(inbox):
    """The popover lists the notifications with their text, not only their dots."""
    item = inbox.locator(".o-inbox-item").first
    expect(item).to_be_visible()
    title = item.locator(".o-row-title")
    expect(title).to_be_visible()
    expect(title).to_contain_text("Bonjour")
    box = title.bounding_box()
    assert box and box["width"] > 60 and box["height"] > 8, box
    assert inbox.locator(".o-inbox-item").count() >= 2


def test_055_journey(browser, server055, shots):
    folder = shots / "055"
    folder.mkdir(parents=True, exist_ok=True)
    j = Journey(browser, server055, folder)
    page = j.page
    url = j.url
    sign_in(j)
    set_theme(page, "light")

    # 1. Hello 1.0.0, then the store says what 1.2.0 brings, above "Mettre à jour".
    j.go("/apps/store")
    store_post(page, url, "/api/store/hello/install", {"version": "1.0.0"})
    j.go("/apps/store")
    card = page.locator('article[data-app="hello"]')
    expect(card.locator("[data-installed]")).to_have_attribute("data-installed", "1.0.0")
    news = card.locator("[data-store-news]")
    expect(news).to_have_attribute("open", "")
    expect(news.locator("summary")).to_have_text("Ce qui change de la 1.0.0 à la 1.2.0")
    versions = news.locator("[data-news-version]").evaluate_all("els => els.map(e => e.dataset.newsVersion)")
    assert versions == ["1.2.0", "1.1.0"], versions
    expect(news).to_contain_text("Chaque mot a une humeur.")
    expect(news).not_to_contain_text("Première version de l'app de démonstration.")
    assert news.bounding_box()["y"] < card.locator('[data-action="update"]').bounding_box()["y"]
    # Meals is not installed: its recent history.
    meals_news = page.locator('article[data-app="meals"] [data-store-news]')
    expect(meals_news.locator("summary")).to_have_text("Nouveautés récentes")
    meals_version = re.search(r'^version = "([^"]+)"', (ROOT / "apps" / "meals" / "oustal-app.toml").read_text(), re.M).group(1)
    expect(meals_news.locator("[data-news-version]").first).to_have_attribute("data-news-version", meals_version)
    expect(meals_news.locator("[data-news-version]")).to_have_count(3)          # the three latest versions
    shot(folder, "01-store-update-news-light-desktop", page)
    with page.expect_navigation():
        card.locator('[data-action="update"]').click()
    settle(page)
    expect(page.locator('article[data-app="hello"] [data-installed]')).to_have_attribute("data-installed", "1.2.0")

    # 2. The "Nouveau" dot on the pinned app and in its ⋯ menu, until "Nouveautés" is opened.
    r = page.request.post(url + "/my-apps/hello/pin", form={"pinned": "1", "_csrf": page.locator('meta[name="csrf"]').get_attribute("content")})
    assert r.ok
    j.go("/apps/hello/")
    pin = page.locator('.o-nav a[data-pin="hello"]')
    expect(pin.locator("[data-news-dot]")).to_be_visible()
    expect(page.locator(".o-appbar-more [data-news-dot]")).to_be_visible()
    page.locator(".o-appbar-more").click()
    entry = page.locator("#o-app-menu [data-news-link]")
    expect(entry).to_be_visible()
    expect(entry).to_contain_text("Nouveautés")
    expect(entry.locator(".o-newchip")).to_have_text("Nouveau")
    shot(folder, "02-app-menu-new-light-desktop", page)
    with page.expect_navigation():
        entry.click()
    settle(page)
    expect(page).to_have_url(re.compile(r"/news/hello$"))
    expect(page.locator("[data-news-page]")).to_contain_text("Nouveautés de Bonjour")
    rel = page.locator("[data-news-page] [data-news-version]").evaluate_all("els => els.map(e => e.dataset.newsVersion)")
    assert rel == ["1.2.0", "1.1.0", "1.0.0"], rel
    expect(page.locator('.o-nav a[data-pin="hello"] [data-news-dot]')).to_have_count(0)        # opened: the dot is gone
    shot(folder, "03-app-news-light-desktop", page)
    j.go("/apps/hello/")
    expect(page.locator("[data-news-dot]")).to_have_count(0)

    # 3. "À propos" from the account menu.
    page.locator(".o-user-btn").click()
    with page.expect_navigation():
        page.locator('#o-account-menu a[href="/about"]').click()
    settle(page)
    import oustal_sdk
    from oustal import config
    expect(page.locator("[data-about-version]")).to_have_text(config.VERSION)            # 0.5.6 since (SDK 1.10.0)
    expect(page.locator("[data-about-api]")).to_have_text(oustal_sdk.API_VERSION)
    rel = page.locator("[data-about] [data-news-version]").evaluate_all("els => els.map(e => e.dataset.newsVersion)")
    assert rel[-5:] == ["0.5.5", "0.5.4", "0.5.3", "0.5.2", "0.5.1"] and rel[0] == config.VERSION, rel
    expect(page.locator("[data-about]")).to_contain_text("la cloche ouvrait une liste de notifications vide")
    shot(folder, "04-about-light-desktop", page)

    # 4. The bell, sidebar unfolded then folded (desktop), with two notifications.
    j.go("/apps/hello/")
    for _ in range(2):
        assert j.api("POST", "/apps/hello/api/notify") == {"ok": True}
    j.go("/today")
    shell = page.locator(".o-shell")
    if "is-collapsed" in (shell.get_attribute("class") or ""):
        with page.expect_response(lambda r: r.url.endswith("/account/sidebar")):
            page.locator("[data-collapse]").click()
    check_inbox_items(open_inbox(page))
    page.keyboard.press("Escape")
    with page.expect_response(lambda r: r.url.endswith("/account/sidebar")):
        page.locator("[data-collapse]").click()
    expect(shell).to_have_class(re.compile("is-collapsed"))
    inbox = open_inbox(page)
    check_inbox_items(inbox)
    shot(folder, "05-bell-collapsed-light-desktop", page)
    page.keyboard.press("Escape")
    page.reload()
    settle(page)
    expect(page.locator(".o-shell")).to_have_class(re.compile("is-collapsed"))       # kept on the account
    check_inbox_items(open_inbox(page))
    page.keyboard.press("Escape")
    # On a phone (the sidebar is a drawer), with the account's sidebar folded, then unfolded.
    for folded in (True, False):
        m_ctx = j.new_context(MOBILE, storage=j.context.storage_state(), mobile=True)
        m = m_ctx.new_page()
        j.watch(m)
        m.goto(url + "/today")
        settle(m)
        assert ("is-collapsed" in (m.locator(".o-shell").get_attribute("class") or "")) == folded
        m.locator("[data-open-nav]").first.click()
        expect(m.locator(".o-bell")).to_be_visible()
        check_inbox_items(open_inbox(m))
        shot(folder, f"06-bell-{'collapsed' if folded else 'expanded'}-light-mobile", m)
        m_ctx.close()
        if folded:
            with page.expect_response(lambda r: r.url.endswith("/account/sidebar")):
                page.locator("[data-collapse]").click()
            expect(page.locator(".o-shell")).not_to_have_class(re.compile("is-collapsed"))

    # 5. Meals: whole cloves and rounded litres when the servings change.
    for app in ("meals", "notes"):
        j.go("/apps/store")
        install = page.locator(f'article[data-app="{app}"] [data-action="install"]')
        if install.count():
            with page.expect_navigation():
                install.click()
            settle(page)
    j.go(MEALS + "/new")
    form = page.locator("form.ml-form")
    form.locator('input[name="title"]').fill("Poulet au citron")
    form.locator('input[name="servings"]').fill("3")
    form.locator('textarea[name="ingredients"]').fill("1 gousse d'ail\n1 l de bouillon\n2 œufs\n1 citron\n500 g de poulet")
    form.locator('textarea[name="steps"]').fill("Dorer le poulet.\nMouiller avec le bouillon.")
    with page.expect_navigation():
        form.locator('button[type="submit"]').click()
    settle(page)
    recipe_url = page.url
    recipe_id = recipe_url.rsplit("/", 1)[1]
    ings = page.locator("#ml-ings")
    expect(ings).to_contain_text("1 gousse d'ail")
    with page.expect_response(lambda r: "/ingredients?s=4" in r.url):
        ings.locator('[data-servings-to="4"]').click()
    ings = page.locator("#ml-ings")
    expect(ings.locator("[data-servings-label]")).to_have_text("4 personnes")
    expect(ings).to_contain_text("2 gousses d'ail")                   # 1 ⅓ → 2 cloves
    expect(ings).to_contain_text("1,3 l de bouillon")                 # 1,333 l → 1,3 l
    expect(ings).to_contain_text("3 œufs")                            # 2 ⅔ → 3 eggs
    expect(ings).to_contain_text("1 ½ citron")
    expect(ings).to_contain_text("665 g de poulet")
    expect(ings).not_to_contain_text("⅓ gousse")
    shot(folder, "07-meals-scaled-light-desktop", page)
    for _ in range(4):                                                 # 4 → 8: 2,67 l
        n = int(page.locator("#ml-ings").get_attribute("data-servings")) + 1
        with page.expect_response(lambda r, n=n: f"/ingredients?s={n}" in r.url):
            page.locator(f'#ml-ings [data-servings-to="{n}"]').click()
        expect(page.locator("#ml-ings [data-servings-label]")).to_have_text(f"{n} personnes")
    expect(page.locator("#ml-ings")).to_contain_text("2,7 l de bouillon")
    expect(page.locator("#ml-ings")).to_contain_text("3 gousses d'ail")

    # 6. The week to the shopping list, twice: one line per food, the same quantities.
    today = paris_today()
    page.goto(recipe_url)
    settle(page)
    page.locator('[data-dialog="ml-plan-dlg"]').click()
    dlg = page.locator("#ml-plan-dlg")
    dlg.locator('select[name="day"]').select_option(today.isoformat())
    dlg.locator('input[name="slot"][value="dinner"]').check()
    dlg.locator('input[name="servings"]').fill("4")
    submit_fetch(page, dlg.locator('button[type="submit"]'), "/plan")
    expect(page.locator(".o-toast").last).to_contain_text("Poulet au citron")
    j.go(MEALS + "/plan")
    submit_fetch(page, page.locator('[data-action="week-to-list"]'), "/shopping/from-plan", navigates=True)
    expect(page.locator(".o-toast").last).to_contain_text("Ingrédients du menu ajoutés")
    lines = page.locator(".ml-item")
    expect(lines).to_have_count(5)
    first = lines.evaluate_all("els => els.map(e => e.querySelector('.ml-item-main').textContent.replace(/\\s+/g, ' ').trim())")
    assert any("2 gousses" in x for x in first) and any("1,3 l" in x for x in first), first
    j.go(MEALS + "/plan")
    submit_fetch(page, page.locator('[data-action="week-to-list"]'), "/shopping/from-plan", navigates=True)
    expect(page.locator(".o-toast").last).to_contain_text("La liste contient déjà les ingrédients du menu")
    expect(page.locator(".ml-item")).to_have_count(5)
    again = page.locator(".ml-item").evaluate_all("els => els.map(e => e.querySelector('.ml-item-main').textContent.replace(/\\s+/g, ' ').trim())")
    assert again == first, (first, again)
    shot(folder, "08-shopping-light-desktop", page)

    # 7. "Envoyer vers Notes" twice: one note, updated.
    send = page.locator('[data-action="to-notes"]')
    submit_fetch(page, send, "/shopping/to-notes")
    toast = page.locator(".o-toast", has_text="Liste envoyée vers Notes").last
    expect(toast).to_be_visible()
    link = toast.locator("a.o-toast-action").get_attribute("href")
    page.reload()
    settle(page)
    submit_fetch(page, page.locator('[data-action="to-notes"]'), "/shopping/to-notes")
    toast = page.locator(".o-toast", has_text="Note de courses mise à jour").last
    expect(toast).to_be_visible()
    assert toast.locator("a.o-toast-action").get_attribute("href") == link
    j.go("/apps/notes/")
    expect(page.locator(".nt-card", has_text="Courses du")).to_have_count(1)
    j.go(link)
    note = page.locator("#nt-note")
    expect(note).to_contain_text("2 gousses d'ail")
    expect(note).not_to_contain_text("·")                          # no aisle prefix on the lines
    expect(note).not_to_contain_text("Fruits et légumes")
    shot(folder, "09-notes-shopping-light-desktop", page)

    # 8. A finger drags a recipe onto a day (pointer events from real touches, through the DevTools protocol).
    m_ctx = j.new_context(MOBILE, storage=j.context.storage_state(), mobile=True)
    m = m_ctx.new_page()
    j.watch(m)
    m.goto(url + MEALS + "/plan")
    settle(m)
    strip = m.locator(".ml-plan-side")
    expect(strip).to_be_visible()
    shot(folder, "10-plan-strip-light-mobile", m)
    free = m.locator(".ml-cell:not(.has-meal)").first
    free.scroll_into_view_if_needed()
    day, slot = free.get_attribute("data-day"), free.get_attribute("data-slot")
    item = m.locator(".ml-side-item", has_text="Poulet au citron")
    src = item.bounding_box()
    dst = m.locator(f'.ml-cell[data-day="{day}"][data-slot="{slot}"]').bounding_box()
    cdp = m_ctx.new_cdp_session(m)
    x0, y0 = src["x"] + 30, src["y"] + src["height"] / 2                  # on the title: a long press picks it up
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": x0, "y": y0}]})
    expect(m.locator(".ml-ghost")).to_be_visible()                         # held still: the copy follows the finger
    x1, y1 = dst["x"] + dst["width"] / 2, dst["y"] + dst["height"] / 2
    for i in range(1, 9):
        cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": x0 + (x1 - x0) * i / 8,
                                                                                     "y": y0 + (y1 - y0) * i / 8}]})
    expect(m.locator(f'.ml-cell[data-day="{day}"][data-slot="{slot}"]')).to_have_class(re.compile("is-over"))
    with m.expect_navigation():
        with m.expect_response(lambda r: r.url.endswith("/plan/set")):
            cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    settle(m)
    expect(m.locator(f'.ml-cell[data-day="{day}"][data-slot="{slot}"]')).to_contain_text("Poulet au citron")
    # The grip starts at once.
    free = m.locator(".ml-cell:not(.has-meal)").first
    free.scroll_into_view_if_needed()
    day2, slot2 = free.get_attribute("data-day"), free.get_attribute("data-slot")
    grip = m.locator(".ml-side-item", has_text="Poulet au citron").locator("[data-grip]").bounding_box()
    dst = m.locator(f'.ml-cell[data-day="{day2}"][data-slot="{slot2}"]').bounding_box()
    gx, gy = grip["x"] + grip["width"] / 2, grip["y"] + grip["height"] / 2
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": gx, "y": gy}]})
    expect(m.locator(".ml-ghost")).to_be_visible()
    cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": dst["x"] + 20, "y": dst["y"] + dst["height"] / 2}]})
    with m.expect_navigation():
        with m.expect_response(lambda r: r.url.endswith("/plan/set")):
            cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    settle(m)
    expect(m.locator(f'.ml-cell[data-day="{day2}"][data-slot="{slot2}"]')).to_contain_text("Poulet au citron")
    # A swipe on the strip scrolls it, nothing is planned.
    planned = m.locator(".ml-cell.has-meal").count()
    box = m.locator(".ml-side-item").first.bounding_box()
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": box["x"] + 20, "y": box["y"] + 10}]})
    cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [{"x": box["x"] + 20, "y": box["y"] + 200}]})
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    expect(m.locator(".ml-ghost")).to_have_count(0)
    assert m.locator(".ml-cell.has-meal").count() == planned
    assert m.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    m_ctx.close()

    # 9. Screenshots: light and dark, desktop and phone.
    pages = (("store", "/apps/store"), ("news", "/news/hello"), ("about", "/about"), ("recipe", f"{MEALS}/r/{recipe_id}?s=4"),
             ("shopping", f"{MEALS}/shopping"), ("plan", f"{MEALS}/plan"))
    for theme in ("light", "dark"):
        j.go("/today")
        set_theme(page, theme)
        for name, path in pages:
            j.go(path)
            shot(folder, f"20-{name}-{theme}-desktop", page)
        j.go("/today")
        with page.expect_response(lambda r: r.url.endswith("/account/sidebar")):
            page.locator("[data-collapse]").click()
        open_inbox(page)
        shot(folder, f"21-bell-collapsed-{theme}-desktop", page)
        page.keyboard.press("Escape")
        with page.expect_response(lambda r: r.url.endswith("/account/sidebar")):
            page.locator("[data-collapse]").click()
    for theme in ("light", "dark"):
        j.go("/today")
        set_theme(page, theme)
        m_ctx = j.new_context(MOBILE, storage=j.context.storage_state(), scheme=theme, mobile=True)
        m = m_ctx.new_page()
        j.watch(m)
        for name, path in pages:
            m.goto(url + path)
            shot(folder, f"30-{name}-{theme}-mobile", m)
            assert m.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), name
        m.goto(url + "/today")
        settle(m)
        m.locator("[data-open-nav]").first.click()
        open_inbox(m)
        shot(folder, f"31-bell-{theme}-mobile", m)
        m_ctx.close()
    j.go("/today")
    set_theme(page, "light")
    assert not [e for e in j.errors if "favicon" not in e], j.errors
