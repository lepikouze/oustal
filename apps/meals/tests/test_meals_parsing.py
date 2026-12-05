"""Meals, pure functions: ingredient lines in French and English (a table of real-world lines), scaling and nice
fractions, merging with safe unit conversions, aisles, the schema.org Recipe of real-world shaped pages, the Markdown
export, the AI's line formats."""
from __future__ import annotations

import pytest

from meals_kit import fixture, pure

I = pure("ingredients")
A = pure("aisles")
J = pure("jsonld")

# line, quantity, second quantity, unit, food, note
LINES = [
    ("200 g de farine", 200, None, "g", "farine", ""),
    ("200g farine", 200, None, "g", "farine", ""),
    ("250 grammes de beurre", 250, None, "g", "beurre", ""),
    ("1,5 kg de bœuf", 1.5, None, "kg", "bœuf", ""),
    ("1 kg de pommes de terre", 1, None, "kg", "pommes de terre", ""),
    ("2 c. à soupe d'huile d'olive", 2, None, "tbsp", "huile d'olive", ""),
    ("3 cuillères à soupe de sucre", 3, None, "tbsp", "sucre", ""),
    ("1 c. à s. de miel", 1, None, "tbsp", "miel", ""),
    ("1 cs de vinaigre", 1, None, "tbsp", "vinaigre", ""),
    ("2 c.à.c de cannelle", 2, None, "tsp", "cannelle", ""),
    ("1 cuillère à café de sel", 1, None, "tsp", "sel", ""),
    ("1 cc de vanille", 1, None, "tsp", "vanille", ""),
    ("1 pincée de sel", 1, None, "pinch", "sel", ""),
    ("une pincée de muscade", 1, None, "pinch", "muscade", ""),
    ("3 œufs", 3, None, "", "œufs", ""),
    ("½ citron", 0.5, None, "", "citron", ""),
    ("1/2 l de lait", 0.5, None, "l", "lait", ""),
    ("un demi citron", 0.5, None, "", "citron", ""),
    ("2 gousses d'ail", 2, None, "clove", "ail", ""),
    ("10 cl de crème liquide", 10, None, "cl", "crème liquide", ""),
    ("1 l de lait", 1, None, "l", "lait", ""),
    ("2-3 tomates", 2, 3, "", "tomates", ""),
    ("2 à 3 tomates", 2, 3, "", "tomates", ""),
    ("4 oignons, émincés", 4, None, "", "oignons", "émincés"),
    ("200 g de farine (type 55)", 200, None, "g", "farine", "type 55"),
    ("1 boîte (400 g) de tomates concassées", 1, None, "can", "tomates concassées", "400 g"),
    ("1 sachet de levure chimique", 1, None, "sachet", "levure chimique", ""),
    ("1 botte de radis", 1, None, "bunch", "radis", ""),
    ("2 tranches de jambon", 2, None, "slice", "jambon", ""),
    ("un filet d'huile d'olive", 1, None, "drizzle", "huile d'olive", ""),
    ("2 filets de saumon", 2, None, "", "filets de saumon", ""),
    ("1 noix de beurre", 1, None, "knob", "beurre", ""),
    ("3 noix", 3, None, "", "noix", ""),
    ("50 g de noix", 50, None, "g", "noix", ""),
    ("1 douzaine d'œufs", 12, None, "", "œufs", ""),
    ("1 yaourt nature", 1, None, "", "yaourt nature", ""),
    ("sel et poivre", None, None, "", "sel et poivre", ""),
    ("Le jus d'un citron", None, None, "", "Le jus d'un citron", ""),
    ("l'huile pour la poêle", None, None, "", "l'huile pour la poêle", ""),
    ("Sel, poivre à volonté", None, None, "", "Sel, poivre", "à volonté"),
    ("- 2 carottes", 2, None, "", "carottes", ""),
    # English
    ("1 1/2 cups all-purpose flour, sifted", 1.5, None, "cup", "all-purpose flour", "sifted"),
    ("2½ cups milk", 2.5, None, "cup", "milk", ""),
    ("1/3 cup melted butter", 1 / 3, None, "cup", "melted butter", ""),
    ("2 tbsp olive oil", 2, None, "tbsp", "olive oil", ""),
    ("1 tbsp. soy sauce", 1, None, "tbsp", "soy sauce", ""),
    ("1 teaspoon vanilla extract", 1, None, "tsp", "vanilla extract", ""),
    ("2 cloves garlic, minced", 2, None, "clove", "garlic", "minced"),
    ("1 (14 oz) can diced tomatoes", 1, None, "can", "diced tomatoes", "14 oz"),
    ("1 cup (240 ml) milk", 1, None, "cup", "milk", "240 ml"),
    ("half a lemon", 0.5, None, "", "lemon", ""),
    ("3 large eggs", 3, None, "", "large eggs", ""),
    ("a pinch of salt", 1, None, "pinch", "salt", ""),
    ("Salt and pepper to taste", None, None, "", "Salt and pepper", "to taste"),
    ("a few sprigs of thyme", None, None, "", "a few sprigs of thyme", ""),
    ("8 oz cream cheese", 8, None, "oz", "cream cheese", ""),
    ("1 lb ground beef", 1, None, "lb", "ground beef", ""),
]


@pytest.mark.parametrize("line,qty,qty2,unit,food,note", LINES, ids=[x[0] for x in LINES])
def test_ingredient_lines(line, qty, qty2, unit, food, note):
    i = I.parse(line)
    assert (i.qty is None) == (qty is None), i
    if qty is not None:
        assert i.qty == pytest.approx(qty)
    assert i.qty2 == (pytest.approx(qty2) if qty2 is not None else None)
    assert (i.unit, i.food, i.note) == (unit, food, note)
    assert i.original == line.lstrip("- ")


def test_language_per_line_and_interface():
    # A short line with no marker says nothing either way: it follows the interface (1.3.1).
    rice = I.parse("300 g arborio rice")
    assert I.detect_lang("300 g arborio rice") == "" and (rice.qty, rice.unit, rice.food) == (300, "g", "arborio rice")
    assert I.line_text(rice, ui="en") == "300 g arborio rice" and I.food_text(rice, ui="en") == "arborio rice"
    assert "d'" not in I.line_text(I.parse("300 g arborio rice", lang="en"), ui="en")
    assert I.parse("300 g arborio rice", lang="en").lang == "en"
    assert I.line_text(I.parse("200 g farine"), ui="fr") == "200 g de farine"           # French page: as before
    # A French line stays French, as before, on a French page (and keeps its own "de" on an English one).
    riz = I.parse("300 g de riz arborio")
    assert riz.lang == "fr" and I.detect_lang(riz.original) == "fr" and riz.food == "riz arborio"
    assert I.line_text(riz, ui="fr") == I.line_text(riz) == "300 g de riz arborio"
    assert I.line_text(I.parse("2 c. à soupe d'huile d'olive"), ui="fr") == "2 c. à soupe d'huile d'olive"
    assert I.line_text(riz, ui="en") == "300 g de riz arborio"
    # A clearly English line stays English on a French page.
    garlic = I.parse("2 cloves garlic, minced")
    assert I.line_text(garlic, ui="fr") == I.line_text(garlic, ui="en") == "2 cloves garlic (minced)"
    # Stored rows from before (lang "fr" for every unmarked line) are written back in the interface's language.
    old = I.Ingredient("300 g arborio rice", 300, None, "g", "arborio rice", lang="fr")
    assert I.line_text(old, ui="en") == "300 g arborio rice" and I.line_text(old, ui="fr") == "300 g d'arborio rice"
    assert I.line_text(old) == "300 g d'arborio rice"                                    # no interface given: as stored


def test_original_kept_and_language_and_keys():
    assert I.parse("2 cloves garlic, minced").lang == "en"
    assert I.parse("2 gousses d'ail").lang == "fr"
    assert I.food_key("Œufs") == I.food_key("oeuf") == "oeuf"
    assert I.food_key("Pommes de terre") == "pomme de terre"
    assert I.food_key("poireaux") == "poireau" and I.food_key("tomatoes") == "tomato"
    lines = I.parse_lines("Pour la pâte :\n200 g de farine\n\n1 œuf\nPour la garniture :\n3 pommes")
    assert [(x.section, x.food) for x in lines] == [("Pour la pâte", "farine"), ("Pour la pâte", "œuf"), ("Pour la garniture", "pommes")]


def test_written_back_in_the_lines_language():
    assert I.line_text(I.parse("2 c. à soupe d'huile d'olive")) == "2 c. à soupe d'huile d'olive"
    assert I.line_text(I.parse("200 g de farine")) == "200 g de farine"
    assert I.line_text(I.parse("2 gousses d'ail")) == "2 gousses d'ail"
    assert I.line_text(I.parse("1 gousse d'ail").scaled(2)) == "2 gousses d'ail"           # the unit agrees
    assert I.line_text(I.parse("2 cloves garlic, minced").scaled(2)) == "4 cloves garlic (minced)"
    assert I.line_text(I.parse("1 1/2 cups flour").scaled(2)) == "3 cups flour"
    assert I.line_text(I.parse("1 pincée de sel").scaled(3)) == "3 pincées de sel"


@pytest.mark.parametrize("q,unit,text", [
    (1.5, "", "1 ½"), (0.5, "", "½"), (1 / 3, "", "⅓"), (2 / 3, "", "⅔"), (0.25, "", "¼"), (0.75, "", "¾"), (2.25, "", "2 ¼"),
    (0.125, "", "⅛"), (1.97, "", "2"), (0.4, "", "0,4"), (24.4, "", "24"), (3, "tbsp", "3"), (1.5, "tsp", "1 ½"),
    (333.33, "g", "335"), (166.67, "g", "165"), (12.4, "g", "12"), (2.5, "g", "2,5"), (1.25, "kg", "1,25"), (0.333, "l", "0,33"),
    (37.5, "cl", "38"), (0, "", "0"),
])
def test_nice_numbers(q, unit, text):
    assert I.nice_number(q, unit, "fr") == text
    assert I.nice_number(0.4, "", "en") == "0.4"


def test_scaling_a_recipe_for_more_or_fewer():
    base = [I.parse(x) for x in ("250 g de farine", "4 œufs", "50 cl de lait", "1 pincée de sel", "2 à 3 pommes", "sel")]
    six = [i.scaled(6 / 4) for i in base]
    assert [I.qty_text(i) for i in six] == ["375 g", "6", "75 cl", "2 pincées", "3 à 5", ""]
    three = [I.qty_text(i.scaled(3 / 4)) for i in base]
    assert three == ["190 g", "3", "38 cl", "1 pincée", "2 à 3", ""]
    big = [I.line_text(i.scaled(4)) for i in base]
    assert big[0] == "1 kg de farine" and big[2] == "2 l de lait"                     # past 1 kg / 1 l: kg and l
    assert I.qty_text(I.parse("1 boîte de thon").scaled(2)) == "2 boîtes"


def test_merging_quantities_with_safe_conversions():
    add = I.add_quantities
    assert add(200, "g", 200, "g") == (400, "g")
    assert add(1, "kg", 500, "g") == (1.5, "kg")
    assert add(600, "g", 600, "g") == (1200, "g")
    assert add(600, "g", 0.5, "kg") == (1.1, "kg")
    assert add(50, "cl", 25, "cl") == (75, "cl")
    assert add(50, "cl", 1, "l") == (1.5, "l")
    assert add(20, "cl", 100, "ml") == (300, "ml")
    assert add(1, "tbsp", 1, "tsp") == (4, "tsp")
    assert add(1, "tbsp", 3, "tsp") == (2, "tbsp")
    assert add(None, "", None, "") == (None, "")
    assert add(2, "", 3, "") == (5, "")
    assert add(1, "pinch", 1, "pinch") == (2, "pinch")
    assert add(200, "g", 2, "") is None                      # 200 g of butter and 2 butters: separate lines
    assert add(100, "g", 10, "cl") is None                   # mass and volume never mix
    assert add(1, "tbsp", 15, "ml") is None                  # spoons and millilitres stay apart
    assert add(1, "cup", 100, "ml") is None
    assert add(None, "", 2, "") is None


def test_aisles_table_and_overrides():
    cases = {"Pommes de terre": "produce", "tomates concassées": "grocery", "200 g de farine": "baking", "farine": "baking",
             "huile d'olive vierge extra": "grocery", "œufs": "dairy", "crème fraîche épaisse": "dairy", "filets de saumon": "meat",
             "lardons fumés": "meat", "sel": "spices", "persil plat": "produce", "baguette": "bakery", "lait de coco": "grocery",
             "lait": "dairy", "eggs": "dairy", "olive oil": "grocery", "papier cuisson": "household", "jus d'orange": "drinks",
             "quinoa": "grocery", "tofu fumé": "other", "Citron vert": "produce", "chocolat noir": "baking", "thym": "spices",
             "thym frais": "produce"}
    for food, aisle in cases.items():
        assert A.lookup(food) == aisle, food
    assert A.lookup("tofu fumé", {"tofu": "dairy"}) == "dairy"            # the household's line, by a known part
    assert A.lookup("farine", {"farine": "grocery"}) == "grocery"         # the household's line wins
    rows = A.table_rows({"tofu": "dairy"})
    assert len(rows) > 300 and next(r for r in rows if r["key"] == "tofu")["own"]
    assert [r["aisle"] for r in rows] == sorted((r["aisle"] for r in rows), key=A.AISLES.index)


# --- schema.org Recipe (JSON-LD) ------------------------------------------------------------------------------------------

def test_marmiton_like_page():
    r = J.extract(fixture("marmiton.html").decode(), "https://www.marmiton.example/recettes/gratin.aspx")
    assert r["title"] == "Gratin dauphinois & crème"
    assert r["servings"] == 6 and r["yield_text"] == "6 personnes"
    assert (r["prep_min"], r["cook_min"], r["total_min"]) == (20, 60, 80)
    assert r["ingredients"][0] == "1,5 kg de pommes de terre" and len(r["ingredients"]) == 8
    assert [s["text"] for s in r["steps"]][1] == "Éplucher les pommes de terre et les couper en rondelles fines."
    assert len(r["steps"]) == 4 and all(s["section"] == "" for s in r["steps"])
    assert r["image"] == "https://assets.marmiton.example/recipes/gratin-800.jpg"
    assert r["keywords"] == "Plat principal, Française, gratin, pommes de terre, facile"
    assert r["description"].startswith("Le vrai gratin")


# --- 1.2.0: lines as recipe sites write them ----------------------------------------------------------------------------

# a site's line, the line kept, the line shown
SITE_LINES = [
    ("4 Endive(s)", "4 endive", "4 endives"),                                       # cuisineaz: was "4 Endives s"
    ("4 endive(s)", "4 endive", "4 endives"),
    ("6 Chou(x) de Bruxelles", "6 chou de Bruxelles", "6 choux de Bruxelles"),
    ("2 Oignon(s) rouge(s)", "2 oignon rouge", "2 oignons rouges"),
    ("3 Tomate(s) bien mûre(s)", "3 tomate bien mûre", "3 tomates bien mûres"),
    ("2 Tomate(es)", "2 tomate", "2 tomates"),
    ("200 g de Comté râpé(e)", "200 g de comté râpé", "200 g de comté râpé"),
    ("100 g de Roquefort", "100 g de roquefort", "100 g de roquefort"),
    ("2 c. à soupe d'Huile de noix", "2 c. à soupe d'huile de noix", "2 c. à soupe d'huile de noix"),
    ("50 g de Cerneaux de noix", "50 g de cerneaux de noix", "50 g de cerneaux de noix"),
    ("1 Gousse(s) d'ail", "1 gousse d'ail", "1 gousse d'ail"),
    ("1 c. à café de Moutarde de Dijon", "1 c. à café de moutarde de Dijon", "1 c. à café de moutarde de Dijon"),
    ("1 pincée de Piment d'Espelette", "1 pincée de piment d'Espelette", "1 pincée de piment d'Espelette"),
    ("2 Saucisse(s) de Toulouse", "2 saucisse de Toulouse", "2 saucisses de Toulouse"),
    ("2 c. à soupe de Maïzena", "2 c. à soupe de Maïzena", "2 c. à soupe de Maïzena"),         # a brand
    ("1 pot de Nutella®", "1 pot de Nutella®", "1 pot de Nutella®"),
    ("1 paquet de Petit Beurre LU", "1 paquet de Petit Beurre LU", "1 paquet de Petit Beurre LU"),
    ("3 Pommes De Terre", "3 pommes de terre", "3 pommes de terre"),
    ("Sel", "sel", "sel"),
    ("Poivre du moulin", "poivre du moulin", "poivre du moulin"),
    ("Pour la vinaigrette :", "Pour la vinaigrette :", "Pour la vinaigrette :"),     # a section keeps its capital
    ("2 cups All-Purpose Flour", "2 cups all-purpose flour", "2 cups all-purpose flour"),
    ("1 tbsp Worcestershire Sauce", "1 tbsp Worcestershire sauce", "1 tbsp Worcestershire sauce"),
]


@pytest.mark.parametrize("line,kept,shown", SITE_LINES, ids=[x[0] for x in SITE_LINES])
def test_site_lines_lose_plural_marks_and_capitals(line, kept, shown):
    assert I.site_line(line) == kept
    i = I.parse(kept)
    assert I.line_text(i) == shown and "(" not in i.note and i.note in ("",)


def test_plural_marks_are_never_a_note():
    for line, food in (("4 endive(s)", "endive"), ("2 noix(x)", "noix"), ("3 carotte(s), râpée(s)", "carotte")):
        i = I.parse(line)
        assert i.food == food and i.note in ("", "râpée"), (line, i)
    assert I.parse("2 oignons (rouges)").note == "rouges"                        # a real parenthesis stays a note


def test_cuisineaz_like_page():
    r = J.extract(fixture("cuisineaz.html").decode(), "https://www.cuisineaz.example/recettes/salade-endives.aspx")
    assert r["title"] == "Salade d'endives au roquefort et aux noix" and r["servings"] == 4
    assert r["ingredients"] == ["4 endive", "100 g de roquefort", "50 g de cerneaux de noix", "2 c. à soupe d'huile de noix",
                                "1 c. à soupe de vinaigre de vin", "1 c. à café de moutarde de Dijon", "1 gousse d'ail", "sel", "poivre"]
    shown = [I.line_text(I.parse(x)) for x in r["ingredients"]]
    assert shown[0] == "4 endives" and "s" not in [I.parse(x).note for x in r["ingredients"]]


def test_750g_like_page_with_graph_and_sections():
    r = J.extract(fixture("g750.html").decode(), "https://www.750g.example/tarte")
    assert r["title"] == "Tarte aux pommes à l’ancienne"
    assert r["servings"] == 8 and r["yield_text"] == "8 parts"
    assert r["total_min"] == 65 and r["prep_min"] is None
    assert r["image"] == "https://www.750g.example/images/tarte.jpg"
    assert [s["section"] for s in r["steps"]] == ["La compote"] * 2 + ["La tarte"] * 3
    assert r["steps"][2]["text"] == "Étaler la pâte dans le moule, garnir de compote."
    assert "Pour la compote :" in r["ingredients"]


def test_english_site_list_with_text_instructions_and_relative_image():
    r = J.extract(fixture("english.html").decode(), "https://cooking.example.com/recipes/banana-bread/")
    assert r["title"] == "Classic Banana Bread" and r["servings"] == 8 and r["yield_text"] == "Serves 8 (1 loaf)"
    assert r["image"] == "https://cooking.example.com/photos/banana-bread.webp"
    assert [s["text"] for s in r["steps"]][0] == "Preheat the oven to 350°F (175°C)." and len(r["steps"]) == 4
    assert r["total_min"] == 75
    parsed = [I.parse(x) for x in r["ingredients"]]
    assert (parsed[1].qty, parsed[1].unit, parsed[1].food) == (pytest.approx(1 / 3), "cup", "melted butter")


def test_missing_fields_comment_wrapper_and_trailing_commas():
    r = J.extract(fixture("minimal.html").decode(), "https://x.example/soupe")
    assert r["title"] == "Soupe express" and r["servings"] is None and r["steps"] == [] and r["image"] == ""
    assert r["ingredients"] == ["1 brique de bouillon de légumes", "200 g de vermicelles"]
    assert r["prep_min"] is None and r["total_min"] is None


def test_page_without_recipe_data():
    page = fixture("norecipe.html").decode()
    assert J.extract(page, "https://blog.example/ratatouille") is None
    assert J.page_title(page) == "Ratatouille de ma grand-mère"
    assert J.extract("<html><title>Rien</title></html>") is None and J.page_title("<html><title>Rien</title></html>") == "Rien"


@pytest.mark.parametrize("value,minutes", [("PT1H30M", 90), ("PT20M", 20), ("P0DT0H15M", 15), ("PT90M", 90), ("PT0.5H", 30),
                                           ("PT1H", 60), ("1 h 30", 90), ("20 min", 20), ("", None), ("PT0S", None), (None, None), (45, 45)])
def test_iso_durations(value, minutes):
    assert J.duration(value) == minutes


@pytest.mark.parametrize("value,n", [(4, 4), ("4", 4), ("4 personnes", 4), (["4", "4 servings"], 4), ("6-8", 6), ("", None), (None, None),
                                     ("Pour 2 gourmands", 2)])
def test_yields(value, n):
    assert J.servings(value)[0] == n


def test_howto_text_with_html_and_numbers():
    steps = J._steps("<ol><li>Couper.</li></ol>1. Mélanger<br>2. Cuire")
    assert [s["text"] for s in steps] == ["Couper. 1. Mélanger", "Cuire"] or [s["text"] for s in steps][-1] == "Cuire"
    steps = J._steps([{"@type": "HowToStep", "text": "Un"}, "Deux", {"@type": "HowToStep", "name": "Trois"}])
    assert [s["text"] for s in steps] == ["Un", "Deux", "Trois"]
    steps = J._steps({"@type": "ItemList", "itemListElement": [{"@type": "HowToStep", "text": "A"}, {"@type": "HowToStep", "text": "B"}]})
    assert [s["text"] for s in steps] == ["A", "B"]


# --- Markdown and the AI's formats ---------------------------------------------------------------------------------------------

def test_markdown_export():
    E = pure("export")
    recipe = {"title": "Crêpes *fines*", "description": "Pour le goûter.", "servings": 4, "prep_min": 10, "cook_min": 20, "total_min": 30,
              "ingredients": I.parse_lines("250 g de farine\n4 œufs\nPour servir :\n1 pincée de sucre"),
              "steps": [{"section": "", "text": "Mélanger."}, {"section": "Cuisson", "text": "Cuire."}], "notes": "Bon appétit",
              "source_url": "https://ex.example/crepes"}
    md = E.markdown(recipe, 8, "fr")
    assert md.startswith("# Crêpes \\*fines\\*\n")
    assert "- Pour 8 personnes" in md and "- Préparation : 10 min" in md and "- Total : 30 min" in md
    assert "- 500 g de farine" in md and "- 8 œufs" in md and "### Pour servir" in md and "- 2 pincées de sucre" in md
    assert "1. Mélanger." in md and "### Cuisson" in md and "1. Cuire." in md and "Source : <https://ex.example/crepes>" in md
    en = E.markdown(recipe, None, "en")
    assert "- Serves 4" in en and "## Ingredients" in en and "Source: <https://ex.example/crepes>" in en
    text = E.plain(recipe, 2, "fr")
    assert text.startswith("Crêpes *fines*\nPour 2 personnes") and "- 125 g de farine" in text and "2. Cuire." in text
    assert E.filename("Crêpes à l'ancienne !", "md") == "crepes-a-l-ancienne.md"


# --- 1.1.0: countable quantities rounded up, sensible precision, agreement ------------------------------------------------

@pytest.mark.parametrize("line,factor,text", [
    ("1 gousse d'ail", 4 / 3, "2 gousses d'ail"),            # 1 ⅓ clove → 2 cloves
    ("2 gousses d'ail", 1 / 4, "1 gousse d'ail"),            # ½ → 1
    ("4 œufs", 1 / 4, "1 œuf"),
    ("4 œufs", 6 / 4, "6 œufs"),
    ("3 œufs", 1 / 2, "2 œufs"),                             # never 1 ½ egg
    ("1 pincée de sel", 1.5, "2 pincées de sel"),
    ("1 pincée de sel", 0.25, "1 pincée de sel"),
    ("4 tranches de jambon", 0.6, "3 tranches de jambon"),   # 2.4 → 3
    ("1 botte de radis", 1.4, "2 bottes de radis"),
    ("1 sachet de levure", 0.5, "1 sachet de levure"),
    ("1 boîte de thon", 2.2, "3 boîtes de thon"),
    ("2 pièces de bœuf", 1.2, "3 pièces de bœuf"),
    ("½ citron", 1, "½ citron"),                             # not scaled: as written
    ("½ citron", 0.5, "½ citron"),                           # ¼ lemon → ½
    ("1 citron", 1.3, "1 ½ citron"),                         # halves below 2…
    ("2 oignons", 1.3, "3 oignons"),                         # …whole ones from 2 on (2.6 → 3)
    ("2 à 3 pommes", 0.75, "2 à 3 pommes"),
    ("1 1/2 cups flour", 1, "1 ½ cups flour"),               # measures keep their fractions
    ("2 c. à soupe d'huile", 1 / 3, "⅔ c. à soupe d'huile"),
    ("3 eggs", 1 / 3, "1 egg"),
    ("2 cloves garlic", 2 / 3, "2 cloves garlic"),           # 1 ⅓ → 2
])
def test_countable_quantities_round_up(line, factor, text):
    assert I.line_text(I.parse(line).scaled(factor)) == text


@pytest.mark.parametrize("line,factor,text", [
    ("1 l de lait", 1.83, "1,8 l de lait"),                  # 1.83 l → 1,8 l
    ("50 cl de lait", 2.2, "1,1 l de lait"),                 # 110 cl → 1,1 l
    ("1,5 l d'eau", 1, "1,5 l d'eau"),
    ("1,25 kg de farine", 1, "1,25 kg de farine"),           # quarters stay
    ("100 g de beurre", 1.83, "185 g de beurre"),            # 183 g → 185 g
    ("600 g de farine", 2, "1,2 kg de farine"),              # big values in the bigger unit
    ("1 kg de pommes de terre", 1.83, "1,8 kg de pommes de terre"),
    ("1 l de bouillon", 1 / 3, "335 ml de bouillon"),        # 0,33 l → 335 ml
    ("1 l de bouillon", 0.5, "0,5 l de bouillon"),
    ("12 g de sel", 1.5, "18 g de sel"),
    ("5 g de levure", 0.5, "2,5 g de levure"),
    ("2 cups milk", 1, "2 cups milk"),
])
def test_liquids_and_weights_sensible_precision(line, factor, text):
    assert I.line_text(I.parse(line).scaled(factor)) == text


def test_display_unit_and_merging_counts():
    assert I.display_unit(1830, None, "ml") == (pytest.approx(1.83), None, "l")
    assert I.display_unit(150, None, "cl") == (pytest.approx(1.5), None, "l")
    assert I.display_unit(0.5, None, "l") == (0.5, None, "l")
    assert I.qty_text(I.Ingredient("", 1.8333, None, "l", "lait")) == "1,8 l"
    assert I.add_quantities(4 / 3, "clove", 1, "clove") == (3, "clove")          # merged counts rounded up too
    assert I.add_quantities(50, "cl", 100 / 3, "cl") == (pytest.approx(83.33, 0.01), "cl")


@pytest.mark.parametrize("food,plural,lang,text", [
    ("œuf", True, "fr", "œufs"), ("œufs", False, "fr", "œuf"),
    ("pommes de terre", False, "fr", "pomme de terre"), ("pomme de terre", True, "fr", "pommes de terre"),
    ("oignon rouge", True, "fr", "oignons rouges"), ("jaunes d'œufs", False, "fr", "jaune d'œufs"),
    ("jaune d’œuf", True, "fr", "jaunes d’œuf"),
    ("poireau", True, "fr", "poireaux"), ("poireaux", False, "fr", "poireau"),
    ("chou", True, "fr", "choux"), ("choux", False, "fr", "chou"), ("chou-fleur", True, "fr", "choux-fleurs"),
    ("radis", False, "fr", "radis"), ("ananas", True, "fr", "ananas"), ("noix", False, "fr", "noix"),
    ("gros oignons", False, "fr", "gros oignon"), ("petits pois", False, "fr", "petit pois"),
    ("bocal", True, "fr", "bocaux"), ("citron vert", True, "fr", "citrons verts"), ("Tomates", False, "fr", "Tomate"),
    ("egg", True, "en", "eggs"), ("eggs", False, "en", "egg"), ("red onion", True, "en", "red onions"),
    ("tomato", True, "en", "tomatoes"), ("tomatoes", False, "en", "tomato"), ("potatoes", False, "en", "potato"),
    ("cherry", True, "en", "cherries"), ("cherries", False, "en", "cherry"), ("leaf of basil", True, "en", "leaves of basil"),
    ("radish", True, "en", "radishes"), ("asparagus", False, "en", "asparagus"), ("peach", True, "en", "peaches"),
])
def test_food_agreement(food, plural, lang, text):
    assert I.agree(food, plural, lang) == text


def test_agreement_in_lines_and_units():
    assert I.line_text(I.Ingredient("", 1, None, "", "œufs", lang="fr")) == "1 œuf"
    assert I.line_text(I.Ingredient("", 3, None, "", "œuf", lang="fr")) == "3 œufs"
    assert I.line_text(I.Ingredient("", 1.5, None, "", "citron", lang="fr")) == "1 ½ citron"     # French: plural from 2
    assert I.line_text(I.Ingredient("", 1.5, None, "", "lemon", lang="en")) == "1 ½ lemons"     # English: above 1
    assert I.line_text(I.Ingredient("", 1, None, "clove", "ail", lang="fr")) == "1 gousse d'ail"
    assert I.line_text(I.Ingredient("", 2, None, "clove", "ail", lang="fr")) == "2 gousses d'ail"
    assert I.line_text(I.Ingredient("", 2, None, "can", "tomates", lang="fr")) == "2 boîtes de tomates"   # after a unit: as written
    assert I.line_text(I.Ingredient("", None, None, "", "sel", lang="fr")) == "sel"
