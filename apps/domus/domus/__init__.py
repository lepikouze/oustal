"""Domus: the house inventory. Imports ``oustal_sdk`` and what the core image provides (FastAPI, Pillow).

A place (a house, a second home, a cellar…) belongs to the person who made it and is shared, read and write by default,
with the other accounts (the owner can change that). A place has levels, rooms drawn on a plan (shapes in centimetres,
on a 50 cm grid, over a background picture put to scale) or simply listed, storage spots in rooms (one level), and
items: equipment with its papers (invoices, warranties, manuals kept as files in the app's folder, core API 1.12),
warranty and upkeep; clothes left in another home (type, colour, style); loose things in a catch-all box, added as a
list or read from a photo. Upkeep is planned every N months or once a year; "Fait" notes what was done and plans the
next time. The local model reads an invoice or a label, the rooms of a plan (names, level, written area — never the
shapes) and the photo of an open box; code checks dates and amounts. Today shows the next deadlines; reminders go to
everyone the place is shared with. With the other apps, only through their public actions: a task in Tasks, upkeep
in a chosen calendar. Nothing reaches the web."""
from oustal_sdk import AIAction, AppSpec, Command, Job, MenuItem, PrimaryAction, Tab, TodaySection

from . import hooks, jobs, links, prompts
from .routes import router

_STR = {"type": "string"}
_INT = {"type": "integer"}
_NUM = {"type": "number"}
_BOOL = {"type": "boolean"}
_PLACE = {"type": "string", "description": "place id (as text) or words of its name; leave out when there is one place"}
_DAY = {"type": "string", "description": "YYYY-MM-DD"}
_CATS = ["appliances", "heating", "plumbing", "electricity", "media", "computing", "furniture", "tools", "garden", "sport", "vehicle",
         "decoration", "clothing", "other"]
_ITEM = {"type": "object", "properties": {
    "name": _STR, "category": {"type": "string", "enum": _CATS}, "room": {"type": "string", "description": "room name or id (created when new)"},
    "spot": {"type": "string", "description": "storage spot in the room (wardrobe, shelf, box)"}, "brand": _STR, "model": _STR, "serial": _STR,
    "bought_on": _DAY, "bought_at": {"type": "string", "description": "shop"}, "price_eur": _NUM,
    "warranty_months": {"type": "integer", "description": "warranty length; the end date is computed from bought_on"}, "warranty_end": _DAY,
    "qty": _INT, "state": {"type": "string", "enum": ["in_use", "broken", "lent", "given", "thrown"]}, "notes": _STR,
    "clothing_type": {"type": "string", "enum": ["sweater", "jeans", "trousers", "shirt", "tshirt", "jacket", "coat", "dress", "skirt", "shorts",
                                                 "shoes", "swimwear", "sportswear", "nightwear", "underwear", "accessory", "other"]},
    "colour": _STR, "style": {"type": "string", "enum": ["dressy", "casual", "sport", "winter", "summer", "all_seasons"]}}}


def _act(name, description, run, props=None, required=None, writes=False, destructive=False):
    params = {"type": "object", "properties": props or {}}
    if required:
        params["required"] = required
    return AIAction(name=name, description=description, run=run, parameters=params, writes=writes, destructive=destructive,
                    undo=hooks.ai_undo if writes else None)


APP = AppSpec(
    router=router,
    tabs=[Tab("plan", "domus.tab.plan", "map", "/plan"), Tab("rooms", "domus.tab.rooms", "door-open", "/rooms"),
          Tab("items", "domus.tab.items", "package", "/items"), Tab("papers", "domus.tab.papers", "file-text", "/papers"),
          Tab("care", "domus.tab.care", "wrench", "/care")],
    primary_action=PrimaryAction("domus.item.add", "plus", "/items?add=1"),
    menu=[MenuItem("domus.menu.new_place", "plus", "/?new=1")],
    today=hooks.today_card,
    today_sections=[TodaySection("domus", "domus.card.title", order=150)],
    day=hooks.day,
    attention=hooks.attention,
    reminders=hooks.reminders,
    recent=hooks.recent,
    search=hooks.search,
    badge=hooks.badge,
    to_text=hooks.to_text,
    ai_context=hooks.ai_context,
    ai_prompts=prompts.ai_prompts,
    jobs=[Job("calendar", links.calendar_job, every=10), Job("files", jobs.files_job, every=360)],
    commands=[
        Command(name="item", label="domus.cmd.item", hint="domus.cmd.item_hint", icon="package",
                triggers={"fr": ["équipement", "appareil", "nouvel équipement", "ajoute un équipement"],
                          "en": ["equipment", "appliance", "new equipment", "add equipment"]},
                words={"fr": "maison inventaire garantie facture", "en": "house inventory warranty invoice"},
                preview=hooks.item_preview, run=hooks.item_run),
        Command(name="where", label="domus.cmd.where", hint="domus.cmd.where_hint", icon="search",
                triggers={"fr": ["où est", "où sont", "où est le", "où est la", "où sont les", "où ai-je rangé"],
                          "en": ["where is", "where are", "where did i put"]},
                words={"fr": "ranger trouver carton cave", "en": "find stored box cellar"},
                preview=hooks.where_preview, run=hooks.where_run),
        Command(name="place", label="domus.cmd.place", hint="domus.cmd.place_hint", icon="house",
                triggers={"fr": ["nouveau lieu", "nouvelle maison"], "en": ["new place", "new home"]},
                words={"fr": "maison cave garage box", "en": "house cellar garage"}, run=hooks.place_run),
    ],
    ai_brief=hooks.AI_BRIEF,
    ai_actions=[
        _act("list_places", "The person's places and those shared with them: levels, rooms (area, spots), number of items, role.", hooks.ai_list_places),
        _act("create_place", "Create a place (house, flat, second_home, cellar, garage, box, other), shared read and write with the other accounts "
                             "unless share=false.", hooks.ai_create_place,
             {"name": _STR, "kind": {"type": "string", "enum": ["house", "flat", "second_home", "cellar", "garage", "box", "other"]},
              "address": _STR, "share": _BOOL}, ["name"], writes=True),
        _act("add_rooms", "Add rooms to a place (name, level name, area_m2), without shapes (they are drawn on the plan later).", hooks.ai_add_rooms,
             {"place": _PLACE, "rooms": {"type": "array", "items": {"type": "object", "properties": {"name": _STR, "level": _STR, "area_m2": _NUM,
                                                                                                    "notes": _STR}, "required": ["name"]}}},
             ["rooms"], writes=True),
        _act("find", "Find things, rooms, storage spots and papers by words in every place (or one): each with where it is "
                     "(\"Cave › Étagère du fond › Carton 3\").", hooks.ai_find, {"query": _STR, "place": _PLACE}, ["query"]),
        _act("item_details", "Everything about one item: where, brand, model, serial, purchase, price, warranty end, papers, upkeep, history.",
             hooks.ai_item_details, {"id": _INT}, ["id"]),
        _act("add_items", "Add equipment or things to a place (rooms and spots by name, created when new). Clothes: category clothing with "
                          "clothing_type, colour and style.", hooks.ai_add_items,
             {"place": _PLACE, "items": {"type": "array", "items": {**_ITEM, "required": ["name"]}}}, ["items"], writes=True),
        _act("update_item", "Change some fields of an item (id from find or list).", hooks.ai_update_item, {"id": _INT, **_ITEM["properties"]},
             ["id"], writes=True),
        _act("move_item", "Move an item to another room or spot, or to another place.", hooks.ai_move_item,
             {"id": _INT, "place": _PLACE, "room": _STR, "spot": _STR}, ["id"], writes=True),
        _act("delete_items", "Delete items (with their papers, upkeep and history).", hooks.ai_delete_items,
             {"ids": {"type": "array", "items": _INT}}, ["ids"], writes=True, destructive=True),
        _act("add_loose", "Add loose things to a storage spot (a box, a shelf) without a full record: things [{name, qty}] or lines "
                          "(\"2 valises\"); the spot is created in the room when new.", hooks.ai_add_loose,
             {"place": _PLACE, "room": _STR, "spot": _STR,
              "things": {"type": "array", "items": {"type": "object", "properties": {"name": _STR, "qty": _INT}, "required": ["name"]}}},
             ["spot", "things"], writes=True),
        _act("add_upkeep", "Plan upkeep: templates (boiler, chimney, vmc, smoke, softener, aircon) and/or upkeep [{title, every_months or "
                           "month_day MM-DD, last_done, item (name or id), room, remind_days, required}].", hooks.ai_add_upkeep,
             {"place": _PLACE, "templates": {"type": "array", "items": {"type": "string", "enum": ["boiler", "chimney", "vmc", "smoke", "softener", "aircon"]}},
              "upkeep": {"type": "array", "items": {"type": "object", "properties": {
                  "title": _STR, "every_months": _INT, "month_day": {"type": "string", "description": "MM-DD, once a year on that day"},
                  "last_done": _DAY, "next_due": _DAY, "item": _STR, "room": _STR, "remind_days": _INT, "required": _BOOL, "notes": _STR},
                  "required": ["title"]}}}, writes=True),
        _act("mark_upkeep_done", "An upkeep was done (day, default today; cost in euros, who, notes): the next date is computed.",
             hooks.ai_mark_upkeep_done, {"id": _INT, "day": _DAY, "cost_eur": _NUM, "who": _STR, "notes": _STR}, ["id"], writes=True),
        _act("upcoming", "Upkeep due (late ones included) and warranties ending within N days (default 90), by date.", hooks.ai_upcoming,
             {"days": _INT, "place": _PLACE}),
        _act("room_summary", "What a room (or a storage spot) holds: spots and their things, items, papers, notes.", hooks.ai_room_summary,
             {"room": _STR, "place": _PLACE}, ["room"]),
        _act("list_clothes", "Clothes kept in a place (or every place), optionally of one type or colour: what is already there.",
             hooks.ai_list_clothes, {"place": _PLACE, "clothing_type": _STR, "colour": _STR}),
    ],
)
