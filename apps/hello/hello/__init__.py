"""Hello, the demo app. It only imports ``oustal_sdk`` (and FastAPI, provided by the core image).

It exercises every hook of the SDK: pages, a Today card with tick boxes, the head of Today and the morning summary
(``day``), "Needs you" (``attention``), reminders, "Pick up where you left off" (``record_open`` + ``recent``), a
palette command in French and English, AI actions, search and a badge."""
from oustal_sdk import AIAction, AppSpec, Command, MenuItem, PrimaryAction, Tab, TodaySection

from . import logic
from .routes import router

APP = AppSpec(
    router=router,
    tabs=[Tab("home", "hello.tab.home", "hand", "/"), Tab("about", "hello.tab.about", "info", "/about")],
    primary_action=PrimaryAction("hello.new", "plus", "/#new"),
    menu=[MenuItem("hello.tab.about", "info", "/about")],
    today=logic.today_card,
    today_sections=[TodaySection("hello", "hello.section", order=70)],
    day=logic.day,
    attention=logic.attention,
    reminders=logic.reminders,
    recent=logic.recent,
    search=logic.search,
    badge=logic.badge,
    to_text=logic.to_text,
    commands=[
        Command(
            name="new_greeting", label="hello.cmd.new", hint="hello.cmd.hint", icon="hand",
            triggers={"fr": ["mot", "nouveau mot", "ajoute un mot", "ajouter un mot"],
                      "en": ["greeting", "new greeting", "add greeting", "add a greeting"]},
            words={"fr": "nouveau ajouter salut", "en": "new add hello hi"},
            guess=logic.command_guess, preview=logic.command_preview, run=logic.command_run,
        ),
    ],
    ai_brief="Hello keeps short greetings written by the user, some planned for a day.",
    ai_actions=[
        AIAction(
            name="add_greeting",
            description="Add a greeting for the user.",
            parameters={"type": "object", "properties": {"text": {"type": "string"},
                                                          "mood": {"type": "string", "enum": list(logic.MOODS)}},
                        "required": ["text"]},
            run=logic.add_greeting_action,
            writes=True,
        ),
        AIAction(
            name="list_greetings",
            description="The user's latest greetings.",
            parameters={"type": "object", "properties": {"limit": {"type": "integer"}}},
            run=logic.list_greetings_action,
        ),
    ],
)
