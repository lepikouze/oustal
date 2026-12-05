"""What the pages show, built from ``model``: times and dates in the person's language, a recipe scaled to a number of
servings (each ingredient split into quantity / food / note for the page), the week's grid, the list by aisle."""
from __future__ import annotations

from datetime import date, timedelta

from . import aisles as aisles_mod
from . import ingredients as ing_mod
from . import model

DAYS = {"fr": ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"],
        "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]}
DAYS_SHORT = {"fr": ["lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."], "en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]}
MONTHS = {"fr": ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."],
          "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]}


def lang(ctx) -> str:
    return "en" if getattr(ctx, "lang", "fr") == "en" else "fr"


def minutes(value, L="fr") -> str:
    if not value:
        return ""
    h, m = divmod(int(value), 60)
    if not h:
        return f"{m} min"
    if not m:
        return f"{h} h"
    return f"{h} h {m:02d}" if L == "fr" else f"{h} h {m} min"


def day_label(d: date, L="fr", short=False) -> str:
    names = (DAYS_SHORT if short else DAYS)[L]
    if L == "fr":
        return f"{names[d.weekday()]} {d.day} {MONTHS[L][d.month - 1]}"
    return f"{names[d.weekday()]} {MONTHS[L][d.month - 1]} {d.day}"


def week_label(a: date, L="fr") -> str:
    b = a + timedelta(days=6)
    if L == "fr":
        if a.month == b.month:
            return f"{a.day} – {b.day} {MONTHS[L][b.month - 1]} {b.year}"
        return f"{a.day} {MONTHS[L][a.month - 1]} – {b.day} {MONTHS[L][b.month - 1]} {b.year}"
    if a.month == b.month:
        return f"{MONTHS[L][a.month - 1]} {a.day} – {b.day}, {b.year}"
    return f"{MONTHS[L][a.month - 1]} {a.day} – {MONTHS[L][b.month - 1]} {b.day}, {b.year}"


def slot_label(ctx, slot) -> str:
    return ctx.t(f"meals.slot.{slot}")


def ingredient_view(i: ing_mod.Ingredient, ui: str = "") -> dict:
    """An ingredient split for the page: the quantity (bold), the food with its connector, the note (muted). ``ui``: the
    interface's language, for the lines that do not say which language they are in."""
    if i.qty is None and not i.unit:
        return {"qty": "", "food": i.food if i.food != i.original or not i.note else i.food, "note": i.note, "section": i.section,
                "original": i.original, "text": ing_mod.line_text(i, ui=ui)}
    return {"qty": ing_mod.qty_text(i, ui=ui), "food": ing_mod.food_text(i, ui=ui), "note": i.note, "section": i.section,
            "original": i.original, "text": ing_mod.line_text(i, ui=ui)}


def scaled(recipe: dict, servings=None, ui: str = "") -> dict:
    """The recipe for ``servings`` people: ingredients scaled (nice fractions), grouped by section."""
    base = recipe["servings"] or 1
    s = model._int(servings, base, 1, 100)
    factor = s / base
    ings = [i.scaled(factor) for i in recipe["ingredients"]]
    groups, current = [], None
    for i in ings:
        if current is None or current["section"] != i.section:
            current = {"section": i.section, "items": []}
            groups.append(current)
        current["items"].append(ingredient_view(i, ui))
    steps, sec = [], None
    for n, st in enumerate(recipe["steps"], 1):
        steps.append({"n": n, "text": st["text"], "section": st["section"] if st["section"] != sec else "", "any_section": st["section"]})
        sec = st["section"]
    return {"servings": s, "factor": factor, "groups": groups, "ingredients": ings, "steps": steps,
            "scaled": abs(factor - 1) > 1e-9}


def week(ctx, conn, start: date) -> dict:
    """The week from Monday ``start``: days × the household's slots, each cell the meal or None."""
    slots = model.slots(conn)
    L = lang(ctx)
    meals = {(m["day"], m["slot"]): m for m in model.plan_between(conn, start, start + timedelta(days=7))}
    today = ctx.now().date()
    days = []
    for i in range(7):
        d = start + timedelta(days=i)
        cells = []
        for s in slots:
            cells.append({"slot": s, "label": slot_label(ctx, s), "meal": meals.get((d.isoformat(), s))})
        days.append({"date": d, "iso": d.isoformat(), "label": day_label(d, L), "short": DAYS_SHORT[L][i], "num": d.day,
                     "is_today": d == today, "is_past": d < today, "cells": cells})
    extra = [m for (k, s), m in meals.items() if s not in slots]          # meals in a slot no longer chosen
    planned = sum(1 for d in days for c in d["cells"] if c["meal"])
    return {"start": start, "iso": start.isoformat(), "label": week_label(start, L), "days": days, "slots": slots,
            "prev": (start - timedelta(days=7)).isoformat(), "next": (start + timedelta(days=7)).isoformat(),
            "this": model.monday(today).isoformat(), "is_this": model.monday(today) == start, "planned": planned,
            "total": 7 * len(slots), "extra": extra, "slot_labels": [(s, slot_label(ctx, s)) for s in slots]}


def shopping(ctx, conn) -> dict:
    groups = model.grouped(conn, lang(ctx))
    for g in groups:
        g["label"] = ctx.t(f"meals.aisle.{g['aisle']}")
    items = [i for g in groups for i in g["items"]]
    return {"groups": groups, "left": sum(1 for i in items if not i["checked"]), "checked": sum(1 for i in items if i["checked"]),
            "total": len(items), "aisles": [(a, ctx.t(f"meals.aisle.{a}")) for a in aisles_mod.AISLES]}
