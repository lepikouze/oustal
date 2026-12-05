"""The suggestions of the core's Ask AI panel on Tasks' pages (core API 1.10), written in the app's locales
(``tasks.ask.<page>``): planning the day on Today (it was a button of the page until 1.4.0), the week on Upcoming,
the list shown, the task open. Each one is done with Tasks' actions, with Undo."""
from __future__ import annotations

import re

from oustal_sdk import prompts


def page(path: str) -> str:
    path = path or "/"
    if re.search(r"[?&]task=\d+", path) or re.match(r"^/t/\d+", path):
        return "task"
    p = path.split("?", 1)[0]
    if p.startswith("/upcoming"):
        return "upcoming"
    if p.startswith("/lists/done"):
        return "done"
    if p.startswith("/lists/high"):
        return "high"
    if re.match(r"^/lists/\d+", p):
        return "list"
    if p.startswith("/lists"):
        return "lists"
    return "today"


def ai_prompts(ctx, path):
    return prompts(ctx, f"tasks.ask.{page(path)}")[:6]
