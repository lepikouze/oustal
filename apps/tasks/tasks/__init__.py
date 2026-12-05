"""Tasks & reminders. Only imports ``oustal_sdk`` (and FastAPI, provided by the core image).

Tabs Today / Upcoming / Lists / Settings, a task editor (notes, day and time, reminders, repeat, priority, list, tags,
steps), plain-language quick add in French and English, lists shared with other accounts, reminders delivered by the
core, and everything Today and the palette need. The assistant (lot 5) gets typed actions through ``ai_actions``."""
from oustal_sdk import AIAction, AppSpec, Command, MenuItem, PrimaryAction, Tab, TodaySection

from . import hooks, prompts
from .routes import router

_IDS = {"type": "array", "items": {"type": "integer"}}

APP = AppSpec(
    router=router,
    tabs=[Tab("today", "tasks.tab.today", "sun", "/"), Tab("upcoming", "tasks.tab.upcoming", "calendar-days", "/upcoming"),
          Tab("lists", "tasks.tab.lists", "list", "/lists"), Tab("settings", "tasks.tab.settings", "sliders-horizontal", "/settings")],
    primary_action=PrimaryAction("tasks.new", "plus", "/?new=1"),
    menu=[MenuItem("tasks.menu.new_list", "list-plus", "/lists?new=1"), MenuItem("tasks.menu.download", "download", "/export.json")],
    today=hooks.today_card,
    today_sections=[TodaySection("tasks", "tasks.card.title", order=70)],
    day=hooks.day,
    attention=hooks.attention,
    reminders=hooks.reminders,
    recent=hooks.recent,
    search=hooks.search,
    badge=hooks.badge,
    to_text=hooks.to_text,
    ai_context=hooks.ai_context,
    ai_prompts=prompts.ai_prompts,
    commands=[
        Command(name="new_task", label="tasks.cmd.new", hint="tasks.cmd.hint", icon="list-todo",
                triggers={"fr": ["tâche", "tache", "nouvelle tâche", "ajoute une tâche", "ajouter une tâche", "ajoute tâche", "à faire"],
                          "en": ["task", "new task", "add task", "add a task", "todo", "to do", "to-do"]},
                words={"fr": "nouvelle ajouter faire liste", "en": "new add todo list"},
                guess=hooks.command_guess, preview=hooks.command_preview, run=hooks.command_run),
        Command(name="remind", label="tasks.cmd.remind", hint="tasks.cmd.remind_hint", icon="bell",
                triggers={"fr": ["rappelle-moi", "rappelle moi", "rappel", "nouveau rappel", "ajoute un rappel"],
                          "en": ["remind me", "remind me to", "reminder", "new reminder", "add reminder", "add a reminder"]},
                words={"fr": "rappel alarme", "en": "reminder alarm"},
                preview=hooks.remind_preview, run=hooks.remind_run),
    ],
    ai_brief=hooks.AI_BRIEF,
    ai_actions=[
        AIAction(name="add_tasks", description="Add 1-100 tasks (title, notes, list name — created if new —, due, time, alerts, repeat, priority, tags, steps).",
                 parameters={"type": "object", "properties": {"tasks": {"type": "array", "items": hooks.AI_ACTIONS_SPEC["task_item"]}},
                             "required": ["tasks"]}, run=hooks.ai_add_tasks, writes=True, undo=hooks.ai_undo),
        AIAction(name="update_task", description="Change some fields of a task (only those given); add_steps appends steps.",
                 parameters={"type": "object", "properties": {"id": {"type": "integer"}, "title": {"type": "string"}, "notes": {"type": "string"},
                                                              "due": {"type": "string"}, "time": {"type": "string"}, "priority": {"type": "integer"},
                                                              "tags": {"type": "array"}, "alerts": {"type": "array"}, "repeat": {"type": "object"},
                                                              "add_steps": {"type": "array"}}, "required": ["id"]},
                 run=hooks.ai_update_task, writes=True, undo=hooks.ai_undo),
        AIAction(name="complete_tasks", description="Tick tasks off (a repeat moves to its next day), or reopen them with done=false.",
                 parameters={"type": "object", "properties": {"ids": _IDS, "done": {"type": "boolean"}}, "required": ["ids"]},
                 run=hooks.ai_complete_tasks, writes=True, undo=hooks.ai_undo),
        AIAction(name="postpone_tasks", description="Move tasks to a day (YYYY-MM-DD) or by N days; overdue=true moves every overdue task.",
                 parameters={"type": "object", "properties": {"ids": _IDS, "day": {"type": "string"}, "days": {"type": "integer"},
                                                              "overdue": {"type": "boolean"}}},
                 run=hooks.ai_postpone_tasks, writes=True, undo=hooks.ai_undo),
        AIAction(name="delete_tasks", description="Delete tasks.", parameters={"type": "object", "properties": {"ids": _IDS}, "required": ["ids"]},
                 run=hooks.ai_delete_tasks, writes=True, destructive=True, undo=hooks.ai_undo),
        AIAction(name="find_tasks", description="Find tasks by keywords (every word must match the title, the notes or a tag name) and/or by tag "
                                                "(tag: one tag name, any case or accents, e.g. \"courses\"); open ones unless include_done. "
                                                "Each task comes with its tags.",
                 parameters={"type": "object", "properties": {"query": {"type": "string"}, "include_done": {"type": "boolean"},
                                                              "tag": {"type": "string", "description": "a tag name: only the tasks with that tag"}}},
                 run=hooks.ai_find_tasks),
        AIAction(name="tasks_between", description="Tasks due between two days (start included, end excluded, YYYY-MM-DD), open ones unless include_done, with their tags.",
                 parameters={"type": "object", "properties": {"start": {"type": "string"}, "end": {"type": "string"},
                                                              "include_done": {"type": "boolean"}}, "required": ["start", "end"]},
                 run=hooks.ai_tasks_between),
        AIAction(name="agenda", description="Today's and overdue tasks with their ids, and what was done today; with done_since "
                                            "(YYYY-MM-DD), every task ticked off since that day (\"what did I do this week\").",
                 parameters={"type": "object", "properties": {"done_since": {"type": "string"}}}, run=hooks.ai_agenda),
    ],
)
