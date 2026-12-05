"""« Coller une confirmation »: the text of a booking e-mail or PDF, pasted by the person, read by the local model
into bookings; the code then checks what the model gave before anything is saved: known types, readable dates, the
zone of each end (from the airport table, else the trip's), arrival after departure, and numbers (flight, booking
reference) that really appear in the pasted text — anything invented is dropped."""
from __future__ import annotations

import json
import re

from .text import fold

MAX_TEXT = 12000

SYSTEM = """You read travel booking confirmations (e-mails, PDF text) and return the bookings they contain as JSON, nothing else.
Answer exactly: {"bookings": [ ... ]} with one object per flight leg, train, hotel stay, car hire, ferry, bus, tour or ticket:
- type: flight, stay, train, car, bus, ferry, tour, ticket, insurance or other
- title (optional, short), provider (airline, hotel, company), number (flight or train number, e.g. TP437)
- from_code, to_code: IATA airport codes for flights
- from_place, to_place: stations, ports, pick-up places; address for a hotel
- start, end: LOCAL date and time as printed, "YYYY-MM-DDTHH:MM" (no offset, no conversion). A hotel without times: check-in 15:00, check-out 11:00.
- start_tz, end_tz: IANA zone only if you are sure (e.g. "Europe/Lisbon"), else leave out
- terminal, seat, cabin, confirmation (booking reference), cost (number), currency (ISO code), travellers (names as printed)
Never invent anything: leave out every field that is not in the text. One object per leg of a journey with a connection.
If there is no booking in the text, answer {"bookings": []}."""


def prompt(text: str, year_hint: str) -> str:
    return f"Today is {year_hint}. Confirmation text:\n\"\"\"\n{text[:MAX_TEXT]}\n\"\"\""


def parse_answer(answer: str) -> list[dict]:
    """The bookings of the model's answer (JSON, possibly inside a code block or with words around it)."""
    s = (answer or "").strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s)
    start = s.find("{")
    if start < 0:
        start = s.find("[")
    for end in range(len(s), start, -1):
        if start < 0:
            break
        try:
            got = json.loads(s[start:end])
        except ValueError:
            continue
        if isinstance(got, dict):
            got = got.get("bookings", [])
        return [b for b in got if isinstance(b, dict)] if isinstance(got, list) else []
    return []


def _present(value, text_folded) -> bool:
    v = re.sub(r"\s+", "", fold(value))
    return bool(v) and v in re.sub(r"\s+", "", text_folded)


def clean(rows: list[dict], text: str, travellers: list[dict]) -> tuple[list[dict], list[str]]:
    """Fields the model gave, kept only when they can be trusted: flight / train numbers and booking references must
    appear in the text; traveller names become the trip's travellers (unknown names are left out)."""
    f = fold(text)
    by_name = {fold(t["name"]).strip(): t["id"] for t in travellers}
    notes = []
    out = []
    for r in rows[:30]:
        r = {k: v for k, v in r.items() if v not in (None, "", [])}
        for key in ("number", "confirmation"):
            if r.get(key) and not _present(str(r[key]), f):
                notes.append(f"dropped {key} {r[key]!r}")
                r.pop(key)
        for key in ("from_code", "to_code"):
            if r.get(key) and str(r[key]).upper() not in text.upper():
                notes.append(f"dropped {key} {r[key]!r}")
                r.pop(key)
        names = r.pop("travellers", None) or []
        ids = []
        for n in names if isinstance(names, list) else [names]:
            n = fold(str(n)).strip()
            hit = by_name.get(n) or next((i for k, i in by_name.items() if k and (k in n or n in k)), None)
            if hit and hit not in ids:
                ids.append(hit)
        if ids:
            r["travellers"] = ids
        if r.get("cost") is not None and not isinstance(r["cost"], (int, float)):
            r["cost"] = str(r["cost"])
        out.append(r)
    return out, notes
