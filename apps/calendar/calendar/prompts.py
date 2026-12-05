"""The suggestions of the core's Ask AI panel on the Calendar's pages (core API 1.10), written in the app's locales
(``cal.ask.<page>``): the day or week shown, the month, the open event, the calendars' settings. Each one is done with
the Calendar's actions (and Tasks' when it is there: "Prépare une tâche")."""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit

from oustal_sdk import prompts

from . import model


def view_of(ctx, path: str) -> str:
    q = parse_qs(urlsplit(path or "/").query)
    v = (q.get("view") or [""])[0]
    if v in model.VIEWS:
        return v
    try:
        return model.prefs(ctx)["view"]
    except Exception:
        return "week"


def page(ctx, path: str) -> str:
    p = urlsplit(path or "/").path or "/"
    if re.match(r"^/e/\d+", p):
        return "event"
    if p.startswith("/settings"):
        return "settings"
    if p == "/":
        return "month" if view_of(ctx, path) == "month" else "week"
    return "week"


def ai_prompts(ctx, path):
    where = page(ctx, path)
    out = prompts(ctx, f"cal.ask.{where}")
    if where == "event":
        try:
            if "tasks__add_tasks" in ctx.actions():
                out = out[:3] + prompts(ctx, "cal.ask.event_task") + out[3:]
        except Exception:
            pass
    return out[:6]
