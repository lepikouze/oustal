"""Times and repeats of events. Pure functions, no database.

Storage
-------
- A timed event keeps its start and end as UTC instants (``2026-12-01T08:00:00Z``) and the time zone it was written in
  (``tz``, Europe/Paris by default): a repeat runs in that zone, so a 9:00 meeting stays at 9:00 across a clock change.
- An all-day event keeps dates (``2026-12-01``); its end is the day after the last day (as in iCalendar).
- A repeat is an iCalendar RRULE value (``FREQ=WEEKLY;BYDAY=MO,TH;UNTIL=20270101T225959Z``), the same text CalDAV
  and Google use, so sync never translates rules.
- An occurrence is named by its original start, a *stamp*: ``20261201T080000Z`` (timed, UTC) or ``20261201``
  (all-day). ``exdates`` lists the stamps deleted from a series; an edited occurrence is an *override* row carrying
  the stamp it replaces (``recurrence_id``), like a VEVENT with RECURRENCE-ID.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Iterable, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dateutil.rrule import rrulestr

UTC = timezone.utc
DEFAULT_TZ = "Europe/Paris"
FREQS = ("DAILY", "WEEKLY", "MONTHLY", "YEARLY")
DAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]
MAX_OCCURRENCES = 2000
FAR = "9999-12-31T00:00:00Z"


# --- Time zones and stored values -------------------------------------------------------------------------------------

def zone(name: Optional[str]) -> ZoneInfo:
    try:
        return ZoneInfo(name or DEFAULT_TZ)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(DEFAULT_TZ)


def valid_zone(name) -> bool:
    try:
        ZoneInfo(str(name))
        return bool(name)
    except (ZoneInfoNotFoundError, ValueError):
        return False


def iso_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def parse_stored(value: str, all_day: bool):
    """A stored start or end: a ``date`` for all-day events, an aware UTC ``datetime`` otherwise."""
    return date.fromisoformat(value[:10]) if all_day else parse_utc(value)


def to_stored(value, all_day: bool) -> str:
    if all_day:
        return (value.date() if isinstance(value, datetime) else value).isoformat()
    return iso_utc(value)


def stamp_of(start, all_day: bool) -> str:
    """The stamp naming an occurrence (its original start)."""
    if all_day:
        d = start.date() if isinstance(start, datetime) else start
        return d.strftime("%Y%m%d")
    return start.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def parse_stamp(stamp: str, tz: Optional[ZoneInfo] = None):
    """A stamp back to a date (all-day) or an aware UTC datetime. Also reads ``20261201T090000`` (local, in ``tz``)."""
    s = stamp.strip()
    if re.fullmatch(r"\d{8}", s):
        return datetime.strptime(s, "%Y%m%d").date()
    if s.endswith("Z"):
        return datetime.strptime(s, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    return datetime.strptime(s, "%Y%m%dT%H%M%S").replace(tzinfo=tz or UTC).astimezone(UTC)


def day_bounds(day: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """Start and end (exclusive) of a local day, as UTC instants (23 or 25 hours on a clock change)."""
    a = datetime.combine(day, time(0), tzinfo=tz)
    b = datetime.combine(day + timedelta(days=1), time(0), tzinfo=tz)
    return a.astimezone(UTC), b.astimezone(UTC)


def local_dt(day: date, clock: str, tz: ZoneInfo) -> datetime:
    """A wall-clock time of a day in ``tz`` (a time inside a spring-forward gap gets the offset before the gap)."""
    h, m = (int(x) for x in clock.split(":"))
    return datetime.combine(day, time(h, m), tzinfo=tz)


# --- RRULE text --------------------------------------------------------------------------------------------------------

def parse_rule(text: str) -> dict:
    """``FREQ=WEEKLY;BYDAY=MO`` → ``{"FREQ": "WEEKLY", "BYDAY": "MO"}`` (a leading ``RRULE:`` is dropped)."""
    text = (text or "").strip()
    if text.upper().startswith("RRULE:"):
        text = text[6:]
    out = {}
    for part in text.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip().upper()] = v.strip().upper() if k.strip().upper() != "UNTIL" else v.strip()
    return out


ORDER = ["FREQ", "INTERVAL", "BYDAY", "BYMONTHDAY", "BYMONTH", "BYSETPOS", "COUNT", "UNTIL", "WKST"]


def format_rule(parts: dict) -> str:
    keys = [k for k in ORDER if k in parts] + sorted(k for k in parts if k not in ORDER)
    return ";".join(f"{k}={parts[k]}" for k in keys if parts[k] not in ("", None))


def clean_rule(text: str, all_day: bool, tz_name: str = DEFAULT_TZ) -> str:
    """A rule we can expand: known FREQ, sane INTERVAL/COUNT, UNTIL written the way RFC 5545 wants it for this event
    (a date for all-day events, a UTC time for timed ones). Unknown parts are kept (BYMONTH, BYSETPOS…). "" if unusable."""
    p = parse_rule(text)
    if p.get("FREQ") not in FREQS:
        return ""
    if "INTERVAL" in p:
        try:
            n = max(1, min(int(p["INTERVAL"]), 999))
        except ValueError:
            n = 1
        if n == 1:
            p.pop("INTERVAL")
        else:
            p["INTERVAL"] = str(n)
    if "COUNT" in p:
        try:
            p["COUNT"] = str(max(1, min(int(p["COUNT"]), 9999)))
        except ValueError:
            p.pop("COUNT")
    if "UNTIL" in p:
        if "COUNT" in p:
            p.pop("COUNT")
        until = _until_value(p["UNTIL"], all_day, zone(tz_name))
        if until is None:
            p.pop("UNTIL")
        else:
            p["UNTIL"] = until
    try:
        _rule_obj(format_rule(p), datetime(2026, 1, 1, 9, 0, tzinfo=zone(tz_name)) if not all_day else datetime(2026, 1, 1))
    except (ValueError, TypeError):
        return ""
    return format_rule(p)


def _until_value(raw: str, all_day: bool, tz: ZoneInfo) -> Optional[str]:
    raw = raw.strip()
    try:
        if re.fullmatch(r"\d{8}", raw):
            d = datetime.strptime(raw, "%Y%m%d").date()
            if all_day:
                return raw
            end = datetime.combine(d, time(23, 59, 59), tzinfo=tz)
            return end.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
        if re.fullmatch(r"\d{8}T\d{6}Z?", raw):
            if raw.endswith("Z"):
                dt = datetime.strptime(raw, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
            else:
                dt = datetime.strptime(raw, "%Y%m%dT%H%M%S").replace(tzinfo=tz)
            if all_day:
                return dt.astimezone(tz).strftime("%Y%m%d")
            return dt.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    except ValueError:
        return None
    return None


def _rule_obj(text: str, dtstart: datetime):
    return rrulestr("RRULE:" + text, dtstart=dtstart, forceset=False, cache=False)


def build_rule(freq: str, interval: int = 1, weekdays: Iterable[int] = (), month_mode: str = "", start_local=None,
               until: Optional[date] = None, count: Optional[int] = None, all_day: bool = False,
               tz_name: str = DEFAULT_TZ) -> str:
    """The rule of the editor's choices. ``freq`` daily|weekly|monthly|yearly|weekdays; ``month_mode`` "day" (the 14th)
    or "nth" (the 2nd Tuesday, "last" for a 5th); ``weekdays`` 0 = Monday."""
    freq = (freq or "").lower()
    p: dict = {}
    if freq == "weekdays":
        p = {"FREQ": "WEEKLY", "BYDAY": "MO,TU,WE,TH,FR"}
    elif freq.upper() in FREQS:
        p["FREQ"] = freq.upper()
        if interval and int(interval) > 1:
            p["INTERVAL"] = str(int(interval))
        days = sorted({int(d) for d in weekdays if 0 <= int(d) <= 6})
        if p["FREQ"] == "WEEKLY" and days:
            p["BYDAY"] = ",".join(DAYS[d] for d in days)
        if p["FREQ"] == "MONTHLY" and month_mode == "nth" and start_local is not None:
            p["BYDAY"] = f"{nth_of(start_local)}{DAYS[start_local.weekday()]}"
    else:
        return ""
    if until:
        p["UNTIL"] = until.strftime("%Y%m%d")
    elif count:
        p["COUNT"] = str(int(count))
    return clean_rule(format_rule(p), all_day, tz_name)


def nth_of(d) -> int:
    """Which weekday of its month a date is: 1–4, or -1 for the last (a 5th)."""
    n = (d.day - 1) // 7 + 1
    return -1 if n == 5 else n


def rule_choice(text: str) -> dict:
    """What the editor shows for a stored rule: ``{"freq", "interval", "weekdays", "month_mode", "until", "count"}``."""
    p = parse_rule(text)
    if not p:
        return {"freq": "", "interval": 1, "weekdays": [], "month_mode": "day", "until": "", "count": ""}
    days = []
    nth = False
    for token in filter(None, p.get("BYDAY", "").split(",")):
        m = re.fullmatch(r"([+-]?\d+)?(MO|TU|WE|TH|FR|SA|SU)", token)
        if m:
            days.append(DAYS.index(m.group(2)))
            nth = nth or bool(m.group(1))
    until = ""
    if p.get("UNTIL"):
        raw = p["UNTIL"]
        until = f"{raw[0:4]}-{raw[4:6]}-{raw[6:8]}"
    freq = p["FREQ"].lower()
    if freq == "weekly" and sorted(days) == [0, 1, 2, 3, 4] and p.get("INTERVAL", "1") == "1":
        freq = "weekdays"
    return {"freq": freq, "interval": int(p.get("INTERVAL", "1")), "weekdays": sorted(set(days)),
            "month_mode": "nth" if nth else "day", "until": until, "count": p.get("COUNT", "")}


# --- Expansion -------------------------------------------------------------------------------------------------------

def _dtstart(start, all_day: bool, tz: ZoneInfo) -> datetime:
    if all_day:
        return datetime.combine(start, time(0))
    return start.astimezone(tz)


def _to_value(local: datetime, all_day: bool):
    return local.date() if all_day else local.astimezone(UTC)


def occurrences(start, end, all_day: bool, tz_name: str, rule: str, exdates: Iterable[str], range_start: datetime,
                range_end: datetime, skip: Iterable[str] = ()) -> list[tuple[str, object, object]]:
    """``(stamp, start, end)`` of each occurrence overlapping ``[range_start, range_end)`` (UTC instants). For all-day
    events start/end are dates, compared with the range read in ``tz_name``. ``skip`` holds stamps replaced by
    overrides (they are listed separately)."""
    tz = zone(tz_name)
    duration = end - start
    gone = set(exdates or ()) | set(skip or ())

    def overlaps(s, e):
        if all_day:
            a, b = datetime.combine(s, time(0), tzinfo=tz), datetime.combine(e, time(0), tzinfo=tz)
            return a < range_end and b > range_start
        return s < range_end and e > range_start

    if not rule:
        st = stamp_of(start, all_day)
        return [(st, start, end)] if overlaps(start, end) and st not in gone else []
    try:
        obj = _rule_obj(rule, _dtstart(start, all_day, tz))
    except (ValueError, TypeError):
        return [(stamp_of(start, all_day), start, end)] if overlaps(start, end) else []
    pad = duration if isinstance(duration, timedelta) else timedelta(days=duration)
    if all_day:
        a = datetime.combine((range_start.astimezone(tz) - pad).date() - timedelta(days=1), time(0))
        b = datetime.combine(range_end.astimezone(tz).date() + timedelta(days=1), time(0))
    else:
        a = (range_start - pad - timedelta(days=1)).astimezone(tz)
        b = (range_end + timedelta(days=1)).astimezone(tz)
    out = []
    for local in obj.between(a, b, inc=True):
        s = _to_value(local, all_day)
        e = s + duration
        st = stamp_of(s, all_day)
        if st in gone or not overlaps(s, e):
            continue
        out.append((st, s, e))
        if len(out) >= MAX_OCCURRENCES:
            break
    return out


def is_occurrence(start, all_day: bool, tz_name: str, rule: str, stamp: str) -> bool:
    """Whether ``stamp`` is one of the series' occurrences (before exceptions)."""
    try:
        when = parse_stamp(stamp, zone(tz_name))
    except ValueError:
        return False
    if all_day:
        if not isinstance(when, date) or isinstance(when, datetime):
            return False
        a = datetime.combine(when, time(0), tzinfo=zone(tz_name))
        found = occurrences(start, start + timedelta(days=1), True, tz_name, rule, (), a, a + timedelta(days=1))
    else:
        if not isinstance(when, datetime):
            return False
        found = occurrences(start, start + timedelta(minutes=1), False, tz_name, rule, (), when, when + timedelta(minutes=1))
    return any(st == stamp for st, _s, _e in found)


def last_end(start, end, all_day: bool, tz_name: str, rule: str) -> Optional[object]:
    """When the final occurrence ends, None for a series without end."""
    if not rule:
        return end
    p = parse_rule(rule)
    if "UNTIL" not in p and "COUNT" not in p:
        return None
    tz = zone(tz_name)
    try:
        obj = _rule_obj(rule, _dtstart(start, all_day, tz))
    except (ValueError, TypeError):
        return end
    last = None
    for i, local in enumerate(obj):
        last = local
        if i > 20000:
            return None
    if last is None:
        return end
    return _to_value(last, all_day) + (end - start)


def span(start, end, all_day: bool, tz_name: str, rule: str) -> tuple[str, str]:
    """UTC bounds of every occurrence, padded for all-day events (dates mean different instants in each zone): what
    range queries filter on before expanding."""
    if all_day:
        a = datetime.combine(start, time(0), tzinfo=UTC) - timedelta(hours=15)
        le = last_end(start, end, True, tz_name, rule)
        b = FAR if le is None else iso_utc(datetime.combine(le, time(0), tzinfo=UTC) + timedelta(hours=15))
        return iso_utc(a), b
    le = last_end(start, end, False, tz_name, rule)
    return iso_utc(start), FAR if le is None else iso_utc(le)


def count_before(start, all_day: bool, tz_name: str, rule: str, stamp: str) -> int:
    """How many occurrences come before the one named ``stamp``."""
    tz = zone(tz_name)
    obj = _rule_obj(rule, _dtstart(start, all_day, tz))
    when = parse_stamp(stamp, tz)
    n = 0
    for local in obj:
        if _to_value(local, all_day) >= when:
            break
        n += 1
        if n > 20000:
            break
    return n


def truncate_before(rule: str, start, all_day: bool, tz_name: str, stamp: str) -> str:
    """The rule ending just before the occurrence ``stamp`` ("this and following" cuts a series in two)."""
    p = parse_rule(rule)
    p.pop("COUNT", None)
    when = parse_stamp(stamp, zone(tz_name))
    if all_day:
        p["UNTIL"] = (when - timedelta(days=1)).strftime("%Y%m%d")
    else:
        p["UNTIL"] = (when - timedelta(seconds=1)).strftime("%Y%m%dT%H%M%SZ")
    return format_rule(p)


def remaining_rule(rule: str, start, all_day: bool, tz_name: str, stamp: str) -> str:
    """The rule of the second half of a cut series (a COUNT keeps only the occurrences left)."""
    p = parse_rule(rule)
    if "COUNT" in p:
        left = int(p["COUNT"]) - count_before(start, all_day, tz_name, rule, stamp)
        p["COUNT"] = str(max(1, left))
    return format_rule(p)


def shift_stamp(stamp: str, delta: timedelta, all_day: bool) -> str:
    when = parse_stamp(stamp)
    if all_day:
        return (when + timedelta(days=delta.days)).strftime("%Y%m%d")
    return (when + delta).strftime("%Y%m%dT%H%M%SZ")


# --- Words ----------------------------------------------------------------------------------------------------------

WORDS = {
    "fr": {"days": ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"],
           "short": ["lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."],
           "months": ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
                      "novembre", "décembre"],
           "every": {"DAILY": ("Tous les jours", "Tous les {n} jours"), "WEEKLY": ("Toutes les semaines", "Toutes les {n} semaines"),
                     "MONTHLY": ("Tous les mois", "Tous les {n} mois"), "YEARLY": ("Tous les ans", "Tous les {n} ans")},
           "on": " le ", "weekdays": "Tous les jours de la semaine (lun.–ven.)", "until": ", jusqu'au {d}",
           "count": ", {n} fois", "nth": {1: "1er", 2: "2e", 3: "3e", 4: "4e", -1: "dernier"}, "day_n": "le {n}"},
    "en": {"days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
           "short": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
           "months": ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
                      "November", "December"],
           "every": {"DAILY": ("Every day", "Every {n} days"), "WEEKLY": ("Every week", "Every {n} weeks"),
                     "MONTHLY": ("Every month", "Every {n} months"), "YEARLY": ("Every year", "Every {n} years")},
           "on": " on ", "weekdays": "Every weekday (Mon–Fri)", "until": ", until {d}", "count": ", {n} times",
           "nth": {1: "1st", 2: "2nd", 3: "3rd", 4: "4th", -1: "last"}, "day_n": "day {n}"},
}


def describe(rule: str, start_local, lang: str = "fr") -> str:
    """"Toutes les 2 semaines le lundi, jeudi, jusqu'au 1 mars 2027" / "Every 2 weeks on Mon, Thu, until 1 March 2027"."""
    if not rule:
        return ""
    w = WORDS.get(lang, WORDS["fr"])
    c = rule_choice(rule)
    p = parse_rule(rule)
    if c["freq"] == "weekdays":
        text = w["weekdays"]
    else:
        n = c["interval"]
        one, many = w["every"][p["FREQ"]]
        text = one if n == 1 else many.format(n=n)
        if p["FREQ"] == "WEEKLY" and c["weekdays"]:
            names = [w["short"][d] for d in c["weekdays"]] if len(c["weekdays"]) > 1 else [w["days"][c["weekdays"][0]]]
            text += w["on"] + ", ".join(names)
        elif p["FREQ"] == "MONTHLY" and start_local is not None:
            if c["month_mode"] == "nth":
                text += w["on"] + f"{w['nth'][nth_of(start_local)]} {w['days'][start_local.weekday()]}"
            else:
                text += " " + w["day_n"].format(n=start_local.day) if lang != "fr" else f" le {start_local.day}"
        elif p["FREQ"] == "YEARLY" and start_local is not None:
            text += (f" le {start_local.day} {w['months'][start_local.month - 1]}" if lang == "fr"
                     else f" on {w['months'][start_local.month - 1]} {start_local.day}")
    if c["until"]:
        d = date.fromisoformat(c["until"])
        label = f"{d.day} {w['months'][d.month - 1]} {d.year}"
        text += w["until"].format(d=label)
    elif c["count"]:
        text += w["count"].format(n=c["count"])
    return text
