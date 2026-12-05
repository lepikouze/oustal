"""Meals and the assistant. Since 1.2.0 the help of the local model goes through the core's Ask AI panel and the chat:
its prompts (``prompts.py``) send a request, and the model answers with Meals' actions, each with Undo (find recipes,
the household's recipes that use what is at hand, keep a recipe it wrote, fill the empty meals of the week, add the
week to the shopping list, clear what is ticked). This module keeps the part done by code, without a model."""
from __future__ import annotations

import re

from . import ingredients as ing_mod


def matching_recipes(conn, have: str, limit=5) -> list[dict]:
    """The household's recipes that use the most of the foods listed (code, no model): [{id, title, used, missing}]."""
    wanted = {ing_mod.food_key(x) for x in re.split(r"[,;\n]| et | and ", have or "") if ing_mod.food_key(x)}
    if not wanted:
        return []
    out = []
    for r in conn.execute("SELECT id, title FROM recipes WHERE deleted_at IS NULL"):
        keys = {row["food_key"] for row in conn.execute("SELECT food_key FROM ingredients WHERE recipe_id = ?", (r["id"],))}
        used = {w for w in wanted if any(w == k or w in k.split() or k in w for k in keys if k)}
        if used:
            out.append({"id": r["id"], "title": r["title"], "used": len(used), "missing": max(0, len(keys) - len(used))})
    out.sort(key=lambda x: (-x["used"], x["missing"], x["title"]))
    return out[:limit]


__all__ = ["matching_recipes"]
