"""Meals, the household's recipe box, week menu and shopping list (in the spirit of Mealie, without nutrition tracking).
Imports ``oustal_sdk`` and what the core image provides (FastAPI, httpx, Pillow).

Recipes are typed by hand (ingredients read from free French or English text into quantity, unit, food and note) or
imported from a web page (its schema.org Recipe, read once, no AI; its photo re-encoded); servings scale with nice
fractions; a cooking mode shows one step at a time and keeps the screen on. The week's menu (configurable slots, a recipe
or a free text in each) shows on Today, in the morning summary and in the Calendar (through ``meals__meals_between``).
The shopping list merges identical foods with safe unit conversions and sorts them by aisle (an editable French table),
and can be sent to Notes as one checklist the household shares (1.3.0). The Ask AI panel offers prompts for each page (what to cook with what is at
hand, the week's menu, what the list is missing…), answered with Meals' actions, each with Undo. Everything is shared by the household; favourites and tags belong to each person."""
from oustal_sdk import AIAction, AppSpec, Command, Job, MenuItem, PrimaryAction, Tab, TodaySection

from . import hooks, prompts, sharednote
from .routes import router

_STR = {"type": "string"}
_INT = {"type": "integer"}
_SLOT = {"type": "string", "enum": ["breakfast", "lunch", "snack", "dinner"]}

APP = AppSpec(
    router=router,
    tabs=[Tab("recipes", "meals.tab.recipes", "book-open", "/"), Tab("plan", "meals.tab.plan", "calendar-days", "/plan"),
          Tab("shopping", "meals.tab.shopping", "shopping-basket", "/shopping"), Tab("settings", "meals.tab.settings", "settings", "/settings")],
    primary_action=PrimaryAction("meals.new", "plus", "/new"),
    menu=[MenuItem("meals.menu.import", "link", "/new?mode=import"), MenuItem("meals.menu.aisles", "shopping-basket", "/settings#aisles")],
    today=hooks.today_card,
    today_sections=[TodaySection("meals", "meals.card.title", order=75)],
    day=hooks.day,
    recent=hooks.recent,
    search=hooks.search,
    to_text=hooks.to_text,
    ai_context=hooks.ai_context,
    ai_prompts=prompts.ai_prompts,
    jobs=[Job("purge", hooks.purge_job, every=720), Job(sharednote.JOB, sharednote.household_job, every=60)],
    commands=[
        Command(name="recipe", label="meals.cmd.recipe", hint="meals.cmd.recipe_hint", icon="chef-hat",
                triggers={"fr": ["recette", "recettes", "cherche une recette"], "en": ["recipe", "recipes", "find recipe", "find a recipe"]},
                words={"fr": "cuisine plat meals", "en": "cooking dish meals"},
                preview=hooks.recipe_preview, run=hooks.recipe_run),
        Command(name="shopping", label="meals.cmd.shop", hint="meals.cmd.shop_hint", icon="shopping-basket",
                triggers={"fr": ["courses", "liste de courses", "ajoute … aux courses", "ajouter … aux courses",
                                 "ajoute … à la liste de courses", "ajoute … à la liste des courses", "ajoute … sur la liste de courses"],
                          "en": ["shopping", "shopping list", "add … to shopping list", "add … to the shopping list",
                                 "add … to shopping", "add … to the shopping"]},
                words={"fr": "acheter supermarché", "en": "buy groceries"},
                preview=hooks.shopping_preview, run=hooks.shopping_run),
        Command(name="menu", label="meals.cmd.menu", hint="meals.cmd.menu_hint", icon="utensils",
                triggers={"fr": ["menu", "au menu", "repas"], "en": ["menu", "meal plan", "plan meal"]},
                words={"fr": "planning semaine dîner déjeuner", "en": "plan week dinner lunch"},
                preview=hooks.menu_preview, run=hooks.menu_run),
    ],
    ai_brief=hooks.AI_BRIEF,
    ai_actions=[
        AIAction(name="find_recipes", description="Find the household's recipes: words to match (title, ingredients, tags), "
                                                  "optionally one of the person's tags or only their favourites. Without words, the latest ones.",
                 parameters={"type": "object", "properties": {"query": _STR, "tag": _STR, "favourites": {"type": "boolean"}, "limit": _INT}},
                 run=hooks.ai_find),
        AIAction(name="get_recipe", description="Read one recipe: servings, times, ingredients, steps, source.",
                 parameters={"type": "object", "properties": {"id": _INT}, "required": ["id"]}, run=hooks.ai_get),
        AIAction(name="add_to_plan", description="Put a recipe (recipe_id) or a free text (title, e.g. \"restes\", \"resto\") on a day's "
                                                 "slot of the menu (date YYYY-MM-DD, slot lunch or dinner by default), replacing what was there.",
                 parameters={"type": "object", "properties": {"date": _STR, "slot": _SLOT, "recipe_id": _INT, "title": _STR, "servings": _INT},
                             "required": ["date"]},
                 run=hooks.ai_add_to_plan, writes=True, undo=hooks.ai_undo),
        AIAction(name="add_to_shopping_list", description="Add to the shared shopping list: items as free text (\"2 l de lait\", \"6 œufs\") "
                                                          "and/or the ingredients of a recipe (recipe_id, scaled to servings). Identical foods are merged.",
                 parameters={"type": "object", "properties": {"items": {"type": "array", "items": _STR}, "recipe_id": _INT, "servings": _INT}},
                 run=hooks.ai_add_to_shopping, writes=True, undo=hooks.ai_undo),
        AIAction(name="week_menu", description="The menu of the week containing a date (start, YYYY-MM-DD; this week by default).",
                 parameters={"type": "object", "properties": {"start": _STR}}, run=hooks.ai_week_menu),
        AIAction(name="recipes_with", description="The household's recipes that use the most of the foods at hand (have: free text, "
                                                  "e.g. \"courgettes, œufs, chèvre\"), best first; read by code, before inventing a recipe.",
                 parameters={"type": "object", "properties": {"have": _STR}, "required": ["have"]}, run=hooks.ai_recipes_with),
        AIAction(name="save_recipe", description="Keep a recipe you wrote in the household's recipes (marked as proposed by the AI), when the "
                                                 "person wants it: title, ingredients and steps (one per line or a list), servings, prep_min, cook_min.",
                 parameters={"type": "object", "properties": {"title": _STR, "ingredients": {"type": "array", "items": _STR},
                                                              "steps": {"type": "array", "items": _STR}, "servings": _INT,
                                                              "prep_min": _INT, "cook_min": _INT}, "required": ["title", "ingredients"]},
                 run=hooks.ai_save_recipe, writes=True, undo=hooks.ai_undo),
        AIAction(name="fill_week", description="Fill several empty meals at once with the household's recipes: entries [{date YYYY-MM-DD, "
                                               "slot, recipe_id}]. Slots already planned, past days and unknown recipes are left alone.",
                 parameters={"type": "object", "properties": {"entries": {"type": "array", "items": {"type": "object", "properties": {
                     "date": _STR, "slot": _SLOT, "recipe_id": _INT}, "required": ["date", "recipe_id"]}}}, "required": ["entries"]},
                 run=hooks.ai_fill_week, writes=True, undo=hooks.ai_undo),
        AIAction(name="add_week_to_shopping_list", description="Put on the shopping list what the menu of a week needs (start: a day of "
                                                               "that week, YYYY-MM-DD; this week by default), scaled to the servings planned. "
                                                               "Asking again never counts a meal twice; ticked items are left alone.",
                 parameters={"type": "object", "properties": {"start": _STR}}, run=hooks.ai_add_week_to_shopping, writes=True, undo=hooks.ai_undo),
        AIAction(name="shopping_list", description="The shared shopping list by aisle, in shop order, with item ids and what is ticked.",
                 parameters={"type": "object", "properties": {}}, run=hooks.ai_shopping_list),
        AIAction(name="clear_ticked_items", description="Remove the ticked (bought) items from the shopping list.",
                 parameters={"type": "object", "properties": {}}, run=hooks.ai_clear_ticked, writes=True, undo=hooks.ai_undo),
        AIAction(name="meals_between", description="Meals planned from start to end (YYYY-MM-DD, end excluded), read only "
                                                   "(the Calendar shows them with its \"Meals\" switch).",
                 parameters={"type": "object", "properties": {"start": _STR, "end": _STR}, "required": ["start", "end"]},
                 run=hooks.meals_between),
    ],
)
