"""Aisles of the shopping list: a French table of common foods (with a few English names) → aisle, read through the same
keys as the ingredients (no accents, no plural: "Pommes de terre" finds "pomme de terre"). The household's own choices
(an item moved to another aisle, a line added on the settings page) are kept in the app's database and win over the
table. A food made of several words is looked up whole first, then by its longest known part ("huile d'olive vierge"
→ "huile d'olive"; "filets de saumon" → "saumon")."""
from __future__ import annotations

from .ingredients import food_key

# Aisle keys in shop order; their names are translations (meals.aisle.<key>).
AISLES = ["produce", "bakery", "meat", "dairy", "grocery", "baking", "spices", "frozen", "drinks", "household", "other"]

_TABLE = {
    "produce": """pomme, poire, banane, orange, citron, citron vert, jus de citron, clémentine, mandarine, pamplemousse, kiwi,
        ananas, mangue, avocat, fraise, framboise, myrtille, cerise, abricot, pêche, nectarine, prune, raisin, melon,
        pastèque, figue, grenade, rhubarbe, tomate, tomate cerise, concombre, courgette, aubergine, poivron, piment, carotte,
        navet, radis, betterave, céleri, céleri-rave, fenouil, poireau, oignon, oignon rouge, oignon nouveau, cébette,
        échalote, ail, gingembre, pomme de terre, patate douce, potiron, courge, butternut, potimarron, citrouille, chou,
        chou-fleur, brocoli, chou de Bruxelles, chou rouge, épinard, salade, laitue, roquette, mâche, endive, cresson,
        haricot vert, petit pois, fève, asperge, artichaut, champignon, champignon de Paris, maïs, persil, basilic,
        coriandre, ciboulette, menthe, aneth, estragon, cerfeuil, thym frais, romarin frais, lemon, lime, apple, pear,
        banana, tomato, cucumber, zucchini, eggplant, bell pepper, carrot, onion, red onion, shallot, garlic, ginger,
        potato, sweet potato, spinach, lettuce, mushroom, parsley, cilantro, basil, mint, scallion, spring onion, celery""",
    "bakery": """pain, baguette, pain de mie, brioche, pain complet, pain burger, pain pita, tortilla, wrap, croissant,
        pâte feuilletée, pâte brisée, pâte sablée, pâte à pizza, bread, bun, puff pastry""",
    "meat": """poulet, blanc de poulet, cuisse de poulet, escalope, dinde, canard, magret, bœuf, steak, steak haché,
        viande hachée, veau, porc, filet mignon, côte de porc, agneau, gigot, jambon, lardon, bacon, saucisse, chorizo,
        merguez, saucisson, boudin, poisson, saumon, cabillaud, colin, lieu, thon frais, truite, dorade, bar, sardine,
        maquereau, crevette, moule, noix de Saint-Jacques, calamar, seiche, chicken, chicken breast, beef, ground beef, pork,
        lamb, ham, sausage, salmon, cod, shrimp, prawn, fish, turkey""",
    "dairy": """lait, beurre, crème, crème fraîche, crème liquide, crème épaisse, yaourt, yaourt grec, fromage blanc,
        faisselle, petit-suisse, œuf, gruyère, emmental, comté, parmesan, mozzarella, feta, chèvre, roquefort, camembert,
        brie, reblochon, raclette, ricotta, mascarpone, cheddar, fromage râpé, fromage, milk, butter, cream, heavy cream,
        sour cream, yogurt, egg, cheese""",
    "grocery": """pâtes, spaghetti, tagliatelle, penne, fusilli, macaroni, coquillette, lasagne, riz, riz basmati,
        riz arborio, semoule, boulgour, quinoa, lentille, lentille corail, lentille verte, pois chiche, haricot rouge,
        haricot blanc, flageolet, couscous, nouille, nouille de riz, vermicelle, huile, huile d'olive, huile de tournesol,
        huile de colza, huile de sésame, vinaigre, vinaigre balsamique, vinaigre de vin, tomate concassée, coulis de tomate,
        concentré de tomate, pulpe de tomate, passata, thon en boîte, maïs en boîte, olive, cornichon, câpre, bouillon,
        cube de bouillon, fond de veau, lait de coco, crème de coco, chapelure, biscotte, cracker, chips, cacahuète, noix,
        noisette, amande, pistache, noix de cajou, pignon, graine de sésame, raisin sec, pruneau, abricot sec, sauce soja,
        sauce tomate, pesto, flocon d'avoine, pasta, rice, lentils, chickpeas, olive oil, vegetable oil, oil, vinegar,
        stock, broth, coconut milk, soy sauce, noodles, oats, canned tomatoes, diced tomatoes, tomato paste, breadcrumbs""",
    "baking": """farine, farine de blé, maïzena, fécule, sucre, sucre roux, sucre glace, sucre vanillé, cassonade, miel,
        sirop d'érable, chocolat, chocolat noir, chocolat au lait, cacao, levure, levure chimique, levure de boulanger,
        bicarbonate, vanille, gousse de vanille, extrait de vanille, gélatine, agar-agar, poudre d'amande, confiture,
        pâte à tartiner, caramel, flour, all-purpose flour, sugar, brown sugar, powdered sugar, honey, chocolate, cocoa,
        baking powder, baking soda, yeast, vanilla, vanilla extract, maple syrup""",
    "spices": """sel, sel fin, gros sel, fleur de sel, poivre, poivre noir, muscade, noix de muscade, cannelle, cumin,
        curry, curcuma, paprika, piment d'Espelette, piment de Cayenne, ras el hanout, herbes de Provence, thym, laurier,
        feuille de laurier, romarin, origan, sauge, clou de girofle, cardamome, badiane, anis, gingembre en poudre,
        moutarde, mayonnaise, ketchup, harissa, tabasco, sauce Worcestershire, bouquet garni, salt, pepper, black pepper,
        cinnamon, nutmeg, oregano, bay leaf, mustard, chili flakes""",
    "frozen": """surgelé, glace, sorbet, petits pois surgelés, épinards surgelés, frites, poêlée, frozen peas, ice cream""",
    "drinks": """eau, eau gazeuse, jus, jus d'orange, jus de pomme, vin, vin blanc, vin rouge, bière, cidre, café, thé,
        tisane, sirop, soda, limonade, rhum, cognac, porto, calvados, water, juice, wine, white wine, red wine, beer,
        coffee, tea""",
    "household": """papier aluminium, film alimentaire, papier cuisson, sac poubelle, essuie-tout, liquide vaisselle, éponge,
        lessive, savon, paper towels, dish soap""",
}

TABLE: dict[str, str] = {}
for _aisle, _words in _TABLE.items():
    for _name in _words.split(","):
        _k = food_key(_name)
        if _k:
            TABLE.setdefault(_k, _aisle)


def lookup(food: str, overrides: dict | None = None) -> str:
    """The aisle key of a food: the household's choice for that key, else the table (whole name, then the longest known
    part of it), else "other"."""
    key = food_key(food)
    overrides = overrides or {}
    if not key:
        return "other"
    for table in (overrides, TABLE):
        if key in table:
            return table[key]
    words = key.split()
    for n in range(len(words) - 1, 0, -1):
        for i in range(0, len(words) - n + 1):
            part = " ".join(words[i:i + n])
            if part in ("de", "d", "a", "au", "en"):
                continue
            for table in (overrides, TABLE):
                if part in table:
                    return table[part]
    return "other"


def table_rows(overrides: dict | None = None) -> list[dict]:
    """The whole table for the settings page: built-in lines and the household's own (marked), by aisle then food."""
    overrides = overrides or {}
    rows = {k: {"key": k, "aisle": a, "own": False, "builtin": a} for k, a in TABLE.items()}
    for k, a in overrides.items():
        rows[k] = {"key": k, "aisle": a, "own": True, "builtin": TABLE.get(k, "")}
    order = {a: i for i, a in enumerate(AISLES)}
    return sorted(rows.values(), key=lambda r: (order.get(r["aisle"], 99), r["key"]))
