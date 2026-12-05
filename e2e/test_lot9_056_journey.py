"""Oustal 0.5.6 in a real browser, on a server of its own (fresh data, the current apps, the fake model server).

The Ask AI panel shows each app's own prompts for the page shown, and follows the person: left open on Meals →
Recettes, it is still open on Courses with the shopping prompts, on the Menu (where "Proposer le menu" is no longer a
button: its prompt sends the request and the fake model answers), then in Tasks (no "Planifier ma journée" button any
more), Notes (a note opened in the page gets the note's prompts), the Calendar, Daily and Today; closed, it stays
closed. A prompt to complete fills the message box. In the store, the folded "Nouveautés récentes" of an app not
installed has a chevron that turns. Screenshots of the panel on each app, light / dark, desktop 1440×900 and mobile
390×844, in $E2E_SHOTS/0.5.6. Every wait is on a response or an element, never a delay.
"""
from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from conftest import oustal_server
from test_journey import MOBILE, Journey, add_compatible_provider
from test_lot1_journey import sign_in
from test_lot3_journey import set_theme
from test_lot5_journey import ensure_added, ensure_installed

APPS = ("tasks", "notes", "calendar", "daily", "meals")
DESKTOP = {"width": 1440, "height": 900}


@pytest.fixture(scope="module")
def server056(tmp_path_factory):
    with oustal_server(tmp_path_factory.mktemp("oustal-056"), apps=APPS) as srv:
        yield srv


def settle(page):
    page.wait_for_load_state("networkidle")


def shot(folder, name, page):
    settle(page)
    page.screenshot(path=str(folder / f"{name}.png"), animations="disabled")


def panel_of(page):
    return page.locator("#o-askai")


def prompt_labels(page):
    return page.locator("#o-askai [data-prompts] [data-suggest]").evaluate_all("els => els.map(e => e.textContent.trim())")


def open_panel(page):
    page.locator("[data-askai]:visible").first.click()
    expect(panel_of(page)).to_be_visible()


def expect_place(page, title, first_prompt):
    panel = panel_of(page)
    expect(panel).to_be_visible()
    expect(panel.locator(".o-aipanel-title")).to_have_text(title)
    expect(panel.locator("[data-prompts] [data-suggest]").first).to_have_text(first_prompt)
    n = panel.locator("[data-prompts] [data-suggest]").count()
    assert 1 <= n <= 6, n


def go(page, url):
    page.goto(url)
    settle(page)


def test_056_journey(browser, server056, shots, fake_llm):
    folder = shots / "0.5.6"
    folder.mkdir(parents=True, exist_ok=True)
    j = Journey(browser, server056, folder)
    page, url = j.page, j.url
    sign_in(j)
    set_theme(page, "light")

    # 1. The store: an app not installed shows "Nouveautés récentes" folded, with a chevron that turns when it opens.
    go(page, url + "/apps/store")
    news = page.locator('article[data-app="meals"] [data-store-news]')
    if news.count() and news.get_attribute("open") is None:
        chev = news.locator("summary .o-store-news-chev")
        expect(chev).to_be_visible()
        assert chev.evaluate("e => getComputedStyle(e).transform") in ("none", "matrix(1, 0, 0, 1, 0, 0)")
        shot(folder, "00-store-chevron-closed-light-desktop", page)
        news.locator("summary").click()
        expect(news).to_have_attribute("open", "")
        page.wait_for_function("""() => getComputedStyle(document.querySelector('article[data-app="meals"] .o-store-news-chev'))
                                       .transform.startsWith('matrix(-1')""")
        shot(folder, "00-store-chevron-open-light-desktop", page)
    else:
        pytest.fail("Meals should be offered, not installed, with its news folded")

    # 2. The apps and the model server.
    for app in APPS:
        ensure_installed(page, url, app)
        ensure_added(page, url, app)
    go(page, url + "/admin?tab=models")
    add_compatible_provider(page, fake_llm.url)

    # 3. Meals → Recettes: no AI button in the page; the panel's prompts are the Recipes ones.
    go(page, url + "/apps/meals/")
    expect(page.locator(".ml-toolbar-ai")).to_have_count(0)
    expect(page.locator('a[href="/apps/meals/ai"]')).to_have_count(0)
    page.locator(".o-appbar-more").click()
    expect(page.locator('#o-app-menu a[href$="/ai"]')).to_have_count(0)                # nor in the ⋯ menu
    page.keyboard.press("Escape")
    open_panel(page)
    expect_place(page, "Demander à Meals", "Que faire avec ce que j'ai ?")
    recipes = prompt_labels(page)
    assert "Une idée rapide pour ce soir" in recipes and "Trouve une recette avec…" in recipes, recipes
    # A prompt to complete fills the message box and sends nothing.
    panel_of(page).locator("[data-prompts] [data-suggest]").first.click()
    box = panel_of(page).locator("[data-input]")
    expect(box).to_have_value("Que faire avec ce que j'ai ? J'ai : ")
    expect(box).to_be_focused()
    expect(panel_of(page).locator(".o-msg--user")).to_have_count(0)
    box.fill("")

    # 4. With the panel open, the Courses tab (a full page load): the panel is open there, with the shopping prompts.
    with page.expect_navigation():
        page.locator('.o-tabs a.o-tab[href$="/shopping"]').click()
    settle(page)
    expect_place(page, "Demander à Meals", "Qu'est-ce que j'oublie pour le menu de la semaine ?")
    assert "Range ma liste" in prompt_labels(page)
    shot(folder, "01-meals-shopping-panel-light-desktop", page)

    # 5. The Menu tab: "Proposer le menu" is no longer a button; its prompt sends the request and the model answers.
    with page.expect_navigation():
        page.locator('.o-tabs a.o-tab[href$="/plan"]').click()
    settle(page)
    expect(page.locator('form[action$="/plan/ai"]')).to_have_count(0)
    expect(page.locator(".ml-plan-actions")).not_to_contain_text("Proposer le menu")
    expect_place(page, "Demander à Meals", "Propose le menu de la semaine")
    with page.expect_response(lambda r: r.url.endswith("/api/ask") and r.request.method == "POST"):
        panel_of(page).locator("[data-prompts] [data-suggest]").first.click()
    expect(panel_of(page).locator(".o-msg--user .o-msg-bubble").last).to_contain_text("Propose le menu de la semaine affichée")
    expect(panel_of(page).locator("[data-stop]")).to_be_hidden(timeout=20000)
    expect(panel_of(page).locator(".o-msg--ai .o-md").last).to_contain_text("Réponse de gemma")
    chips = panel_of(page).locator("[data-chips]")
    expect(chips).to_be_visible()                                               # the page's prompts stay at hand
    expect(chips.locator("[data-suggest]").first).to_have_text("Propose le menu de la semaine")
    shot(folder, "02-meals-plan-answer-light-desktop", page)

    # 6. Tasks, the panel still open: its own thread (empty) and its prompts; no "Planifier ma journée" button.
    go(page, url + "/apps/tasks/")
    expect(page.locator("[data-plan-day]")).to_have_count(0)
    expect_place(page, "Demander à Tâches & rappels", "Planifier ma journée")
    expect(panel_of(page).locator(".o-msg--user")).to_have_count(0)
    expect(panel_of(page).locator("[data-chips]")).to_be_hidden()
    go(page, url + "/apps/tasks/upcoming")
    expect_place(page, "Demander à Tâches & rappels", "Qu'est-ce qui m'attend cette semaine ?")

    # 7. Notes: a note opened in the page (its address changes without a reload) gets the note's prompts.
    r = page.request.post(url + "/api/ai/tools/notes__create_note", data={"title": "Vacances", "text": "Réserver le gîte"},
                          headers={"X-CSRF-Token": j.csrf(page)})
    note_id = r.json()["result"]["id"]
    go(page, url + "/apps/notes/")
    expect_place(page, "Demander à Notes", "Trouve ma liste de courses")
    with page.expect_response(lambda r: "/api/ask/prompts" in r.url and f"%2Fn%2F{note_id}" in r.url):
        page.locator(f'[data-open-note="{note_id}"]').click()
    expect(page).to_have_url(re.compile(rf"/n/{note_id}$"))
    expect(panel_of(page).locator("[data-prompts] [data-suggest]").first).to_have_text("Résume cette note")
    note = page.locator("#nt-note")
    note.locator('button[popovertarget^="nt-pop-more"]').click()
    note.locator("[data-more-menu] [data-askai]").click()                       # moves the open panel into the note
    expect(note.locator("#o-askai")).to_be_visible()
    shot(folder, "03-notes-note-panel-light-desktop", page)
    page.keyboard.press("Escape")                                              # the panel closes inside the note
    expect(note.locator("#o-askai")).to_be_hidden()
    page.keyboard.press("Escape")                                              # then the note: back to the list
    expect(page).to_have_url(re.compile(r"/apps/notes/$"))
    expect(note).to_be_hidden()
    expect(panel_of(page).locator("[data-prompts] [data-suggest]").first).to_have_text("Trouve ma liste de courses")
    open_panel(page)                                                           # open again for the next pages

    # 8. The Calendar, Daily and Today follow, each with its prompts.
    go(page, url + "/apps/calendar/?view=month")
    expect_place(page, "Demander à Agenda", "Résume mon mois")
    go(page, url + "/apps/calendar/?view=week")
    expect_place(page, "Demander à Agenda", "Qu'ai-je de prévu demain ?")
    go(page, url + "/apps/daily/")
    expect_place(page, "Demander à Daily", "Résume-moi la une")
    go(page, url + "/today")
    expect_place(page, "Demander à Oustal", "Qu'ai-je à faire aujourd'hui ?")
    assert "Qu'est-ce qu'on mange ce soir ?" in prompt_labels(page)

    # 9. Closed, it stays closed from page to page.
    panel_of(page).locator("[data-ask-close]").click()
    expect(panel_of(page)).to_be_hidden()
    go(page, url + "/apps/meals/")
    expect(panel_of(page)).to_be_hidden()
    expect(page.locator("[data-askai]:visible").first).to_be_visible()

    # 10. Screenshots of the panel on each app, light and dark, desktop and mobile (the account follows the system).
    set_theme(page, "system")
    storage = j.context.storage_state()
    places = [("meals-recipes", "/apps/meals/", "Que faire avec ce que j'ai ?"),
              ("meals-shopping", "/apps/meals/shopping", "Qu'est-ce que j'oublie pour le menu de la semaine ?"),
              ("meals-plan", "/apps/meals/plan", "Propose le menu de la semaine"),
              ("tasks", "/apps/tasks/", "Planifier ma journée"),
              ("notes", "/apps/notes/", "Trouve ma liste de courses"),
              ("calendar", "/apps/calendar/?view=week", "Qu'ai-je de prévu demain ?"),
              ("daily", "/apps/daily/", "Résume-moi la une"),
              ("today", "/today", "Qu'ai-je à faire aujourd'hui ?")]
    for scheme in ("light", "dark"):
        for kind, viewport, mobile in (("desktop", DESKTOP, False), ("mobile", MOBILE, True)):
            ctx = j.new_context(viewport, storage=storage, scheme=scheme, mobile=mobile)
            p = ctx.new_page()
            j.watch(p)
            first = True
            for name, path, label in places:
                go(p, url + path)
                if first:
                    open_panel(p)
                    first = False
                expect(panel_of(p).locator("[data-prompts] [data-suggest]").first).to_have_text(label)
                expect(panel_of(p)).to_be_visible()
                shot(folder, f"10-{name}-{scheme}-{kind}", p)
                if mobile:
                    width = p.evaluate("document.documentElement.scrollWidth")
                    assert width <= MOBILE["width"], f"horizontal scroll on {path} ({width}px)"
            ctx.close()
    set_theme(page, "light")
    assert not [e for e in j.errors if "favicon" not in e], j.errors
