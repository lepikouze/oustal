"""The suggestions of the core's Ask AI panel on Meals' pages (core API 1.10), written in the app's locales
(``meals.ask.<page>``): what to cook on Recipes, the open recipe, the week's menu, the shopping list. Each can be done
with Meals' actions (``__init__.py``), with Undo; none needs the web."""
from __future__ import annotations

import re

from oustal_sdk import prompts


def page(path: str) -> str:
    p = (path or "/").split("?", 1)[0]
    if re.match(r"^/r/\d+/cook", p):
        return "cook"
    if re.match(r"^/r/\d+", p):
        return "recipe"
    if p.startswith("/plan"):
        return "plan"
    if p.startswith("/shopping"):
        return "shopping"
    return "recipes"


def ai_prompts(ctx, path):
    return prompts(ctx, f"meals.ask.{page(path)}")[:6]
