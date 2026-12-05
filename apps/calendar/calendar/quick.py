"""Quick add for events in French and English (decision 1): "dentiste jeudi 10h", "dîner chez Paul samedi 20h-23h",
"lunch with Sam fri 1pm for 90 min", "yoga tous les mardis 18h30", "vacances du 21 au 28 décembre".

Days, times and repeats come from the core (``oustal_sdk.when``); this module adds what only events need:

- time ranges: 20h-23h, de 20h à 23h, 14:00–15:30, 7-9pm, from 10 to 11:30;
- lengths: pendant 2h, pendant 1h30, pendant 45 min, for 2 hours, for 90 min, for an hour, for half an hour;
- all day: "toute la journée", "all day"; day ranges: "du 21 au 28 décembre", "from 21 to 28 December";
- a place: "@ Café de Flore", "at Mum's", "à Lyon" (a capitalised word: "à 10h" stays a time).

No time at all gives an all-day event (as Google does); a length without a time starts at the next hour today (9:00
another day); no day means today (the next matching day for a repeat). The words found are cut out of the title.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional

from oustal_sdk.when import MONTHS, fold, parse

from . import recur

T = r"(?:\d{1,2}(?:[h:]\d{2}|h)?\s*(?:am|pm)?|midi|minuit|noon|midnight)"
_RANGE = re.compile(rf"(?:\b(?:de|from|entre)\s+)?(?<![\d/])(?P<a>{T})\s*(?:-|–|—|\bà\b|\ba\b|\bto\b|\buntil\b|\btill\b|\bet\b|\band\b|jusqu'?à)\s*(?P<b>{T})(?![\d/])", re.I)
_LEN = re.compile(r"\b(?:pendant|durant|for)\s+(?:(?P<h>\d{1,2})\s*(?:h|heures?|hours?|hrs?)\s*(?P<hm>\d{1,2})?\s*(?:min)?|"
                  r"(?P<m>\d{1,3})\s*(?:min|minutes?|mins?)|(?P<an>an?|une?)\s+(?:hour|heure)|(?P<half>half an hour|une demi-heure|1/2\s*h))\b", re.I)
_ALLDAY = re.compile(r"\b(?:toute la journ[ée]e|all[- ]day|journ[ée]e enti[èe]re|whole day)\b", re.I)
_MONTH_WORDS = "|".join(sorted(MONTHS, key=len, reverse=True))
_DAYS_RANGE = re.compile(r"\b(?:du|from)\s+(?P<a>\d{1,2})(?:er|st|nd|rd|th)?\s+(?:au|to|until|-)\s+(?P<b>\d{1,2})(?:st|nd|rd|th)?\s+(?P<mo>[^\W\d_]+)", re.I)
_PLACE_AT = re.compile(r"(?:\s|^)@\s*(?P<p>[^@]+?)\s*$")
_PLACE_WORD = re.compile(r"\s(?:at|à)\s+(?P<p>(?:[A-ZÀ-ÖØ-Þ][\w'’.-]*|l[ae']\s*[A-ZÀ-ÖØ-Þ][\w'’.-]*)(?:\s+[\w'’.-]+){0,4})\s*$")
_TIMEWORD = re.compile(r"^(?:\d|midi|minuit|noon|midnight)", re.I)
_TRAIL = re.compile(r"(?:\s+(?:le|la|à|a|on|at|de|du|for|pour|from|et|and|-|–|,))+\s*$", re.I)
_LEAD = re.compile(r"^\s*(?:(?:le|on|at|à|pour|for|-|–|,)\s+)+", re.I)


@dataclass
class QuickEvent:
    title: str
    all_day: bool
    start: object                  # aware datetime, or a date (all-day)
    end: object                    # exclusive
    rrule: str = ""
    location: str = ""
    saw_day: bool = False
    saw_time: bool = False
    pieces: list = field(default_factory=list)


def _clock(token: str) -> Optional[tuple[int, int, str]]:
    t = token.strip().lower()
    if t in ("midi", "noon"):
        return 12, 0, "x"
    if t in ("minuit", "midnight"):
        return 0, 0, "x"
    m = re.fullmatch(r"(\d{1,2})(?:[h:](\d{2})|h)?\s*(am|pm)?", t)
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3) or ""
    unit = "h" if ("h" in t or ":" in t) else ""
    if ap:
        if h > 12:
            return None
        h = (h % 12) + (12 if ap == "pm" else 0)
    if h > 23 or mi > 59:
        return None
    return h, mi, ap or unit


def _range(text):
    """A time range: returns (text with the range replaced by its start, end "HH:MM") or (text, None)."""
    for m in _RANGE.finditer(text):
        a, b = _clock(m.group("a")), _clock(m.group("b"))
        if not a or not b:
            continue
        if not (a[2] or b[2] or re.match(r"\s*(?:de|from|entre)\b", m.group(0), re.I)):
            continue                                         # "3-4" alone may be a date: not a time range
        ah, am_, bh, bm = a[0], a[1], b[0], b[1]
        raw_a = m.group("a").lower()
        if b[2] in ("am", "pm") and a[2] == "" and "pm" not in raw_a and "am" not in raw_a:
            cand = ah % 12 + (12 if b[2] == "pm" else 0)
            if cand * 60 + am_ < bh * 60 + bm:
                ah = cand
            elif b[2] == "pm" and ah < 12:
                ah = ah                                      # 11-1pm: 11:00 → 13:00
        elif a[2] in ("", "h") and b[2] in ("", "h") and 1 <= ah <= 7 and bh <= 11 and not re.search(r"h|:", raw_a):
            ah, bh = ah + 12, bh + 12 if bh < 12 else bh       # "from 7 to 9": the evening
        start = f"{ah:02d}:{am_:02d}"
        return text[:m.start()] + f" {start} " + text[m.end():], f"{bh:02d}:{bm:02d}"
    return text, None


def _length(text):
    m = _LEN.search(text)
    if not m:
        return text, None
    if m.group("half"):
        minutes = 30
    elif m.group("an"):
        minutes = 60
    elif m.group("m"):
        minutes = int(m.group("m"))
    else:
        minutes = int(m.group("h")) * 60 + int(m.group("hm") or 0)
    if not 0 < minutes <= 24 * 60 * 14:
        return text, None
    return (text[:m.start()] + " " + text[m.end():]), minutes


def _rrule(rep, start_day: date, all_day: bool, tz_name: str) -> str:
    p = {"FREQ": rep.freq.upper()}
    if rep.interval and rep.interval > 1:
        p["INTERVAL"] = str(rep.interval)
    if rep.freq == "weekly" and rep.weekdays:
        p["BYDAY"] = ",".join(recur.DAYS[d] for d in sorted(set(rep.weekdays)))
    if rep.freq == "monthly" and rep.month_day:
        p["BYMONTHDAY"] = str(rep.month_day)
    if rep.until:
        p["UNTIL"] = rep.until.strftime("%Y%m%d")
    return recur.clean_rule(recur.format_rule(p), all_day, tz_name)


def _first_day(rep, today: date) -> date:
    """The first day a repeat without a day falls on (today or after)."""
    if rep.freq == "weekly" and rep.weekdays:
        for i in range(7):
            d = today + timedelta(days=i)
            if d.weekday() in rep.weekdays:
                return d
    if rep.freq == "monthly" and rep.month_day:
        d = today
        for _ in range(62):
            if d.day == rep.month_day:
                return d
            d += timedelta(days=1)
    return today


def _clean_title(text: str) -> str:
    t = " ".join(text.split())
    t = _TRAIL.sub("", t)
    t = _LEAD.sub("", t)
    return t.strip(" -–,")


def parse_event(text: str, now: datetime, week_start: int = 0) -> QuickEvent:
    """Read a quick-add line. ``now`` is aware, in the person's time zone (new events are written in it)."""
    tz = now.tzinfo
    tz_name = getattr(tz, "key", None) or recur.DEFAULT_TZ
    today = now.date()
    src = " " + (text or "").strip() + " "
    pieces = []
    all_day = False
    if _ALLDAY.search(src):
        src = _ALLDAY.sub(" ", src)
        all_day = True
        pieces.append("all_day")
    day_range = None
    m = _DAYS_RANGE.search(src)
    if m and fold(m.group("mo")).rstrip(".") in MONTHS:
        mo = MONTHS[fold(m.group("mo")).rstrip(".")]
        a, b = int(m.group("a")), int(m.group("b"))
        year = today.year
        try:
            first = date(year, mo, a)
            if first < today - timedelta(days=1):
                first = date(year + 1, mo, a)
            last = date(first.year, mo, b) if b >= a else date(first.year + (mo == 12), mo % 12 + 1, b)
            day_range = (first, last)
            src = src[:m.start()] + " " + src[m.end():]
            all_day = True
            pieces.append("range")
        except ValueError:
            day_range = None
    src, end_clock = _range(src)
    src, minutes = _length(src)
    location = ""
    m = _PLACE_AT.search(src.rstrip())
    if m:
        location = m.group("p").strip()
        src = src.rstrip()[:m.start()]
    w = parse(src, today, week_start=week_start, repeats=True)
    rest = w.rest
    if not location:
        m = _PLACE_WORD.search(" " + rest)
        if m and not _TIMEWORD.match(m.group("p")):
            location = m.group("p").strip()
            rest = (" " + rest)[:m.start()]
    title = _clean_title(rest)
    if day_range:
        start, end = day_range[0], day_range[1] + timedelta(days=1)
        return QuickEvent(title, True, start, end, "", location, True, False, pieces)
    day = w.day
    if w.repeat and day is None:
        day = _first_day(w.repeat, today)
    saw_day = w.day is not None
    clock = w.time if not all_day else None
    if clock is None and minutes and not all_day:
        if (day or today) == today:
            nxt = (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
            clock = nxt.strftime("%H:%M")
            day = nxt.date()
        else:
            clock = "09:00"
    day = day or today
    rule = _rrule(w.repeat, day, clock is None, tz_name) if w.repeat else ""
    if clock is None:
        return QuickEvent(title, True, day, day + timedelta(days=1), rule, location, saw_day, False, pieces)
    start = recur.local_dt(day, clock, tz)
    if end_clock:
        end = recur.local_dt(day, end_clock, tz)
        if end <= start:
            end = recur.local_dt(day + timedelta(days=1), end_clock, tz)
    elif minutes:
        end = start + timedelta(minutes=minutes)
    else:
        end = start + timedelta(hours=1)
    return QuickEvent(title, False, start.astimezone(recur.UTC), end.astimezone(recur.UTC), rule, location, saw_day, True, pieces)
