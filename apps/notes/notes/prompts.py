"""The suggestions of the core's Ask AI panel on Notes' pages (core API 1.10), written in the app's locales
(``notes.ask.<page>``): the notes, the open note (a text or a checklist), a label, the archive. Each one is done with
Notes' actions; "Fais-en des tâches" only shows when Tasks is there to take them. "Suggérer un titre" stays in the
note's menu: it acts on that one note."""
from __future__ import annotations

import re

from oustal_sdk import prompts

from . import model


def page(ctx, path: str) -> str:
    p = (path or "/").split("?", 1)[0]
    m = re.match(r"^/n/([\w-]+)", p)
    if m:
        try:
            n = model.get_note(ctx, m.group(1))
        except (model.NotFound, model.Forbidden):
            return "home"
        return "list" if n["kind"] == "list" else "note"
    if p.startswith("/archive"):
        return "archive"
    if p.startswith("/trash"):
        return "archive"
    if p.startswith("/label/"):
        return "label"
    return "home"


def ai_prompts(ctx, path):
    where = page(ctx, path)
    out = prompts(ctx, f"notes.ask.{where}")
    if where in ("note", "list"):
        try:
            tasks = "tasks__add_tasks" in ctx.actions()
        except Exception:
            tasks = False
        if tasks:
            out = out[:4] + prompts(ctx, "notes.ask.to_tasks") + out[4:]
    return out[:6]
