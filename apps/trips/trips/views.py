"""Words and numbers as people read them, in French and English: dates ("jeu. 10 déc."), date ranges and nights,
countdowns, durations ("2 h 40"), local times with their zone ("09:05 CET"), amounts ("1 234,50 €"), the texts of the
trip check. Used by the pages, Today, the reminders and the assistant's answers."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from . import logic
from . import tz as tzm

MONTHS = {"fr": ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."],
          "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]}
MONTHS_LONG = {"fr": ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"],
               "en": ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]}
DAYS = {"fr": ["lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."], "en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]}
DAYS_LONG = {"fr": ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"],
             "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]}


def lang(ctx) -> str:
    return "en" if getattr(ctx, "lang", "fr") == "en" else "fr"


def _d(value):
    if isinstance(value, date):
        return value
    s = tzm.norm_day(value)
    return date.fromisoformat(s) if s else None


def day_label(value, lg="fr", weekday=True, year=False) -> str:
    d = _d(value)
    if d is None:
        return ""
    if lg == "fr":
        s = f"{d.day} {MONTHS[lg][d.month - 1]}"
        if weekday:
            s = f"{DAYS[lg][d.weekday()]} {s}"
    else:
        s = f"{MONTHS[lg][d.month - 1]} {d.day}"
        if weekday:
            s = f"{DAYS[lg][d.weekday()]}, {s}"
    return f"{s} {d.year}" if year else s


def day_long(value, lg="fr") -> str:
    d = _d(value)
    if d is None:
        return ""
    if lg == "fr":
        return f"{DAYS_LONG[lg][d.weekday()]} {d.day} {MONTHS_LONG[lg][d.month - 1]}"
    return f"{DAYS_LONG[lg][d.weekday()]}, {MONTHS_LONG[lg][d.month - 1]} {d.day}"


def range_label(start, end, lg="fr", year=True) -> str:
    """"10–14 déc. 2026", "28 déc. – 3 janv. 2027", "Dec 10–14, 2026"."""
    a, b = _d(start), _d(end) or _d(start)
    if a is None:
        return ""
    if a == b:
        return day_label(a, lg, weekday=False, year=year)
    y = f" {b.year}" if year else ""
    if lg == "fr":
        if a.year == b.year and a.month == b.month:
            return f"{a.day}–{b.day} {MONTHS[lg][a.month - 1]}{y}"
        ya = f" {a.year}" if a.year != b.year and year else ""
        return f"{a.day} {MONTHS[lg][a.month - 1]}{ya} – {b.day} {MONTHS[lg][b.month - 1]}{y}"
    if a.year == b.year and a.month == b.month:
        return f"{MONTHS[lg][a.month - 1]} {a.day}–{b.day}" + (f", {b.year}" if year else "")
    ya = f", {a.year}" if a.year != b.year and year else ""
    return f"{MONTHS[lg][a.month - 1]} {a.day}{ya} – {MONTHS[lg][b.month - 1]} {b.day}" + (f", {b.year}" if year else "")


def nights(start, end) -> int:
    a, b = _d(start), _d(end)
    return max(0, (b - a).days) if a and b else 0


def minutes(n, lg="fr") -> str:
    """"2 h 40", "45 min" (fr); "2h 40m", "45 min" (en)."""
    if n is None:
        return ""
    n = int(n)
    sign = "−" if n < 0 else ""
    n = abs(n)
    h, m = divmod(n, 60)
    if lg == "fr":
        if h and m:
            return f"{sign}{h} h {m:02d}"
        return f"{sign}{h} h" if h else f"{sign}{m} min"
    if h and m:
        return f"{sign}{h}h {m:02d}m"
    return f"{sign}{h}h" if h else f"{sign}{m} min"


def in_time(at: datetime, now: datetime, lg="fr") -> str:
    """"dans 3 h", "dans 25 min", "dans 4 jours" — or "maintenant"."""
    secs = (at - now).total_seconds()
    mins = int(secs // 60)
    if mins < 1:
        return "maintenant" if lg == "fr" else "now"
    if mins < 60:
        s = f"{mins} min"
    elif mins < 48 * 60:
        s = f"{mins // 60} h" if lg == "fr" else f"{mins // 60}h"
    else:
        days = (at.date() - now.date()).days
        s = f"{days} jours" if lg == "fr" else f"{days} days"
    return f"dans {s}" if lg == "fr" else f"in {s}"


def local_time(local, zone, show_zone=True) -> str:
    t = tzm.time_of(local)
    if not t:
        return ""
    a = tzm.abbr(local, zone) if show_zone else ""
    return f"{t} {a}".strip()


def money(minor, code, lg="fr") -> str:
    return tzm.fmt_money(minor, code, lg)


def initials(name: str) -> str:
    words = [w for w in str(name or "").replace(".", " ").split() if w]
    return ("".join(w[0] for w in words[:2]) or "?").upper()


def countdown(ctx, data, today) -> str:
    p = logic.phase(data, today)
    if p["phase"] == "before":
        n = p["days_to_go"]
        return ctx.t("trips.countdown.tomorrow") if n == 1 else ctx.t("trips.countdown.before", n=n)
    if p["phase"] == "during":
        return ctx.t("trips.countdown.during", day=p["day"], of=p["of"])
    if p["phase"] == "after":
        return ctx.t("trips.countdown.after")
    return ctx.t("trips.countdown.undated")


def check_text(ctx, c, lg="fr") -> str:
    p = dict(c.get("params") or {})
    for k in ("day", "from", "to", "start", "end", "expires"):
        if p.get(k):
            p[k] = day_label(p[k], lg, weekday=k in ("day", "from", "to"), year=k in ("expires",))
    if "minutes" in p:
        p["duration"] = minutes(p["minutes"], lg)
    if "type" in p:
        p["doc"] = p.get("doc") or ctx.t(f"trips.doc.type.{p['type']}")
    if p.get("who") and "doc" in p:
        p["doc"] = f"{p['doc']} ({p['who']})"
    keys = {"doc", "who", "what", "a", "b", "at", "to", "time", "tz", "day", "from", "start", "end", "n", "code", "duration",
            "months", "expires", "title", "days"}
    return ctx.t(f"trips.check.{c['kind']}", **{k: p.get(k, "") for k in keys})


def moment_text(ctx, m, lg="fr") -> str:
    """"Départ : TP437 ORY → LIS", "Arrivée à l'hôtel : Alfama", "Musée des Azulejos"."""
    if m["kind"] == "item":
        return m["item"]["title"]
    b = m["booking"]
    return ctx.t(f"trips.edge.{b['type'] if b['type'] in ('stay', 'car') else 'move'}.{m['edge']}", what=logic.booking_label(b, lg))


def type_label(ctx, btype) -> str:
    return ctx.t(f"trips.btype.{btype}")


def at_text(m, lg="fr") -> str:
    """"jeu. 10 déc. 09:05" for a moment."""
    return f"{day_label(m['date'], lg)} {m['time']}".strip()


def maps_link(address: str) -> str:
    from urllib.parse import quote
    return "https://www.openstreetmap.org/search?query=" + quote(address) if address else ""


def today_iso(ctx) -> str:
    return ctx.now().date().isoformat()


def week_days(start: date, n: int):
    return [start + timedelta(days=i) for i in range(n)]
