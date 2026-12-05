"""Hello, the demo app. It only imports ``oustal_sdk`` (and FastAPI, provided by the core image)."""
from oustal_sdk import AIAction, AppSpec, MenuItem, PrimaryAction, Tab

from . import logic
from .routes import router

APP = AppSpec(
    router=router,
    tabs=[Tab("home", "hello.tab.home", "hand", "/"), Tab("about", "hello.tab.about", "info", "/about")],
    primary_action=PrimaryAction("hello.new", "plus", "/#new"),
    menu=[MenuItem("hello.tab.about", "info", "/about")],
    today=logic.today_card,
    search=logic.search,
    badge=logic.badge,
    to_text=logic.to_text,
    ai_brief="Hello keeps short greetings written by the user.",
    ai_actions=[
        AIAction(
            name="add_greeting",
            description="Add a greeting for the user.",
            parameters={"type": "object", "properties": {"text": {"type": "string"}},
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
