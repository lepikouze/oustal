"""Meals in a real browser (written for 1.0.0, kept up to date). The recipe pages to import come from a local fixture HTTP server (allowed by the
administrator's "local network" setting); nothing reaches the internet.

Louis installs Meals, types a recipe with its photo, imports another from a URL (and tries a page without recipe
data), scales the servings, cooks step by step, plans the week (dialog and drag and drop), builds the shopping list from
the week and adds an item by hand, sees it merged and grouped by aisle, ticks and clears with Undo, sends it to Notes,
finds the Today card and the Calendar's "Repas" switch, then downloads, prints to PDF, duplicates, deletes and undoes.
Léa, a second account, sees the same recipes and list. Screenshots light / dark, desktop 1440×900 and mobile 390×844,
in $E2E_SHOTS/meals. Every wait is on a response or an element, never a fixed delay.
"""
from __future__ import annotations

import io
import json
import re
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

from playwright.sync_api import expect

from conftest import free_port
from test_journey import DESKTOP, MOBILE, Journey
from test_lot1_journey import sign_in
from test_lot2_journey import create_user, login_as
from test_lot3_journey import set_theme
from test_lot5_journey import ensure_added, ensure_installed
from oustal_sdk.testing import password_for

APP = "/apps/meals"
LEA = ("lea", "Léa", password_for("lea"))


def food_photo(base=(214, 160, 92), plate=(246, 242, 234), dots=((176, 72, 40), (96, 128, 58)), size=(1200, 800)) -> bytes:
    """A warm, food-like picture (a plate on a wooden table) so that the screenshots look like a recipe box."""
    from PIL import Image, ImageDraw, ImageFilter
    w, h = size
    im = Image.new("RGB", size, base)
    d = ImageDraw.Draw(im)
    for y in range(0, h, 38):
        d.rectangle([0, y, w, y + 18], fill=tuple(max(0, c - 18) for c in base))
    cx, cy, r = w // 2, h // 2, int(h * 0.38)
    d.ellipse([cx - r - 14, cy - r - 10, cx + r + 14, cy + r + 18], fill=(120, 90, 60))
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=plate)
    d.ellipse([cx - r + 40, cy - r + 40, cx + r - 40, cy + r - 40], fill=dots[0])
    for i in range(14):
        x = cx - r // 2 + (i * 53) % r
        y = cy - r // 2 + (i * 37) % r
        d.ellipse([x, y, x + 46, y + 34], fill=dots[1] if i % 3 else (232, 190, 80))
    im = im.filter(ImageFilter.GaussianBlur(1.2))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=88)
    return out.getvalue()


class Site:
    """The fixture web: a cooking site with a schema.org Recipe and its photo, and a blog page without recipe data."""

    def __init__(self):
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.photo = food_photo(base=(196, 150, 104), dots=((222, 188, 120), (180, 120, 60)))
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                body, ctype = site.answer(self.path)
                self.send_response(200 if body is not None else 404)
                self.send_header("Content-Type", ctype)
                self.end_headers()
                self.wfile.write(body if isinstance(body, bytes) else (body or "not found").encode())
        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, path):
        if path == "/recettes/gratin-dauphinois":
            ld = {"@context": "https://schema.org", "@graph": [
                {"@type": "WebSite", "name": "Cuisine du dimanche"},
                {"@type": "Recipe", "name": "Gratin dauphinois", "description": "Le vrai gratin, fondant et doré, sans fromage.",
                 "image": {"@type": "ImageObject", "url": "/img/gratin.jpg"}, "recipeYield": ["6", "6 personnes"],
                 "prepTime": "PT25M", "cookTime": "PT1H15M", "recipeCategory": "Plat", "recipeCuisine": "Française",
                 "recipeIngredient": ["1,5 kg de pommes de terre", "50 cl de lait", "25 cl de crème fraîche", "2 gousses d'ail",
                                      "30 g de beurre", "1 pincée de muscade", "sel", "poivre"],
                 "recipeInstructions": [
                     {"@type": "HowToSection", "name": "Préparation", "itemListElement": [
                         {"@type": "HowToStep", "text": "Préchauffer le four à 160 °C."},
                         {"@type": "HowToStep", "text": "Éplucher les pommes de terre et les couper en rondelles de 3 mm."}]},
                     {"@type": "HowToSection", "name": "Cuisson", "itemListElement": [
                         {"@type": "HowToStep", "text": "Frotter le plat avec l'ail, le beurrer, ranger les rondelles."},
                         {"@type": "HowToStep", "text": "Chauffer le lait, la crème et la muscade, verser sur les pommes de terre."},
                         {"@type": "HowToStep", "text": "Cuire 1 h 15 jusqu'à ce que le dessus soit bien doré."}]}]}]}
            return (f"<!doctype html><html lang='fr'><head><meta charset='utf-8'><title>Gratin dauphinois — Cuisine du dimanche</title>"
                    f"<script type='application/ld+json'>{json.dumps(ld, ensure_ascii=False)}</script></head>"
                    f"<body><h1>Gratin dauphinois</h1><p>Publicité…</p></body></html>"), "text/html; charset=utf-8"
        if path == "/img/gratin.jpg":
            return self.photo, "image/jpeg"
        if path == "/blog/ratatouille":
            return ("<!doctype html><html><head><meta charset='utf-8'><title>Mon blog</title>"
                    "<meta property='og:title' content='Ratatouille de mamie'></head><body>Il faut des légumes.</body></html>"), "text/html; charset=utf-8"
        return None, "text/plain"

    def stop(self):
        self.server.shutdown()


def settle(page):
    page.wait_for_load_state("networkidle")


def shot(folder, name, page, full=False):
    settle(page)
    page.screenshot(path=str(folder / f"{name}.png"), animations="disabled", full_page=full)


def paris_today():
    return datetime.now(ZoneInfo("Europe/Paris")).date()


def submit_fetch(page, button, url_part, navigates=False):
    """Click a button of a form answering in place (data-fetch) and wait for its answer (and the page it leads to)."""
    if navigates:
        with page.expect_navigation():
            with page.expect_response(lambda r: url_part in r.url and r.request.method == "POST"):
                button.click()
        settle(page)
    else:
        with page.expect_response(lambda r: url_part in r.url and r.request.method == "POST"):
            button.click()


def toast_undo(page, text):
    toast = page.locator(".o-toast", has_text=text).last
    expect(toast).to_be_visible()
    return toast.locator("button.o-toast-action")


def test_meals_journey(browser, server, shots):
    folder = shots / "meals"
    folder.mkdir(parents=True, exist_ok=True)
    site = Site()
    try:
        run_journey(browser, server, folder, site)
    finally:
        site.stop()


def run_journey(browser, server, folder, site):
    j = Journey(browser, server, folder)
    page = j.page
    j.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=j.url)
    sign_in(j)
    set_theme(page, "light")

    # 1. Meals from the store, on Louis's page (with Notes and the Calendar).
    for app in ("meals", "notes", "calendar"):
        ensure_installed(page, j.url, app)
        ensure_added(page, j.url, app)
    j.go(APP + "/")
    expect(page.locator(".o-empty-title")).to_have_text("Les recettes de la maison")
    shot(folder, "01-empty-light-desktop", page)

    # 2. A recipe typed in, with its photo and a new tag.
    j.go(APP + "/new")
    form = page.locator("form.ml-form")
    form.locator('input[name="title"]').fill("Crêpes de la Chandeleur")
    form.locator('textarea[name="description"]').fill("Fines et dorées, la pâte repose une heure.")
    form.locator('input[name="servings"]').fill("4")
    form.locator('input[name="prep_min"]').fill("15")
    form.locator('input[name="cook_min"]').fill("30")
    form.locator('textarea[name="ingredients"]').fill("250 g de farine\n4 œufs\n50 cl de lait\n1 pincée de sel\n2 c. à soupe de sucre\n"
                                                      "Pour la cuisson :\n30 g de beurre")
    form.locator('textarea[name="steps"]').fill("Mélanger la farine, le sucre et le sel.\nAjouter les œufs puis le lait petit à petit.\n"
                                                "Laisser reposer une heure.\nCuire les crêpes dans une poêle beurrée.")
    form.locator('input[name="new_tag"]').fill("Goûter")
    form.locator('input[name="photo"]').set_input_files({"name": "crepes.jpg", "mimeType": "image/jpeg",
                                                         "buffer": food_photo(base=(170, 120, 80), dots=((236, 196, 120), (210, 150, 70)))})
    with page.expect_navigation():
        form.locator('button[type="submit"]').click()
    settle(page)
    expect(page).to_have_url(re.compile(APP + r"/r/\d+$"))
    crepes_url = page.url
    expect(page.locator("h1.ml-title")).to_have_text("Crêpes de la Chandeleur")
    expect(page.locator(".ml-ings")).to_contain_text("250 g")
    expect(page.locator(".ml-ings h3")).to_have_text("Pour la cuisson")
    expect(page.locator(".ml-hero-tags")).to_contain_text("Goûter")
    assert page.locator(".ml-hero-photo").evaluate("img => img.naturalWidth") == 1200
    shot(folder, "02-recipe-light-desktop", page)

    # 3. Import from a URL: the site is on 127.0.0.1, so the administrator allows the local network first.
    j.go(APP + "/new?mode=import")
    page.locator('form[data-import-form] input[name="url"]').fill(site.url + "/recettes/gratin-dauphinois")
    submit_fetch(page, page.locator('form[data-import-form] button[type="submit"]'), "/import")
    expect(page.locator(".o-toast--err")).to_contain_text("réseau local")
    j.go(APP + "/settings")
    net = page.locator('form[action$="/settings/network"]')
    net.locator('input[name="allow_private"][type="checkbox"]').check()
    with page.expect_navigation():
        net.locator('button[type="submit"]').click()
    j.go(APP + "/new?mode=import")
    page.locator('form[data-import-form] input[name="url"]').fill(site.url + "/recettes/gratin-dauphinois")
    shot(folder, "03-import-light-desktop", page)
    submit_fetch(page, page.locator('form[data-import-form] button[type="submit"]'), "/import", navigates=True)
    expect(page).to_have_url(re.compile(APP + r"/r/\d+$"))
    gratin_url = page.url
    gratin_id = gratin_url.rsplit("/", 1)[1]
    expect(page.locator(".o-toast").last).to_contain_text("Recette importée : Gratin dauphinois")
    expect(page.locator("h1.ml-title")).to_have_text("Gratin dauphinois")
    expect(page.locator(".ml-facts")).to_contain_text("1 h 40")
    expect(page.locator(".ml-steps")).to_contain_text("Préparation")
    expect(page.locator(".ml-ings")).to_contain_text("1,5 kg")
    assert page.locator(".ml-hero-photo").evaluate("img => img.complete && img.naturalWidth") == 1200
    # A page without recipe data: a clear message, the form with its title.
    j.go(APP + "/new?mode=import")
    page.locator('form[data-import-form] input[name="url"]').fill(site.url + "/blog/ratatouille")
    submit_fetch(page, page.locator('form[data-import-form] button[type="submit"]'), "/import", navigates=True)
    expect(page.locator(".ml-callout")).to_contain_text("Cette page ne contient pas de recette lisible.")
    expect(page.locator('form.ml-form input[name="title"]')).to_have_value("Ratatouille de mamie")

    # 4. Scale the servings (in place).
    page.goto(crepes_url)
    settle(page)
    ings = page.locator("#ml-ings")
    with page.expect_response(lambda r: "/ingredients?s=5" in r.url):
        ings.locator('[data-servings-to="5"]').click()
    expect(page.locator("#ml-ings [data-servings-label]")).to_have_text("5 personnes")
    with page.expect_response(lambda r: "/ingredients?s=6" in r.url):
        page.locator('#ml-ings [data-servings-to="6"]').click()
    expect(page.locator("#ml-ings")).to_contain_text("375 g")
    expect(page.locator("#ml-ings")).to_contain_text("2 pincées")               # counted: rounded up (Meals 1.1.0)
    expect(page.locator("#ml-ings")).to_contain_text("75 cl")
    assert page.url.endswith("?s=6")
    assert "s=6" in page.locator('a[href*="/cook"]').get_attribute("href")
    shot(folder, "04-recipe-scaled-light-desktop", page)

    # 5. Cooking mode: one step at a time, the screen kept on when the browser allows it.
    with page.expect_navigation():
        page.locator('a[href*="/cook"]').click()
    settle(page)
    cook = page.locator("[data-cook]")
    expect(cook.locator(".ml-cook-step.is-current")).to_contain_text("Mélanger la farine")
    expect(cook.locator('[data-step="1"]')).to_be_hidden()
    expect(cook.locator("[data-wake]")).to_be_visible()
    assert cook.locator("[data-wake]").get_attribute("data-wake-state") in ("on", "off")
    cook.locator("[data-cook-next]").click()
    expect(cook.locator(".ml-cook-step.is-current")).to_contain_text("Ajouter les œufs")
    expect(cook.locator(".ml-cook-count").nth(1)).to_have_text("Étape 2 sur 4")
    page.keyboard.press("ArrowRight")
    page.keyboard.press("ArrowRight")
    expect(cook.locator(".ml-cook-step.is-current")).to_contain_text("Cuire les crêpes")
    expect(cook.locator("[data-cook-done]")).to_be_visible()
    page.keyboard.press("ArrowLeft")
    expect(cook.locator(".ml-cook-step.is-current")).to_contain_text("reposer")
    cook.locator(".ml-cook-ings-toggle summary").click()
    expect(cook.locator(".ml-cook-ings")).to_contain_text("375 g")
    cook.locator(".ml-cook-ings-toggle summary").click()
    shot(folder, "05-cook-light-desktop", page)

    # 6. The menu: "Ajouter au menu" from the recipe, then a drag and drop on the week.
    today = paris_today()
    page.goto(gratin_url)
    settle(page)
    page.locator('[data-dialog="ml-plan-dlg"]').click()
    dlg = page.locator("#ml-plan-dlg")
    expect(dlg).to_be_visible()
    dlg.locator('select[name="day"]').select_option(today.isoformat())
    dlg.locator('input[name="slot"][value="dinner"]').check()
    dlg.locator('input[name="servings"]').fill("4")
    submit_fetch(page, dlg.locator('button[type="submit"]'), "/plan")
    expect(page.locator(".o-toast").last).to_contain_text("Gratin dauphinois")
    j.go(APP + "/plan")
    cell = page.locator(f'.ml-cell[data-day="{today.isoformat()}"][data-slot="dinner"]')
    expect(cell).to_contain_text("Gratin dauphinois")
    expect(cell).to_contain_text("4 personnes")
    target_day = today + timedelta(days=1) if today.weekday() < 6 else today          # stays in this week
    target = page.locator(f'.ml-cell[data-day="{target_day.isoformat()}"][data-slot="lunch"]')
    source = page.locator(".ml-side-item", has_text="Crêpes de la Chandeleur")
    with page.expect_navigation():
        with page.expect_response(lambda r: r.url.endswith("/plan/set")):
            source.drag_to(target)
    settle(page)
    target = page.locator(f'.ml-cell[data-day="{target_day.isoformat()}"][data-slot="lunch"]')
    expect(target).to_contain_text("Crêpes de la Chandeleur")
    expect(page.locator(".o-toast").last).to_contain_text("Crêpes de la Chandeleur")
    # A free text with the "+" of an empty slot (the evening after the crêpes).
    add = page.locator(f'.ml-cell[data-day="{target_day.isoformat()}"][data-slot="dinner"] [data-add-meal]')
    if target_day != today:
        add.click()
        meal = page.locator("#ml-meal-dlg")
        expect(meal).to_be_visible()
        meal.locator('[data-quick-free="Restes"]').click()
        submit_fetch(page, meal.locator('button[type="submit"]'), "/plan/set", navigates=True)
        expect(page.locator(f'.ml-cell[data-day="{target_day.isoformat()}"][data-slot="dinner"]')).to_contain_text("Restes")
    shot(folder, "06-plan-light-desktop", page)

    # 7. The shopping list from the week, plus an item typed in.
    submit_fetch(page, page.locator('[data-action="week-to-list"]'), "/shopping/from-plan", navigates=True)
    expect(page).to_have_url(re.compile(APP + r"/shopping$"))
    expect(page.locator(".o-toast").last).to_contain_text("Ingrédients du menu ajoutés")
    add_form = page.locator("form.ml-shop-add")
    add_form.locator('input[name="text"]').fill("200 g de farine, 1 l de lait, une baguette")
    submit_fetch(page, add_form.locator('button[type="submit"]'), "/shopping/add", navigates=True)

    # 8. Merged and grouped by aisle: the crêpes for 4 (250 g) + 200 g of flour = 450 g; milk: 50 cl (crêpes) + 50 cl × 4/6
    #    (the gratin planned for 4 instead of 6) + 1 l = 1.83 l, written 1,8 l (Meals 1.1.0).
    farine = page.locator(".ml-item", has_text="farine")
    expect(farine).to_have_count(1)
    expect(farine).to_contain_text("450 g")
    lait = page.locator(".ml-item", has_text="lait")
    expect(lait).to_have_count(1)
    expect(lait).to_contain_text("1,8 l")
    order = page.locator(".ml-aisle").evaluate_all("els => els.map(e => e.getAttribute('data-aisle'))")
    assert order.index("produce") < order.index("bakery") < order.index("dairy") < order.index("baking") < order.index("spices"), order
    expect(page.locator('.ml-aisle[data-aisle="produce"] .ml-aisle-h')).to_contain_text("Fruits et légumes", ignore_case=True)
    expect(page.locator('.ml-aisle[data-aisle="produce"]')).to_contain_text("pommes de terre")
    expect(page.locator('.ml-aisle[data-aisle="bakery"]')).to_contain_text("baguette")
    expect(farine.locator(".ml-item-src")).to_contain_text("Crêpes de la Chandeleur")
    shot(folder, "07-shopping-light-desktop", page)

    # 9. Tick items; clear the ticked ones, then Undo.
    baguette = page.locator(".ml-item", has_text="baguette")
    with page.expect_response(lambda r: "/check" in r.url):
        baguette.locator(".ml-tick").click()
    expect(baguette).to_have_class(re.compile("is-checked"))
    page.reload()
    settle(page)
    expect(page.locator(".ml-item", has_text="baguette")).to_have_class(re.compile("is-checked"))
    submit_fetch(page, page.locator('[data-action="clear-checked"]'), "/shopping/clear-checked", navigates=True)
    expect(page.locator(".ml-item", has_text="baguette")).to_have_count(0)
    undo = toast_undo(page, "article coché retiré")
    with page.expect_navigation():
        with page.expect_response(lambda r: "/undo/" in r.url):
            undo.click()
    settle(page)
    expect(page.locator(".ml-item", has_text="baguette")).to_have_count(1)

    # 10. Send to Notes: a checklist note.
    send = page.locator('[data-action="to-notes"]')
    submit_fetch(page, send, "/shopping/to-notes")
    toast = page.locator(".o-toast", has_text="Liste envoyée vers Notes").last
    expect(toast).to_be_visible()
    link = toast.locator("a.o-toast-action").get_attribute("href")
    assert link.startswith("/apps/notes/n/")
    j.go(link)
    expect(page.locator("#nt-note")).to_contain_text("450 g de farine")
    expect(page.locator("#nt-note")).not_to_contain_text("Fruits et légumes")      # no aisle prefix (Meals 1.1.0)

    # 11. Today's card and the Calendar's "Repas" switch.
    j.go("/today")
    card = page.locator('[data-card="meals"]')
    expect(card).to_contain_text("Repas")
    expect(card).to_contain_text("Gratin dauphinois")
    shot(folder, "08-today-light-desktop", page)
    j.go(f"/apps/calendar/?view=week&d={today.isoformat()}")
    chip = page.locator("[data-meal]", has_text="Gratin dauphinois")
    expect(chip).to_be_visible()
    shot(folder, "09-calendar-light-desktop", page)
    switch = page.locator("[data-meals-switch]")
    with page.expect_navigation():
        switch.click()
    settle(page)
    expect(page.locator("[data-meal]", has_text="Gratin dauphinois")).to_have_count(0)
    with page.expect_navigation():
        page.locator("[data-meals-switch]").click()
    settle(page)
    expect(page.locator("[data-meal]", has_text="Gratin dauphinois")).to_be_visible()

    # 12. Download, copy the text, PDF, duplicate, delete and Undo.
    page.goto(gratin_url)
    settle(page)
    page.locator('[popovertarget="ml-recipe-menu"]').click()
    with page.expect_download() as dl:
        page.locator('[data-action="download"]').click()
    md = open(dl.value.path(), encoding="utf-8").read()
    assert dl.value.suggested_filename == "gratin-dauphinois.md" and md.startswith("# Gratin dauphinois\n") and "- 1,5 kg de pommes de terre" in md
    page.keyboard.press("Escape")
    page.locator('[popovertarget="ml-recipe-menu"]').click()
    page.locator("[data-copy-text]").click()
    expect(page.locator(".o-toast").last).to_contain_text("Texte de la recette copié.")
    copied = page.evaluate("navigator.clipboard.readText()")
    assert copied.startswith("Gratin dauphinois\nPour 6 personnes") and "- 2 gousses d'ail" in copied
    pdf_href = page.locator('[data-action="pdf"]').get_attribute("href")
    page.goto(j.url + pdf_href.replace("&go=1", ""))
    settle(page)
    expect(page.locator(".ml-printbar-hint")).to_contain_text("Enregistrer au format PDF")
    shot(folder, "10-print-light-desktop", page)
    page.emulate_media(media="print")
    expect(page.locator(".o-sidebar")).to_be_hidden()
    expect(page.locator(".ml-printbar")).to_be_hidden()
    expect(page.locator(".ml-sheet")).to_be_visible()
    pdf = page.pdf(format="A4")
    assert pdf[:5] == b"%PDF-" and len(pdf) > 20000
    (folder / "gratin-dauphinois.pdf").write_bytes(pdf)
    page.emulate_media(media="screen")
    # Duplicate, then Undo.
    page.goto(gratin_url)
    settle(page)
    page.locator('[popovertarget="ml-recipe-menu"]').click()
    submit_fetch(page, page.locator('[data-action="duplicate"]'), "/duplicate", navigates=True)
    expect(page.locator("h1.ml-title")).to_have_text("Gratin dauphinois (copie)")
    undo = toast_undo(page, "Recette dupliquée.")
    with page.expect_navigation():
        undo.click()
    settle(page)
    j.go(APP + "/")
    expect(page.locator(".ml-card", has_text="(copie)")).to_have_count(0)
    # Delete, then Undo.
    page.goto(crepes_url)
    settle(page)
    page.locator('[popovertarget="ml-recipe-menu"]').click()
    submit_fetch(page, page.locator('[data-action="delete"]'), "/delete", navigates=True)
    expect(page).to_have_url(re.compile(APP + "/$"))
    expect(page.locator(".ml-card", has_text="Crêpes de la Chandeleur")).to_have_count(0)
    undo = toast_undo(page, "Recette supprimée.")
    with page.expect_navigation():
        undo.click()
    settle(page)
    expect(page.locator(".ml-card", has_text="Crêpes de la Chandeleur")).to_have_count(1)
    shot(folder, "11-recipes-light-desktop", page)

    # 13. Léa, a second account, sees the same recipes and the same list.
    create_user(j, LEA[0], LEA[1], LEA[2])
    l_ctx, lea = login_as(j, LEA[0], LEA[2])
    lea.goto(j.url + APP + "/")
    expect(lea.locator(".o-empty-title")).to_have_text("Meals n'est pas sur votre page d'apps")
    ensure_added(lea, j.url, "meals")
    lea.goto(j.url + APP + "/")
    expect(lea.locator(".ml-card")).to_have_count(2)
    expect(lea.locator(".ml-card", has_text="Gratin dauphinois")).to_be_visible()
    lea.goto(j.url + APP + "/shopping")
    expect(lea.locator(".ml-item", has_text="farine")).to_contain_text("450 g")
    lea.goto(j.url + gratin_url.replace(j.url, ""))
    expect(lea.locator(".ml-hero-tags")).not_to_contain_text("Goûter")
    l_ctx.close()

    # 14. Screenshots: light and dark on the desktop, then the phone.
    pages = (("recipes", "/"), ("recipe", f"/r/{gratin_id}"), ("plan", "/plan"), ("shopping", "/shopping"), ("new", "/new"),
             ("settings", "/settings"))
    for theme in ("light", "dark"):
        j.go(APP + "/")                                                    # (the cooking mode covers the account menu)
        set_theme(page, theme)
        for name, path in pages:
            j.go(APP + path)
            shot(folder, f"20-{name}-{theme}-desktop", page)
        j.go(APP + f"/r/{gratin_id}/cook?s=6")
        expect(page.locator(".ml-cook-step.is-current")).to_be_visible()
        shot(folder, f"21-cook-{theme}-desktop", page)
    for theme in ("light", "dark"):
        j.go("/today")
        set_theme(page, theme)
        m_ctx = j.new_context(MOBILE, storage=j.context.storage_state(), scheme=theme, mobile=True)
        m = m_ctx.new_page()
        j.watch(m)
        for name, path in pages[:4]:
            m.goto(j.url + APP + path)
            shot(folder, f"30-{name}-{theme}-mobile", m)
        m.goto(j.url + APP + f"/r/{gratin_id}/cook")
        expect(m.locator(".ml-cook-step.is-current")).to_be_visible()
        box = m.locator(".ml-cook-text").first.bounding_box()
        assert box and box["width"] > 300
        shot(folder, f"31-cook-{theme}-mobile", m)
        m.goto(j.url + APP + f"/r/{gratin_id}")
        shot(folder, f"32-recipe-full-{theme}-mobile", m, full=True)
        assert m.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")      # no sideways scroll
        m_ctx.close()
    j.go("/today")
    set_theme(page, "light")
    # The refused import (400) and Léa's page before she added Meals (403) are expected answers, not errors of the page.
    expected = ("favicon", "status of 400 (Bad Request)", "status of 403 (Forbidden)")
    assert not [e for e in j.errors if not any(x in e for x in expected)], j.errors
