"""Dates, times and repeats written in plain French or English ("demain 15h", "tous les lundis", "tomorrow at 3pm").

Apps use it for their palette commands and quick adds (decision 1: both languages are understood, whatever the
interface language). Pure functions, no I/O::

    from oustal_sdk.when import parse
    w = parse("acheter du pain demain 8h30", today=date(2026, 11, 28))
    w.rest, w.day, w.time      # "acheter du pain", date(2026, 11, 29), "08:30"
    w = parse("sortir les poubelles tous les mardis 19h", today, repeats=True)
    w.repeat                   # Repeat(freq="weekly", weekdays=[1]), w.time == "19:00"

What is understood (each piece found is cut out of ``rest``):

- days: aujourd'hui / today, demain / tomorrow, après-demain, hier, lundi… / Monday… (next one), "lundi prochain",
  "12/03", "12 mars", "March 12", "le 15" / "on the 15th", "dans 3 jours|semaines|mois|ans" / "in 3 days|weeks|
  months|years", "semaine prochaine" / "next week" (first day of next week, ``week_start``), "mois prochain" /
  "next month" (the 1st), "ce week-end" / "this weekend" (Saturday), "en mars" / "in March" (the 1st, or today in
  the current month); a date without a year that is already past means next year;
- times: 15h, 15h30, 15:30, 3pm, midi / noon, minuit / midnight, "at 5" (1–7 mean the afternoon);
- parts of the day: "demain matin", "ce soir", "cet après-midi", "tomorrow morning", "this evening", "tonight"
  (morning 09:00, afternoon 15:00, evening 18:00, night 20:00, tonight / ce soir 19:00; a time written out wins,
  and "ce soir 8h" / "this evening at 8" is 20:00);
- with ``repeats=True``, repeats: "tous les jours", "toutes les 2 semaines", "chaque mois", "tous les lundis et
  jeudis", "un lundi sur deux", "en semaine", "le 1er de chaque mois", "tous les 12 mars", "every day", "every
  other week", "every Mon and Thu", "every weekday", "every month on the 1st", "every 12 March", "daily",
  "fortnightly"…, followed or not by "après l'avoir fait" / "after done" (counted from completion).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

__all__ = ["When", "Repeat", "parse", "fold", "describe"]

WEEKDAYS = {
    "lundi": 0, "mardi": 1, "mercredi": 2, "jeudi": 3, "vendredi": 4, "samedi": 5, "dimanche": 6,
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
    "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4,
}
MONTHS = {
    "janvier": 1, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6, "juillet": 7, "aout": 8,
    "septembre": 9, "octobre": 10, "novembre": 11, "decembre": 12, "janv": 1, "fevr": 2, "fev": 2, "avr": 4,
    "juil": 7, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12, "jan": 1, "feb": 2, "mar": 3, "apr": 4,
    "jun": 6, "jul": 7, "aug": 8, "sep": 9,
}
_WD = "|".join(sorted(WEEKDAYS, key=len, reverse=True))
_MO = "|".join(sorted(MONTHS, key=len, reverse=True))
_PRE = r"(?:(?:a|at|le|on|pour|for|for the|d'ici|by)\s+)?"


@dataclass
class Repeat:
    """A repeat rule: every ``interval`` days / weeks / months / years. ``weekdays`` (0 = Monday) for weekly rules,
    ``month_day`` (1–31) for monthly ones; ``from_completion`` counts from the day it is done."""
    freq: str = "weekly"                       # daily | weekly | monthly | yearly
    interval: int = 1
    weekdays: list = field(default_factory=list)
    month_day: Optional[int] = None
    from_completion: bool = False
    until: Optional[date] = None


@dataclass
class When:
    rest: str                      # the text without the date, time and repeat words
    day: Optional[date] = None
    time: Optional[str] = None     # "HH:MM"
    repeat: Optional[Repeat] = None

    @property
    def found(self) -> bool:
        return self.day is not None or self.time is not None


def fold(text: str) -> str:
    """Lower case without accents, same length as ``text`` (so positions match the original)."""
    out = []
    for ch in text:
        base = unicodedata.normalize("NFKD", ch)
        out.append((base[0] if base and unicodedata.combining(base[-1]) else ch).lower()[:1] or ch)
    return "".join(out)


def _clock(h: int, m: int = 0) -> Optional[str]:
    return f"{h:02d}:{m:02d}" if 0 <= h <= 23 and 0 <= m <= 59 else None


def _next_weekday(today: date, wd: int, allow_today: bool = False) -> date:
    """The coming ``wd`` (a weekday named on that very day means next week, unless ``allow_today``)."""
    delta = (wd - today.weekday()) % 7
    return today + timedelta(days=delta if (delta or allow_today) else 7)


def _safe_date(y, m, d):
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _add_months(d: date, n: int, dom: Optional[int] = None) -> date:
    import calendar
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(dom or d.day, calendar.monthrange(y, m)[1]))


def _future(today: date, m: int, d: int, y: Optional[int]):
    if y is not None:
        return _safe_date(y if y > 99 else 2000 + y, m, d)
    found = _safe_date(today.year, m, d)
    if found and found < today:
        found = _safe_date(today.year + 1, m, d)
    return found


NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
           "nine": 9, "ten": 10, "other": 2, "un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5,
           "sept": 7, "huit": 8, "neuf": 9, "dix": 10, "quinze": 15}
_NUM = "|".join(sorted(NUMBERS, key=len, reverse=True))
# Weekdays as repeats name them (plurals allowed: "tous les lundis").
REPEAT_DAYS = {"lundi": 0, "mardi": 1, "mercredi": 2, "jeudi": 3, "vendredi": 4, "samedi": 5, "dimanche": 6,
               "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6,
               "mon": 0, "tue": 1, "tues": 1, "wed": 2, "weds": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4, "sat": 5,
               "sun": 6}
_RWD = "(?:" + "|".join(sorted(REPEAT_DAYS, key=len, reverse=True)) + ")s?"
UNITS = {"day": "daily", "days": "daily", "jour": "daily", "jours": "daily", "week": "weekly", "weeks": "weekly",
         "semaine": "weekly", "semaines": "weekly", "month": "monthly", "months": "monthly", "mois": "monthly",
         "year": "yearly", "years": "yearly", "an": "yearly", "ans": "yearly", "annee": "yearly", "annees": "yearly"}
_UNIT_EN = r"(?:day|week|month|year)s?"
_UNIT_FR = r"(?:jours?|semaines?|mois|ans|annees?)"
PARTS = {"morning": "09:00", "afternoon": "15:00", "evening": "18:00", "night": "20:00", "tonight": "19:00"}
_PART_WORDS = {"matin": "morning", "morning": "morning", "matinee": "morning", "apres-midi": "afternoon",
               "apres midi": "afternoon", "afternoon": "afternoon", "soir": "evening", "soiree": "evening",
               "evening": "evening", "night": "night", "nuit": "night"}
_B, _E = r"(?<![\w'])", r"(?![\w])"


def _num(word: str) -> int:
    return int(word) if word.isdigit() else NUMBERS.get(word, 1)


def _days_in(text: str) -> list:
    found = re.findall("|".join(sorted(REPEAT_DAYS, key=len, reverse=True)), text)
    return sorted({REPEAT_DAYS[w] for w in found})


def _repeat_rules():
    """(regex, fn(match) -> (Repeat, day or None) or None). The first that fits wins."""
    def unit(m, n=1):
        return Repeat(freq=UNITS[m], interval=max(1, min(365, n))), None

    def yearly(today, mo, d):
        day = _future(today, MONTHS[mo], int(d), None)
        return (Repeat(freq="yearly"), day) if day else None

    def monthly(d):
        d = int(d)
        return (Repeat(freq="monthly", month_day=d), None) if 1 <= d <= 31 else None

    return [
        # French
        (r"(?:tous|toutes)\s+les\s+jours\s+de\s+la\s+semaine|en\s+semaine|(?:les\s+|chaque\s+)?jours?\s+ouvres?|du\s+lundi\s+au\s+vendredi",
         lambda m, t: (Repeat(freq="weekly", weekdays=[0, 1, 2, 3, 4]), None)),
        (r"(?:tous\s+les|chaque)\s+(?:week-?ends?|fins?\s+de\s+semaine)", lambda m, t: (Repeat(freq="weekly", weekdays=[5, 6]), None)),
        (rf"un\s+(?P<wd>{_RWD})\s+sur\s+deux|(?:tous|toutes)\s+les\s+deux\s+(?P<wd2>{_RWD})",
         lambda m, t: (Repeat(freq="weekly", interval=2, weekdays=_days_in(m.group(0))), None)),
        (rf"(?:tous\s+les|chaque)\s+(?P<days>{_RWD}(?:\s*(?:,|et|&)\s*(?:les\s+)?{_RWD})*)",
         lambda m, t: (Repeat(freq="weekly", weekdays=_days_in(m.group("days"))), None)),
        (rf"(?:tous\s+les|chaque)\s+(?P<d>\d{{1,2}})(?:er)?\s+(?P<mo>{_MO})|chaque\s+annee\s+le\s+(?P<d2>\d{{1,2}})(?:er)?\s+(?P<mo2>{_MO})",
         lambda m, t: yearly(t, m.group("mo") or m.group("mo2"), m.group("d") or m.group("d2"))),
        (r"le\s+(?P<d>\d{1,2})(?:er)?\s+de\s+chaque\s+mois|(?:tous\s+les|chaque)\s+(?P<d2>\d{1,2})(?:er)?\s+du\s+mois|(?:chaque|tous\s+les)\s+mois\s+le\s+(?P<d3>\d{1,2})(?:er)?",
         lambda m, t: monthly(m.group("d") or m.group("d2") or m.group("d3"))),
        (r"tous\s+les\s+quinze\s+jours", lambda m, t: (Repeat(freq="weekly", interval=2), None)),
        (rf"(?:tous|toutes)\s+les\s+(?P<n>\d{{1,3}}|{_NUM})\s+(?P<u>{_UNIT_FR})", lambda m, t: unit(m.group("u"), _num(m.group("n")))),
        (rf"un\s+(?P<u>jour)\s+sur\s+(?P<n>\d{{1,2}}|{_NUM})|une\s+(?P<u2>semaine)\s+sur\s+(?P<n2>\d{{1,2}}|{_NUM})",
         lambda m, t: unit(m.group("u") or m.group("u2"), _num(m.group("n") or m.group("n2")))),
        (rf"(?:tous\s+les|toutes\s+les|chaque)\s+(?P<u>{_UNIT_FR})", lambda m, t: unit(m.group("u"))),
        (r"(?P<w>quotidien(?:ne)?(?:ment)?|hebdomadaire(?:ment)?|hebdo|mensuel(?:le)?(?:ment)?|annuel(?:le)?(?:ment)?)",
         lambda m, t: unit({"q": "jour", "h": "semaine", "m": "mois", "a": "an"}[m.group("w")[0]])),
        # English
        (r"(?:every|each)\s+(?P<w>weekdays?|workdays?|work\s+days?|weekends?)",
         lambda m, t: (Repeat(freq="weekly", weekdays=[5, 6] if "end" in m.group("w") else [0, 1, 2, 3, 4]), None)),
        (rf"(?:every|each)\s+(?P<other>other\s+)?(?P<days>(?:{_RWD})(?:\s*(?:,|and|&|\+)\s*(?:{_RWD}))*)",
         lambda m, t: (Repeat(freq="weekly", interval=2 if m.group("other") else 1, weekdays=_days_in(m.group("days"))), None)),
        (rf"(?:every|each)\s+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<mo>{_MO})|(?:every|each)\s+(?P<mo2>{_MO})\s+(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?",
         lambda m, t: yearly(t, m.group("mo") or m.group("mo2"), m.group("d") or m.group("d2"))),
        (r"(?:every|each)\s+(?:month\s+on\s+)?(?:the\s+)?(?P<d>\d{1,2})(?:st|nd|rd|th)?(?:\s+of\s+(?:the|every)\s+month)?(?!\s*(?:days?|weeks?|months?|years?)\b)",
         lambda m, t: monthly(m.group("d"))),
        (r"(?:every|each)\s+(?P<other>other\s+)?(?P<u>day|week|month|year)", lambda m, t: unit(m.group("u"), 2 if m.group("other") else 1)),
        (rf"(?:every|each)\s+(?P<n>\d{{1,3}}|{_NUM})\s+(?P<u>{_UNIT_EN})", lambda m, t: unit(m.group("u").rstrip("s"), _num(m.group("n")))),
        (r"(?P<w>daily|weekly|fortnightly|monthly|yearly|annually)",
         lambda m, t: (Repeat(freq={"d": "daily", "w": "weekly", "f": "weekly", "m": "monthly"}.get(m.group("w")[0], "yearly"),
                              interval=2 if m.group("w") == "fortnightly" else 1), None)),
    ]


_REPEAT_RULES = [(re.compile(_B + f"(?:{pattern})" + _E), fn) for pattern, fn in _repeat_rules()]
_AFTER_DONE = re.compile(_B + r"(?:after\s+(?:it'?s\s+)?(?:done|completed|completion|finished)|apres\s+(?:l'avoir\s+|l avoir\s+|avoir\s+)?(?:fait|faite|termine|terminee|fini|finie)|une\s+fois\s+(?:fait|faite|termine|terminee|fini|finie))" + _E)
_MONTH_DAY = re.compile(_B + r"(?:(?:on\s+)?the\s+(?P<d>\d{1,2})(?:st|nd|rd|th)?|le\s+(?P<d2>\d{1,2})(?:er)?)" + r"(?![\w:/.]|\s*h\b)")
_ON_DAYS = re.compile(_B + rf"(?:on|le|les)\s+(?P<days>{_RWD}(?:\s*(?:,|and|et|&)\s*{_RWD})*)" + _E)
_MOMENT_DAY = re.compile(_B + r"(?P<day>aujourd'hui|aujourd hui|today|demain|tomorrow|tmrw|tmr)\s+(?:(?:dans\s+la|in\s+the)\s+)?(?P<part>matinee|matin|apres[- ]midi|soiree|soir|nuit|morning|afternoon|evening|night)" + _E)
_MOMENT = re.compile(_B + r"(?:(?:this|in\s+the)\s+(?P<en>morning|afternoon|evening)|(?P<fr>ce\s+matin|cet\s+apres[- ]midi|ce\s+soir|cette\s+nuit|dans\s+la\s+(?:matinee|soiree))|(?P<tonight>tonight))" + _E)


# Each rule: (regex on the folded text, function(match, today, week_start) -> ("day"|"time", value)).
def _rules():
    def rel(days):
        return lambda m, today, ws: ("day", today + timedelta(days=days))

    def weekday(m, today, ws):
        return "day", _next_weekday(today, WEEKDAYS[m.group("wd")])

    def numeric(m, today, ws):
        y = m.group("y")
        return "day", _future(today, int(m.group("m")), int(m.group("d")), int(y) if y else None)

    def day_month(m, today, ws):
        y = m.group("y")
        return "day", _future(today, MONTHS[m.group("mo")], int(m.group("d")), int(y) if y else None)

    def next_week(m, today, ws):
        return "day", today + timedelta(days=(ws - today.weekday()) % 7 or 7)

    def next_month(m, today, ws):
        return "day", _add_months(today.replace(day=1), 1, 1)

    def weekend(m, today, ws):
        return "day", _next_weekday(today, 5, allow_today=True)

    def nth(m, today, ws):
        d = int(m.group("d") or m.group("d2"))
        if not 1 <= d <= 31:
            return "day", None
        here = _safe_date(today.year, today.month, d)
        return "day", here if here and here >= today else _add_months(today.replace(day=1), 1, d)

    def in_month(m, today, ws):
        mo = MONTHS[m.group("mo")]
        return "day", today if mo == today.month else _future(today, mo, 1, None)

    def h_fr(m, today, ws):
        return "time", _clock(int(m.group("h")), int(m.group("m") or 0))

    def colon(m, today, ws):
        return "time", _clock(int(m.group("h")), int(m.group("m")))

    def ampm(m, today, ws):
        h, mi = int(m.group("h")), int(m.group("m") or 0)
        if not 1 <= h <= 12:
            return "time", None
        if m.group("p") == "pm" and h != 12:
            h += 12
        if m.group("p") == "am" and h == 12:
            h = 0
        return "time", _clock(h, mi)

    def bare_at(m, today, ws):
        h = int(m.group("h"))
        return "time", _clock(h + 12 if 1 <= h <= 7 else h, 0)

    return [
        (r"apres[- ]demain|(?:the\s+)?day after tomorrow", rel(2)),
        (r"aujourd'hui|aujourd hui|auj|today|tonight|ce soir", rel(0)),
        (r"demain|tomorrow|tmrw|tmr", rel(1)),
        (r"avant[- ]hier|day before yesterday", rel(-2)),
        (r"hier|yesterday", rel(-1)),
        (r"(?:la\s+)?semaine\s+prochaine|next\s+week", next_week),
        (r"(?:le\s+)?mois\s+prochain|next\s+month", next_month),
        (r"(?:ce\s+|le\s+|this\s+)?week-?end", weekend),
        (r"dans\s+(?P<n>\d{1,3}|" + _NUM + r")\s+(?P<u>jours?|semaines?|mois|ans|annees?)|in\s+(?P<n2>\d{1,3}|" + _NUM + r")\s+(?P<u2>days?|weeks?|months?|years?)", None),
        (rf"(?:(?:next|prochain|ce|this)\s+)?(?P<wd>{_WD})(?:\s+(?:prochain|next))?", weekday),
        (r"(?P<d>\d{1,2})[/.](?P<m>\d{1,2})(?:[/.](?P<y>\d{2,4}))?", numeric),
        (rf"(?:le\s+|the\s+)?(?P<d>\d{{1,2}})(?:er|st|nd|rd|th)?\s+(?:of\s+)?(?P<mo>{_MO})\.?(?:\s+(?P<y>\d{{4}}))?", day_month),
        (rf"(?P<mo>{_MO})\.?\s+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(?P<y>\d{{4}}))?", day_month),
        (r"on\s+the\s+(?P<d>\d{1,2})(?:st|nd|rd|th)?|the\s+(?P<d2>\d{1,2})(?:st|nd|rd|th)|le\s+(?P<d3>\d{1,2})(?:er)?(?![\w:/.]|\s*h\b|\s*\d)",
         lambda m, t, ws: nth(_Pick(d=m.group("d") or m.group("d2") or m.group("d3")), t, ws)),
        (rf"(?:in|by|during|en|d'ici|courant|au\s+mois\s+de)\s+(?P<mo>{_MO})", in_month),
        (r"(?:@\s*)?(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<p>am|pm)", ampm),
        (r"(?P<h>\d{1,2})\s*h\s*(?P<m>\d{2})?", h_fr),
        (r"(?P<h>\d{1,2}):(?P<m>\d{2})", colon),
        (r"midi|noon|midday", lambda m, today, ws: ("time", "12:00")),
        (r"minuit|midnight", lambda m, today, ws: ("time", "00:00")),
        (r"(?:at|@)\s*(?P<h>\d{1,2})(?![\w:])", bare_at),
    ]


class _Pick:
    """A stand-in match for rules that combine several alternatives."""
    def __init__(self, **groups):
        self.groups_ = groups

    def group(self, name):
        return self.groups_.get(name)


_RULES = [(re.compile(rf"(?<![\w'])(?:{_PRE})(?:{pattern})(?![\w])"), fn) for pattern, fn in _rules()]


def _in_days(m, today, ws):
    n = _num(m.group("n") or m.group("n2"))
    unit = m.group("u") or m.group("u2")
    if unit.startswith(("sem", "week")):
        return "day", today + timedelta(days=7 * n)
    if unit.startswith(("mois", "month")):
        return "day", _add_months(today, n)
    if unit.startswith(("an", "year")):
        return "day", _add_months(today, 12 * n)
    return "day", today + timedelta(days=n)


class _Text:
    """The folded text and what rules already took (taken characters become spaces in ``rest``)."""
    def __init__(self, original):
        self.original = original
        self.folded = fold(original)
        self.taken = [False] * len(original)

    def take(self, regex, fn):
        """First match not overlapping what is taken; ``fn(m)`` may refuse it by returning None."""
        for m in regex.finditer(self.folded):
            if any(self.taken[m.start():m.end()]):
                continue
            got = fn(m)
            if got is None:
                continue
            for i in range(m.start(), m.end()):
                self.taken[i] = True
            return got
        return None

    def rest(self):
        rest = "".join(" " if self.taken[i] else ch for i, ch in enumerate(self.original))
        return re.sub(r"\s+", " ", rest).strip(" ,;-")


def parse(text: str, today: date, week_start: int = 0, repeats: bool = False) -> When:
    """Find one day, one time (and with ``repeats=True`` one repeat) in ``text``, French or English. Unknown words stay
    in ``rest``. ``week_start`` (0 = Monday, 6 = Sunday) is the first day of the week for "next week"."""
    src = _Text(text or "")
    found: dict = {}
    if repeats:
        for regex, fn in _REPEAT_RULES:
            got = src.take(regex, lambda m: fn(m, today))
            if got:
                found["repeat"], day = got
                if day:
                    found["day"] = day
                break
        rep = found.get("repeat")
        if rep is not None:
            if rep.freq == "monthly" and not rep.month_day:
                d = src.take(_MONTH_DAY, lambda m: int(m.group("d") or m.group("d2")) if 1 <= int(m.group("d") or m.group("d2")) <= 31 else None)
                rep.month_day = d
            if rep.freq == "weekly" and not rep.weekdays:
                rep.weekdays = src.take(_ON_DAYS, lambda m: _days_in(m.group("days")) or None) or []
            if src.take(_AFTER_DONE, lambda m: True):
                rep.from_completion = True
    part = None
    got = src.take(_MOMENT_DAY, lambda m: (m.group("day"), _PART_WORDS[m.group("part").replace("apres midi", "apres-midi")]))
    if got:
        found.setdefault("day", today + timedelta(days=0 if got[0].startswith(("auj", "tod")) else 1))
        part = got[1]
    else:
        got = src.take(_MOMENT, lambda m: m)
        if got is not None:
            word = got.group("en") or got.group("fr") or "tonight"
            part = ("tonight" if word in ("tonight", "ce soir") else _PART_WORDS.get(word) or
                    _PART_WORDS.get(word.split()[-1].replace("apres-midi", "apres-midi"), "evening"))
            if word.startswith("cet apres"):
                part = "afternoon"
            if word == "cette nuit":
                part = "night"
            found.setdefault("day", today)
    explicit_ampm = False
    for regex, fn in _RULES:
        fn = fn or _in_days
        for m in regex.finditer(src.folded):
            if any(src.taken[m.start():m.end()]):
                continue
            kind, value = fn(m, today, week_start)
            if value is None or kind in found:
                continue
            found[kind] = value
            if kind == "time" and re.search(r"\d\s*(?:am|pm)", m.group(0)):
                explicit_ampm = True
            if kind == "time" and part and re.match(r"\s*(?:at|@)", m.group(0)) and not explicit_ampm and m.group(0).strip()[-1].isdigit() and ":" not in m.group(0):
                h = int(re.findall(r"\d+", m.group(0))[-1])
                found[kind] = _clock(h if part == "morning" else (h + 12 if 1 <= h < 12 else h), 0)
            for i in range(m.start(), m.end()):
                src.taken[i] = True
            break
    if part:
        if "time" not in found:
            found["time"] = PARTS[part]
        elif part != "morning" and not explicit_ampm:
            h, mi = (int(x) for x in found["time"].split(":"))
            if 1 <= h < 12:
                found["time"] = _clock(h + 12, mi)
    return When(rest=src.rest(), day=found.get("day"), time=found.get("time"), repeat=found.get("repeat"))


def describe(w: When, today: date, lang: str = "fr") -> str:
    """Short words for a parsed date ("demain 15:00", "tomorrow 15:00", "lun. 3 nov.")."""
    parts = []
    if w.day is not None:
        delta = (w.day - today).days
        names = {"fr": {-1: "hier", 0: "aujourd'hui", 1: "demain", 2: "après-demain"},
                 "en": {-1: "yesterday", 0: "today", 1: "tomorrow", 2: "in 2 days"}}
        if delta in names.get(lang, names["fr"]):
            parts.append(names.get(lang, names["fr"])[delta])
        elif 0 < delta < 7:
            days = {"fr": ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"],
                    "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]}
            parts.append(days.get(lang, days["fr"])[w.day.weekday()])
        else:
            parts.append(w.day.strftime("%d/%m/%Y") if lang == "fr" else w.day.isoformat())
    if w.time:
        parts.append(w.time)
    return " ".join(parts)
