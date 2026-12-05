"""Repeating tasks: the next due day after a completion, and the first one of a new repeat.

Rules (same as the reference app):

- From the schedule (default): the next occurrence after the current due day, but never on or before the day it was
  done, so a daily task done three days late comes back tomorrow, not on three past days.
- ``from_completion``: counted from the day it was done.
- Weekly with weekdays: the next listed weekday, in weeks that are a multiple of ``interval`` from the due day's week.
- Monthly keeps ``month_day`` (the 31st gives 30 April, then 31 May); yearly keeps the date (29 February gives the
  28th in other years).
- Past ``until``: no next occurrence, the task is finished for good.

A rule is a dict: ``{"freq": "daily|weekly|monthly|yearly", "interval": 1-365, "weekdays": [0-6], "month_day": 1-31
or None, "from_completion": bool, "until": "YYYY-MM-DD" or None}``.
"""
from __future__ import annotations

import calendar
from datetime import date, timedelta

FREQS = ("daily", "weekly", "monthly", "yearly")


def add_months(d: date, n: int, dom: int) -> date:
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(dom, calendar.monthrange(y, m)[1]))


def clean(rep) -> dict | None:
    """A valid rule from untrusted input (a form, the AI, the quick add), or None."""
    if not isinstance(rep, dict) or rep.get("freq") not in FREQS:
        return None
    try:
        interval = max(1, min(365, int(rep.get("interval") or 1)))
    except (TypeError, ValueError):
        interval = 1
    days = sorted({int(d) for d in (rep.get("weekdays") or []) if str(d).lstrip("-").isdigit() and 0 <= int(d) <= 6})
    month_day = rep.get("month_day")
    try:
        month_day = int(month_day) if month_day not in (None, "") else None
    except (TypeError, ValueError):
        month_day = None
    if month_day is not None and not 1 <= month_day <= 31:
        month_day = None
    until = rep.get("until") or None
    if until:
        try:
            until = date.fromisoformat(str(until)).isoformat()
        except ValueError:
            until = None
    return {"freq": rep["freq"], "interval": interval, "weekdays": days if rep["freq"] == "weekly" else [],
            "month_day": month_day if rep["freq"] == "monthly" else None,
            "from_completion": bool(rep.get("from_completion")), "until": until}


def _step(rep: dict, d: date, anchor_dom: int, anchor: date) -> date:
    n = int(rep.get("interval") or 1)
    freq = rep.get("freq") or "weekly"
    if freq == "daily":
        return d + timedelta(days=n)
    if freq == "weekly":
        days = rep.get("weekdays") or []
        if not days:
            return d + timedelta(weeks=n)
        week0 = anchor - timedelta(days=anchor.weekday())
        c = d + timedelta(days=1)
        for _ in range(7 * n + 7):
            if c.weekday() in days and ((c - week0).days // 7) % n == 0:
                return c
            c += timedelta(days=1)
        return d + timedelta(weeks=n)
    if freq == "monthly":
        return add_months(d, n, int(rep.get("month_day") or anchor_dom))
    y = d.year + n
    return date(y, anchor.month, min(anchor.day, calendar.monthrange(y, anchor.month)[1]))


def next_due(rep: dict, due: str | None, done_day: str) -> str | None:
    """The day after ``due`` (or ``done_day``) the task is next due, or None (past ``until``)."""
    done = date.fromisoformat(done_day)
    base = date.fromisoformat(due) if due else done
    if rep.get("from_completion"):
        base = done
    anchor_dom = rep.get("month_day") or base.day
    nxt = _step(rep, base, anchor_dom, base)
    guard = 0
    while nxt <= done and guard < 1000:
        nxt = _step(rep, nxt, anchor_dom, base)
        guard += 1
    until = rep.get("until")
    if until and nxt > date.fromisoformat(until):
        return None
    return nxt.isoformat()


def first_due(rep: dict, start: date) -> date:
    """The first occurrence on or after ``start`` (a repeat given without a day)."""
    if rep.get("freq") == "weekly" and rep.get("weekdays"):
        c = start
        for _ in range(7):
            if c.weekday() in rep["weekdays"]:
                return c
            c += timedelta(days=1)
    if rep.get("freq") == "monthly" and rep.get("month_day"):
        dom = int(rep["month_day"])
        here = date(start.year, start.month, min(dom, calendar.monthrange(start.year, start.month)[1]))
        return here if here >= start else add_months(here, 1, dom)
    return start


def ordinal(n: int, lang: str) -> str:
    if lang == "fr":
        return "1er" if n == 1 else str(n)
    suffix = "th" if 11 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def describe(rep: dict | None, t, lang: str = "fr") -> str:
    """"chaque semaine le sam.", "every 2 weeks on Mon, Thu", "every month on the 15th" (``t`` is the app translator)."""
    if not rep:
        return ""
    n = int(rep.get("interval") or 1)
    freq = rep.get("freq") or "weekly"
    s = t(f"tasks.rep.every.{freq}", n=n)
    days = rep.get("weekdays") or []
    if freq == "weekly" and days:
        if days == [0, 1, 2, 3, 4] and n == 1:
            s = t("tasks.rep.weekdays")
        else:
            names = t("tasks.wd.short")
            s = t("tasks.rep.on_days", base=s, days=", ".join(names[d] for d in days))
    if freq == "monthly" and rep.get("month_day"):
        s = t("tasks.rep.on_day", base=s, day=ordinal(int(rep["month_day"]), lang))
    if rep.get("from_completion"):
        s = t("tasks.rep.after_done", base=s)
    if rep.get("until"):
        s = t("tasks.rep.until", base=s, date=rep["until"])
    return s
