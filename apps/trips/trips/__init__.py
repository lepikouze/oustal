"""Trips (Voyages): the household's trips, from the first idea to settling up. Imports ``oustal_sdk`` and what the
core image provides (FastAPI).

A trip belongs to the person who made it and is shared, read and write, with the travellers who have an account
(the owner can change that). Bookings keep the local times printed on the ticket with the zone of each end (filled
from a bundled airport table), so a flight landing the next day on another continent reads right; the programme
puts the day's booking moments among the activities; ideas wait in their own list until "Placer le…" puts them on
a day (no drag and drop, so it works the same on a phone). The trip check, computed by code, finds what does not fit
(a night without a bed, overlapping journeys, a tight connection, a passport that expires too soon…). Packing starts
from nine lists made for French travellers; money is split equally by default (exact amounts when needed) and
settled with the fewest transfers, foreign currencies with rates typed by hand; documents keep only the last four
characters of a number. With the other apps, only through their public actions: the trip (and its flights and
trains) in a chosen calendar, kept up to date; what is left to do in one task list; a note of the trip. Today shows
the trip under way or the next one within 60 days; reminders go to everyone the trip is shared with, at the right
local time. The assistant has the same actions, each with Undo; nothing reaches the web."""
from oustal_sdk import AIAction, AppSpec, Command, Job, MenuItem, PrimaryAction, Tab, TodaySection

from . import hooks, links, prompts
from .routes import router

_STR = {"type": "string"}
_INT = {"type": "integer"}
_NUM = {"type": "number"}
_BOOL = {"type": "boolean"}
_TRIP = {"type": "string", "description": "trip id (as text), or words of its title or a destination; leave out for the current or next trip"}
_DAY = {"type": "string", "description": "YYYY-MM-DD"}
_BOOKING = {"type": "object", "properties": {
    "type": {"type": "string", "enum": ["flight", "stay", "car", "train", "bus", "ferry", "tour", "ticket", "insurance", "other"]},
    "title": _STR, "provider": _STR, "number": {"type": "string", "description": "flight or train number"},
    "from_code": {"type": "string", "description": "IATA code of the departure airport"}, "to_code": {"type": "string", "description": "IATA code of the arrival airport"},
    "from_place": _STR, "to_place": _STR, "address": _STR,
    "start": {"type": "string", "description": "LOCAL date-time at the place, YYYY-MM-DDTHH:MM (check-in for a stay)"},
    "end": {"type": "string", "description": "LOCAL date-time at the place, YYYY-MM-DDTHH:MM (check-out for a stay)"},
    "start_tz": {"type": "string", "description": "IANA zone of the start (filled from from_code for flights)"},
    "end_tz": {"type": "string", "description": "IANA zone of the end (filled from to_code for flights)"},
    "terminal": _STR, "seat": _STR, "cabin": _STR, "confirmation": {"type": "string", "description": "booking reference"},
    "cost": _NUM, "currency": _STR, "paid": _BOOL, "status": {"type": "string", "enum": ["confirmed", "pending", "cancelled"]},
    "travellers": {"type": "array", "items": _STR, "description": "names of the trip's travellers (all when left out)"},
    "url": _STR, "phone": _STR, "notes": _STR}}
_ITEM = {"type": "object", "properties": {
    "title": _STR, "time": {"type": "string", "description": "HH:MM local"}, "duration_min": _INT,
    "type": {"type": "string", "enum": ["activity", "food", "transport", "stay", "flight", "note"]},
    "place": _STR, "address": _STR, "area": {"type": "string", "description": "neighbourhood"},
    "cost": {"type": "number", "description": "estimated cost (≈)"}, "currency": _STR, "url": _STR,
    "travel_after": {"type": "string", "description": "how to get to the next one, e.g. \"10 min à pied\""},
    "priority": {"type": "string", "enum": ["must", "want", "maybe"]}, "hours": {"type": "string", "description": "opening hours, à vérifier"},
    "book_ahead": _BOOL, "status": {"type": "string", "enum": ["idea", "planned", "booked", "done"]}, "notes": _STR}, "required": ["title"]}
_EXPENSE = {"type": "object", "properties": {
    "label": _STR, "amount": _NUM, "currency": {"type": "string", "description": "ISO code; the trip's currency when left out"},
    "date": _DAY, "category": {"type": "string", "enum": ["flights", "stays", "transport", "food", "activities", "shopping", "insurance", "fees", "other"]},
    "paid_by": {"type": "string", "description": "traveller name, or \"me\""},
    "among": {"type": "array", "items": _STR, "description": "split equally among these travellers (everyone when left out)"},
    "exact": {"type": "object", "description": "exact amounts per traveller name, instead of an equal split"}},
    "required": ["label", "amount"]}
_DOCUMENT = {"type": "object", "properties": {
    "type": {"type": "string", "enum": ["passport", "id_card", "visa", "eta", "insurance", "vaccination", "driving_permit", "other"]},
    "traveller": {"type": "string", "description": "traveller name, or \"me\""}, "title": _STR, "country": _STR,
    "number": {"type": "string", "description": "only the last 4 characters are kept"}, "expires": _DAY, "issued": _DAY,
    "status": {"type": "string", "enum": ["todo", "applied", "done"]}, "remind_on": _DAY, "url": _STR, "notes": _STR}}


def _act(name, description, run, props=None, required=None, writes=False, destructive=False):
    params = {"type": "object", "properties": props or {}}
    if required:
        params["required"] = required
    return AIAction(name=name, description=description, run=run, parameters=params, writes=writes, destructive=destructive,
                    undo=hooks.ai_undo if writes else None)


APP = AppSpec(
    router=router,
    tabs=[Tab("trips", "trips.tab.trips", "plane", "/"), Tab("plan", "trips.tab.plan", "calendar-days", "/plan"),
          Tab("bookings", "trips.tab.bookings", "ticket", "/bookings"), Tab("packing", "trips.tab.packing", "luggage", "/packing"),
          Tab("money", "trips.tab.money", "wallet", "/money")],
    primary_action=PrimaryAction("trips.new", "plus", "/new"),
    menu=[MenuItem("trips.menu.past", "history", "/?show=past")],
    today=hooks.today_card,
    today_sections=[TodaySection("trips", "trips.card.title", order=140)],
    day=hooks.day,
    attention=hooks.attention,
    reminders=hooks.reminders,
    recent=hooks.recent,
    search=hooks.search,
    to_text=hooks.to_text,
    ai_context=hooks.ai_context,
    ai_prompts=prompts.ai_prompts,
    jobs=[Job("calendar", links.calendar_job, every=10)],
    commands=[
        Command(name="trip", label="trips.cmd.new", hint="trips.cmd.new_hint", icon="plane",
                triggers={"fr": ["voyage", "nouveau voyage", "séjour", "vacances"], "en": ["trip", "new trip", "holiday", "vacation"]},
                words={"fr": "partir voyage vacances", "en": "travel journey holiday"},
                preview=hooks.new_trip_preview, run=hooks.new_trip_run),
        Command(name="expense", label="trips.cmd.expense", hint="trips.cmd.expense_hint", icon="wallet",
                triggers={"fr": ["dépense", "dépense voyage", "j'ai payé"], "en": ["expense", "trip expense", "i paid"]},
                words={"fr": "argent payé partage", "en": "money paid split"},
                preview=hooks.expense_preview, run=hooks.expense_run),
    ],
    ai_brief=hooks.AI_BRIEF,
    ai_actions=[
        _act("list_trips", "The person's trips and those shared with them: id, dates, status, destinations, travellers, role.", hooks.ai_list_trips),
        _act("trip_summary", "One trip in figures: dates, phase (days to go / day N of M), travellers, bookings in local time, what is next, "
                             "days without a plan, packing, money, the trip check's remarks.", hooks.ai_trip_summary, {"trip": _TRIP}),
        _act("create_trip", "Create a trip: title (else the first destination), start and end (YYYY-MM-DD), destinations (names), travellers "
                            "(names: people with an Oustal account get the trip shared read and write; others are just names), i_go "
                            "(the person goes too, default true), currency (default EUR), emoji.", hooks.ai_create_trip,
             {"title": _STR, "start": _DAY, "end": _DAY, "destinations": {"type": "array", "items": _STR},
              "travellers": {"type": "array", "items": _STR}, "i_go": _BOOL, "currency": _STR, "emoji": _STR, "notes": _STR}, writes=True),
        _act("update_trip", "Change a trip's title, dates, emoji, currency, status (planning, booked, done) or notes.", hooks.ai_update_trip,
             {"trip": _TRIP, "title": _STR, "start": _DAY, "end": _DAY, "emoji": _STR, "currency": _STR,
              "status": {"type": "string", "enum": ["planning", "booked", "done"]}, "notes": _STR}, writes=True),
        _act("duplicate_trip", "Copy a trip to prepare another one (places, travellers, programme moved to the new start, ideas, packing; "
                               "not bookings, money or documents).", hooks.ai_duplicate_trip, {"trip": _TRIP, "start": _DAY, "title": _STR}, writes=True),
        _act("delete_trip", "Delete a whole trip (its owner only).", hooks.ai_delete_trip, {"trip": _TRIP}, writes=True, destructive=True),
        _act("add_bookings", "Add bookings (flights, stays, trains, car hire…) with LOCAL times and zones; one already there (same number or "
                             "reference on the same day) is updated, not copied. Answers the check's remarks about them.", hooks.ai_add_bookings,
             {"trip": _TRIP, "bookings": {"type": "array", "items": _BOOKING}}, ["bookings"], writes=True),
        _act("update_booking", "Change some fields of a booking (id from trip_summary).", hooks.ai_update_booking,
             {"trip": _TRIP, "id": _INT, **_BOOKING["properties"]}, ["id"], writes=True),
        _act("delete_booking", "Delete a booking.", hooks.ai_delete_booking, {"trip": _TRIP, "id": _INT}, ["id"], writes=True, destructive=True),
        _act("day_plan", "One day of a trip: its zone, place, the night's stay and every entry in order (booking moments and activities "
                         "with ids).", hooks.ai_day_plan, {"trip": _TRIP, "date": _DAY}, ["date"]),
        _act("plan_days", "Plan several days at once: days [{date, theme, items: [activities]}]; replace=true first removes the activities "
                          "of those days that are not booked or done.", hooks.ai_plan_days,
             {"trip": _TRIP, "days": {"type": "array", "items": {"type": "object", "properties": {"date": _DAY, "theme": _STR,
                                                                                                    "items": {"type": "array", "items": _ITEM}},
                                                                 "required": ["date"]}}, "replace": _BOOL}, ["days"], writes=True),
        _act("add_ideas", "Add ideas (places to see, restaurants…) not yet on a day.", hooks.ai_add_ideas,
             {"trip": _TRIP, "ideas": {"type": "array", "items": _ITEM}}, ["ideas"], writes=True),
        _act("place_item", "Put an idea or an activity on a day (date YYYY-MM-DD), or back among the ideas (date empty).", hooks.ai_place_item,
             {"trip": _TRIP, "id": _INT, "date": _DAY}, ["id"], writes=True),
        _act("update_item", "Change an activity or an idea (time, duration, place, cost, status…).", hooks.ai_update_item,
             {"trip": _TRIP, "id": _INT, **{k: v for k, v in _ITEM["properties"].items()}}, ["id"], writes=True),
        _act("delete_item", "Remove an activity or an idea.", hooks.ai_delete_item, {"trip": _TRIP, "id": _INT}, ["id"], writes=True, destructive=True),
        _act("add_packing", "Add to the packing list: a template (essentials, city, beach, ski, business, baby, hiking, camping, winter; personal "
                            "things once per traveller) and/or items [{name, category, traveller, qty, essential}]. Nothing is added twice.",
             hooks.ai_add_packing, {"trip": _TRIP, "template": {"type": "string", "enum": ["essentials", "city", "beach", "ski", "business", "baby",
                                                                                              "hiking", "camping", "winter"]},
                                    "items": {"type": "array", "items": {"type": "object", "properties": {
                                        "name": _STR, "category": {"type": "string", "enum": ["documents", "money", "tech", "health", "toiletries",
                                                                                                "clothes", "gear", "kids", "work", "food", "other"]},
                                        "traveller": _STR, "qty": _INT, "essential": _BOOL}, "required": ["name"]}}}, writes=True),
        _act("packing_list", "The packing list with ids, who each line is for and what is packed.", hooks.ai_packing_list, {"trip": _TRIP}),
        _act("check_packing", "Mark packing lines as packed (or not, packed=false): ids, or all=true.", hooks.ai_check_packing,
             {"trip": _TRIP, "ids": {"type": "array", "items": _INT}, "packed": _BOOL, "all": _BOOL}, writes=True),
        _act("add_expenses", "Note expenses: who paid (default: the person), split equally among some or all travellers, or exact amounts. "
                             "A foreign currency needs a rate (set_rates).", hooks.ai_add_expenses,
             {"trip": _TRIP, "expenses": {"type": "array", "items": _EXPENSE}}, ["expenses"], writes=True),
        _act("settle_up", "Who owes whom: balances and the fewest transfers, in the trip's currency.", hooks.ai_settle_up, {"trip": _TRIP}),
        _act("record_settlement", "Note that a traveller paid another one back (amount in the trip's currency).", hooks.ai_record_settlement,
             {"trip": _TRIP, "from_traveller": _STR, "to_traveller": _STR, "amount": _NUM}, ["from_traveller", "to_traveller", "amount"], writes=True),
        _act("budget_status", "Budget per category against what is booked and spent; estimates of the programme.", hooks.ai_budget_status, {"trip": _TRIP}),
        _act("set_budget", "Set the budget per category: lines {category: amount in the trip's currency} (flights, stays, transport, food, "
                           "activities, shopping, insurance, fees, other). Replaces the whole budget.", hooks.ai_set_budget,
             {"trip": _TRIP, "lines": {"type": "object"}}, ["lines"], writes=True),
        _act("set_rates", "Exchange rates typed by the person: rates {currency: units for 1 unit of the trip's currency} (e.g. {\"USD\": 1.08} "
                          "for a trip in EUR); empty removes one. Never guess a rate.", hooks.ai_set_rates,
             {"trip": _TRIP, "rates": {"type": "object"}}, ["rates"], writes=True),
        _act("add_documents", "Note travel documents (passport, ID card, visa, ETA, insurance, vaccination, driving permit) per traveller, with "
                              "expiry date and status (todo, applied, done). Only the last 4 characters of a number are kept.",
             hooks.ai_add_documents, {"trip": _TRIP, "documents": {"type": "array", "items": _DOCUMENT}}, ["documents"], writes=True),
        _act("trip_check", "The trip check, computed by code: conflicts, nights without a stay, tight connections, missing zones, documents "
                           "that expire, missing rates.", hooks.ai_trip_check, {"trip": _TRIP}),
    ],
)
