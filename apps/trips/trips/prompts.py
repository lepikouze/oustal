"""The suggestions of the core's Ask AI panel on Trips' pages (core API 1.10+), written in the app's locales
(``trips.ask.<page>``). They replace buttons that only ask the assistant ("Check this day", "Suggest ideas",
"Prepare the packing", "Suggest a budget", "Which documents do we need?"): each can be done with Trips' actions,
with Undo, and none needs the web."""
from __future__ import annotations

import re

from oustal_sdk import prompts

from . import views


def page(path: str) -> str:
    p = (path or "/").split("?", 1)[0]
    m = re.match(r"^/t/\d+(?:/([a-z]+))?", p)
    if not m:
        return "home"
    tab = m.group(1) or "plan"
    if tab == "plan" and re.search(r"[?&]d=\d{4}-\d{2}-\d{2}", path or ""):
        return "day"
    return tab if tab in ("plan", "bookings", "documents", "packing", "money", "check") else "plan"


def ai_prompts(ctx, path):
    d = re.search(r"[?&]d=(\d{4}-\d{2}-\d{2})", path or "")
    day = d.group(1) if d else ""
    when = views.day_label(day, views.lang(ctx)) if day else ""
    return prompts(ctx, f"trips.ask.{page(path)}", day=day, when=when)[:6]
