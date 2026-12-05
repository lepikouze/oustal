"""Quick add: "Payer le loyer le 1er de chaque mois #maison !!!" → the fields of a task.

Dates, times and repeats are Oustal's shared wording (``oustal_sdk.when``, French and English); on top of it:

- priority: ``!1``–``!3``, ``!`` ``!!`` ``!!!`` (1 low … 3 high), ``p1``–``p3`` (p1 = high, like Todoist);
- ``#word``: the first list whose name matches (case, accents and punctuation ignored), else a tag; ``@word``: a tag.

What is left is the title, without a leading "remind me to" / "rappelle-moi de" and a dangling "on" / "le".
Defaults depend on where the text was typed: Today gives today, a list gives that list, a day of Upcoming gives that
day. A time without a day means today; a repeat without a day starts at its first occurrence from today.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

from oustal_sdk.when import fold, parse

from . import recur

_TAKE_PRIORITY = [
    (re.compile(r"(?<!\S)!([1-3])(?!\S)"), lambda m: int(m.group(1))),
    (re.compile(r"(?<!\S)(!{1,3})(?!\S)"), lambda m: len(m.group(1))),
    (re.compile(r"(?<!\S)[pP]([1-3])(?!\S)"), lambda m: 4 - int(m.group(1))),
]
_HASH = re.compile(r"(?<!\S)#([\w-]+)", re.UNICODE)
_AT = re.compile(r"(?<!\S)@([\w-]+)", re.UNICODE)
_LEAD = re.compile(r"^\s*(?:remind\s+me\s+(?:to|about)|remember\s+to|don'?t\s+forget\s+to|rappelle[- ]moi\s+(?:de\s+|d'|d’)?|"
                   r"rappelle[- ]moi|penser\s+[aà]|pense\s+[aà]|n'oublie\s+pas\s+(?:de\s+|d'|d’)?|n’oublie\s+pas\s+(?:de\s+|d'|d’)?)\s*",
                   re.IGNORECASE)
_TAIL = re.compile(r"\s+(?:on|at|by|due|for|every|le|la|à|au|pour|chaque|tous|de)\s*$", re.IGNORECASE)


def norm(text: str) -> str:
    """Lower case, no accents, letters and digits only ("Courses !" and "courses" match)."""
    return re.sub(r"[^\w]+", "", fold(text or "")).replace("_", "")


@dataclass
class Parsed:
    title: str
    due: Optional[date] = None
    time: Optional[str] = None
    repeat: Optional[dict] = None
    priority: Optional[int] = None
    list_id: Optional[int] = None
    list_name: str = ""
    tags: list = field(default_factory=list)


def clean_title(text: str) -> str:
    s = re.sub(r"\s+", " ", text or "").strip()
    s = re.sub(r"\s+[.!,;]+$", "", s)
    for _ in range(2):
        s = _TAIL.sub("", s)
    s = _LEAD.sub("", s)
    return s.strip().strip(",;").strip()


def parse_quick(text: str, today: date, lists=(), week_start: int = 0) -> Parsed:
    """``lists``: ``[(id, name)]`` the person can add to (``#name`` picks one)."""
    w = parse(text or "", today, week_start=week_start, repeats=True)
    s = f" {w.rest} "
    priority = None
    for regex, fn in _TAKE_PRIORITY:
        m = regex.search(s)
        if m:
            priority = fn(m)
            s = s[:m.start()] + " " + s[m.end():]
            break
    list_id, list_name, tags = None, "", []
    by_name = {norm(name): (lid, name) for lid, name in lists}
    for m in list(_HASH.finditer(s)):
        word = m.group(1)
        hit = by_name.get(norm(word))
        if hit and list_id is None:
            list_id, list_name = hit
        elif word not in tags:
            tags.append(word)
    s = _HASH.sub(" ", s)
    for m in _AT.finditer(s):
        if m.group(1) not in tags:
            tags.append(m.group(1))
    s = _AT.sub(" ", s)
    rep = None
    if w.repeat is not None:
        rep = recur.clean({"freq": w.repeat.freq, "interval": w.repeat.interval, "weekdays": w.repeat.weekdays,
                           "month_day": w.repeat.month_day, "from_completion": w.repeat.from_completion})
    due = w.day
    if rep and due is None:
        due = recur.first_due(rep, today)
    if w.time and due is None:
        due = today
    return Parsed(title=clean_title(s), due=due, time=w.time, repeat=rep, priority=priority, list_id=list_id,
                  list_name=list_name, tags=[t[:40] for t in tags][:20])


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text or "")
