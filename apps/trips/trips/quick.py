"""Plain-language input of the palette: "voyage Lisbonne du 10 au 14 décembre", "trip to Rome from May 3 to 7",
"dépense 45 € dîner", "expense 12.50 USD taxi"."""
from __future__ import annotations

import re
from datetime import date

from .text import fold
from . import tz as tzm

_MONTHS = {
    "janvier": 1, "janv": 1, "jan": 1, "january": 1, "fevrier": 2, "fevr": 2, "fev": 2, "feb": 2, "february": 2, "mars": 3, "mar": 3,
    "march": 3, "avril": 4, "avr": 4, "apr": 4, "april": 4, "mai": 5, "may": 5, "juin": 6, "jun": 6, "june": 6, "juillet": 7,
    "juil": 7, "jul": 7, "july": 7, "aout": 8, "aug": 8, "august": 8, "septembre": 9, "sept": 9, "sep": 9, "september": 9,
    "octobre": 10, "oct": 10, "october": 10, "novembre": 11, "nov": 11, "november": 11, "decembre": 12, "dec": 12, "december": 12,
}
_M = "(" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\.?"
_D = r"(\d{1,2})(?:er|st|nd|rd|th)?"
_Y = r"(?:\s+(\d{4}))?"


def _mk(day, month, year, today):
    try:
        d = date(int(year) if year else today.year, month, int(day))
    except ValueError:
        return None
    if not year and d < today:
        try:
            d = d.replace(year=d.year + 1)
        except ValueError:
            return None
    return d


def parse_range(text: str, today: date):
    """(rest of the text, start, end) — the dates as ISO strings or "" when none were found. Understands "du 10 au 14
    décembre", "du 28 décembre au 3 janvier", "10-14 déc.", "from 10 to 14 December", "December 10-14", "May 3 to 7",
    "10/12 au 14/12", and one day ("le 10 décembre")."""
    src = text or ""
    f = fold(src)
    pats = [
        (rf"(?:\bdu\s+|\bfrom\s+)?{_D}\s+{_M}{_Y}\s*(?:au|-|–|to|until|jusqu'au)\s*{_D}\s+{_M}{_Y}", "dmdm"),
        (rf"(?:\bdu\s+|\bfrom\s+)?{_D}\s*(?:au|-|–|to)\s*{_D}\s+{_M}{_Y}", "ddm"),
        (rf"(?:\bfrom\s+)?{_M}\s+{_D}\s*(?:-|–|to|until)\s*(?:{_M}\s+)?{_D}(?:,?\s+(\d{{4}}))?", "mdmd"),
        (r"(?:\bdu\s+|\bfrom\s+)?(\d{1,2})/(\d{1,2})(?:/(\d{4}))?\s*(?:au|-|–|to)\s*(\d{1,2})/(\d{1,2})(?:/(\d{4}))?", "slash"),
        (rf"(?:\ble\s+|\bon\s+)?{_D}\s+{_M}{_Y}", "dm"),
        (rf"(?:\bon\s+)?{_M}\s+{_D}(?:,?\s+(\d{{4}}))?", "md"),
    ]
    for rx, kind in pats:
        m = re.search(rx, f)
        if not m:
            continue
        g = m.groups()
        if kind == "dmdm":
            a = _mk(g[0], _MONTHS[g[1]], g[2] or g[5], today)
            b = _mk(g[3], _MONTHS[g[4]], g[5], today)
        elif kind == "ddm":
            a = _mk(g[0], _MONTHS[g[2]], g[3], today)
            b = _mk(g[1], _MONTHS[g[2]], g[3], today)
        elif kind == "mdmd":
            a = _mk(g[1], _MONTHS[g[0]], g[4], today)
            b = _mk(g[3], _MONTHS[g[2] or g[0]], g[4], today)
        elif kind == "slash":
            a = _mk(g[0], int(g[1]), g[2], today) if 1 <= int(g[1]) <= 12 else None
            b = _mk(g[3], int(g[4]), g[5], today) if 1 <= int(g[4]) <= 12 else None
        elif kind == "dm":
            a = _mk(g[0], _MONTHS[g[1]], g[2], today)
            b = None
        else:
            a = _mk(g[1], _MONTHS[g[0]], g[2], today)
            b = None
        if a is None:
            continue
        if b is not None and b < a:
            try:
                b = b.replace(year=b.year + 1)
            except ValueError:
                b = None
        rest = (src[:m.start()] + " " + src[m.end():]).strip()
        rest = re.sub(r"^(?:à|a|en|au|aux|to|in|pour|for)\s+|\s+(?:du|from|le|on)$", "", rest.strip(), flags=re.I).strip(" ,:-")
        return rest, a.isoformat(), (b or a).isoformat() if b else ""
    rest = re.sub(r"^(?:à|a|en|au|aux|to|in)\s+", "", src.strip(), flags=re.I).strip(" ,:-")
    return rest, "", ""


def parse_expense(text: str, default_currency="EUR"):
    """(amount in minor units, currency, label) of "45 € dîner", "dîner 45,50€", "12.50 USD taxi", "€30 museum"."""
    s = (text or "").strip()
    m = re.search(r"(?:(€|\$|£)\s*)?(\d+(?:[.,]\d{1,2})?)\s*(€|\$|£|eur(?:os?)?\b|dollars?\b|livres?\b|usd\b|gbp\b|chf\b|[A-Za-z]{3}\b)?", s, re.I)
    if not m:
        return None, default_currency, s
    sym = m.group(1) or m.group(3) or ""
    word = {"dollar": "USD", "dollars": "USD", "livre": "GBP", "livres": "GBP", "euro": "EUR", "euros": "EUR"}.get(sym.lower())
    cur = word or (tzm.norm_currency(sym, default_currency) if sym else default_currency)
    if sym and not word and len(sym) == 3 and sym.upper() not in tzm.CURRENCIES:
        cur = default_currency
        label_end = m.start(3)
        m_end = label_end
    else:
        m_end = m.end()
    amount = tzm.to_minor(m.group(2), cur)
    label = (s[:m.start()] + " " + s[m_end:]).strip(" ,:-")
    label = re.sub(r"^(?:pour|for|de|d')\s+", "", label, flags=re.I).strip()
    return amount, cur, label
