"""What the local model reads for Domus (``ctx.ai(..., images=…)``, core API 1.12), always checked by code before
anything is shown as a proposal:

* "Lire une facture ou une étiquette": an invoice, a receipt or a rating plate → the fields of an item. Dates must be
  real, the purchase not in the future, the end of a warranty after the purchase and within 15 years; an amount must be
  an amount; with the text of a PDF, a date, an amount or a serial number is kept only when it is written in that text.
  The warranty is also looked for by code in that text ("garantie … jusqu'au 01.12.2027", "garantie 2 ans") when the
  model gave none.
* "Préremplir les pièces": the picture of a plan → rooms (name, level, area written on the plan). No shapes: the
  test of 04/12 showed the model places walls only roughly (decision 2 of the spec).
* "Photo du contenu": the picture of an open box → loose things with a quantity.

Nothing here reaches the web."""
from __future__ import annotations

import json
import re
from datetime import date

from . import logic, model, names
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
Answer ONLY one JSON object, no prose: {"name": short name of the thing bought (e.g. "Lave-linge"), "category": one of %s, "brand": "", "model": "", "serial": serial number if written, "bought_on": purchase or invoice date YYYY-MM-DD, "bought_at": shop or seller, "price": total price paid for the thing in euros as a number, "warranty_months": warranty length in months if written, "warranty_end": the date the warranty ends YYYY-MM-DD if written (e.g. "garantie jusqu'au 01.12.2027"), "paper": "invoice" | "warranty" | "label" | "other"}.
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

WARRANTY_YEARS_MAX = 15
_MONTHS = {"janvier": 1, "janv": 1, "january": 1, "jan": 1, "fevrier": 2, "fevr": 2, "fev": 2, "february": 2, "feb": 2, "mars": 3,
           "march": 3, "mar": 3, "avril": 4, "april": 4, "avr": 4, "apr": 4, "mai": 5, "may": 5, "juin": 6, "june": 6, "jun": 6,
           "juillet": 7, "juil": 7, "july": 7, "jul": 7, "aout": 8, "august": 8, "aug": 8, "septembre": 9, "september": 9, "sept": 9,
           "sep": 9, "octobre": 10, "october": 10, "oct": 10, "novembre": 11, "november": 11, "nov": 11, "decembre": 12,
           "december": 12, "dec": 12}
_DAY = (r"(\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{1,2}(?:er|st|nd|rd|th)?\s+[a-z]{3,9}\.?\s+\d{4}"
        r"|[a-z]{3,9}\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})")
_WARRANTY = r"(?:garantie|garanti|garantis|warranty|guarantee|guaranteed)"
_END_FORMS = [
    re.compile(_WARRANTY + r"[^\n]{0,60}?(?:jusqu.?(?:au|a)|valable jusqu.?au|until|till|valid until|expires?(?: on)?|expiring(?: on)?)\s*(?:le\s+|the\s+)?:?\s*" + _DAY),
    re.compile(r"(?:fin|date de fin|expiration|echeance)\s+(?:de\s+(?:la\s+)?)?" + _WARRANTY + r"\s*(?:le\s+)?:?\s*" + _DAY),
    re.compile(_WARRANTY + r"\s+(?:end|expiry|expiration)(?:\s+date)?\s*:?\s*" + _DAY),
]
_LENGTH_FORMS = [
    re.compile(_WARRANTY + r"[^\n.]{0,40}?\b(\d{1,3})\s*(ans?|annees?|years?|yrs?|mois|months?)\b"),
    re.compile(r"\b(\d{1,3})[\s-]*(ans?|years?|year|mois|months?|month)\s+(?:de\s+)?" + _WARRANTY),
]


def _parse_day(s: str) -> str:
    """YYYY-MM-DD of a date written in a folded text ("01.12.2027", "1er decembre 2027", "December 1, 2027"), else ""."""
    s = s.strip().rstrip(".,")
    day = model.norm_day(s)
    if day:
        return day
    m = re.fullmatch(r"(\d{1,2})(?:er|st|nd|rd|th)?\s+([a-z]{3,9})\.?\s+(\d{4})", s) or None
    if m:
        d, mo, y = m.group(1), m.group(2), m.group(3)
    else:
        m = re.fullmatch(r"([a-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", s)
        if not m:
            return ""
        mo, d, y = m.group(1), m.group(2), m.group(3)
    if mo not in _MONTHS:
        return ""
    try:
        return date(int(y), _MONTHS[mo], int(d)).isoformat()
    except ValueError:
        return ""


def warranty_in_text(text: str) -> dict:
    """The warranty written in a document's text, by code: {"warranty_end": "YYYY-MM-DD"} and/or {"warranty_months": n}."""
    t = fold(text).replace("\u2019", "'")
    out = {}
    for form in _END_FORMS:
        m = form.search(t)
        if m and _parse_day(m.group(1)):
            out["warranty_end"] = _parse_day(m.group(1))
            break
    for form in _LENGTH_FORMS:
        for m in form.finditer(t):
            n, unit = int(m.group(1)), m.group(2)
            months = n if unit.startswith("mo") else n * 12
            if 1 <= months <= 120:
                out["warranty_months"] = months
                break
        if "warranty_months" in out:
            break
    return out


def _warranty_end_ok(end: str, bought_on: str | None, today: date) -> bool:
    d = date.fromisoformat(end)
    start = date.fromisoformat(bought_on) if bought_on else date(1980, 1, 1)
    return start < d <= date(today.year + WARRANTY_YEARS_MAX, today.month, min(today.day, 28))


def _warranty_fallback(out: dict, text: str, today: date):
    """Fill the warranty from the text when the model gave none; a written end wins over a length that does not match."""
    if text:
        found = warranty_in_text(text)
        if "warranty_end" not in out and found.get("warranty_end") and _warranty_end_ok(found["warranty_end"], out.get("bought_on"), today):
            out["warranty_end"] = found["warranty_end"]
        if "warranty_months" not in out and "warranty_end" not in out and found.get("warranty_months"):
            out["warranty_months"] = found["warranty_months"]
    if out.get("warranty_end") and out.get("warranty_months") and out.get("bought_on"):
        computed = date.fromisoformat(logic.add_months(out["bought_on"], out["warranty_months"]))
        if abs((computed - date.fromisoformat(out["warranty_end"])).days) > 31:
            del out["warranty_months"]


def check_invoice(raw, text: str, today: date) -> tuple[dict, list[str]]:
    """The fields kept from the model's answer, and the names of the fields dropped by the checks."""
    out, dropped = {}, []
    if not isinstance(raw, dict):
        _warranty_fallback(out, text, today)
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
    end = model.norm_day(raw.get("warranty_end"))
    if end:
        if _warranty_end_ok(end, out.get("bought_on"), today) and (not text or _date_written(end, text)):
            out["warranty_end"] = end
        else:
            dropped.append("warranty_end")
    elif raw.get("warranty_end") not in (None, "", "null"):
        dropped.append("warranty_end")
    _warranty_fallback(out, text, today)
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


def check_rooms(raw, existing_names=(), levels=None, current=None) -> list[dict]:
    """The rooms read on a plan, checked: names tidied (capitals of plans, ``names.tidy_room``), areas between 0.3 and
    500 m², 40 rooms at most.

    ``levels`` (the place's levels, dicts with id and name) and ``current`` (the level shown in the editor): every room
    goes on ``current`` unless the model reports two distinct floors or more; then a floor equivalent to an existing
    level ("RDC" for "Rez-de-chaussée") takes that level (``level_id``), another one keeps its name (a level to create)
    and a room without a floor goes on ``current``.

    ``existing_names``: names of rooms already there (any level), or (level name, room name) pairs; a room of the same
    name or a synonym ("Bains" for "Salle de bains") on the same level is not proposed again. Synonyms read twice on the
    plan (a table of areas and the labels of the drawing) are kept once: the one with an area (else the longest name);
    the others come with ``dup_of`` (the name kept), to be shown unticked."""
    out, seen = [], {}
    items = raw.get("rooms") if isinstance(raw, dict) else raw
    for r in items if isinstance(items, list) else []:
        if not isinstance(r, dict):
            continue
        name = names.tidy_room(line(r.get("name"), 60))
        if not name:
            continue
        level = line(r.get("level"), 40)
        area = r.get("area")
        a = model.cents(area) if area not in (None, "", 0) else None
        area = round(a / 100, 2) if a and 30 <= a <= 50000 else None
        lk, nk = names.level_key(level) if level else "", fold(name).strip()
        twin = seen.get((lk, nk)) or seen.get(("", nk)) or (next((v for (k, n), v in seen.items() if n == nk), None) if not lk else None)
        if twin is not None:                                  # the same name read twice: once, with the area if one had it
            twin["area"] = twin["area"] if twin["area"] is not None else area
            continue
        if len(out) >= MAX_ROOMS:
            break
        out.append({"name": name, "level": level, "area": area})
        seen[(lk, nk)] = out[-1]
    if current is not None:
        _resolve_levels(out, levels or [], current)
    by_level = {}
    for e in existing_names:
        lk, n = (names.level_key(e[0]) if e[0] else "*", e[1]) if isinstance(e, (tuple, list)) else ("*", e)
        by_level.setdefault(lk, set()).add(names.room_key(n))
    every = by_level.get("*", set())
    out = [r for r in out if names.room_key(r["name"]) not in every | by_level.get(names.level_key(r["level"]) if r["level"] else "", set())]
    groups = {}
    for r in out:
        groups.setdefault((names.level_key(r["level"]) if r["level"] else "", names.room_key(r["name"])), []).append(r)
    for g in groups.values():
        if len(g) < 2:
            continue
        keep = max(g, key=lambda r: (r["area"] is not None, len(r["name"]), -out.index(r)))
        for r in g:
            if r is not keep:
                r["dup_of"] = keep["name"]
    return out


def _resolve_levels(rooms, levels, current):
    floors = {names.level_key(r["level"]) for r in rooms if r["level"]}
    if len(floors) < 2:
        for r in rooms:
            r["level"], r["level_id"] = current["name"], current["id"]
        return
    spelled = {}
    for r in rooms:
        lv = names.find_level(levels, r["level"]) if r["level"] else current
        if lv is not None:
            r["level"], r["level_id"] = lv["name"], lv["id"]
        else:                                                # a new floor, one spelling for all its rooms
            r["level"] = spelled.setdefault(names.level_key(r["level"]), r["level"])


def read_plan(ctx, picture: bytes, existing_names=(), levels=None, current=None) -> list[dict]:
    """Rooms read on a plan's picture (already reduced). Raises AIError."""
    answer = ctx.ai("List the rooms of this plan.", system=PLAN_SYSTEM, max_tokens=1200, timeout=240, images=[picture])
    return check_rooms(parse_json(answer), existing_names, levels, current)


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
