"""Words and numbers as people read them, in French and English: dates ("12 mars 2025"), how far a date is ("dans
12 jours", "3 days late"), amounts ("1 299,90 €"), areas ("12,5 m²"), lengths ("4,20 m"), file sizes ("2,4 Mo")."""
from __future__ import annotations

from datetime import date

MONTHS = {"fr": ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."],
          "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]}


def lang(ctx) -> str:
    return "en" if getattr(ctx, "lang", "fr") == "en" else "fr"


def _d(value):
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def day_label(value, lg="fr", year=True) -> str:
    d = _d(value)
    if d is None:
        return ""
    s = f"{d.day} {MONTHS[lg][d.month - 1]}" if lg == "fr" else f"{MONTHS[lg][d.month - 1]} {d.day}"
    if year:
        s += f" {d.year}" if lg == "fr" else f", {d.year}"
    return s


def short_day(value, lg="fr", today=None) -> str:
    """A date without its year when it is this year."""
    d = _d(value)
    if d is None:
        return ""
    return day_label(d, lg, year=today is None or d.year != today.year)


def _num(x: float, lg: str, decimals=2) -> str:
    s = f"{x:,.{decimals}f}"
    if decimals:
        s = s.rstrip("0").rstrip(".")
    return s.replace(",", " ").replace(".", ",") if lg == "fr" else s


def money(cents, lg="fr") -> str:
    if cents is None:
        return ""
    euros = cents / 100
    s = f"{euros:,.2f}" if cents % 100 else f"{euros:,.0f}"
    if lg == "fr":
        return s.replace(",", " ").replace(".", ",") + " €"
    return "€" + s


def money_input(cents) -> str:
    """An amount as typed back in a form ("1299,90")."""
    if cents is None:
        return ""
    return f"{cents // 100},{cents % 100:02d}" if cents % 100 else str(cents // 100)


def area(m2, lg="fr") -> str:
    if m2 is None:
        return ""
    return _num(m2, lg, 1 if m2 < 100 else 0) + " m²"


def length(m, lg="fr") -> str:
    return _num(m, lg, 2) + " m"


def file_size(n, lg="fr") -> str:
    n = int(n or 0)
    unit = ("o", "Ko", "Mo") if lg == "fr" else ("B", "KB", "MB")
    if n < 1024:
        return f"{n} {unit[0]}"
    if n < 1024 * 1024:
        return f"{_num(n / 1024, lg, 0)} {unit[1]}"
    return f"{_num(n / 1024 / 1024, lg, 1)} {unit[2]}"


def when(ctx, value, today: date) -> str:
    """"aujourd'hui", "demain", "dans 12 jours", "en retard de 3 jours", "il y a 2 jours"."""
    d = _d(value)
    if d is None:
        return ""
    n = (d - today).days
    if n == 0:
        return ctx.t("domus.when.today")
    if n == 1:
        return ctx.t("domus.when.tomorrow")
    if n > 1:
        return ctx.t("domus.when.in", n=n) if n <= 60 else short_day(d, lang(ctx), today)
    return ctx.t("domus.when.late", n=-n)
