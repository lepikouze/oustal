"""A recipe as text: the Markdown file of "Télécharger" and the plain text of "Partager" / "Copier le texte" (the phone's
share sheet). The PDF is the print page (``print.html`` with its own print stylesheet) saved as PDF by the browser."""
from __future__ import annotations

import re

from . import ingredients as ing_mod
from . import views


def _labels(L):
    return {"fr": {"servings": "Pour {n} personnes", "prep": "Préparation", "cook": "Cuisson", "total": "Total",
                   "ingredients": "Ingrédients", "steps": "Étapes", "source": "Source", "notes": "Notes"},
            "en": {"servings": "Serves {n}", "prep": "Prep", "cook": "Cook", "total": "Total",
                   "ingredients": "Ingredients", "steps": "Steps", "source": "Source", "notes": "Notes"}}[L]


def _md_escape(text: str) -> str:
    return re.sub(r"([\\`*_\[\]<>#|])", r"\\\1", text or "")


def markdown(recipe: dict, servings=None, L="fr") -> str:
    s = views.scaled(recipe, servings, L)
    lab = _labels(L)
    out = [f"# {_md_escape(recipe['title'])}", ""]
    if recipe.get("description"):
        out += [_md_escape(recipe["description"]), ""]
    meta = [lab["servings"].format(n=s["servings"])]
    for key, field in (("prep", "prep_min"), ("cook", "cook_min"), ("total", "total_min")):
        if recipe.get(field):
            meta.append(f"{lab[key]} : {views.minutes(recipe[field], L)}" if L == "fr" else f"{lab[key]}: {views.minutes(recipe[field], L)}")
    out += ["- " + m for m in meta] + [""]
    out += [f"## {lab['ingredients']}", ""]
    section = ""
    for i in s["ingredients"]:
        if i.section and i.section != section:
            section = i.section
            out += ["", f"### {_md_escape(section)}", ""]
        out.append(f"- {_md_escape(ing_mod.line_text(i, ui=L))}")
    out += ["", f"## {lab['steps']}", ""]
    section = ""
    n = 0
    for st in recipe["steps"]:
        if st["section"] and st["section"] != section:
            section = st["section"]
            out += ["", f"### {_md_escape(section)}", ""]
            n = 0
        n += 1
        out.append(f"{n}. {_md_escape(st['text'])}")
    if recipe.get("notes"):
        out += ["", f"## {lab['notes']}", "", _md_escape(recipe["notes"])]
    if recipe.get("source_url"):
        out += ["", f"{lab['source']} : <{recipe['source_url']}>" if L == "fr" else f"{lab['source']}: <{recipe['source_url']}>"]
    return "\n".join(out).replace("\n\n\n", "\n\n").strip() + "\n"


def plain(recipe: dict, servings=None, L="fr") -> str:
    """The recipe as plain text for a message (share sheet, copy)."""
    s = views.scaled(recipe, servings, L)
    lab = _labels(L)
    out = [recipe["title"], lab["servings"].format(n=s["servings"])]
    times = [f"{lab[k]} {views.minutes(recipe[f], L)}" for k, f in (("prep", "prep_min"), ("cook", "cook_min")) if recipe.get(f)]
    if times:
        out.append(" · ".join(times))
    out += ["", lab["ingredients"] + " :" if L == "fr" else lab["ingredients"] + ":"]
    out += [f"- {ing_mod.line_text(i, ui=L)}" for i in s["ingredients"]]
    out += ["", lab["steps"] + " :" if L == "fr" else lab["steps"] + ":"]
    out += [f"{n}. {st['text']}" for n, st in enumerate(recipe["steps"], 1)]
    if recipe.get("source_url"):
        out += ["", recipe["source_url"]]
    return "\n".join(out).strip() + "\n"


def filename(title: str, ext: str) -> str:
    base = ing_mod.fold(title)
    base = re.sub(r"[^a-z0-9]+", "-", base).strip("-")[:60] or "recette"
    return f"{base}.{ext}"
