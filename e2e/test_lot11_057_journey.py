"""Oustal 0.5.7 in a real browser, on a server of its own (fresh data, the current apps, the fake model server, a fixture
web for Daily's feeds).

1. Room for the page with the sidebar and the Ask AI panel both open. From 1160 to 1399 px the open sidebar folds to
   its rail while the panel is open (from the first paint on the next pages) and unfolds when it closes, unless the
   person folded or unfolded it themselves; below 1160 px the panel is a drawer over the page with a scrim (Escape,
   the scrim, ✕); from 1400 px it sits beside the page. Every app page keeps at least 720 px and no column of text
   turns into one word per line (Daily, Meals, Tasks, Notes, Calendar, Today at 1024, 1260, 1280 and 1440 px, and a
   phone). A dialog opened while the panel is open takes the panel along, which stays usable, and gives it back.
2. Meals: "Envoyer vers Notes" keeps one note for the household, shared with Camille, who ticks and sends to it.
3. The "Nouveau" dot on the account button and on "À propos" after a core update, until the person opens it.

Screenshots in $E2E_SHOTS/0.5.7 (light, the panel open). Every wait is on a response or an element, never a delay.
"""
from __future__ import annotations

import re
import sqlite3
from datetime import date

import pytest
from playwright.sync_api import expect

from conftest import oustal_server
from test_journey import MOBILE, Journey, add_compatible_provider
from test_lot1_journey import sign_in
from test_lot2_journey import create_user, login_as
from test_lot3_journey import set_theme
from test_lot5_journey import ensure_added, ensure_installed
from test_lot6_daily_journey import Feeds, refresh_and_wait
from oustal_sdk.testing import password_for

APPS = ("tasks", "notes", "calendar", "daily", "meals")
CAMILLE = ("camille", "Camille", password_for("camille"))
WIDTHS = (1024, 1260, 1280, 1440)
MAIN_MIN = 720


@pytest.fixture(scope="module")
def server057(tmp_path_factory):
    with oustal_server(tmp_path_factory.mktemp("oustal-057"), apps=APPS) as srv:
        yield srv


def settle(page):
    page.wait_for_load_state("networkidle")


def shot(folder, name, page):
    settle(page)
    page.screenshot(path=str(folder / f"{name}.png"), animations="disabled")


def go(page, url):
    page.goto(url)
    settle(page)


def panel_of(page):
    return page.locator("#o-askai")


def open_panel(page):
    page.locator("[data-askai]:visible").first.click()
    expect(panel_of(page)).to_be_visible()


def close_panel(page):
    panel_of(page).locator("[data-ask-close]").click()
    expect(panel_of(page)).to_be_hidden()


def layout(page):
    return page.evaluate("""() => {
      const shell = document.querySelector('.o-shell'), p = document.getElementById('o-askai');
      const w = el => el ? el.getBoundingClientRect().width : 0;
      return {side: w(document.querySelector('.o-sidebar')), main: w(document.getElementById('main')),
              panel: p.hidden ? 0 : w(p), fixed: getComputedStyle(p).position === 'fixed',
              collapsed: shell.classList.contains('is-collapsed'), auto: shell.classList.contains('is-autofolded'),
              scrim: !document.querySelector('[data-ask-scrim]').hidden, inDialog: p.classList.contains('is-in-dialog')};
    }""")


def until(page, check, what=""):
    """Poll ``check(layout)`` for up to 5 s (the layout settles after a script or a font): the last layout on failure."""
    lay = None
    for _ in range(50):
        lay = layout(page)
        if check(lay):
            return lay
        page.wait_for_timeout(100)
    raise AssertionError((what, lay))


CRUSHED = """() => {
  /* Paragraphs, titles and list rows of the page (not the panel) that wrap one or two words per line. */
  const out = [];
  document.querySelectorAll('#main p, #main li, #main h1, #main h2, #main h3, #main .dl-row-title, #main .ml-card-title, #main .tk-title, #main a')
    .forEach(el => {
      if (!el.offsetParent || el.closest('dialog:not([open])') || el.closest('[hidden]')) { return; }
      const text = (el.innerText || '').trim();
      if (text.split(/\\s+/).length < 4) { return; }
      const r = el.getBoundingClientRect(), lh = parseFloat(getComputedStyle(el).lineHeight) || 18;
      if (r.width > 0 && r.width < 140 && r.height / lh >= 4) { out.push(el.tagName + '.' + el.className + ': ' + text.slice(0, 40) + ' (' + Math.round(r.width) + 'px)'); }
    });
  return out;
}"""


def seed(j, page, url, feeds, fake_llm):
    """Apps on Louis's page, the model, and something in every app: Daily's front page, recipes on the week's menu
    and the shopping list, tasks, notes."""
    for app in APPS:
        ensure_installed(page, url, app)
        ensure_added(page, url, app)
    go(page, url + "/admin?tab=models")
    add_compatible_provider(page, fake_llm.url)

    def tool(name, data):
        r = page.request.post(url + f"/api/ai/tools/{name}", data=data, headers={"X-CSRF-Token": j.csrf(page)})
        assert r.ok, (name, r.status, r.text()[:300])
        return r.json()["result"]

    # Daily: topics and sources, then "Actualiser".
    go(page, url + "/apps/daily/profile")
    for name, kw in (("Homelab", "proxmox, docker"), ("IA", "qwen, llama.cpp, mcp"), ("Actualité", "")):
        form = page.locator("form.dl-topic-new")
        form.locator('input[name="name"]').fill(name)
        form.locator('input[name="keywords"]').fill(kw)
        with page.expect_navigation():
            form.locator('button[type="submit"]').click()
    go(page, url + "/apps/daily/sources")
    for path, topic in (("/homelab.xml", "Homelab"), ("/ia.xml", "IA"), ("/news.xml", "Actualité")):
        form = page.locator("form[data-add-source]")
        form.locator('input[name="url"]').fill(feeds.url + path)
        form.locator('select[name="topic_id"]').select_option(label=topic)
        with page.expect_navigation():
            form.locator('button[type="submit"]').click()
    go(page, url + "/apps/daily/")
    refresh_and_wait(page)
    expect(page.locator(".dl-digest .dl-bullets li").first).to_be_visible()

    # Meals: three recipes, the week's dinners, the shopping list.
    ids = []
    for title, ings in (("Gratin dauphinois", ["1 kg de pommes de terre", "50 cl de crème", "1 gousse d'ail"]),
                        ("Soupe de potiron rôti au lait de coco et gingembre", ["1 potiron", "40 cl de lait de coco", "1 oignon"]),
                        ("Crêpes de la Chandeleur", ["250 g de farine", "4 œufs", "50 cl de lait"])):
        ids.append(tool("meals__save_recipe", {"title": title, "ingredients": ings, "steps": ["Préparer.", "Cuire doucement."],
                                               "servings": 4})["saved"]["id"])
    monday = date.fromordinal(date.today().toordinal() - date.today().weekday())
    for i, rid in enumerate(ids * 2):
        tool("meals__add_to_plan", {"date": date.fromordinal(monday.toordinal() + i).isoformat(), "slot": "dinner", "recipe_id": rid})
    tool("meals__add_to_shopping_list", {"items": ["2 poireaux", "pain de campagne", "6 œufs", "1 l de lait", "café moulu"]})

    # Tasks and notes.
    tool("tasks__add_tasks", {"tasks": [{"title": "Appeler le plombier pour la fuite sous l'évier de la cuisine", "due": date.today().isoformat()},
                                        {"title": "Renouveler l'assurance de la voiture avant la fin du mois"},
                                        {"title": "Préparer la valise pour le week-end chez les grands-parents"}]})
    note = tool("notes__create_note", {"title": "Idées de sorties", "text": "Le marché de Noël de Strasbourg, une balade en raquettes "
                                                                            "dans le Vercors et le musée des Confluences à Lyon."})
    tool("notes__create_note", {"title": "Cadeaux", "items": ["Livre de cuisine italienne", "Écharpe en laine bleue", "Puzzle de 1000 pièces"]})
    return note["id"]


def test_057_journey(browser, server057, shots, fake_llm):
    folder = shots / "0.5.7"
    folder.mkdir(parents=True, exist_ok=True)
    feeds = Feeds()
    try:
        run_journey(browser, server057, folder, fake_llm, feeds)
    finally:
        feeds.stop()


def run_journey(browser, server, folder, fake_llm, feeds):
    j = Journey(browser, server, folder)
    page, url = j.page, j.url
    sign_in(j)
    set_theme(page, "light")
    note_id = seed(j, page, url, feeds, fake_llm)

    # --- 3. The "Nouveau" dot of "À propos": none on a fresh install; after a core update, until About is opened. ----
    go(page, url + "/today")
    expect(page.locator("[data-core-news-dot]")).to_have_count(0)
    with sqlite3.connect(str(server["data"] / "core.sqlite")) as db:            # Louis last opened About in 0.5.6
        uid = db.execute("SELECT id FROM users WHERE username = 'louis'").fetchone()[0]
        db.execute("INSERT OR REPLACE INTO news_seen(user_id, app_id, version, seen_at) VALUES (?, '_core', '0.5.6', 0)", (uid,))
    go(page, url + "/today")
    expect(page.locator(".o-user-btn [data-core-news-dot]")).to_be_visible()
    expect(page.locator(".o-user-btn")).to_have_attribute("aria-label", re.compile("Nouveau"))
    page.locator(".o-user-btn").click()
    about = page.locator("#o-account-menu [data-about-link]")
    expect(about.locator(".o-newchip")).to_have_text("Nouveau")
    shot(folder, "30-about-dot-menu-light-desktop", page)
    with page.expect_navigation():
        about.click()
    settle(page)
    expect(page.locator("[data-about-version]")).to_have_text(re.compile(r"^\d+\.\d+\.\d+$"))      # the current version, whatever it is
    expect(page.locator("[data-core-news-dot]")).to_have_count(0)
    shot(folder, "31-about-opened-light-desktop", page)
    go(page, url + "/today")
    expect(page.locator("[data-core-news-dot]")).to_have_count(0)

    # --- 1. Room for the page. ----------------------------------------------------------------------------------------
    storage = j.context.storage_state()

    def at(width, height=900, mobile=False):
        ctx = j.new_context({"width": width, "height": height}, storage=storage, mobile=mobile)
        p = ctx.new_page()
        j.watch(p)
        return ctx, p

    # 1a. 1260 px (Louis's screen), sidebar open: the panel folds it to the rail; Daily's front page keeps its columns.
    ctx, p = at(1260)
    go(p, url + "/apps/daily/")
    before = layout(p)
    assert before["side"] == 288 and not before["collapsed"], before
    open_panel(p)
    lay = until(p, lambda lay: lay["collapsed"] and lay["auto"] and lay["side"] == 56 and lay["panel"] == 380 and not lay["fixed"])
    assert lay["main"] >= MAIN_MIN, lay
    assert p.evaluate("document.querySelector('.dl-list').getBoundingClientRect().width") >= 340
    assert p.evaluate(CRUSHED) == []
    shot(folder, "01-daily-front-1260-panel-light", p)
    # The next page: folded from the first paint, the panel open again.
    with p.expect_navigation():
        p.locator('.o-tabs a.o-tab[href$="/all"]').click()
    settle(p)
    lay = until(p, lambda lay: lay["collapsed"] and lay["auto"] and lay["panel"] == 380 and lay["main"] >= MAIN_MIN)
    assert p.evaluate("document.documentElement.classList.contains('askai-fold')") is False      # handed to the shell
    # Closed: the sidebar unfolds again.
    close_panel(p)
    lay = until(p, lambda lay: not lay["collapsed"] and lay["side"] == 288)
    # The person unfolds it while the panel is open: it stays open (their choice), also after the panel closes.
    open_panel(p)
    until(p, lambda lay: lay["collapsed"])
    p.locator(".o-shell form.js-collapse button:visible").first.click()
    expect(p.locator(".o-shell")).not_to_have_class(re.compile(r"is-collapsed"))
    close_panel(p)
    until(p, lambda lay: not lay["collapsed"])
    # The person folded it themselves: closing the panel leaves it folded.
    p.locator(".o-shell form.js-collapse button:visible").first.click()
    expect(p.locator(".o-shell")).to_have_class(re.compile(r"is-collapsed"))
    open_panel(p)
    close_panel(p)
    until(p, lambda lay: lay["collapsed"])
    p.locator(".o-shell form.js-collapse button:visible").first.click()              # back to open for the next steps
    expect(p.locator(".o-shell")).not_to_have_class(re.compile(r"is-collapsed"))
    ctx.close()

    # 1b. 1024 px: a drawer over the page, the page untouched; Escape and the scrim close it.
    ctx, p = at(1024)
    go(p, url + "/apps/daily/")
    main_before = layout(p)["main"]
    open_panel(p)
    lay = until(p, lambda lay: lay["fixed"] and lay["scrim"] and not lay["collapsed"] and lay["main"] == main_before)
    shot(folder, "02-daily-front-1024-drawer-light", p)
    p.keyboard.press("Escape")
    expect(panel_of(p)).to_be_hidden()
    open_panel(p)
    p.mouse.click(40, 450)                                         # on the scrim, over the sidebar, left of the drawer
    expect(panel_of(p)).to_be_hidden()
    until(p, lambda lay: not lay["scrim"])
    ctx.close()

    # 1c. Every app at 1024, 1260, 1280 and 1440 px with the panel open, then a phone.
    places = [("today", "/today"), ("daily-front", "/apps/daily/"), ("daily-all", "/apps/daily/all"),
              ("meals-recipes", "/apps/meals/"), ("meals-plan", "/apps/meals/plan"), ("meals-shopping", "/apps/meals/shopping"),
              ("tasks", "/apps/tasks/"), ("notes", "/apps/notes/"), ("calendar-week", "/apps/calendar/?view=week"),
              ("calendar-month", "/apps/calendar/?view=month")]
    for width in WIDTHS:
        ctx, p = at(width)
        first = True
        for name, path in places:
            go(p, url + path)
            if first:
                open_panel(p)
                first = False
            expect(panel_of(p)).to_be_visible()
            if width >= 1160:
                until(p, lambda lay: not lay["fixed"] and lay["main"] >= MAIN_MIN and lay["collapsed"] == (width < 1400), (name, width))
            else:
                until(p, lambda lay: lay["fixed"] and lay["scrim"], (name, width))
            assert p.evaluate(CRUSHED) == [], (name, width, p.evaluate(CRUSHED))
            if name == "meals-plan":                          # a day is never narrower than 140 px, words never cut
                days = p.evaluate("[...document.querySelectorAll('.ml-day')].map(d => d.getBoundingClientRect().width)")
                assert days and min(days) >= 140, (width, days)
                assert p.evaluate("[...document.querySelectorAll('.ml-meal-title')].every(t => getComputedStyle(t).hyphens !== 'auto')")
            assert p.evaluate("document.documentElement.scrollWidth") <= width, (name, width)
            shot(folder, f"10-{name}-{width}-panel-light", p)
        ctx.close()
    ctx, p = at(MOBILE["width"], MOBILE["height"], mobile=True)
    first = True
    for name, path in places:
        go(p, url + path)
        if first:
            open_panel(p)
            first = False
        expect(panel_of(p)).to_be_visible()
        assert p.evaluate("document.getElementById('o-askai').getBoundingClientRect().width") == MOBILE["width"]
        shot(folder, f"10-{name}-phone-panel-light", p)
    close_panel(p)
    go(p, url + "/apps/daily/")
    shot(folder, "11-daily-front-phone-light", p)
    ctx.close()

    # 1d. A note opened while the panel is open beside the page: the panel goes into the note and stays usable.
    ctx, p = at(1440)
    go(p, url + "/apps/notes/")
    open_panel(p)
    p.locator(f'[data-open-note="{note_id}"]').click()
    note = p.locator("#nt-note")
    expect(note).to_be_visible()
    expect(note.locator("#o-askai")).to_be_visible()
    until(p, lambda lay: lay["inDialog"])
    box = note.locator("#o-askai [data-input]")
    box.click()
    box.fill("Résume cette note")
    expect(box).to_have_value("Résume cette note")
    shot(folder, "20-notes-dialog-panel-1440-light", p)
    box.fill("")
    note.locator("[data-close-editor]").click()
    expect(note).to_be_hidden()
    expect(panel_of(p)).to_be_visible()                                              # back beside the page, still open
    lay = until(p, lambda lay: not lay["inDialog"] and not lay["fixed"])
    close_panel(p)
    ctx.close()

    # --- 2. Meals: one shopping note for the household. ----------------------------------------------------------------
    create_user(j, *CAMILLE)
    c_ctx, c = login_as(j, CAMILLE[0], CAMILLE[2])
    for app in ("meals", "notes"):
        ensure_added(c, url, app)
    go(page, url + "/apps/meals/shopping")
    with page.expect_response(lambda r: r.url.endswith("/shopping/to-notes")):
        page.locator('form[action$="/shopping/to-notes"] button').click()
    expect(page.locator(".o-toast").last).to_contain_text("Liste envoyée vers Notes")
    go(c, url + "/apps/notes/")
    card = c.locator(".nt-card", has_text="Courses du")
    expect(card).to_have_count(1)
    expect(card).to_contain_text("pain de campagne")
    shot(folder, "40-camille-notes-shared-list-light-desktop", c)
    # Camille adds to the list in Meals and sends: the same note, updated.
    r = c.request.post(url + "/api/ai/tools/meals__add_to_shopping_list", data={"items": ["lessive"]},
                       headers={"X-CSRF-Token": j.csrf(c)})
    assert r.ok
    go(c, url + "/apps/meals/shopping")
    with c.expect_response(lambda r: r.url.endswith("/shopping/to-notes")):
        c.locator('form[action$="/shopping/to-notes"] button').click()
    expect(c.locator(".o-toast").last).to_contain_text("Note de courses mise à jour")
    go(page, url + "/apps/notes/")
    mine = page.locator(".nt-card", has_text="Courses du")
    expect(mine).to_have_count(1)
    expect(mine).to_contain_text("lessive")
    shot(folder, "41-louis-notes-same-list-light-desktop", page)
    c_ctx.close()

    assert not [e for e in j.errors if "favicon" not in e], j.errors
