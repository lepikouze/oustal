# Meals — changelog

## 1.3.1
- Ingredient language per line and per interface (`ingredients.detect_lang`, `render_lang`). `guess_lang` answered
  "fr" for any line without an English marker, so "300 g arborio rice" was stored `lang = "fr"` and written back
  "300 g d'arborio rice" (French connector after a unit) even on an English page; views never passed the interface's
  language. Now `detect_lang` returns "" when a line has no marker either way; `parse(line, section, lang)` and
  `parse_lines(text, lang)` take the interface's language as the fallback (shopping list additions from routes and the
  assistant pass it); `qty_text`, `food_text`, `line_text` take `ui` and write a line in its own detected language, else
  the interface's, else the stored one. `views.scaled` / `ingredient_view`, `model.grouped`, the Markdown and plain
  exports and the assistant's shopping list pass the interface's language. Stored rows need no migration: their
  language is detected again from the original line when shown. French pages are unchanged ("200 g farine" is still
  "200 g de farine"); a French line keeps its "de" on an English page.

## 1.3.0
- Needs core API 1.11 (Oustal 0.5.7): layouts switch on the page's width (`@container main`): the recipes become a strip
  above the week below 960 px of page, the week goes four days then three below 1320 px (a day keeps 140 px) and by
  rows below 760 px; meal titles wrap on whole words (no more `hyphens: auto`), a recipe goes to one column below 680 px.
- One shopping note for the household (`meals/sharednote.py`). The list was already shared; the note "Envoyer vers
  Notes" keeps up to date was per person (state `shopping_note` per user). It is now kept in the shared state
  (`{"id", "owner", "older", "shared_with_all"}`), updated by whoever sends (`notes__set_items`); when it cannot be
  reached the sender makes a new one, which becomes the household's (the previous one goes to `older`). The new job
  `household_note` (every 60 minutes, and at once after a send that made or adopted a note) shares it to read and
  write with every account that has Meals on its page (`notes__share_note`, Notes 1.6.0, run as the note's owner with
  `ctx.for_user`), appends the unticked items found only in the notes it replaces (the per-person notes of 1.1 / 1.2,
  and `older`), and forgets the per-person ids. Old notes stay in their owner's Notes.

## 1.2.0
- Needs core API 1.10 (Oustal 0.5.6). `ai_prompts` (`meals/prompts.py`): the Ask AI panel's suggestions per page, from
  the app's locales (`meals.ask.recipes`, `.recipe`, `.cook`, `.plan`, `.shopping`; the settings and new-recipe pages use
  the Recipes ones). Prompts that need words from the person ("Que faire avec ce que j'ai ?", "Trouve une recette
  avec…", "Par quoi remplacer… ?") fill the message box instead of sending.
- The page's AI buttons moved into the panel, as decided: the "Que faire avec ce que j'ai ?" page (`/ai`, its form,
  `/ai/suggest`, `/ai/keep`, the ⋯ menu entry and the Recipes toolbar button) and "Proposer le menu" on the Menu page
  (`/plan/ai`) are gone; `GET /ai` redirects to Recipes for old bookmarks. `ai.py` keeps only `matching_recipes` (code);
  the model's line formats (`read_recipe`, `read_menu`, `suggest`, `propose_week`) are removed with their tests.
- New actions for the assistant and Hermes, each with Undo: `recipes_with` (the household's recipes that use the
  foods at hand, read by code), `save_recipe` (keeps a recipe the model wrote, origin "ai" with the "check the
  quantities" note), `fill_week` (several meals at once, only in empty slots, never in the past, unknown recipes
  skipped; one Undo), `add_week_to_shopping_list` (`model.add_plan_to_list`: never counted twice),
  `shopping_list` (by aisle, read only), `clear_ticked_items` (the chat asks first: a "clear" action). `week_menu` now
  lists the week's empty meals (from today on). The brief names them.
- Ask AI's context: the Menu page sends the week shown (`?w=`), not always this week; the shopping list goes by aisle
  with item ids.
- Ingredients from recipe sites (`ingredients.site_line`, used by `jsonld.extract`): "(s)", "(x)", "(es)", "(e)" marks
  glued to a word are removed (also by `parse` for typed lines), so "4 Endive(s)" (cuisineaz) is "4 endive", shown "4
  endives", never a note "s"; the food is put in lower case ("de Roquefort" → "de roquefort", "d'Huile de noix" →
  "d'huile de noix", a unit word too: "1 Gousse d'ail"), keeping a capital later in the name when the first word has one
  ("moutarde de Dijon": a place), words in capitals or with a capital inside, "®"/"™", sections ("Pour la pâte :") and
  the names of `ingredients.PROPER` (places such as Dijon, Bayonne, Espelette, Provence; brands such as Maïzena, Nutella,
  Tabasco). A name entirely in title case ("Pommes De Terre") is lowered as a whole. French agreement leaves
  invariable adverbs alone ("tomates bien mûres", was "biens mûres"). Tests: a table of real-site lines and a
  cuisineaz-shaped page.

## 1.1.0
- Second migration (`shopping_links`). User-facing news in `news.toml` (shown by the core's "Nouveautés").
- Rounding (`ingredients.count_step`, `round_up`): when a recipe is scaled or quantities are merged, countable units
  (clove, pinch, can, slice, bunch, sprig, leaf, sachet, pack, jar, brick, piece, the new "pièce" unit `pc`, knob,
  stick, cube, square, dash, drop, tablet) round **up** to a whole one; a food without a unit rounds up to a half below
  2 (½ lemon, 1 ½ onion) and to a whole one from 2 on; eggs, yolks, yoghurts, sausages and the like are always whole
  (`WHOLE_FOODS`). "1 ⅓ gousse" → "2 gousses". A recipe shown at its own servings is written as typed.
- Precision (`display_unit`, `nice_number`): kg and l to one decimal unless a quarter (1,83 l → 1,8 l; 1,25 kg stays),
  g / ml from 100 to the nearest 5 (183 g → 185 g), 1 000 g / ml and more in kg / l (also cl ≥ 100), an odd amount
  below 1 kg / 1 l in g / ml (0,33 l → 335 ml).
- Agreement (`agree`, `is_plural`): a food without a unit agrees with its quantity, French from 2 ("1 œuf", "3 œufs",
  "pommes de terre", "oignons rouges", "jaunes d'œuf"; -eau/-au/-eu +x, -al → -aux, words already in s/x/z, a list
  of invariable words and exceptions such as chou → choux), English above 1 (last word of the head: "red onions",
  -y → -ies, -o → -oes for tomato / potato / mango, s/x/ch/sh + es, leaf → leaves); English words in a line read as
  French follow the English rules. The unit agreed already ("2 gousses").
- Adding the week's menu to the shopping list again (`model.add_plan_to_list`, `/shopping/from-plan`) no longer
  doubles it: every quantity taken from a planned meal is remembered (`shopping_links`: week, day, slot, recipe,
  ingredient, quantity). Again: what is there is skipped, a meal whose servings changed changes its quantity, a meal no
  longer planned (or an ingredient changed in the recipe since) takes its quantity back (the item goes when nothing
  else needs it), what is new is added; a ticked
  item is left alone, a deleted one comes back. Quantities typed by hand are never changed (an item that took a hand
  quantity is marked manual and never removed). One Undo for all of it. Toasts: "Ingrédients du menu ajoutés",
  "Liste mise à jour avec le menu", "La liste contient déjà les ingrédients du menu".
- Touch and pen drag and drop on the week (`meals.js`, pointer events, no library): hold a recipe still for 350 ms (or
  press its grip) and drag it onto a day; a copy follows the finger, the day under it lights up, the page scrolls near
  the edges. Below 1 100 px the recipes become a sticky strip above the week (they were hidden). The "+" of each slot
  stays. Mouse drag and drop is unchanged (HTML drag and drop).
- "Envoyer vers Notes" updates the same checklist note each time, through Notes' new public action
  `notes__set_items` (Notes 1.4.0): its id is kept per person (`ctx.set_state("shopping_note")`), a new one is made
  when it was deleted or trashed (or with an older Notes, which has no `set_items`). Lines are in aisle order without
  the aisle prefix (Notes checklists have no section headers); ticks made in the note stay on the lines that did not
  change. Toast "Note de courses mise à jour dans Notes".

## 1.0.0
- First version, needs core API 1.9 (Oustal 0.5.4: Pillow in the image, "…" in palette triggers). The household's
  recipe box, week menu and shopping list, in the spirit of Mealie, without nutrition tracking. Everything is shared
  by the household (favourites and the core's tags on a recipe are each person's); someone who has not added Meals to
  their Apps page sees none of it.
- Recipes typed by hand: title, photo, description, servings, prep and cook times, ingredients written as in a
  cookbook and read into quantity (ranges, fractions, "½", "un demi"), unit (g, kg, ml, cl, l, c. à soupe, c. à café,
  pincée, gousse, boîte, botte… and their English names), food and note, the original line kept; groups ("Pour la
  sauce :"), steps with parts, core tags, keywords, source.
- Import from a web page: read once, with an honest User-Agent, 5 MB / 4 redirects / 20 s at most, never an address
  of this machine or the local network (checked at each redirect) unless an administrator allows it; the page's
  schema.org Recipe in JSON-LD (in `@graph` or not, `HowToStep`, `HowToSection`, ISO 8601 durations, `recipeYield`,
  images); the photo downloaded (10 MB at most) and re-encoded as JPEG without metadata. No AI. A page without
  recipe data gives a clear message and the form with its title.
- Servings scale the quantities with nice fractions (⅓, ½, 1 ¼…), grams and millilitres rounded sensibly; a cooking
  mode in large text, one step at a time (buttons, arrow keys), the ingredients to tick, the screen kept on with the
  Screen Wake Lock when the browser has it.
- Search by words (title, ingredients, keywords, tag names; accents and plurals do not matter), tag filters, favourites.
- On a recipe: download as Markdown, PDF and print (a print page with its own stylesheet, saved as PDF by the
  browser's print window), duplicate, add to the menu, add to the shopping list, share (the phone's share sheet with
  the recipe text, or "Copy the text"; no public link), delete with Undo (kept 30 days).
- The week's menu: the household's slots (lunch and dinner by default; breakfast and snack can be added), a recipe
  (with the servings planned) or a free text ("Restes", "Resto") in each; drag a recipe from the side list onto a
  day, or a meal onto another day; "Add to the menu" from a recipe; previous / next week; a list per day on phones.
- Shopping list, shared: items typed in, or the ingredients of chosen recipes or of a week's menu, scaled to the
  servings planned. Identical foods are merged with the safe conversions (g / kg, ml / cl / dl / l, teaspoon /
  tablespoon), otherwise listed apart; sorted by aisle from a French table of about 400 foods, editable (an item moved
  to another aisle is remembered); tick while shopping, "Vider les cochés" with Undo, "Envoyer vers Notes" (a checklist
  note through Notes' public action `notes__create_note`, when Notes is on the person's page).
- Local AI (`ctx.ai`, no web): "Que faire avec ce que j'ai ?" (the household's recipes using those foods, then a
  recipe written by the model, kept with one click and Undo, marked "Proposée par l'IA"); "Proposer le menu" fills
  the week's empty slots with the household's recipes (Undo). Assistant and Hermes actions: `find_recipes`,
  `get_recipe`, `add_to_plan`, `add_to_shopping_list` (both undoable), `week_menu`.
- Oustal: Today card "Repas" (today's meals), morning summary ("Ce soir : …"), recents, palette search, commands
  "recette …", "ajoute … aux courses" / "add … to shopping list", "menu mardi soir gratin", Ask AI context (recipe,
  list, menu), and the public action `meals__meals_between` the Calendar reads for its "Repas" switch (no events made).
