"""Time zones and money, the two things a trip must get exactly right.

A booking endpoint is a wall-clock local time (``YYYY-MM-DDTHH:MM``, as printed on the ticket) plus the IANA zone of
that place (``Europe/Lisbon``). The moment it refers to comes from the zone database, so changes of hour and long
flights come out right. A wall time that does not exist (the spring-forward gap) or exists twice (fall back) is read
like Python's ``fold=0``: with the offset in force before the change, the first occurrence.

Amounts are integers in the minor unit of their own currency (cents; whole yen) with the ISO code beside them; a
trip converts with its own rates typed by hand (``per_home``: units of that currency for 1 unit of the trip's).
"""
from __future__ import annotations

import math
import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, available_timezones

UTC = timezone.utc
_ZONES: set | None = None


def valid_zone(name) -> str:
    """The zone name when it is a real IANA zone, else ""."""
    global _ZONES
    name = str(name or "").strip()
    if not name or len(name) > 64 or ".." in name or name.startswith("/"):
        return ""
    if _ZONES is None:
        _ZONES = available_timezones()
    return name if name in _ZONES else ""


def zone(name, fallback=None):
    name = valid_zone(name)
    if name:
        return ZoneInfo(name)
    return fallback or UTC


def norm_local(value) -> str:
    """``YYYY-MM-DDTHH:MM`` from a date-time typed or read anywhere ("2026-12-10 9:05", seconds, an offset dropped:
    the wall time is what counts). "" when it cannot be read."""
    if isinstance(value, datetime):
        return value.replace(tzinfo=None).strftime("%Y-%m-%dT%H:%M")
    s = str(value or "").strip().replace(" ", "T")
    if not s:
        return ""
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(?:T(\d{1,2})[:h](\d{2})(?::\d{2}(?:\.\d+)?)?)?(?:Z|[+-]\d{2}:?\d{2})?", s)
    if not m:
        return ""
    try:
        d = date.fromisoformat(m.group(1))
    except ValueError:
        return ""
    hh, mm = (int(m.group(2)), int(m.group(3))) if m.group(2) else (0, 0)
    if hh > 23 or mm > 59:
        return ""
    return f"{d.isoformat()}T{hh:02d}:{mm:02d}"


def norm_day(value) -> str:
    s = str(value or "").strip()[:10]
    try:
        return date.fromisoformat(s).isoformat()
    except ValueError:
        return ""


def norm_hhmm(value) -> str:
    m = re.fullmatch(r"(\d{1,2})(?:[:h](\d{2})?)?", str(value or "").strip().lower())
    if not m:
        return ""
    hh, mm = int(m.group(1)), int(m.group(2) or 0)
    if hh > 23 or mm > 59:
        return ""
    return f"{hh:02d}:{mm:02d}"


def instant(local, tz_name, fallback=None):
    """The aware moment a local wall time in ``tz_name`` refers to (None without a time)."""
    local = norm_local(local)
    if not local:
        return None
    return datetime.fromisoformat(local).replace(tzinfo=zone(tz_name, fallback), fold=0)


def in_gap(local, tz_name) -> bool:
    """True when ``local`` does not exist in ``tz_name`` (clocks jump forward that night)."""
    at = instant(local, tz_name)
    if at is None or not valid_zone(tz_name):
        return False
    back = at.astimezone(UTC).astimezone(at.tzinfo).replace(tzinfo=None)
    return back.strftime("%Y-%m-%dT%H:%M") != norm_local(local)


def duration(start, start_tz, end, end_tz, fallback=None):
    a, b = instant(start, start_tz, fallback), instant(end, end_tz or start_tz, fallback)
    if a is None or b is None:
        return None
    return b.astimezone(UTC) - a.astimezone(UTC)


def abbr(local, tz_name) -> str:
    """"CET", "WEST", "+03"… for a wall time in a zone ("" without a zone)."""
    if not valid_zone(tz_name):
        return ""
    at = instant(local, tz_name)
    return at.strftime("%Z") if at else ""


def day_of(local) -> str:
    return (local or "")[:10]


def time_of(local) -> str:
    return local[11:16] if local and len(local) >= 16 else ""


def date_range(start, end, cap=400) -> list[str]:
    a, b = norm_day(start), norm_day(end) or norm_day(start)
    if not a:
        return []
    d0, d1 = date.fromisoformat(a), date.fromisoformat(b)
    if d1 < d0:
        d0, d1 = d1, d0
    out = []
    while d0 <= d1 and len(out) < cap:
        out.append(d0.isoformat())
        d0 += timedelta(days=1)
    return out


def add_months(d: date, months: int) -> date:
    import calendar
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


# --- Money -----------------------------------------------------------------------------------------------------------

_EXPONENT = {"BIF": 0, "CLP": 0, "DJF": 0, "GNF": 0, "ISK": 0, "JPY": 0, "KMF": 0, "KRW": 0, "PYG": 0, "RWF": 0, "UGX": 0,
             "VND": 0, "VUV": 0, "XAF": 0, "XOF": 0, "XPF": 0, "BHD": 3, "IQD": 3, "JOD": 3, "KWD": 3, "LYD": 3, "OMR": 3, "TND": 3}
SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£", "JPY": "¥", "CHF": "CHF", "CAD": "$ CA", "AUD": "$ AU", "CNY": "¥", "MAD": "MAD"}
CURRENCIES = ["EUR", "USD", "GBP", "CHF", "CAD", "JPY", "MAD", "TND", "SEK", "NOK", "DKK", "PLN", "CZK", "HUF", "RON", "BGN",
              "TRY", "ISK", "AUD", "NZD", "CNY", "HKD", "SGD", "THB", "VND", "IDR", "INR", "KRW", "MXN", "BRL", "ARS", "ZAR", "EGP", "AED", "XOF", "XPF"]


def half_up(x: float) -> int:
    return int(math.floor(x + 0.5))


def exponent(code) -> int:
    return _EXPONENT.get(str(code or "").upper(), 2)


def norm_currency(code, default="EUR") -> str:
    code = str(code or "").strip().upper()
    if code in ("€", "EURO", "EUROS"):
        return "EUR"
    if code == "$":
        return "USD"
    if code == "£":
        return "GBP"
    return code if re.fullmatch(r"[A-Z]{3}", code) else default


def to_minor(amount, code) -> int | None:
    """"45,50" / "1 234.5" / 45.5 → minor units of ``code`` (None when it is not a number)."""
    if amount is None or amount == "":
        return None
    if isinstance(amount, (int, float)):
        v = float(amount)
    else:
        s = str(amount).strip().replace(" ", "").replace("\xa0", "").replace(" ", "")
        s = re.sub(r"[€$£¥]|[A-Za-z]{3}$", "", s)
        if "," in s and "." in s:
            s = s.replace(",", "") if s.rfind(".") > s.rfind(",") else s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", ".")
        try:
            v = float(s)
        except ValueError:
            return None
    if math.isnan(v) or math.isinf(v) or abs(v) > 1e10:
        return None
    return half_up(v * 10 ** exponent(code))


def to_major(minor, code) -> float:
    return (minor or 0) / 10 ** exponent(code)


def major_text(minor, code) -> str:
    """The amount as typed back in a form field ("45.5" → "45.50")."""
    if minor is None:
        return ""
    e = exponent(code)
    return f"{to_major(minor, code):.{e}f}"


def fmt_money(minor, code, lang="fr") -> str:
    if minor is None:
        return ""
    code = norm_currency(code)
    e = exponent(code)
    v = to_major(minor, code)
    neg = v < 0
    s = f"{abs(v):,.{e}f}"
    if e and s.endswith("." + "0" * e) and abs(v) >= 100:
        s = s[: -(e + 1)]
    sym = SYMBOLS.get(code, code)
    if lang == "fr":
        s = s.replace(",", " ").replace(".", ",")
        out = f"{s} {sym}"
    else:
        out = f"{sym}{s}" if len(sym) == 1 else f"{s} {sym}"
    return ("−" if neg else "") + out


def convert(minor, code, home, rate):
    """``minor`` units of ``code`` in minor units of ``home``, ``rate`` = units of ``code`` for 1 ``home`` (None
    when there is no rate)."""
    if minor is None:
        return None
    code, home = norm_currency(code, home), norm_currency(home)
    if code == home:
        return int(minor)
    if not rate:
        return None
    return half_up(to_major(minor, code) / float(rate) * 10 ** exponent(home))
