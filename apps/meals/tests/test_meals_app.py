"""Meals in a throw-away core: recipes (typed in, photo, tags, search, favourites, scaling), exports (Markdown, the
print page for PDF, share text), duplicate / delete / undo, the week's menu, the shopping list (merging, aisles, ticks,
"Vider les cochés", "Envoyer vers Notes"), the household sharing and the access checks, the SDK contributions, the
Calendar's public action, translations, the strict CSP, packaging and install / update / rollback."""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
from datetime import date, timedelta
from html import unescape

import pytest

from meals_kit import APP, APP_DIR, ROOT, VERSION, Meals, jpeg, ml  # noqa: F401
from oustal_sdk.testing import password_for


def monday(d=None):
    d = d or date.today()
    return d - timedelta(days=d.weekday())


def today_paris():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("Europe/Paris")).date()


# --- Pages, CSP, translations ------------------------------------------------------------------------------------------------------

def test_pages_render_without_inline_script_or_style(ml):
    rid = ml.recipe()
    paths = ["/", "/?q=crepes", "/new", "/new?mode=import", f"/r/{rid}", f"/r/{rid}?s=6", f"/r/{rid}/cook", f"/r/{rid}/print?pdf=1&go=1",
             f"/r/{rid}/edit", "/plan", f"/plan?add={date.today().isoformat()}|dinner", "/shopping", "/settings", "/ai"]
    for path in paths:
        r = ml.client.get(APP + path)
        assert r.status_code == 200, path
        html = r.text
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), path
        assert " style=" not in html and "<style" not in html, path
        assert not re.search(r"<[^>]+\son[a-z]+=", html), path
        csp = r.headers.get("content-security-policy", "")
        assert "'unsafe-inline'" not in csp and "script-src 'self'" in csp, path
    for name in ("meals.js", "meals.css"):
        assert ml.client.get(APP + f"/static/{VERSION}/{name}").status_code == 200
    css = (APP_DIR / "static" / "meals.css").read_text()
    assert "@media print" in css and ".o-sidebar" in css and "border-left" not in css     # print stylesheet; no left accent border


def test_translations_complete_and_english(ml):
    fr = json.loads((APP_DIR / "locales" / "fr.json").read_text())
    en = json.loads((APP_DIR / "locales" / "en.json").read_text())
    assert set(fr) == set(en)
    for k in fr:
        a, b = fr[k], en[k]
        assert type(a) is type(b), k
        if isinstance(a, list):                                  # Ask AI prompts (1.2.0): same count, same kinds
            assert len(a) == len(b) and [sorted(x) if isinstance(x, dict) else "s" for x in a] == \
                [sorted(y) if isinstance(y, dict) else "s" for y in b], k
            continue
        for x, y in ((a, b),) if isinstance(a, str) else ((a["one"], b["one"]), (a["other"], b["other"])):
            assert set(re.findall(r"{(\w+)}", x)) == set(re.findall(r"{(\w+)}", y)), k
    m = ml.mod("model")
    from_code = [f"meals.slot.{s}" for s in m.SLOTS] + [f"meals.aisle.{a}" for a in ml.mod("aisles").AISLES] + \
                [f"meals.import.err.{c}" for c in ("bad_address", "private", "too_large", "timeout", "http", "network")]
    for key in from_code:
        assert key in fr, key
    with ml.core.db.tx() as conn:
        conn.execute("UPDATE users SET lang = 'en' WHERE id = ?", (ml.user["id"],))
    page = ml.client.get(APP + "/").text
    assert "The household&#39;s recipes" in page and "New recipe" in page
    rid = ml.recipe()
    assert "4 servings" in ml.client.get(APP + f"/r/{rid}").text


def test_english_interface_keeps_english_lines(ml):
    """1.3.1: "300 g arborio rice" on an English page was written "300 g d'arborio rice"."""
    with ml.core.db.tx() as conn:
        conn.execute("UPDATE users SET lang = 'en' WHERE id = ?", (ml.user["id"],))
    rid = ml.recipe(title="Risotto", ingredients="300 g arborio rice\n1 l chicken stock\n300 g de riz arborio", servings=4)
    page = unescape(ml.client.get(APP + f"/r/{rid}").text)
    assert "arborio rice" in page and "d'arborio" not in page and "de chicken" not in page
    assert "de riz arborio" in page                                                      # a French line keeps its own "de"
    md = ml.client.get(APP + f"/r/{rid}/download.md").text
    assert "- 300 g arborio rice" in md and "- 1 l chicken stock" in md and "d'arborio" not in md
    assert ml.post(f"/r/{rid}/shopping", {}).status_code == 200
    texts = [i["text"] for g in ml.mod("model").grouped(ml.conn(), "en") for i in g["items"]]
    assert "300 g arborio rice" in texts, texts
    assert not any("d'arborio" in t or "de chicken" in t for t in texts), texts
    # The same lines on a French page: as before.
    with ml.core.db.tx() as conn:
        conn.execute("UPDATE users SET lang = 'fr' WHERE id = ?", (ml.user["id"],))
    page = unescape(ml.client.get(APP + f"/r/{rid}").text)
    assert "de riz arborio" in page


# --- Recipes ---------------------------------------------------------------------------------------------------------------------

def test_create_with_photo_tags_and_structured_ingredients(ml):
    files = {"photo": ("plat.jpg", jpeg(2400, 1600), "image/jpeg")}
    r = ml.post("/new", {"title": "Gratin dauphinois", "description": "Fondant.", "servings": "6", "prep_min": "20", "cook_min": "60",
                         "ingredients": "Pour le gratin :\n1,5 kg de pommes de terre\n50 cl de lait\n2 gousses d'ail\nsel",
                         "steps": "Préparation :\nÉplucher.\nCuisson :\n1. Cuire 1 h.", "new_tag": "Plat, Hiver",
                         "source_url": "https://example.org/gratin", "keywords": "four"}, files=files)
    assert r.status_code == 200 and r.json()["redirect"].startswith(APP + "/r/")
    rid = r.json()["id"]
    db = ml.conn()
    row = db.execute("SELECT * FROM recipes WHERE id = ?", (rid,)).fetchone()
    assert (row["servings"], row["prep_min"], row["cook_min"], row["total_min"]) == (6, 20, 60, 80)
    assert json.loads(row["steps"]) == [{"section": "Préparation", "text": "Éplucher."}, {"section": "Cuisson", "text": "Cuire 1 h."}]
    ings = db.execute("SELECT section, original, qty, unit, food, note FROM ingredients WHERE recipe_id = ? ORDER BY position", (rid,)).fetchall()
    assert [tuple(x) for x in ings] == [("Pour le gratin", "1,5 kg de pommes de terre", 1.5, "kg", "pommes de terre", ""),
                                        ("Pour le gratin", "50 cl de lait", 50, "cl", "lait", ""),
                                        ("Pour le gratin", "2 gousses d'ail", 2, "clove", "ail", ""), ("Pour le gratin", "sel", None, "", "sel", "")]
    photo = ml.client.get(APP + f"/r/{rid}/photo").content
    from PIL import Image
    import io
    with Image.open(io.BytesIO(photo)) as im:
        assert im.size == (1600, 1067) and not im.getexif()
    with ml.ctx() as ctx:
        names = {t.name for t in ctx.tags()}
    assert {"Plat", "Hiver"} <= names                                             # the core's tags, created for this person
    page = ml.client.get(APP + f"/r/{rid}").text
    assert "Pour le gratin" in page and "<strong class=\"ml-qty\">1,5 kg</strong>" in page and "1 h 20" in page
    assert "Plat" in page and "example.org/gratin" in page
    # Edit: the ingredients text comes back as typed, the photo can be removed.
    edit = ml.client.get(APP + f"/r/{rid}/edit").text
    assert "Pour le gratin :\n1,5 kg de pommes de terre" in unescape(edit) and "Préparation :\nÉplucher." in unescape(edit)
    r = ml.post(f"/r/{rid}/edit", {"title": "Gratin", "servings": "4", "ingredients": "1 kg de pommes de terre", "steps": "Cuire.",
                                   "remove_photo": "1"})
    assert r.json()["ok"] and ml.client.get(APP + f"/r/{rid}/photo").status_code == 404
    assert ml.conn().execute("SELECT COUNT(*) FROM ingredients WHERE recipe_id = ?", (rid,)).fetchone()[0] == 1


def test_create_refuses_no_title_and_bad_photo(ml):
    r = ml.post("/new", {"title": "  ", "ingredients": "x"})
    assert r.status_code == 400 and "titre" in r.json()["message"]
    r = ml.post("/new", {"title": "X"}, files={"photo": ("x.svg", b"<svg onload='alert(1)'/>", "image/svg+xml")})
    assert r.status_code == 400 and "photo" in r.json()["message"]
    assert ml.conn().execute("SELECT COUNT(*) FROM recipes").fetchone()[0] == 0
    r = ml.form("/new", {"title": "Sans JS", "ingredients": "1 œuf", "steps": "Cuire."})
    assert r.status_code == 303 and re.search(r"/apps/meals/r/\d+$", r.headers["location"])


def test_search_tags_and_favourites(ml):
    a = ml.recipe("Gratin de courgettes", "3 courgettes\n100 g de gruyère râpé")
    b = ml.recipe("Tarte aux pommes", "6 pommes\n1 pâte brisée")
    c = ml.recipe("Œufs cocotte", "4 œufs\n10 cl de crème")
    ml.post(f"/r/{b}/tags", {"new_tag": "Dessert"})
    def titles(q):
        return re.findall(r'class="ml-card-title">([^<]+)<', unescape(ml.client.get(APP + "/?" + q).text))
    assert titles("q=gratin") == ["Gratin de courgettes"]
    assert titles("q=courgette") == ["Gratin de courgettes"]                      # an ingredient, singular
    assert titles("q=oeufs") == ["Œufs cocotte"] and titles("q=ŒUF") == ["Œufs cocotte"]
    assert titles("q=dessert") == ["Tarte aux pommes"] and titles("q=%23dessert") == ["Tarte aux pommes"]   # a tag name
    assert titles("q=pomme+brisee") == ["Tarte aux pommes"] and titles("q=chocolat") == []
    with ml.ctx() as ctx:
        tag = next(t for t in ctx.tags() if t.name == "Dessert")
    assert titles(f"tag={tag.id}") == ["Tarte aux pommes"]
    ml.post(f"/r/{c}/favourite", {"on": "1"})
    assert titles("fav=1") == ["Œufs cocotte"]
    assert len(titles("")) == 3 and a


def test_scaling_on_the_page_and_the_partial(ml):
    rid = ml.recipe()
    page = unescape(ml.client.get(APP + f"/r/{rid}?s=6").text)
    assert "375 g" in page and "6 personnes" in page and "2 pincées" in page and "Quantités recalculées (recette pour 4)" in page
    part = unescape(ml.client.get(APP + f"/r/{rid}/ingredients?s=2").text)
    assert "<html" not in part and "125 g" in part and "2 personnes" in part and "25 cl" in part and "1 pincée" in part
    assert "o-appbar" not in part
    assert "s=6" in ml.client.get(APP + f"/r/{rid}?s=6").text                        # cook / print / download keep the servings
    cook = unescape(ml.client.get(APP + f"/r/{rid}/cook?s=8").text)
    assert "Étape 1 sur 2" in cook and "Étape 2 sur 2" in cook and "500 g" in cook and "data-wake" in cook


def test_markdown_print_page_and_share_text(ml):
    rid = ml.recipe("Crêpes à l'ancienne")
    r = ml.client.get(APP + f"/r/{rid}/download.md?s=8")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/markdown")
    assert 'filename="crepes-a-l-ancienne.md"' in r.headers["content-disposition"]
    assert r.text.startswith("# Crêpes à l'ancienne\n") and "- 500 g de farine" in r.text and "- 1 l de lait" in r.text and "2. Cuire." in r.text
    page = ml.client.get(APP + f"/r/{rid}/print?s=2&pdf=1&go=1").text
    assert "Enregistrer au format PDF" in unescape(page) and "data-print-now" in page and 'class="ml-sheet"' in page
    assert "125 g" in page and "ml-noprint" in page
    plain = ml.client.get(APP + f"/r/{rid}/text?s=4").text
    assert plain.startswith("Crêpes à l'ancienne\nPour 4 personnes") and "- 250 g de farine" in plain
    js = ml.client.get(APP + f"/r/{rid}/text", headers={"X-Requested-With": "fetch"}).json()
    assert js["title"] == "Crêpes à l'ancienne" and "1. Mélanger." in js["text"]
    script = (APP_DIR / "static" / "meals.js").read_text()
    assert "navigator.share" in script and "clipboard" in script and "wakeLock" in script and "window.print()" in script


def test_duplicate_delete_and_undo(ml):
    rid = ml.recipe()
    ml.post(f"/r/{rid}/tags", {"new_tag": "Goûter"})
    r = ml.post(f"/r/{rid}/duplicate")
    copy = r.json()["id"]
    assert copy != rid and r.json()["redirect"] == f"{APP}/r/{copy}" and r.json()["message"] == "Recette dupliquée."
    page = unescape(ml.client.get(APP + f"/r/{copy}").text)
    assert "Crêpes (copie)" in page and "250 g" in page and "Goûter" in page
    assert ml.client.post(r.json()["undo"], headers=ml.headers()).json()["ok"]
    assert ml.client.get(APP + f"/r/{copy}").status_code == 404
    # Delete with undo (page script) …
    r = ml.post(f"/r/{rid}/delete")
    assert r.json()["redirect"] == APP + "/" and r.json()["message"] == "Recette supprimée."
    assert ml.client.get(APP + f"/r/{rid}").status_code == 404 and "Crêpes" not in ml.client.get(APP + "/").text
    u = ml.client.post(r.json()["undo"], headers=ml.headers())
    assert u.json()["ok"] and ml.client.get(APP + f"/r/{rid}").status_code == 200
    assert ml.client.post(r.json()["undo"], headers=ml.headers()).status_code == 400          # once
    # … and without JavaScript: the list shows a banner with its Undo button.
    r = ml.form(f"/r/{rid}/delete")
    assert r.status_code == 303 and "undo=" in r.headers["location"]
    page = ml.client.get(r.headers["location"]).text
    action = re.search(r'class="ml-banner[^"]*".*?action="([^"]+)"', page, re.S).group(1)
    assert "Recette supprimée." in page
    r = ml.form(action.removeprefix(APP))
    assert r.status_code == 303 and ml.client.get(APP + f"/r/{rid}").status_code == 200
    # Deleted recipes are forgotten after 30 days.
    ml.post(f"/r/{rid}/delete")
    m = ml.mod("model")
    m.NOW = m.ts() + 31 * 86400
    try:
        with ml.ctx() as ctx:
            assert ml.core.host.loaded["meals"].spec.jobs[0].run(ctx) == 1
    finally:
        m.NOW = None
    assert ml.conn().execute("SELECT COUNT(*) FROM ingredients WHERE recipe_id = ?", (rid,)).fetchone()[0] == 0


# --- Menu ----------------------------------------------------------------------------------------------------------------------------

def test_week_menu_set_replace_move_clear_and_undo(ml):
    rid = ml.recipe("Gratin", servings=6)
    wk = monday(today_paris())
    tue, wed = (wk + timedelta(days=1)).isoformat(), (wk + timedelta(days=2)).isoformat()
    r = ml.post("/plan/set", {"day": tue, "slot": "dinner", "recipe_id": str(rid), "servings": "3"})
    assert r.json()["ok"] and "Gratin" in r.json()["message"] and r.json()["undo"]
    page = unescape(ml.client.get(APP + f"/plan?w={wk.isoformat()}").text)
    assert "Gratin" in page and "3 personnes" in page and "1 repas prévus sur 14" in page
    r2 = ml.post("/plan/set", {"day": tue, "slot": "dinner", "title": "Restes"})                     # replaces
    assert ml.conn().execute("SELECT title, recipe_id FROM plan WHERE day = ?", (tue,)).fetchone()[0] == "Restes"
    ml.client.post(r2.json()["undo"], headers=ml.headers())                                           # the gratin is back
    assert tuple(ml.conn().execute("SELECT recipe_id, servings FROM plan WHERE day = ?", (tue,)).fetchone()) == (rid, 3)
    r = ml.post("/plan/set", {"day": wed, "slot": "lunch", "from_day": tue, "from_slot": "dinner"})   # moved by drag and drop
    assert r.json()["message"] == "Repas déplacé."
    assert [tuple(x) for x in ml.conn().execute("SELECT day, slot FROM plan")] == [(wed, "lunch")]
    ml.client.post(r.json()["undo"], headers=ml.headers())
    assert [tuple(x) for x in ml.conn().execute("SELECT day, slot FROM plan")] == [(tue, "dinner")]
    r = ml.post("/plan/clear", {"day": tue, "slot": "dinner"})
    assert ml.conn().execute("SELECT COUNT(*) FROM plan").fetchone()[0] == 0
    ml.client.post(r.json()["undo"], headers=ml.headers())
    assert ml.conn().execute("SELECT COUNT(*) FROM plan").fetchone()[0] == 1
    # From the recipe: "Ajouter au menu".
    r = ml.post(f"/r/{rid}/plan", {"day": wed, "slot": "lunch", "servings": "2"})
    assert r.json()["ok"] and "Midi" in r.json()["message"]
    # Bad input.
    assert ml.post("/plan/set", {"day": "demain", "slot": "dinner", "title": "x"}).status_code == 400
    assert ml.post("/plan/set", {"day": tue, "slot": "brunch", "title": "x"}).status_code == 400
    assert ml.post("/plan/set", {"day": tue, "slot": "dinner"}).status_code == 400
    assert ml.post("/plan/set", {"day": tue, "slot": "dinner", "recipe_id": "999"}).status_code == 404
    # Without JavaScript, the "+" of an empty slot opens the dialog on the page.
    page = ml.client.get(APP + f"/plan?w={wk.isoformat()}&add={wed}|dinner").text
    assert re.search(r'<dialog id="ml-meal-dlg"[^>]* open', page) and f'value="{wed}"' in page


def test_meal_slots_are_set_for_the_household(ml):
    assert ml.post("/settings/slots", {"slots[]": ["breakfast", "dinner"]}).json()["ok"]
    page = unescape(ml.client.get(APP + "/plan").text)
    assert "Petit-déjeuner" in page and "Soir" in page and "Midi" not in re.sub(r"<option.*?</option>", "", page)
    assert "0 repas prévus sur 14" in page
    ml.post("/settings/slots", {"slots[]": []})                                          # nothing chosen: back to the default
    assert ml.mod("model").slots(ml.conn()) == ["lunch", "dinner"]


# --- Shopping list ---------------------------------------------------------------------------------------------------------------------

def items(ml):
    return [(r["food"], r["qty"], r["unit"], r["aisle"], r["checked"]) for r in ml.conn().execute("SELECT * FROM shopping ORDER BY id")]


def test_manual_items_merge_with_conversions(ml):
    ml.post("/shopping/add", {"text": "200 g de farine, 2 l de lait"})
    ml.post("/shopping/add", {"text": "200 g de farine\n50 cl de lait\n1 kg de farine"})
    ml.post("/shopping/add", {"text": "1 c. à soupe d'huile d'olive, 1 c. à café d'huile d'olive, 3 œufs, 2 oeufs, beurre, 100 g de beurre"})
    got = {(f, u): q for f, q, u, a, c in items(ml)}
    assert got[("farine", "kg")] == pytest.approx(1.4)                  # 200 g + 200 g + 1 kg
    assert got[("lait", "l")] == pytest.approx(2.5)                     # 2 l + 50 cl
    assert got[("huile d'olive", "tsp")] == 4                            # 1 tbsp + 1 tsp
    assert got[("œufs", "")] == 5
    assert ("beurre", "") in got and ("beurre", "g") in got              # no quantity and 100 g: two lines
    page = unescape(ml.client.get(APP + "/shopping").text)
    assert "1,4 kg" in page and "2,5 l" in page and "4 c. à café" in page


def test_aisles_order_and_remembered_moves(ml):
    ml.post("/shopping/add", {"text": "2 poireaux, 1 baguette, 6 œufs, 200 g de farine, tofu fumé, 500 g de pâtes"})
    data = ml.client.get(APP + "/shopping").text
    order = re.findall(r'data-aisle="([a-z]+)"', data)
    assert order == ["produce", "bakery", "dairy", "grocery", "baking", "other"]
    tofu = ml.conn().execute("SELECT id FROM shopping WHERE food = 'tofu fumé'").fetchone()[0]
    r = ml.post(f"/shopping/{tofu}/aisle", {"aisle": "dairy"})
    assert r.json()["ok"] and "Crèmerie" in r.json()["message"]
    ml.post("/shopping/add", {"text": "Tofu fumé bio"})                   # a later item of that food goes there too
    assert ml.conn().execute("SELECT aisle FROM shopping WHERE food = 'Tofu fumé bio'").fetchone()[0] == "dairy"
    assert ml.conn().execute("SELECT aisle FROM shopping WHERE food_key = 'tofu fume'").fetchone()[0] == "dairy"
    assert ml.post(f"/shopping/{tofu}/aisle", {"aisle": "nowhere"}).status_code == 400
    # The settings page: the household's line, a new one, removing one.
    page = ml.client.get(APP + "/settings").text
    assert "tofu fume" in page and "à vous" in page
    ml.post("/settings/aisles", {"food": "Pois gourmands", "aisle": "frozen"})
    assert ml.mod("aisles").lookup("pois gourmands", ml.mod("model").overrides(ml.conn())) == "frozen"
    ml.post("/settings/aisles/delete", {"key": "pois gourmand"})
    assert "pois gourmand" not in ml.mod("model").overrides(ml.conn())
    assert "pomme de terre" in ml.client.get(APP + "/settings?q=pomme").text


def test_recipes_and_week_to_the_list_scaled_to_servings(ml):
    crepes = ml.recipe("Crêpes", "250 g de farine\n4 œufs\n50 cl de lait", servings=4)
    gateau = ml.recipe("Gâteau", "200 g de farine\n3 œufs\n1 sachet de levure", servings=8)
    wk = monday(today_paris())
    ml.post("/plan/set", {"day": wk.isoformat(), "slot": "dinner", "recipe_id": str(crepes), "servings": "8"})   # doubled
    ml.post("/plan/set", {"day": (wk + timedelta(days=3)).isoformat(), "slot": "lunch", "recipe_id": str(gateau), "servings": "4"})  # halved
    ml.post("/plan/set", {"day": (wk + timedelta(days=4)).isoformat(), "slot": "dinner", "title": "Resto"})
    ml.post("/plan/set", {"day": (wk + timedelta(days=7)).isoformat(), "slot": "dinner", "recipe_id": str(crepes)})  # next week: not taken
    r = ml.post("/shopping/from-plan", {"w": wk.isoformat()})
    assert r.json()["ok"] and r.json()["undo"]
    got = {(f, u): q for f, q, u, a, c in items(ml)}
    # Eggs and sachets are counted: 3 eggs halved = 2 (not 1 ½), ½ sachet = 1 sachet.
    assert got == {("farine", "g"): 600, ("œufs", ""): 10, ("lait", "l"): 1, ("levure", "sachet"): 1}
    srcs = json.loads(ml.conn().execute("SELECT sources FROM shopping WHERE food = 'farine'").fetchone()[0])
    assert srcs == ["Crêpes", "Gâteau"]
    ml.client.post(r.json()["undo"], headers=ml.headers())
    assert items(ml) == []
    r = ml.post("/shopping/from-recipes", {"recipes[]": [str(crepes)], f"servings_{crepes}": "2"})
    assert {(f, u): q for f, q, u, a, c in items(ml)} == {("farine", "g"): 125, ("œufs", ""): 2, ("lait", "cl"): 25}
    r = ml.post(f"/r/{gateau}/shopping", {"servings": "8"})
    assert r.json()["message"] == "Ingrédients ajoutés aux courses."
    assert {(f, u): q for f, q, u, a, c in items(ml)}[("farine", "g")] == 325
    assert ml.post("/shopping/from-plan", {"w": (wk + timedelta(days=14)).isoformat()}).status_code == 400
    assert ml.post("/shopping/from-recipes", {}).status_code == 400


def test_tick_clear_ticked_delete_and_undo(ml):
    ml.post("/shopping/add", {"text": "lait, pain, beurre"})
    ids = {r["food"]: r["id"] for r in ml.conn().execute("SELECT id, food FROM shopping")}
    assert ml.post(f"/shopping/{ids['lait']}/check", {"checked": "1"}).json()["ok"]
    ml.post(f"/shopping/{ids['pain']}/check", {"checked": "1"})
    ml.post(f"/shopping/{ids['pain']}/check", {"checked": "0"})
    ml.post("/shopping/add", {"text": "1 l de lait"})                       # a ticked item is not merged into: a new line
    assert sum(1 for f, *_ in items(ml) if f == "lait") == 2
    page = ml.client.get(APP + "/shopping").text
    assert 'aria-checked="true"' in page and "1 coché" in unescape(page)
    r = ml.post("/shopping/clear-checked")
    assert r.json()["message"] == "1 article coché retiré." and len(items(ml)) == 3
    ml.client.post(r.json()["undo"], headers=ml.headers())
    assert len(items(ml)) == 4 and any(c for *_, c in items(ml))
    r = ml.post(f"/shopping/{ids['beurre']}/delete")
    assert len(items(ml)) == 3
    ml.client.post(r.json()["undo"], headers=ml.headers())
    assert len(items(ml)) == 4
    assert ml.post("/shopping/999/check", {"checked": "1"}).status_code == 404
    ml.post("/shopping/clear-checked")
    assert ml.post("/shopping/clear-checked").status_code == 400


def test_adding_the_week_twice_does_not_double_the_list(ml):
    crepes = ml.recipe("Crêpes", "250 g de farine\n4 œufs\n50 cl de lait", servings=4)
    soupe = ml.recipe("Soupe", "3 poireaux\n1 l de bouillon\n50 cl de lait", servings=4)
    wk = monday(today_paris())
    ml.post("/plan/set", {"day": wk.isoformat(), "slot": "dinner", "recipe_id": str(crepes), "servings": "4"})
    ml.post("/plan/set", {"day": (wk + timedelta(days=2)).isoformat(), "slot": "lunch", "recipe_id": str(soupe), "servings": "4"})
    ml.post("/shopping/add", {"text": "1 l de lait, pain"})                                 # typed in by hand first
    r1 = ml.post("/shopping/from-plan", {"w": wk.isoformat()})
    assert r1.json()["message"].startswith("Ingrédients du menu ajoutés")
    first = {(f, u): q for f, q, u, a, c in items(ml)}
    assert first == {("farine", "g"): 250, ("œufs", ""): 4, ("lait", "l"): 2, ("pain", ""): None, ("poireaux", ""): 3,
                     ("bouillon", "l"): 1}
    links = ml.conn().execute("SELECT week, day, slot, recipe_id FROM shopping_links ORDER BY id").fetchall()
    assert {tuple(x) for x in links} == {(wk.isoformat(), wk.isoformat(), "dinner", crepes),
                                         (wk.isoformat(), (wk + timedelta(days=2)).isoformat(), "lunch", soupe)}
    # Again: nothing changes.
    r2 = ml.post("/shopping/from-plan", {"w": wk.isoformat()})
    assert r2.json()["message"].startswith("La liste contient déjà les ingrédients du menu")
    assert {(f, u): q for f, q, u, a, c in items(ml)} == first and len(items(ml)) == 6
    # The crêpes for 8 now, the soup taken off the menu: the list follows, the hand-typed litre of milk stays.
    ml.post("/plan/set", {"day": wk.isoformat(), "slot": "dinner", "recipe_id": str(crepes), "servings": "8"})
    ml.post("/plan/clear", {"day": (wk + timedelta(days=2)).isoformat(), "slot": "lunch"})
    r3 = ml.post("/shopping/from-plan", {"w": wk.isoformat()})
    assert r3.json()["message"].startswith("Liste mise à jour avec le menu")
    third = {(f, u): q for f, q, u, a, c in items(ml)}
    assert third == {("farine", "g"): 500, ("œufs", ""): 8, ("lait", "l"): 2, ("pain", ""): None}
    # A ticked item (already bought) is left alone; a deleted one comes back.
    farine = ml.conn().execute("SELECT id FROM shopping WHERE food = 'farine'").fetchone()[0]
    oeufs = ml.conn().execute("SELECT id FROM shopping WHERE food = 'œufs'").fetchone()[0]
    ml.post(f"/shopping/{farine}/check", {"checked": "1"})
    ml.post(f"/shopping/{oeufs}/delete")
    ml.post("/plan/set", {"day": wk.isoformat(), "slot": "dinner", "recipe_id": str(crepes), "servings": "4"})
    r4 = ml.post("/shopping/from-plan", {"w": wk.isoformat()})
    fourth = {(f, u): q for f, q, u, a, c in items(ml)}
    assert fourth == {("farine", "g"): 500, ("œufs", ""): 4, ("lait", "l"): 1.5, ("pain", ""): None}
    # Undo puts the list back as it was before that last addition.
    ml.client.post(r4.json()["undo"], headers=ml.headers())
    assert {(f, u): q for f, q, u, a, c in items(ml)} == {("farine", "g"): 500, ("lait", "l"): 2, ("pain", ""): None}
    assert ml.conn().execute("SELECT COUNT(*) FROM shopping_links").fetchone()[0] == 2
    # The recipe is edited (cream first, no milk any more): the milk it had added goes (the hand-typed litre stays),
    # the cream comes; the flour already bought (ticked) stays and the flour still needed is a new line.
    ml.mod("model").update(ml.conn(), ml.user["id"], crepes, {**ml.mod("model").get(ml.conn(), crepes),
                                                           "ingredients": "20 cl de crème\n250 g de farine\n4 œufs"})
    ml.post("/shopping/from-plan", {"w": wk.isoformat()})
    assert sorted((f, q, u, c) for f, q, u, a, c in items(ml)) == [
        ("crème", 20, "cl", 0), ("farine", 250, "g", 0), ("farine", 500, "g", 1), ("lait", 1, "l", 0), ("pain", None, "", 0),
        ("œufs", 4, "", 0)]


def test_send_to_notes(tmp_path):
    m = Meals(tmp_path, apps=("notes",))
    try:
        m.post("/shopping/add", {"text": "2 poireaux, 200 g de farine, 6 œufs, pain"})
        pain = m.conn().execute("SELECT id FROM shopping WHERE food = 'pain'").fetchone()[0]
        m.post(f"/shopping/{pain}/check", {"checked": "1"})
        assert "Envoyer vers Notes" in m.client.get(APP + "/shopping").text
        r = m.post("/shopping/to-notes")
        d = r.json()
        assert d["ok"] and d["message"] == "Liste envoyée vers Notes (3 articles)." and d["link"].startswith("/apps/notes/n/")
        note = m.core.host.run_ai_action(m.row(), "notes__read_note", {"id": d["link"].rsplit("/", 1)[1]})
        texts = [i["text"] for i in note["items"]]
        assert texts == ["2 poireaux", "6 œufs", "200 g de farine"]               # in aisle order, no aisle prefix
        assert note["title"].startswith("Courses du ")
        nid = d["link"].rsplit("/", 1)[1]
        # Ticked in the shop, then the list changes and is sent again: the same note is updated, ticks kept.
        m.core.host.run_ai_action(m.row(), "notes__tick_items", {"id": nid, "items": ["2 poireaux"]})
        m.post("/shopping/add", {"text": "1 citron, 200 g de farine"})
        d2 = m.post("/shopping/to-notes").json()
        assert d2["ok"] and d2["link"] == d["link"] and d2["message"] == "Note de courses mise à jour dans Notes (4 articles)."
        note = m.core.host.run_ai_action(m.row(), "notes__read_note", {"id": nid})
        assert [(i["text"], i["ticked"]) for i in note["items"]] == [("1 citron", False), ("2 poireaux", True), ("6 œufs", False),
                                                                    ("400 g de farine", False)]
        found = m.core.host.run_ai_action(m.row(), "notes__find_notes", {"query": "Courses"})
        assert len([n for n in found["notes"] if n["title"].startswith("Courses du ")]) == 1
        # The note went to the trash: a new one is made, and kept for the next time.
        with m.core.host.context("notes", m.row()) as nctx:
            import importlib
            importlib.import_module(m.core.host.loaded["notes"].module_name + ".model").trash(nctx, nid)
        d3 = m.post("/shopping/to-notes").json()
        assert d3["ok"] and d3["link"] != d["link"] and d3["message"] == "Liste envoyée vers Notes (4 articles)."
        d4 = m.post("/shopping/to-notes").json()
        assert d4["link"] == d3["link"]
    finally:
        m.core.close()


def test_send_to_notes_needs_notes(ml):
    ml.post("/shopping/add", {"text": "pain"})
    assert "Envoyer vers Notes" not in ml.client.get(APP + "/shopping").text
    r = ml.post("/shopping/to-notes")
    assert r.status_code == 400 and "Notes" in r.json()["message"]


# --- Household sharing and access ---------------------------------------------------------------------------------------------------

def test_the_household_shares_recipes_menu_and_list(ml):
    claire, cc = ml.add_user("claire")
    rid = ml.recipe("Soupe de potiron", "1 potiron\n1 oignon")
    ml.post(f"/r/{rid}/favourite", {"on": "1"})
    ml.post(f"/r/{rid}/tags", {"new_tag": "Hiver"})
    ml.post("/shopping/add", {"text": "2 l de lait"})
    ml.post("/plan/set", {"day": today_paris().isoformat(), "slot": "dinner", "recipe_id": str(rid)})
    assert "Soupe de potiron" in unescape(cc.get(APP + "/").text)
    assert "2 l" in cc.get(APP + "/shopping").text and "Soupe de potiron" in unescape(cc.get(APP + "/plan").text)
    page = unescape(cc.get(APP + f"/r/{rid}").text)
    assert "Hiver" not in page and 'aria-pressed="false"' in page                   # tags and favourites stay personal
    # Claire changes the shared list and the recipe; Louis sees it.
    ml.post("/shopping/add", {"text": "50 cl de lait"}, client=cc)
    assert ml.conn().execute("SELECT qty, unit FROM shopping").fetchone()[:] == (2.5, "l")
    r = ml.post(f"/r/{rid}/edit", {"title": "Soupe de potiron rôti"}, client=cc)
    assert r.json()["ok"] and "Soupe de potiron rôti" in unescape(ml.client.get(APP + f"/r/{rid}").text)
    # Claire's undo token is hers: Louis cannot use it, nor the reverse.
    r = ml.post("/shopping/add", {"text": "pain"}, client=cc)
    assert ml.client.post(r.json()["undo"], headers=ml.headers()).status_code == 400
    assert cc.post(r.json()["undo"], headers=ml.headers(cc)).json()["ok"]


def test_an_account_without_meals_on_its_page_sees_nothing(ml):
    rid = ml.recipe("Recette secrète")
    ml.post("/shopping/add", {"text": "caviar"})
    paul, pc = ml.add_user("paul", add_app=False)
    for path in ("/", "/plan", "/shopping", "/settings", f"/r/{rid}", f"/r/{rid}/cook", f"/r/{rid}/print", f"/r/{rid}/edit", "/new", "/ai"):
        r = pc.get(APP + path)
        assert r.status_code == 403, path
        assert "Recette secrète" not in r.text and "caviar" not in r.text and "Meals n&#39;est pas sur votre page d&#39;apps" in r.text
    for path in (f"/r/{rid}/photo", f"/r/{rid}/download.md", f"/r/{rid}/text", f"/r/{rid}/ingredients"):
        assert pc.get(APP + path).status_code == 403, path
    h = ml.headers(pc)
    for path, data in ((f"/r/{rid}/delete", {}), (f"/r/{rid}/edit", {"title": "x"}), ("/shopping/add", {"text": "x"}), ("/new", {"title": "x"}),
                       ("/plan/set", {"day": "2026-12-01", "slot": "dinner", "title": "x"}), ("/shopping/clear-checked", {}),
                       ("/import", {"url": "https://x.example"}), (f"/r/{rid}/duplicate", {}), ("/settings/slots", {})):
        assert pc.post(APP + path, data=data, headers=h).status_code == 403, path
    assert pc.get("/api/palette?q=caviar").json()["sections"] == []
    assert "Recette secr" not in pc.get("/api/palette?q=recette secrete").text
    assert ml.conn().execute("SELECT COUNT(*) FROM recipes WHERE deleted_at IS NULL").fetchone()[0] == 1
    with pytest.raises(KeyError):
        ml.core.host.run_ai_action(ml.row(paul), "meals__find_recipes", {})
    # Once Paul adds Meals, he sees the household's recipes.
    with ml.core.db.tx() as conn:
        conn.execute("INSERT INTO user_apps(user_id, app_id, position) VALUES (?, 'meals', 0)", (paul["id"],))
    assert "Recette secrète" in unescape(pc.get(APP + "/").text)


def test_only_admins_allow_the_local_network(ml):
    claire, cc = ml.add_user("claire")
    assert ml.post("/settings/network", {"allow_private": "1"}, client=cc).status_code == 403
    assert "allow_private" not in cc.get(APP + "/settings").text and "allow_private" in ml.client.get(APP + "/settings").text


# --- SDK contributions ------------------------------------------------------------------------------------------------------------------

def test_today_card_morning_summary_recents_and_search(ml):
    from oustal import morning
    rid = ml.recipe("Dal de lentilles corail", "200 g de lentilles corail\n40 cl de lait de coco")
    today = today_paris()
    ml.post("/plan/set", {"day": today.isoformat(), "slot": "lunch", "title": "Restes"})
    ml.post("/plan/set", {"day": today.isoformat(), "slot": "dinner", "recipe_id": str(rid), "servings": "2"})
    cards = ml.client.get("/api/today/cards").json()
    card = next(c for c in cards["cards"] if c["key"] == "meals")
    assert card["title"] == "Repas" and [(l["text"], l["detail"]) for l in card["lines"]] == [("Restes", "Midi"), ("Dal de lentilles corail", "Soir")]
    assert card["lines"][1]["link"] == f"/apps/meals/r/{rid}?s=2"
    text = morning.compose(ml.core, ml.row())
    assert text and "Ce soir : Dal de lentilles corail" in text[0]
    # Nothing planned: an empty card, no summary bit.
    ml.post("/plan/clear", {"day": today.isoformat(), "slot": "dinner"})
    ml.post("/plan/clear", {"day": today.isoformat(), "slot": "lunch"})
    card = next(c for c in ml.client.get("/api/today/cards").json()["cards"] if c["key"] == "meals")
    assert card["lines"] == [] and card["empty"] == "Rien de prévu aujourd'hui."
    assert ml.core.host.call("meals", ml.row(), "day", lambda ctx: ml.core.host.loaded["meals"].spec.day(ctx)) is None
    # Recents and palette search.
    ml.client.get(APP + f"/r/{rid}")
    state, item = ml.core.host.resolve_recent(ml.row(), "meals", "recipe", str(rid))
    assert state == "ok" and item.title == "Dal de lentilles corail"
    found = ml.client.get("/api/palette?q=lentilles").json()
    assert any("Dal de lentilles" in r["title"] for s in found["sections"] for r in s["rows"])
    ml.post(f"/r/{rid}/delete")
    assert ml.core.host.resolve_recent(ml.row(), "meals", "recipe", str(rid))[0] != "ok"


def run_palette(ml, q):
    do = ml.client.get("/api/palette", params={"q": q}).json()["sections"][0]
    assert do["id"] == "do", (q, do)
    row = do["rows"][0]
    r = ml.client.post("/api/palette/run", json={"command": row["command"], "text": row.get("text", "")}, headers=ml.headers())
    assert r.status_code == 200, r.text
    return row, r.json()


def test_palette_commands_french_and_english(ml):
    rid = ml.recipe("Gratin dauphinois")
    row, res = run_palette(ml, "recette gratin")
    assert "Gratin dauphinois" in row["title"] and res["link"] == f"/apps/meals/r/{rid}"
    row, res = run_palette(ml, "recipe soupe")
    assert res["link"].startswith("/apps/meals/?q=soupe")
    row, res = run_palette(ml, "ajoute lait, 6 œufs et 200 g de beurre aux courses")
    assert row["title"] == "Ajouter aux courses : lait · 6 œufs · 200 g de beurre" and "3 articles" in res["message"]
    row, res = run_palette(ml, "add 2 lemons to the shopping list")
    assert "2 lemons" in row["title"] and res["link"] == "/apps/meals/shopping"
    row, res = run_palette(ml, "courses pain")
    assert sorted(f for f, *_ in items(ml)) == ["beurre", "lait", "lemons", "pain", "œufs"]
    row, res = run_palette(ml, "menu mardi soir gratin")
    assert "Gratin dauphinois" in row["title"] and "mardi" in row["title"] and "Soir" in row["title"]
    plan = ml.conn().execute("SELECT day, slot, recipe_id FROM plan").fetchall()
    assert len(plan) == 1 and plan[0]["slot"] == "dinner" and plan[0]["recipe_id"] == rid
    assert date.fromisoformat(plan[0]["day"]).weekday() == 1
    row, res = run_palette(ml, "menu demain midi restes")
    assert ml.conn().execute("SELECT title FROM plan WHERE slot = 'lunch'").fetchone()[0] == "restes"
    # "ajoute" alone is not Meals' (only "ajoute … aux courses" is).
    assert "meals:shopping" not in json.dumps(ml.client.get("/api/palette", params={"q": "ajoute du pain demain"}).json())


def test_ai_actions_with_undo(ml):
    rid = ml.recipe("Gratin de pâtes", "250 g de pâtes\n100 g de gruyère râpé", servings=4)
    ml.post(f"/r/{rid}/tags", {"new_tag": "Rapide"})
    assert {t["name"] for t in ml.core.host.ai_tools(ml.row())} >= {"meals__find_recipes", "meals__get_recipe", "meals__add_to_plan",
                                                                    "meals__add_to_shopping_list", "meals__week_menu", "meals__meals_between"}
    found = ml.run("find_recipes", query="gruyere")
    assert found["recipes"][0]["id"] == rid and found["recipes"][0]["tags"] == ["Rapide"]
    assert ml.run("find_recipes", tag="#rapide")["recipes"][0]["id"] == rid
    assert "note" in ml.run("find_recipes", tag="dessert")
    full = ml.run("get_recipe", id=rid)
    assert full["ingredients"] == ["250 g de pâtes", "100 g de gruyère râpé"] and full["link"] == f"/apps/meals/r/{rid}"
    assert "error" in ml.run("get_recipe", id=999)
    day = (today_paris() + timedelta(days=2)).isoformat()
    res = ml.run("add_to_plan", date=day, slot="dinner", recipe_id=rid, servings=2)
    assert res["planned"] == {"date": day, "slot": "dinner", "title": "Gratin de pâtes", "servings": 2}
    week = ml.run("week_menu", start=day)
    assert week["meals"][0]["title"] == "Gratin de pâtes"
    loaded = ml.core.host.loaded["meals"].spec
    undo = next(a for a in loaded.ai_actions if a.name == "add_to_plan").undo
    with ml.ctx() as ctx:
        undo(ctx, {}, res)
    assert ml.run("week_menu", start=day)["meals"] == []
    res = ml.run("add_to_shopping_list", items=["2 l de lait", "pain"], recipe_id=rid, servings=8)
    assert res["list"] == ["2 l de lait", "pain", "500 g de pâtes", "200 g de gruyère râpé"]
    with ml.ctx() as ctx:
        next(a for a in loaded.ai_actions if a.name == "add_to_shopping_list").undo(ctx, {}, res)
    assert items(ml) == []
    with pytest.raises(ValueError):
        ml.run("add_to_plan", date=day, slot="brunch", title="x")                 # the schema refuses it
    assert "error" in ml.run("add_to_shopping_list")
    # Ask AI's context.
    assert "Gratin de pâtes" in ml.core.host.ai_context(ml.row(), "meals", f"/r/{rid}")
    ml.post("/shopping/add", {"text": "pain"})
    assert "pain" in ml.core.host.ai_context(ml.row(), "meals", "/shopping")


def test_calendar_public_action(ml):
    rid = ml.recipe("Pot-au-feu", servings=6)
    d = date(2026, 12, 3)
    ml.post("/plan/set", {"day": d.isoformat(), "slot": "dinner", "recipe_id": str(rid), "servings": "4"})
    ml.post("/plan/set", {"day": d.isoformat(), "slot": "lunch", "title": "Resto"})
    ml.post("/plan/set", {"day": "2026-12-20", "slot": "dinner", "title": "Plus tard"})
    got = ml.run("meals_between", start="2026-12-01", end="2026-12-08")
    assert got == {"meals": [
        {"date": "2026-12-03", "slot": "lunch", "slot_label": "Midi", "time": "12:30", "title": "Resto", "recipe_id": None, "link": "/plan?w=2026-11-30"},
        {"date": "2026-12-03", "slot": "dinner", "slot_label": "Soir", "time": "19:30", "title": "Pot-au-feu", "recipe_id": rid, "link": f"/r/{rid}?s=4"}]}
    assert ml.run("meals_between", start="2026-12-08", end="2026-12-01") == {"meals": []}
    assert ml.run("meals_between", start="x", end="y") == {"meals": []}


# --- Packaging and the store ------------------------------------------------------------------------------------------------------

def tool(*args):
    return subprocess.run([sys.executable, str(ROOT / "tools" / "oustal_apps.py"), *map(str, args)], capture_output=True, text=True, cwd=ROOT)


def test_checks_and_packages(tmp_path):
    r = tool("check", APP_DIR)
    assert r.returncode == 0 and r.stdout.strip() == f"meals {VERSION}: ok (schema 2)", r.stdout + r.stderr
    r = tool("package", APP_DIR, "-o", tmp_path)
    assert r.returncode == 0, r.stderr
    with tarfile.open(tmp_path / f"meals-{VERSION}.tar.gz") as tar:
        names = tar.getnames()
    assert {"oustal-app.toml", "meals/__init__.py", "meals/ingredients.py", "meals/jsonld.py", "meals/fetch.py", "meals/images.py",
            "static/meals.js", "static/meals.css", "locales/fr.json", "locales/en.json", "migrations/0001_init.sql",
            "templates/recipe.html", "templates/print.html", "templates/cook.html"} <= set(names)
    assert not any(n.startswith("tests") for n in names)
    from oustal.appsys import manifest
    m = manifest.load(APP_DIR)
    assert m.libraries == ["PIL"] and m.compatible("1.11.0") and not m.compatible("1.10.0")    # 1.3.0: @container main


def bump(tmp_path, version):
    folder = tmp_path / f"meals-{version}"
    shutil.copytree(APP_DIR, folder, ignore=shutil.ignore_patterns("tests", "__pycache__"))
    toml = folder / "oustal-app.toml"
    toml.write_text(toml.read_text().replace(f'version = "{VERSION}"', f'version = "{version}"'))
    (folder / "migrations" / "0003_probe.sql").write_text("ALTER TABLE recipes ADD COLUMN probe TEXT NOT NULL DEFAULT '';\n")
    return folder


def test_install_update_rollback_from_a_local_registry(tmp_path):
    from fastapi.testclient import TestClient

    from oustal import accounts
    from oustal.appsys.store import publish_local
    from oustal.config import Config
    from oustal.main import create_app
    registry = tmp_path / "registry"
    publish_local(APP_DIR, registry)
    nxt = ".".join(VERSION.split(".")[:2] + [str(int(VERSION.split(".")[2]) + 1)])
    publish_local(bump(tmp_path, nxt), registry)
    app = create_app(Config.from_env(data=tmp_path / "data", store_dir=str(registry), reminders_loop=False, bootstrap_admin="admin:" + password_for("admin")))
    core = app.state.core
    core.sync_notifications = True
    try:
        with core.db.tx() as conn:
            admin = accounts.by_username(conn, "admin")
        client = TestClient(app)
        page = client.get("/auth/login")
        token = re.search(r'name="_csrf" value="([^"]+)"', page.text).group(1)
        client.post("/auth/login", data={"_csrf": token, "username": "admin", "password": password_for("admin")})
        h = {"X-CSRF-Token": re.search(r'<meta name="csrf" content="([^"]+)"', client.get("/account").text).group(1), "X-Requested-With": "fetch"}
        cat = core.store.catalogue(refresh=True)
        assert cat["meals"]["versions"] == [nxt, VERSION]
        assert core.store.install("meals", VERSION, actor=admin)["kind"] == "installed"
        with core.db.tx() as conn:
            conn.execute("INSERT OR IGNORE INTO user_apps(user_id, app_id, position) VALUES (?, 'meals', 0)", (admin["id"],))
        assert client.post(APP + "/new", data={"title": "Avant la mise à jour", "ingredients": "1 œuf"}, headers=h).status_code == 200
        r = core.store.install("meals", nxt, actor=admin)
        assert r["kind"] == "updated" and r["schema"]["from"] == 2 and r["schema"]["to"] == 3
        assert "Avant la mise à jour" in unescape(client.get(APP + "/").text)
        assert client.post(APP + "/new", data={"title": "Après", "ingredients": "1 œuf"}, headers=h).status_code == 200
        core.store.rollback("meals", actor=admin)
        page = unescape(client.get(APP + "/").text)
        assert "Avant la mise à jour" in page and "Après" not in page
        assert sqlite3.connect(core.host.db_path("meals")).execute("PRAGMA user_version").fetchone()[0] == 2
        core.store.remove("meals", actor=admin)
        assert client.get(APP + "/", follow_redirects=False).status_code == 404
        core.store.install("meals", VERSION, actor=admin)
        assert "Avant la mise à jour" in unescape(client.get(APP + "/").text)
    finally:
        core.close()
