"""Notes. Only imports ``oustal_sdk`` (and FastAPI, provided by the core image).

Quick notes and checklists on coloured cards, like the reference app: a composer ("Take a note…"), a light rich-text
editor (headings, bold, italic, underline, links) cleaned on the server, lists with sub-items and a ticked section,
autosave with a conflict check, pin / archive / trash (30 days) / restore, colours, labels (the core's tags, decision
13), notes shared with other accounts, keyword search with filters, grid or list layout, manual order by drag and
drop. Today card, recents, palette search and commands, AI actions for the assistant (lot 5), and "Turn into tasks"
through the Tasks app's public action when it is installed. 1.2.0: read-only or read-and-write sharing, "Remind me"
(the core's reminders), pictures kept in the app's database."""
from oustal_sdk import AIAction, AppSpec, Command, MenuItem, PrimaryAction, TodaySection

from . import prompts, hooks
from .routes import router

_ID = {"type": "string"}

APP = AppSpec(
    router=router,
    primary_action=PrimaryAction("notes.new", "plus", "/?new=note"),
    menu=[MenuItem("notes.menu.new_list", "list-checks", "/?new=list"), MenuItem("notes.menu.download", "download", "/export.zip")],
    today=hooks.today_card,
    reminders=hooks.reminders,
    today_sections=[TodaySection("notes", "notes.card.title", order=80)],
    recent=hooks.recent,
    search=hooks.search,
    to_text=hooks.to_text,
    ai_context=hooks.ai_context,
    ai_prompts=prompts.ai_prompts,
    commands=[
        Command(name="new_note", label="notes.cmd.new", hint="notes.cmd.hint", icon="sticky-note",
                triggers={"fr": ["note", "nouvelle note", "ajoute une note", "ajouter une note", "noter", "note que"],
                          "en": ["note", "new note", "add note", "add a note", "take a note", "jot down"]},
                words={"fr": "nouvelle ajouter écrire mémo", "en": "new add write memo"},
                preview=hooks.note_preview, run=hooks.note_run),
        Command(name="new_list", label="notes.cmd.new_list", hint="notes.cmd.list_hint", icon="list-checks",
                triggers={"fr": ["nouvelle liste", "liste", "liste à cocher", "checklist"],
                          "en": ["new list", "list", "checklist", "new checklist"]},
                words={"fr": "liste cocher courses", "en": "list checklist shopping"},
                preview=hooks.list_preview, run=hooks.list_run),
    ],
    ai_brief=hooks.AI_BRIEF,
    ai_actions=[
        AIAction(name="create_note", description="Create a note: a text note (title, text) or a checklist (items), "
                                                 "optionally with labels (tags: label names, made when missing).",
                 parameters={"type": "object", "properties": {"title": {"type": "string"}, "text": {"type": "string"},
                                                              "items": {"type": "array", "items": {"type": "string"}},
                                                              "color": {"type": "string", "enum": ["default", "coral", "peach", "sand", "mint", "sage", "fog", "storm", "dusk", "blossom", "clay", "chalk"]},
                                                              "pinned": {"type": "boolean"},
                                                              "tags": {"type": "array", "items": {"type": "string"},
                                                                       "description": "label names to put on the note (the person's own labels, any case; a missing one is made)"}}},
                 run=hooks.ai_create_note, writes=True, undo=hooks.ai_undo),
        AIAction(name="find_notes", description="Find notes by keywords (every word must match the title, text, an item or a label name) and/or by "
                                                "label (tag: one label name, any case or accents, e.g. \"recettes\"); without either, the latest "
                                                "ones. Each note comes with its labels.",
                 parameters={"type": "object", "properties": {"query": {"type": "string"}, "include_archived": {"type": "boolean"},
                                                              "tag": {"type": "string", "description": "a label name: only the notes with that label"}}},
                 run=hooks.ai_find_notes),
        AIAction(name="read_note", description="Read a note: its text, or its items with their ids and ticks.",
                 parameters={"type": "object", "properties": {"id": _ID}, "required": ["id"]}, run=hooks.ai_read_note),
        AIAction(name="add_to_note", description="Append text to a note, or items to a checklist.",
                 parameters={"type": "object", "properties": {"id": _ID, "text": {"type": "string"},
                                                              "items": {"type": "array", "items": {"type": "string"}}}, "required": ["id"]},
                 run=hooks.ai_add_to_note, writes=True),
        AIAction(name="set_items", description="Replace all the items of a checklist with these, in this order (items whose words "
                                               "stay the same keep their tick), and rename it when a title is given. Meant for "
                                               "a list another app keeps up to date, such as Meals' shopping list.",
                 parameters={"type": "object", "properties": {"id": _ID, "items": {"type": "array", "items": {"type": "string"}},
                                                              "title": {"type": "string"}}, "required": ["id", "items"]},
                 run=hooks.ai_set_items, writes=True, destructive=True),
        AIAction(name="share_note", description="Share a note you own with other accounts of this Oustal, to read and write "
                                                "(role \"write\", the default) or to read only. people: account ids or user names. "
                                                "Meant for a note the household keeps together, such as Meals' shopping list.",
                 parameters={"type": "object", "properties": {"id": _ID, "people": {"type": "array", "items": {"type": "string"}},
                                                              "role": {"type": "string", "enum": ["read", "write"]}},
                             "required": ["id", "people"]},
                 run=hooks.ai_share_note, writes=True),
        AIAction(name="tick_items", description="Tick (or untick with ticked=false) checklist items, by id or exact words.",
                 parameters={"type": "object", "properties": {"id": _ID, "items": {"type": "array", "items": {"type": "string"}},
                                                              "ticked": {"type": "boolean"}}, "required": ["id", "items"]},
                 run=hooks.ai_tick_items, writes=True, undo=hooks.ai_undo),
    ],
)
