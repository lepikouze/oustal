"""The suggestions of the core's Ask AI panel on Daily's pages (core API 1.10), written in the app's locales
(``daily.ask.<page>``): the front page and the list, the stories saved for later, the open story. Each one is answered
from the person's stories with Daily's actions (no web search)."""
from __future__ import annotations

import re

from oustal_sdk import prompts


def page(path: str) -> str:
    p = (path or "/").split("?", 1)[0]
    if re.match(r"^/s/\d+", p):
        return "story"
    if p.startswith("/saved"):
        return "saved"
    return "front"


def ai_prompts(ctx, path):
    return prompts(ctx, f"daily.ask.{page(path)}")[:6]
