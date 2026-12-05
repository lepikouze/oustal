"""What the local model reads for Domus (``ctx.ai(..., images=…)``, core API 1.12), always checked by code before
anything is shown as a proposal:

* "Lire une facture ou une étiquette": an invoice, a receipt or a rating plate → the fields of an item. Dates must be
  real and not in the future; an amount must be an amount; with the text of a PDF, a date, an amount or a serial
  number is kept only when it is written in that text.
* "Préremplir les pièces": the picture of a plan → rooms (name, level, area written on the plan). No shapes: the
  test of 04/12 showed the model places walls only roughly (decision 2 of the spec).
* "Photo du contenu": the picture of an open box → loose things with a quantity.

Nothing here reaches the web."""
from __future__ import annotations

import json
import re
from datetime import date

from . import model
from .text import fold, line

MAX_ROOMS = 40
MAX_THINGS = 60


def parse_json(answer: str):
    """The first JSON object or list in a model's answer (code fences and words around it are ignored); None."""
    text = str(answer or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I | re.M)
    pairs = sorted((("{", "}"), ("[", "]")), key=lambda oc: (text.find(oc[0]) < 0, text.find(oc[0])))   # the first one written
    for opener, closer in pairs:
        start = text.find(opener)
        while start >= 0:
            depth = 0
            for i in range(start, len(text)):
                ch = text[i]
                if ch == opener:
                    depth += 1
                elif ch == closer:
                    depth -= 1
                    if depth == 0:
                        try:
                            return json.loads(text[start:i + 1])
                        except ValueError:
                            break
            start = text.find(opener, start + 1)
    return None


# --- Invoices and labels -------------------------------------------------------------------------------------------------------

INVOICE_SYSTEM = """You read a French or English invoice, receipt, warranty card or the rating plate (label) of an appliance for a house inventory.
Answer ONLY one JSON object, no prose: {"name": short name of the thing bought (e.g. "Lave-linge"), "category": one of %s, "brand": "", "model": "", "serial": serial number if written, "bought_on": purchase or invoice date YYYY-MM-DD, "bought_at": shop or seller, "price": total price paid for the thing in euros as a number, "warranty_months": warranty length in months if written, "paper": "invoice" | "warranty" | "label" | "other"}.
Leave a field empty ("" or null) when it is not written. Never invent a serial number, a date or a price. Use the language of the document for the name."""


def _date_written(day: str, text: str) -> bool:
    d = date.fromisoformat(day)
    t = fold(text)
    forms = {d.isoformat(), f"{d.day:02d}/{d.month:02d}/{d.year}", f"{d.day}/{d.month}/{d.year}", f"{d.day:02d}/{d.month:02d}/{d.year % 100:02d}",
             f"{d.day:02d}.{d.month:02d}.{d.year}", f"{d.day:02d}-{d.month:02d}-{d.year}", f"{d.month:02d}/{d.day:02d}/{d.year}"}
    if any(f in t for f in forms):
        return True
    months = [("janvier", "january", "jan"), ("fevrier", "february", "feb"), ("mars", "march", "mar"), ("avril", "april", "apr"),
              ("mai", "may", "may"), ("juin", "june", "jun"), ("juillet", "july", "jul"), ("aout", "august", "aug"),
              ("septembre", "september", "sep"), ("octobre", "october", "oct"), ("novembre", "november", "nov"),
              ("decembre", "december", "dec")][d.month - 1]
    return any(re.search(rf"\b{d.day}(?:er|st|nd|rd|th)?\s+{m}\.?\s+{d.year}\b", t) or re.search(rf"\b{m}\.?\s+{d.day},?\s+{d.year}\b", t)
               for m in months)


def _amount_written(c: int, text: str) -> bool:
    t = text.replace(" ", " ").replace("\xa0", " ")
    euros, cts = divmod(c, 100)
    th = f"{euros:,}"
    forms = {f"{euros},{cts:02d}", f"{euros}.{cts:02d}", f"{th.replace(',', ' ')},{cts:02d}", f"{th.replace(',', '.')},{cts:02d}",
             f"{th}.{cts:02d}"}
    if cts == 0:
        forms |= {f"{euros} €", f"{euros}€", f"{euros} eur", f"€{euros}"}
    low = t.lower()
    return any(f.lower() in low for f in forms if f)


def check_invoice(raw, text: str, today: date) -> tuple[dict, list[str]]:
    """The fields kept from the model's answer, and the names of the fields dropped by the checks."""
    out, dropped = {}, []
    if not isinstance(raw, dict):
        return out, ["all"]
    for k, n in (("name", 120), ("brand", 60), ("model", 80), ("bought_at", 80)):
        v = line(raw.get(k), n)
        if v and v.lower() not in ("null", "none", "n/a", "inconnu", "unknown"):
            out[k] = v
    cat = str(raw.get("category") or "")
    if cat in model.CATEGORIES:
        out["category"] = cat
    serial = line(raw.get("serial"), 60)
    if serial and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ./\-]{2,59}", serial):
        if not text or fold(serial).replace(" ", "") in fold(text).replace(" ", ""):
            out["serial"] = serial
        else:
            dropped.append("serial")
    elif serial:
        dropped.append("serial")
    day = model.norm_day(raw.get("bought_on"))
    if day:
        d = date.fromisoformat(day)
        if d.year < 1980 or d > today:
            dropped.append("bought_on")
        elif text and not _date_written(day, text):
            dropped.append("bought_on")
        else:
            out["bought_on"] = day
    elif raw.get("bought_on"):
        dropped.append("bought_on")
    price = raw.get("price")
    if price not in (None, "", 0):
        c = model.cents(price)
        if c is None or c <= 0 or c > 10_000_000:
            dropped.append("price")
        elif text and not _amount_written(c, text):
            dropped.append("price")
        else:
            out["price"] = c
    months = raw.get("warranty_months")
    if months not in (None, ""):
        m = model._int(months)
        if m is not None and 1 <= m <= 120:
            out["warranty_months"] = m
        else:
            dropped.append("warranty_months")
    paper = str(raw.get("paper") or "")
    out["paper"] = {"invoice": "invoice", "warranty": "warranty", "label": "photo"}.get(paper, "invoice" if out.get("price") else "other")
    return out, dropped


def read_invoice(ctx, data: bytes, today: date) -> tuple[dict, list[str]]:
    """Ask the model about a file (picture or PDF). Raises files.BadFile, AIError."""
    from . import files
    text, picture = files.for_ai(data)
    if not text and not picture:
        raise files.BadFile("unreadable")
    prompt = f"Today is {today.isoformat()}."
    if text:
        prompt += "\nText of the document:\n" + text[:8000]
    else:
        prompt += "\nThe document is the picture."
    answer = ctx.ai(prompt, system=INVOICE_SYSTEM % ", ".join(model.CATEGORIES), max_tokens=500, timeout=240,
                    images=[picture] if picture else None)
    return check_invoice(parse_json(answer), text, today)


# --- Rooms of a plan ---------------------------------------------------------------------------------------------------------------

PLAN_SYSTEM = """You read the picture of a floor plan of a home (from an architect, an estate agent's listing or a scan).
List EVERY room you can read, cupboards and outside spaces included. Answer ONLY a JSON list, no prose:
[{"name": the room's name as written (e.g. "Chambre 1", "Séjour", "WC"), "level": the floor if the plan shows several ("RDC", "Étage"…) else "", "area": the area in m² ONLY when it is written next to the room, else null}].
Do not draw shapes or give coordinates."""


def check_rooms(raw, existing_names=()) -> list[dict]:
    seen = {fold(n).strip() for n in existing_names}
    out = []
    items = raw.get("rooms") if isinstance(raw, dict) else raw
    for r in items if isinstance(items, list) else []:
        if not isinstance(r, dict):
            continue
        name = line(r.get("name"), 60)
        if not name or fold(name).strip() in seen:
            continue
        seen.add(fold(name).strip())
        area = r.get("area")
        a = model.cents(area) if area not in (None, "", 0) else None
        out.append({"name": name, "level": line(r.get("level"), 40), "area": round(a / 100, 2) if a and 30 <= a <= 50000 else None})
        if len(out) >= MAX_ROOMS:
            break
    return out


def read_plan(ctx, picture: bytes, existing_names=()) -> list[dict]:
    """Rooms read on a plan's picture (already reduced). Raises AIError."""
    answer = ctx.ai("List the rooms of this plan.", system=PLAN_SYSTEM, max_tokens=1200, timeout=240, images=[picture])
    return check_rooms(parse_json(answer), existing_names)


# --- What is in a box ------------------------------------------------------------------------------------------------------------

BOX_SYSTEM = """You look at the photo of an open box, a shelf or a cupboard, for a house inventory.
List the things you can see, grouped when identical. Answer ONLY a JSON list, no prose: [{"name": short name in %s (e.g. "guirlande lumineuse"), "qty": how many}].
Do not guess what you cannot see; leave out the box itself."""


def check_things(raw) -> list[dict]:
    out, seen = [], set()
    items = raw.get("things") if isinstance(raw, dict) else raw
    for r in items if isinstance(items, list) else []:
        if isinstance(r, str):
            r = {"name": r, "qty": 1}
        if not isinstance(r, dict):
            continue
        name = line(r.get("name"), 120)
        if not name or fold(name) in seen:
            continue
        seen.add(fold(name))
        out.append({"name": name, "qty": model._int(r.get("qty"), 1, 1, 999)})
        if len(out) >= MAX_THINGS:
            break
    return out


def read_box(ctx, picture: bytes) -> list[dict]:
    lang = "French" if getattr(ctx, "lang", "fr") != "en" else "English"
    answer = ctx.ai("What is in it?", system=BOX_SYSTEM % lang, max_tokens=900, timeout=240, images=[picture])
    return check_things(parse_json(answer))
