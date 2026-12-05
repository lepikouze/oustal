"""The suggestions of the core's Ask AI panel on Domus' pages (core API 1.10+), written in the app's locales
(``domus.ask.<page>``). Each can be done with Domus' actions, with Undo, and none needs the web."""
from __future__ import annotations

import re

from oustal_sdk import prompts


def page(path: str) -> str:
    p = (path or "/").split("?", 1)[0]
    m = re.match(r"^/p/\d+(?:/([a-z]+))?", p)
    if not m:
        return "home"
    tab = m.group(1) or "plan"
    return {"i": "item", "r": "room", "clothes": "clothes"}.get(tab, tab if tab in ("plan", "rooms", "items", "papers", "care") else "plan")


def ai_prompts(ctx, path):
    return prompts(ctx, f"domus.ask.{page(path)}")[:6]
