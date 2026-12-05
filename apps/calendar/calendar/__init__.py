"""Calendar. Imports ``oustal_sdk`` and the libraries the core image provides (FastAPI, httpx, icalendar, dateutil,
holidays — named in the manifest's ``libraries``).

Day / week / month / schedule views with a side panel (mini month, calendars, labels, "Also show" tasks, holidays and a
second time zone), an event editor (all day, repeats with "this / following / all", reminders, label, place, notes),
quick add in French and English, drag to move and resize, calendars shared with other accounts (free/busy, details,
changes), two-way sync with CalDAV / iCloud / Google Calendar, ICS subscriptions, a subscribe link for phones, and
everything Today, the palette and the assistant need."""
from oustal_sdk import AIAction, AppSpec, Command, Job, MenuItem, TodaySection

from . import hooks, prompts, sync
from .routes import public_router, router

_STR = {"type": "string"}

APP = AppSpec(
    router=router,
    public_router=public_router,
    menu=[MenuItem("cal.menu.new", "calendar-plus", "/new"), MenuItem("cal.menu.settings", "settings", "/settings"),
          MenuItem("cal.menu.search", "search", "/search")],
    today=hooks.today_cards,
    today_sections=[TodaySection("schedule", "cal.card.schedule", order=10), TodaySection("coming", "cal.card.coming", order=140)],
    day=hooks.day,
    attention=hooks.attention,
    reminders=hooks.reminders,
    recent=hooks.recent,
    search=hooks.search,
    to_text=hooks.to_text,
    ai_context=hooks.ai_context,
    ai_prompts=prompts.ai_prompts,
    jobs=[Job("sync", hooks.sync_job, every=sync.JOB_EVERY_MINUTES)],
    account=hooks.account_entries,
    commands=[
        Command(name="new_event", label="cal.cmd.new", hint="cal.cmd.hint", icon="calendar-plus",
                triggers={"fr": ["rdv", "rendez-vous", "rendez vous", "événement", "evenement", "nouvel événement",
                                 "ajoute un événement", "ajouter un événement", "réunion", "agenda"],
                          "en": ["event", "new event", "add event", "add an event", "appointment", "meeting", "schedule"]},
                words={"fr": "agenda calendrier rendez-vous réunion", "en": "calendar appointment meeting"},
                guess=hooks.command_guess, preview=hooks.command_preview, run=hooks.command_run),
    ],
    ai_brief=hooks.AI_BRIEF,
    ai_actions=[
        AIAction(name="list_events", description="Events between two moments (dates or ISO times in the person's zone), optionally matching words "
                                                 "(title, place or label) and/or with a label (tag: one label name, any case or accents, e.g. "
                                                 "\"anniversaire\"). Each event comes with its label.",
                 parameters={"type": "object", "properties": {"start": _STR, "end": _STR, "query": _STR,
                                                              "tag": {"type": "string", "description": "a label name: only the events with that label"}},
                             "required": ["start", "end"]},
                 run=hooks.ai_list_events),
        AIAction(name="find_free_slots", description="Free slots of at least duration_minutes between day_start and day_end (HH:MM) on each day from start to end (YYYY-MM-DD).",
                 parameters={"type": "object", "properties": {"start": _STR, "end": _STR, "duration_minutes": {"type": "integer"},
                                                              "day_start": _STR, "day_end": _STR, "calendar_ids": {"type": "array"}},
                             "required": ["start", "end"]},
                 run=hooks.ai_find_free_slots),
        AIAction(name="create_event", description="Create an event (title, start, end, all_day, location, notes, calendar name or id, repeat as an RRULE, reminders in minutes before).",
                 parameters={"type": "object", "properties": {"title": _STR, "start": _STR, "end": _STR, "all_day": {"type": "boolean"},
                                                              "location": _STR, "notes": _STR, "calendar_id": {"type": "integer"},
                                                              "calendar": _STR, "repeat": _STR, "reminders": {"type": "array"}},
                             "required": ["title", "start"]},
                 run=hooks.ai_create_event, writes=True, undo=hooks.ai_undo),
        AIAction(name="move_event", description="Move an event (or one occurrence: occurrence from list_events, scope this|following|all) to a new start (and end).",
                 parameters={"type": "object", "properties": {"id": {"type": "integer"}, "start": _STR, "end": _STR, "occurrence": _STR,
                                                              "scope": {"type": "string", "enum": ["this", "following", "all"]}},
                             "required": ["id", "start"]},
                 run=hooks.ai_move_event, writes=True),
        AIAction(name="update_event", description="Change the title, place or notes of an event (scope this|following|all for a repeating one).",
                 parameters={"type": "object", "properties": {"id": {"type": "integer"}, "title": _STR, "location": _STR, "notes": _STR,
                                                              "occurrence": _STR, "scope": {"type": "string", "enum": ["this", "following", "all"]}},
                             "required": ["id"]},
                 run=hooks.ai_update_event, writes=True),
        AIAction(name="delete_event", description="Delete an event, or one occurrence of a repeating one (occurrence + scope this|following|all).",
                 parameters={"type": "object", "properties": {"id": {"type": "integer"}, "occurrence": _STR,
                                                              "scope": {"type": "string", "enum": ["this", "following", "all"]}},
                             "required": ["id"]},
                 run=hooks.ai_delete_event, writes=True, destructive=True),
        AIAction(name="calendars", description="The person's calendars (own, shared, synced) with what they may do in each.",
                 parameters={"type": "object", "properties": {}}, run=hooks.ai_calendars),
    ],
)
