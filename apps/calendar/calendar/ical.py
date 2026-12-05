"""Events ↔ iCalendar (RFC 5545), with the ``icalendar`` library: what CalDAV servers store, what ICS subscriptions
serve and what the subscribe link gives a phone.

One resource = one UID: the series (or single event) and its overrides (VEVENTs with a RECURRENCE-ID). Reminders are
VALARMs of type DISPLAY triggered before the start. Timed events are written in their own time zone (with its
VTIMEZONE), all-day events as dates.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

import icalendar

from . import recur

PRODID = "-//Oustal//Calendar 1.0//EN"


def _dt_value(value, all_day: bool, tz_name: str):
    if all_day:
        return value if not isinstance(value, datetime) else value.date()
    return value.astimezone(recur.zone(tz_name)) if tz_name != "UTC" else value.astimezone(recur.UTC)


def _stamp_value(stamp: str, all_day: bool, tz_name: str):
    v = recur.parse_stamp(stamp, recur.zone(tz_name))
    return _dt_value(v, all_day, tz_name)


def _vevent(ev: dict, uid: str, recurrence_id: str = "", master: dict | None = None) -> icalendar.Event:
    e = icalendar.Event()
    e.add("uid", uid)
    e.add("dtstamp", datetime.now(recur.UTC))
    e.add("dtstart", _dt_value(ev["start"], ev["all_day"], ev["tz"]))
    e.add("dtend", _dt_value(ev["end"], ev["all_day"], ev["tz"]))
    e.add("summary", ev.get("title") or "")
    if ev.get("location"):
        e.add("location", ev["location"])
    if ev.get("notes"):
        e.add("description", ev["notes"])
    if ev.get("updated_at"):
        e.add("last-modified", datetime.fromtimestamp(ev["updated_at"], recur.UTC))
    if recurrence_id:
        m = master or ev
        e.add("recurrence-id", _stamp_value(recurrence_id, m["all_day"], m["tz"]))
    else:
        if ev.get("rrule"):
            e.add("rrule", icalendar.vRecur.from_ical(ev["rrule"]))
        if ev.get("exdates"):
            e.add("exdate", [_stamp_value(s, ev["all_day"], ev["tz"]) for s in sorted(ev["exdates"])])
    for minutes in ev.get("reminders") or []:
        a = icalendar.Alarm()
        a.add("action", "DISPLAY")
        a.add("description", ev.get("title") or "Reminder")
        a.add("trigger", timedelta(minutes=-int(minutes)))
        e.add_component(a)
    return e


def to_ics(master: dict, overrides=(), with_tz=True) -> bytes:
    """The resource of one series (master + overrides) as iCalendar bytes."""
    cal = icalendar.Calendar()
    cal.add("prodid", PRODID)
    cal.add("version", "2.0")
    cal.add_component(_vevent(master, master["uid"]))
    for o in overrides:
        cal.add_component(_vevent(o, master["uid"], o["recurrence_id"], master))
    if with_tz:
        cal.add_missing_timezones()
    return cal.to_ical()


def feed(items, name: str) -> bytes:
    """Many series in one calendar (the subscribe link): ``items`` = [(master, overrides)]."""
    cal = icalendar.Calendar()
    cal.add("prodid", PRODID)
    cal.add("version", "2.0")
    cal.add("x-wr-calname", name)
    for master, overrides in items:
        cal.add_component(_vevent(master, master["uid"]))
        for o in overrides:
            cal.add_component(_vevent(o, master["uid"], o["recurrence_id"], master))
    cal.add_missing_timezones()
    return cal.to_ical()


# --- Reading -------------------------------------------------------------------------------------------------------------

def _tz_of(value) -> str:
    tz = getattr(value, "tzinfo", None)
    name = getattr(tz, "key", None) or getattr(tz, "zone", None) or (str(tz) if tz else "")
    if name in ("UTC", "Z", "Etc/UTC", "GMT"):
        return "UTC"
    return name if recur.valid_zone(name) else ""


def _value_stamp(value, all_day: bool, default_tz) -> str:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=default_tz)
        if all_day:
            return value.strftime("%Y%m%d")
        return recur.stamp_of(value, False)
    if all_day:
        return value.strftime("%Y%m%d")
    return recur.stamp_of(datetime.combine(value, datetime.min.time(), tzinfo=default_tz), False)


def _fields(comp, default_tz_name: str) -> dict | None:
    start_prop = comp.get("dtstart")
    if start_prop is None:
        return None
    start = start_prop.dt
    all_day = isinstance(start, date) and not isinstance(start, datetime)
    default_tz = recur.zone(default_tz_name)
    tz_name = default_tz_name
    if not all_day:
        name = _tz_of(start)
        if start.tzinfo is None:
            start = start.replace(tzinfo=default_tz)
        elif name:
            tz_name = name if (name != "UTC" or comp.get("rrule")) else default_tz_name
        start = start.astimezone(recur.UTC)
    end_prop = comp.get("dtend")
    if end_prop is not None:
        end = end_prop.dt
        if all_day:
            end = end.date() if isinstance(end, datetime) else end
        else:
            if not isinstance(end, datetime):
                end = datetime.combine(end, datetime.min.time(), tzinfo=default_tz)
            if end.tzinfo is None:
                end = end.replace(tzinfo=default_tz)
            end = end.astimezone(recur.UTC)
    elif comp.get("duration") is not None:
        end = start + comp.get("duration").dt
    else:
        end = start + (timedelta(days=1) if all_day else timedelta(0))
    rrule = ""
    if comp.get("rrule") is not None:
        r = comp.get("rrule")
        r = r[0] if isinstance(r, list) else r
        rrule = recur.clean_rule(r.to_ical().decode(), all_day, tz_name)
    exdates = []
    ex = comp.get("exdate")
    if ex is not None:
        for group in (ex if isinstance(ex, list) else [ex]):
            for d in group.dts:
                exdates.append(_value_stamp(d.dt, all_day, recur.zone(tz_name)))
    reminders = []
    for alarm in comp.walk("VALARM"):
        trig = alarm.get("trigger")
        if trig is None:
            continue
        td = trig.dt
        if isinstance(td, timedelta) and td <= timedelta(0) and str(trig.params.get("RELATED", "START")).upper() == "START":
            reminders.append(int(-td.total_seconds() // 60))
    lm = comp.get("last-modified") or comp.get("dtstamp")
    status = str(comp.get("status", "")).upper()
    rid = comp.get("recurrence-id")
    return {
        "title": str(comp.get("summary", "")), "notes": str(comp.get("description", "")),
        "location": str(comp.get("location", "")), "all_day": all_day, "start": start, "end": end, "tz": tz_name,
        "rrule": rrule, "exdates": exdates, "reminders": sorted(set(reminders)),
        "remote_updated": recur.iso_utc(lm.dt) if lm is not None and isinstance(lm.dt, datetime) and lm.dt.tzinfo else "",
        "recurrence_id": _value_stamp(rid.dt, all_day, recur.zone(tz_name)) if rid is not None else "",
        "cancelled": status == "CANCELLED",
    }


def parse(data, default_tz: str = recur.DEFAULT_TZ) -> list[dict]:
    """iCalendar text → ``[{"uid", "master": fields | None, "overrides": [fields]}]`` (VEVENTs only)."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    try:
        cals = icalendar.Calendar.from_ical(data, multiple=True)
    except (ValueError, IndexError) as exc:
        raise ValueError(f"not an iCalendar file: {exc}") from exc
    by_uid: dict = {}
    for cal in cals:
        for comp in cal.walk("VEVENT"):
            f = _fields(comp, default_tz)
            uid = str(comp.get("uid", "")).strip()
            if f is None or not uid:
                continue
            entry = by_uid.setdefault(uid, {"uid": uid, "master": None, "overrides": []})
            if f["recurrence_id"]:
                entry["overrides"].append(f)
            else:
                entry["master"] = f
    return list(by_uid.values())
