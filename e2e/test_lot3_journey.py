"""Lot 3 in a real browser: Notes installed from the store by the administrator and added by a member (Zoé), who
writes a note with formatting and a checklist in the composer, edits them in the note dialog (autosave survives a
reload), pins, archives (with Undo), deletes and restores, searches, labels, colours, shares a note with Louis (who
sees and edits it, Zoé sees his change) while Théo is refused, finds the Notes card on Today and creates a note from
Ctrl K. Screenshots light/dark, desktop 1440×900 and mobile 390×844, in $E2E_SHOTS/lot3. Every wait is on a
response or an element, never a fixed delay.

Runs after the earlier journeys (same server) or on its own (it then does the first-run setup itself).
"""
from __future__ import annotations

import re
from urllib.parse import quote

from playwright.sync_api import expect

from test_journey import MOBILE, Journey
from test_lot1_journey import open_palette, sign_in
from test_lot2_journey import create_user, login_as
from oustal_sdk.testing import password_for


def app_version(app):
    """The version in the app's manifest (what the store installs from the local registry)."""
    from pathlib import Path
    text = (Path(__file__).resolve().parent.parent / "apps" / app / "oustal-app.toml").read_text()
    return re.search(r'^version = "([^"]+)"', text, re.M).group(1)

APP = "/apps/notes"
ZOE = ("zoe", "Zoé", password_for("zoe"))
THEO = ("theo", "Théo", password_for("theo"))


def card(page, title):
    return page.locator(f'#nt-board .nt-card:has(.nt-card-title:text-is("{title}"))')


def settle(page):
    """The page swaps its regions after an action: wait for that fetch to finish."""
    page.wait_for_load_state("networkidle")


def shot(j, name, page):
    settle(page)
    page.screenshot(path=str(j.shots / f"{name}.png"), animations="disabled")


def set_theme(page, theme):
    page.locator(".o-user-btn").click()
    with page.expect_response(lambda r: r.url.endswith("/account/theme")):
        page.locator(f'#o-account-menu button[value="{theme}"]').click()
    page.keyboard.press("Escape")


def add_from_store(page, url):
    page.goto(url + "/apps/store")
    form = page.locator('article[data-app="notes"] form[action="/my-apps/notes/add"] button')
    if form.count():
        form.click()
        settle(page)


def open_note(page, title):
    card(page, title).locator("[data-open-note]").click()
    dialog = page.locator("#nt-note")
    expect(dialog.locator("[data-editor]")).to_be_visible()
    expect(page).to_have_url(re.compile(r"/apps/notes/n/[0-9a-f-]+$"))
    return dialog


def close_note(page):
    page.keyboard.press("Escape")
    expect(page.locator("#nt-note")).to_be_hidden()
    expect(page).not_to_have_url(re.compile(r"/apps/notes/n/"))          # back to the list address
    settle(page)


def test_lot3_journey(browser, server, shots, models_server):
    folder = shots / "lot3"
    folder.mkdir(parents=True, exist_ok=True)
    j = Journey(browser, server, folder)
    page = j.page
    sign_in(j)
    j.set_theme("light")

    # 1. The administrator installs Notes from the store; two member accounts exist.
    j.go("/apps/store")
    store = page.locator('article[data-app="notes"]')
    expect(store).to_be_visible()
    if store.locator('[data-action="install"]').count():
        store.locator('[data-action="install"]').click()
        settle(page)
    expect(store.locator("[data-installed]")).to_have_attribute("data-installed", app_version("notes"))
    shot(j, "01-store-light-desktop", page)
    for who in (ZOE, THEO):
        create_user(j, who[0], who[1], who[2])

    # 2. Zoé adds Notes to her page: the empty state.
    z_ctx, z = login_as(j, ZOE[0], ZOE[2])
    add_from_store(z, j.url)
    z.goto(j.url + APP + "/")
    expect(z.locator(".nt-empty-title")).to_have_text("Les notes que vous ajoutez apparaissent ici")
    shot(j, "02-empty-light-desktop", z)

    # 3. The composer: a note with a heading, bold text and a link.
    z.locator("[data-composer-bar] [data-compose=text]").click()
    draft = z.locator("[data-composer-ed] [data-editor]")
    expect(draft).to_be_visible()
    draft.locator("[data-title]").fill("Week-end à Lyon")
    body = draft.locator("[data-body]")
    body.click()
    draft.locator('[data-fmt="h2"]').click()
    z.keyboard.type("Programme")
    z.keyboard.press("Enter")
    z.keyboard.type("Réserver l'")
    draft.locator('[data-fmt="bold"]').click()
    z.keyboard.type("hôtel")
    draft.locator('[data-fmt="bold"]').click()
    z.keyboard.type(" près de la gare")
    expect(body.locator("h2")).to_have_text("Programme")
    expect(body.locator("b, strong")).to_have_text("hôtel")
    shot(j, "03-composer-light-desktop", z)
    with z.expect_response(lambda r: r.url.endswith(APP + "/notes") and r.request.method == "POST") as created:
        draft.locator("[data-close-editor]").click()
    assert created.value.ok and "<strong>hôtel</strong>" in created.value.json()["body"]
    settle(z)
    expect(card(z, "Week-end à Lyon")).to_contain_text("Réserver l'hôtel près de la gare")

    # 4. A checklist in the composer: Enter makes the next item, Tab a sub-item; ticking moves an item away.
    z.locator("[data-composer-bar] [data-compose=list]").click()
    draft = z.locator("[data-composer-ed] [data-editor]")
    draft.locator("[data-title]").fill("Courses")
    draft.locator("[data-add-item]").click()
    z.keyboard.type("Lait")
    z.keyboard.press("Enter")
    z.keyboard.type("Pain")
    z.keyboard.press("Enter")
    z.keyboard.type("complet")
    z.keyboard.press("Tab")
    z.keyboard.press("Enter")
    z.keyboard.press("Shift+Tab")
    z.keyboard.type("Œufs")
    rows = draft.locator("[data-open-items] .nt-item")
    expect(rows).to_have_count(4)
    expect(rows.nth(2)).to_have_class(re.compile(r"\bis-sub\b"))
    expect(rows.nth(3)).not_to_have_class(re.compile(r"\bis-sub\b"))
    rows.nth(0).locator(".nt-check").click()
    expect(draft.locator("[data-ticked-items] .nt-item")).to_have_count(1)
    shot(j, "04-composer-list-light-desktop", z)
    with z.expect_response(lambda r: r.url.endswith(APP + "/notes") and r.request.method == "POST") as created:
        z.mouse.click(1380, 860)                                            # a click outside closes the composer
    assert created.value.ok
    settle(z)
    courses = card(z, "Courses")
    expect(courses.locator(".nt-card-items li")).to_have_count(3)
    expect(courses).to_contain_text("+ 1 élément coché")

    # 5. The note dialog: tick, add, rename; autosave; everything is still there after a reload.
    dialog = open_note(z, "Courses")
    expect(dialog.locator("[data-open-items] .nt-item")).to_have_count(3)
    with z.expect_response(lambda r: re.search(r"/items/[0-9a-f-]+$", r.url) and r.request.method == "POST"):
        dialog.locator('[data-open-items] .nt-item:has(textarea:text-is("Œufs")) .nt-check').click()
    expect(dialog.locator("[data-ticked-items] .nt-item")).to_have_count(2)
    with z.expect_response(lambda r: re.search(r"/n/[0-9a-f-]+/items$", r.url) and r.request.method == "POST"):
        dialog.locator("[data-add-item]").fill("Beurre")
    with z.expect_response(lambda r: re.search(r"/n/[0-9a-f-]+$", r.url) and r.request.method == "POST") as saved:
        dialog.locator("[data-title]").fill("Courses samedi")
    assert saved.value.json()["title"] == "Courses samedi"
    expect(dialog.locator("[data-status]")).to_contain_text("Modifiée")
    shot(j, "05-note-dialog-light-desktop", z)
    close_note(z)
    z.reload()
    settle(z)
    dialog = open_note(z, "Courses samedi")
    expect(dialog.locator("[data-title]")).to_have_value("Courses samedi")
    expect(dialog.locator("[data-open-items] .nt-item textarea")).to_have_count(3)
    expect(dialog.locator('[data-open-items] textarea:text-is("Beurre")')).to_have_count(1)
    expect(dialog.locator("[data-ticked-items] .nt-item")).to_have_count(2)
    close_note(z)
    # The text note: typing saves by itself (600 ms after the last key); a reload shows it.
    dialog = open_note(z, "Week-end à Lyon")
    with z.expect_response(lambda r: re.search(r"/n/[0-9a-f-]+$", r.url) and r.request.method == "POST") as saved:
        dialog.locator("[data-body]").click()
        z.keyboard.press("Control+End")
        z.keyboard.press("Enter")
        z.keyboard.type("Musée des Confluences")
    assert "Musée des Confluences" in saved.value.json()["body"]
    close_note(z)
    z.reload()
    settle(z)
    expect(card(z, "Week-end à Lyon")).to_contain_text("Musée des Confluences")

    # 6. Pin (Pinned / Others), archive with Undo, delete and restore.
    with z.expect_response(lambda r: r.url.endswith("/state")):
        card(z, "Week-end à Lyon").hover()
        card(z, "Week-end à Lyon").locator(".nt-card-pin button").click()
    settle(z)
    expect(z.locator('[data-section="pinned"] .nt-card-title')).to_have_text(["Week-end à Lyon"])
    expect(z.locator('[data-section="others"] .nt-section-title')).to_have_text("Autres")
    c = card(z, "Courses samedi")
    c.hover()
    with z.expect_response(lambda r: r.url.endswith("/state")):
        c.locator("[data-archive-form] button").click()
    toast = z.locator(".o-toast").last
    expect(toast).to_contain_text("Note archivée")
    with z.expect_response(lambda r: r.url.endswith("/state")):
        toast.locator(".o-toast-action").click()
    settle(z)
    expect(card(z, "Courses samedi")).to_be_visible()
    c = card(z, "Courses samedi")
    c.hover()
    with z.expect_response(lambda r: r.url.endswith("/state")):
        c.locator("[data-archive-form] button").click()
    settle(z)
    expect(card(z, "Courses samedi")).to_have_count(0)
    z.goto(j.url + APP + "/archive")
    expect(card(z, "Courses samedi")).to_be_visible()
    c = card(z, "Courses samedi")
    c.hover()
    with z.expect_response(lambda r: r.url.endswith("/state")):
        c.locator("[data-archive-form] button").click()                    # unarchive
    settle(z)
    z.goto(j.url + APP + "/")
    c = card(z, "Week-end à Lyon")
    c.hover()
    c.locator("[data-card-more]").click()
    with z.expect_response(lambda r: r.url.endswith("/trash")):
        z.locator('#nt-card-more [data-card-act="trash"]').click()
    expect(z.locator(".o-toast").last).to_contain_text("Note mise à la corbeille")
    settle(z)
    z.goto(j.url + APP + "/trash")
    expect(z.locator(".nt-trashnote")).to_contain_text("30 jours")
    shot(j, "06-trash-light-desktop", z)
    c = card(z, "Week-end à Lyon")
    c.hover()
    with z.expect_response(lambda r: r.url.endswith("/restore")):
        c.locator('form[action$="/restore"] button').click()
    settle(z)
    expect(z.locator(".nt-empty-title")).to_have_text("Aucune note dans la corbeille")
    z.goto(j.url + APP + "/")
    expect(card(z, "Week-end à Lyon")).to_be_visible()

    # 7. Search (keywords), a label, a colour.
    search = z.locator("[data-search-input]")
    with z.expect_response(lambda r: "q=h%C3%B4tel" in r.url or "q=hôtel" in r.url):
        search.fill("hôtel")
    settle(z)
    expect(z.locator(".nt-title")).to_have_text("Recherche")
    expect(z.locator("#nt-board .nt-card-title")).to_have_text(["Week-end à Lyon"])
    shot(j, "07-search-light-desktop", z)
    with z.expect_response(lambda r: r.url.endswith(APP + "/")):
        z.locator("[data-search-clear]").click()
    settle(z)
    dialog = open_note(z, "Week-end à Lyon")
    dialog.locator('[popovertarget^="nt-pop-labels"]').click()
    find = dialog.locator("[data-labels-find]")
    expect(find).to_be_focused()
    find.fill("Voyage")
    with z.expect_response(lambda r: r.url.endswith("/labels")):
        find.press("Enter")
    expect(dialog.locator("[data-label-chip]")).to_contain_text("Voyage")
    shot(j, "08-labels-light-desktop", z)
    z.keyboard.press("Escape")
    dialog.locator('[popovertarget^="nt-pop-color"]').click()
    with z.expect_response(lambda r: re.search(r"/n/[0-9a-f-]+$", r.url) and r.request.method == "POST"):
        dialog.locator('[data-set-color="sand"]').click()
    expect(dialog.locator("[data-editor]")).to_have_class(re.compile(r"\bnt-c-sand\b"))
    shot(j, "09-colors-light-desktop", z)
    z.keyboard.press("Escape")
    close_note(z)
    expect(z.locator("#nt-rail-labels")).to_contain_text("Voyage")
    expect(card(z, "Week-end à Lyon")).to_have_class(re.compile(r"\bnt-c-sand\b"))

    # 8. Zoé shares her shopping list with Louis.
    dialog = open_note(z, "Courses samedi")
    note_url = z.url
    dialog.locator("[data-open-share]").first.click()
    share = dialog.locator("[data-share]")
    expect(share).to_be_visible()
    share.locator('.nt-person--role:has-text("Louis") input').check()
    shot(j, "10-share-light-desktop", z)
    with z.expect_response(lambda r: r.url.endswith("/share")):
        share.locator("[data-share-submit]").click()
    expect(z.locator(".o-toast").last).to_contain_text("Partagée avec Louis")
    expect(dialog.locator("[data-ed-chips]")).to_contain_text("Partagée avec Louis")
    close_note(z)

    # Louis sees it (he installed the app, it is on his page) and adds an item.
    j.go(APP + "/")
    expect(card(page, "Courses samedi")).to_be_visible()
    dialog = open_note(page, "Courses samedi")
    expect(dialog.locator("[data-ed-chips]")).to_contain_text("Note de Zoé")
    with page.expect_response(lambda r: re.search(r"/n/[0-9a-f-]+/items$", r.url) and r.request.method == "POST"):
        dialog.locator("[data-add-item]").fill("Confiture")
    shot(j, "11-member-edits-light-desktop", page)
    close_note(page)
    # Zoé sees that Louis made changes; opening the note shows his item.
    z.goto(j.url + APP + "/")
    expect(card(z, "Courses samedi").locator(".nt-card-changed")).to_contain_text(re.compile(r"Louis.* a fait des changements"))
    shot(j, "12-changed-by-louis-light-desktop", z)
    dialog = open_note(z, "Courses samedi")
    expect(dialog.locator('[data-open-items] textarea:text-is("Confiture")')).to_have_count(1)
    close_note(z)

    # Théo has no access: the note answers 404 and search finds nothing.
    t_ctx, t = login_as(j, THEO[0], THEO[2], watch=False)                # its 404 is expected
    add_from_store(t, j.url)
    resp = t.goto(note_url)
    assert resp.status == 404
    t.goto(j.url + APP + "/?q=" + quote("Courses"))
    expect(t.locator(".nt-empty-title")).to_have_text("Rien ne correspond à « Courses »")
    shot(j, "13-other-account-denied-light-desktop", t)
    t_ctx.close()

    # 9. Today: the Notes card shows Zoé's pinned notes.
    c = card(z, "Courses samedi")
    c.hover()
    with z.expect_response(lambda r: r.url.endswith("/state")):
        c.locator(".nt-card-pin button").click()
    z.goto(j.url + "/today")
    notes_card = z.locator("#today-card-notes")
    expect(notes_card).to_contain_text("Courses samedi")
    expect(notes_card).to_contain_text("restant")
    shot(j, "14-today-card-light-desktop", z)

    # 10. Ctrl K: "note …" creates a note.
    pal = open_palette(z)
    text = "note appeler le plombier"
    with z.expect_response(lambda r: "/api/palette" in r.url and r.url.endswith("q=" + quote(text, safe=""))):
        pal.locator("input[name=q]").fill(text)
    expect(pal.locator(".o-pal-row.is-active")).to_contain_text("appeler le plombier")
    shot(j, "15-palette-note-light-desktop", z)
    with z.expect_response(lambda r: r.url.endswith("/api/palette/run")):
        pal.locator("input[name=q]").press("Enter")
    expect(z.locator(".o-toast").last).to_contain_text("Note ajoutée : appeler le plombier")
    z.goto(j.url + APP + "/")
    expect(z.locator('#nt-board .nt-card:has-text("appeler le plombier")')).to_be_visible()

    # 11. Screenshots: light and dark, desktop and mobile.
    for theme in ("light", "dark"):
        set_theme(z, theme)
        z.goto(j.url + APP + "/")
        shot(j, f"20-home-{theme}-desktop", z)
        if theme == "light":                                                # the single-column layout, saved per person
            with z.expect_response(lambda r: r.url.endswith(APP + "/view")):
                z.locator("[data-view-toggle]").click()
            expect(z.locator("#nt-board")).to_have_class(re.compile(r"\bis-list\b"))
            shot(j, "24-list-view-light-desktop", z)
            z.reload()
            expect(z.locator("#nt-board")).to_have_class(re.compile(r"\bis-list\b"))
            with z.expect_response(lambda r: r.url.endswith(APP + "/view")):
                z.locator("[data-view-toggle]").click()
            expect(z.locator("#nt-board")).not_to_have_class(re.compile(r"\bis-list\b"))
        open_note(z, "Courses samedi")
        shot(j, f"21-note-{theme}-desktop", z)
        close_note(z)
        z.locator("[data-composer-bar] [data-compose=text]").click()
        expect(z.locator("[data-composer-ed] [data-editor]")).to_be_visible()
        shot(j, f"22-composer-{theme}-desktop", z)
        z.keyboard.press("Escape")
        z.locator("[data-dialog=nt-labels]").click()
        expect(z.locator("#nt-labels")).to_be_visible()
        shot(j, f"23-edit-labels-{theme}-desktop", z)
        z.keyboard.press("Escape")
    set_theme(z, "system")
    for scheme in ("light", "dark"):
        mobile = j.new_context(MOBILE, z_ctx.storage_state(), scheme=scheme, mobile=True)
        mp = mobile.new_page()
        j.watch(mp)
        mp.goto(j.url + APP + "/")
        settle(mp)
        expect(mp.locator(".nt-fab").last).to_be_visible()
        shot(j, f"30-home-{scheme}-mobile", mp)
        open_note(mp, "Courses samedi")
        shot(j, f"31-note-{scheme}-mobile", mp)
        close_note(mp)
        mp.locator(".nt-fab").last.click()
        expect(mp.locator("[data-composer-ed] [data-editor]")).to_be_visible()
        shot(j, f"32-new-note-{scheme}-mobile", mp)
        mobile.close()
    z_ctx.close()
    assert [e for e in j.errors if "favicon" not in e] == []
