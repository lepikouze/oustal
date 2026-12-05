"""Calendars, events and who may see or change them. Every function that takes an id checks access first: something
the person may not see raises ``NotFound`` (answered 404, exactly like a missing id), something they may see but not
change raises ``Forbidden``.

Roles on a calendar, lowest first: ``busy`` (free/busy only: times, never what or where), ``read`` (all details),
``edit`` (add and change events), ``owner`` (also shares, renames, deletes). Calendars subscribed from an ICS address
are read-only for everybody. A person's own calendar shared with someone does not send them its reminders; a
"shared calendar" (``is_group``, made with "New shared calendar") reminds every member, as in the reference app.

Synced calendars (CalDAV, Google) keep, per event, the server's address and ETag and two flags: ``dirty`` (changed
here, to send) and ``deleted`` (deleted here, the server still has to be told; the row is hidden meanwhile). A
change in a synced calendar asks for it to be sent at once (``push_soon``: the ``sync`` job, started in the background).
"""
from __future__ import annotations

import json
import logging
import secrets
import time
import uuid
from datetime import date, datetime, timedelta

from oustal_sdk.when import fold

from . import recur

PALETTE = ["#4F7FE0", "#3AA7B5", "#3FA66B", "#D9A23B", "#E0584F", "#D95B9E", "#8E5BD9", "#7A8597"]
ROLES = ["busy", "read", "edit", "owner"]
REMINDER_CHOICES = [0, 5, 10, 30, 60, 1440, 10080]
SYNCED = ("caldav", "google")
log = logging.getLogger("oustal.apps.calendar")
MAX_TITLE, MAX_NOTES, MAX_LOCATION = 200, 5000, 300


class NotFound(Exception):
    pass


class Forbidden(Exception):
    pass


def now_ts() -> float:
    return time.time()


def _j(value, default):
    try:
        out = json.loads(value) if value else default
    except (TypeError, ValueError):
        return default
    return out if isinstance(out, type(default)) else default


def color_index(hex_color: str) -> int:
    """The palette colour nearest to any colour (a Google or iCloud calendar brings its own)."""
    h = (hex_color or "").lstrip("#")
    if len(h) < 6:
        return 0
    try:
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except ValueError:
        return 0
    best, dist = 0, None
    for i, p in enumerate(PALETTE):
        pr, pg, pb = int(p[1:3], 16), int(p[3:5], 16), int(p[5:7], 16)
        d = (r - pr) ** 2 + (g - pg) ** 2 + (b - pb) ** 2
        if dist is None or d < dist:
            best, dist = i, d
    return best


def clean_color(value) -> str:
    return PALETTE[color_index(str(value or ""))] if value else PALETTE[0]


# --- Preferences --------------------------------------------------------------------------------------------------------

PREFS = {"view": "week", "week_start": 0, "show_tasks": True, "show_meals": True, "holidays": "", "tz2": "", "reminder": 10,
         "hidden_tags": [], "default_calendar": 0}
VIEWS = ("day", "week", "month", "schedule")


def prefs(ctx) -> dict:
    stored = ctx.get_state("prefs", {}) or {}
    out = {**PREFS, **{k: v for k, v in stored.items() if k in PREFS}}
    if out["view"] not in VIEWS:
        out["view"] = "week"
    return out


def save_prefs(ctx, **changes) -> dict:
    p = prefs(ctx)
    for key, value in changes.items():
        if key not in PREFS:
            continue
        if key == "view" and value not in VIEWS:
            continue
        if key == "week_start":
            value = 6 if str(value) == "6" else 0
        if key in ("show_tasks", "show_meals"):
            value = value in (True, "1", "on", "true", 1)
        if key == "reminder":
            try:
                value = int(value)
            except (TypeError, ValueError):
                continue
            if value not in REMINDER_CHOICES and value != -1:
                continue
        if key == "holidays":
            value = str(value or "").upper()[:3]
        if key == "tz2":
            value = str(value or "") if recur.valid_zone(value) else ""
        if key == "hidden_tags":
            value = [int(v) for v in value if str(v).isdigit()][:100]
        if key == "default_calendar":
            try:
                value = int(value)
            except (TypeError, ValueError):
                value = 0
        p[key] = value
    ctx.set_state("prefs", p)
    return p


def user_tz(ctx):
    return ctx.now().tzinfo


def tz_name(ctx) -> str:
    tz = user_tz(ctx)
    return getattr(tz, "key", None) or recur.DEFAULT_TZ


# --- Calendars ---------------------------------------------------------------------------------------------------------

def _people(ctx) -> dict:
    return {p.id: p for p in ctx.people(include_self=True)}


def ensure_default(ctx) -> int:
    """The person's own calendar, made the first time they open the app (or need one)."""
    uid = ctx.user.id
    row = ctx.db.execute("SELECT id FROM calendars WHERE owner_id = ? AND is_default = 1", (uid,)).fetchone()
    if row:
        return row["id"]
    with ctx.db:
        cur = ctx.db.execute("INSERT INTO calendars(owner_id, name, color, kind, is_default, created_at) VALUES (?,?,?,?,1,?)",
                             (uid, "", PALETTE[0], "local", now_ts()))
    return cur.lastrowid


def _role(row, uid) -> str:
    if row["owner_id"] == uid:
        return "owner"
    return row["member_role"] or ""


_CAL_SELECT = ("SELECT c.*, m.role AS member_role, COALESCE(p.hidden, 0) AS hidden, "
               "(SELECT COUNT(*) FROM members x WHERE x.calendar_id = c.id) AS members_count "
               "FROM calendars c LEFT JOIN members m ON m.calendar_id = c.id AND m.user_id = :uid "
               "LEFT JOIN calendar_prefs p ON p.calendar_id = c.id AND p.user_id = :uid ")


def _cal(ctx, row, people=None) -> dict:
    uid = ctx.user.id if ctx.user else 0
    d = dict(row)
    d["role"] = _role(row, uid)
    d["hidden"] = bool(d.get("hidden"))
    d["is_owner"] = d["role"] == "owner"
    d["read_only"] = bool(d["read_only"]) or d["kind"] == "ics"
    d["can_edit"] = d["role"] in ("edit", "owner") and not d["read_only"]
    d["can_read"] = d["role"] in ("read", "edit", "owner")
    d["shared"] = bool(d.get("members_count"))
    d["color_class"] = f"cc-{color_index(d['color'])}"
    people = people if people is not None else _people(ctx)
    owner = people.get(d["owner_id"])
    d["owner_name"] = owner.name if owner else "?"
    if d["is_default"] and not d["name"]:
        d["display_name"] = ctx.t("cal.my_calendar") if d["is_owner"] else ctx.t("cal.someones_calendar", name=d["owner_name"])
    else:
        d["display_name"] = d["name"] or ctx.t("cal.untitled")
    return d


def calendars(ctx, include_hidden=True) -> list[dict]:
    """Calendars this person can see: their own first (the default one on top), then the ones shared with them."""
    ensure_default(ctx)
    rows = ctx.db.execute(_CAL_SELECT + "WHERE c.owner_id = :uid OR m.user_id IS NOT NULL "
                          "ORDER BY (c.owner_id != :uid), c.is_default DESC, c.position, c.id", {"uid": ctx.user.id}).fetchall()
    people = _people(ctx)
    out = [_cal(ctx, r, people) for r in rows]
    return out if include_hidden else [c for c in out if not c["hidden"]]


def get_calendar(ctx, cid, need="busy") -> dict:
    try:
        cid = int(cid)
    except (TypeError, ValueError):
        raise NotFound()
    row = ctx.db.execute(_CAL_SELECT + "WHERE c.id = :cid", {"uid": ctx.user.id, "cid": cid}).fetchone()
    if row is None:
        raise NotFound()
    c = _cal(ctx, row)
    if not c["role"]:
        raise NotFound()
    if need == "edit" and not c["can_edit"]:
        raise Forbidden()
    if need == "owner" and not c["is_owner"]:
        raise Forbidden()
    if need == "read" and not c["can_read"]:
        raise NotFound()
    return c


def default_calendar(ctx) -> dict:
    """Where new events go: the chosen default when it can still be edited, else the person's own calendar."""
    p = prefs(ctx)
    if p["default_calendar"]:
        try:
            return get_calendar(ctx, p["default_calendar"], "edit")
        except (NotFound, Forbidden):
            pass
    return get_calendar(ctx, ensure_default(ctx), "edit")


def members(ctx, cid) -> list[dict]:
    people = _people(ctx)
    rows = ctx.db.execute("SELECT user_id, role FROM members WHERE calendar_id = ? ORDER BY added_at", (cid,)).fetchall()
    return [{"id": r["user_id"], "role": r["role"], "name": people[r["user_id"]].name if r["user_id"] in people else "?",
             "username": people[r["user_id"]].username if r["user_id"] in people else "",
             "initials": people[r["user_id"]].initials if r["user_id"] in people else "?"} for r in rows]


def create_calendar(ctx, name, color=None, share=None, is_group=False, kind="local", account_id=None, remote_url="",
                    read_only=False, owner_id=None) -> dict:
    name = (name or "").strip()[:80]
    if not name:
        raise ValueError("a calendar needs a name")
    owner = owner_id or ctx.user.id
    pos = ctx.db.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM calendars WHERE owner_id = ?", (owner,)).fetchone()[0]
    with ctx.db:
        cur = ctx.db.execute("INSERT INTO calendars(owner_id, name, color, kind, is_group, account_id, remote_url, read_only, "
                             "position, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                             (owner, name, clean_color(color), kind, 1 if is_group else 0, account_id, remote_url,
                              1 if read_only else 0, pos, now_ts()))
    cid = cur.lastrowid
    if share:
        set_members(ctx, cid, share)
    return get_calendar(ctx, cid) if ctx.user else {"id": cid}


def update_calendar(ctx, cid, name=None, color=None) -> dict:
    c = get_calendar(ctx, cid, "owner")
    fields = {}
    if name is not None and not (c["is_default"] and not name.strip()):
        if not name.strip():
            raise ValueError("a calendar needs a name")
        fields["name"] = name.strip()[:80]
    if color:
        fields["color"] = clean_color(color)
    if fields:
        with ctx.db:
            ctx.db.execute(f"UPDATE calendars SET {', '.join(k + ' = ?' for k in fields)} WHERE id = ?", (*fields.values(), c["id"]))
    return get_calendar(ctx, cid)


def set_members(ctx, cid, entries) -> list[dict]:
    """Share a calendar: ``{user_id: role}`` (busy | read | edit) replaces the member list. Only the owner shares, only
    with other active accounts of this Oustal (decision 12). Newly added people get an inbox message."""
    c = get_calendar(ctx, cid, "owner")
    people = {p.id: p for p in ctx.people()}
    wanted = {}
    for uid, role in (entries.items() if isinstance(entries, dict) else ((u, "edit") for u in entries)):
        try:
            uid = int(uid)
        except (TypeError, ValueError):
            continue
        if uid in people and role in ("busy", "read", "edit"):
            wanted[uid] = role
    before = {r["user_id"]: r["role"] for r in ctx.db.execute("SELECT user_id, role FROM members WHERE calendar_id = ?", (c["id"],))}
    with ctx.db:
        for uid in set(before) - set(wanted):
            ctx.db.execute("DELETE FROM members WHERE calendar_id = ? AND user_id = ?", (c["id"], uid))
        for uid, role in wanted.items():
            ctx.db.execute("INSERT INTO members(calendar_id, user_id, role, added_at) VALUES (?,?,?,?) "
                           "ON CONFLICT(calendar_id, user_id) DO UPDATE SET role = excluded.role", (c["id"], uid, role, now_ts()))
    me = ctx.user.name
    for uid in set(wanted) - set(before):
        if c["is_default"] and not c["name"]:
            title, body = ctx.t("cal.notify.shared_own", name=me), ctx.t("cal.notify.shared_own_body", name=me)
        else:
            title, body = ctx.t("cal.notify.shared", name=me), ctx.t("cal.notify.shared_body", calendar=c["display_name"])
        ctx.notify(title, body, "/", user_id=uid)
    return members(ctx, c["id"])


def leave_calendar(ctx, cid):
    c = get_calendar(ctx, cid)
    if c["is_owner"]:
        raise Forbidden()
    with ctx.db:
        ctx.db.execute("DELETE FROM members WHERE calendar_id = ? AND user_id = ?", (c["id"], ctx.user.id))
        ctx.db.execute("DELETE FROM calendar_prefs WHERE calendar_id = ? AND user_id = ?", (c["id"], ctx.user.id))


def delete_calendar(ctx, cid):
    c = get_calendar(ctx, cid, "owner")
    if c["is_default"]:
        raise Forbidden()
    with ctx.db:
        ctx.db.execute("DELETE FROM calendars WHERE id = ?", (c["id"],))


def set_hidden(ctx, cid, hidden: bool):
    c = get_calendar(ctx, cid)
    with ctx.db:
        ctx.db.execute("INSERT INTO calendar_prefs(calendar_id, user_id, hidden) VALUES (?,?,?) "
                       "ON CONFLICT(calendar_id, user_id) DO UPDATE SET hidden = excluded.hidden",
                       (c["id"], ctx.user.id, 1 if hidden else 0))


# --- Events ----------------------------------------------------------------------------------------------------------

def _event(row) -> dict:
    d = dict(row)
    d["all_day"] = bool(d["all_day"])
    d["start"] = recur.parse_stored(d["start_at"], d["all_day"])
    d["end"] = recur.parse_stored(d["end_at"], d["all_day"])
    d["exdates"] = _j(d["exdates"], [])
    d["reminders"] = _j(d["reminders"], [])
    return d


def get_event(ctx, eid, need="read") -> tuple[dict, dict]:
    """``(event, calendar)`` of an event row (a series, a single event or an override) the person may read."""
    try:
        eid = int(eid)
    except (TypeError, ValueError):
        raise NotFound()
    row = ctx.db.execute("SELECT * FROM events WHERE id = ? AND deleted = 0", (eid,)).fetchone()
    if row is None:
        raise NotFound()
    cal = get_calendar(ctx, row["calendar_id"], "busy")
    if need == "busy":
        return _event(row), cal
    if not cal["can_read"]:
        raise NotFound()
    if need == "edit" and not cal["can_edit"]:
        raise Forbidden()
    return _event(row), cal


def master_of(ctx, ev) -> dict:
    if not ev["parent_id"]:
        return ev
    row = ctx.db.execute("SELECT * FROM events WHERE id = ?", (ev["parent_id"],)).fetchone()
    return _event(row) if row else ev


def _clean_reminders(values, all_day) -> list[int]:
    out = []
    for v in values or []:
        try:
            v = int(v)
        except (TypeError, ValueError):
            continue
        if 0 <= v <= 40320 and v not in out:
            out.append(v)
    return sorted(out)[:5]


def clean_fields(fields: dict, base: dict | None = None) -> dict:
    """Validate what an editor, a command, the assistant or a sync sends. ``start``/``end``: aware datetimes (timed) or
    dates (all-day). Returns the columns to write."""
    base = base or {}
    out = {}
    if "title" in fields:
        out["title"] = " ".join(str(fields["title"] or "").split())[:MAX_TITLE]
    if "notes" in fields:
        out["notes"] = str(fields["notes"] or "")[:MAX_NOTES]
    if "location" in fields:
        out["location"] = " ".join(str(fields["location"] or "").split())[:MAX_LOCATION]
    all_day = bool(fields.get("all_day", base.get("all_day", False)))
    tzn = fields.get("tz") or base.get("tz") or recur.DEFAULT_TZ
    if not recur.valid_zone(tzn):
        tzn = recur.DEFAULT_TZ
    out["tz"] = tzn
    out["all_day"] = 1 if all_day else 0
    start = fields.get("start", base.get("start"))
    end = fields.get("end", base.get("end"))
    if start is None:
        raise ValueError("an event needs a start")
    if all_day:
        start = start.astimezone(recur.zone(tzn)).date() if isinstance(start, datetime) else start
        if isinstance(end, datetime):
            end = end.astimezone(recur.zone(tzn)).date()
        if end is None or end <= start:
            end = start + timedelta(days=1)
    else:
        if not isinstance(start, datetime):
            start = recur.local_dt(start, "09:00", recur.zone(tzn))
        if not isinstance(end, datetime):
            end = start + timedelta(hours=1)
        if start.tzinfo is None or end.tzinfo is None:
            raise ValueError("times need a time zone")
        if end <= start:
            end = start + timedelta(minutes=30) if end == start else start + timedelta(hours=1)
    if end - start > timedelta(days=370):
        raise ValueError("an event lasts a year at most")
    out["start_at"] = recur.to_stored(start, all_day)
    out["end_at"] = recur.to_stored(end, all_day)
    if "rrule" in fields:
        out["rrule"] = recur.clean_rule(fields["rrule"] or "", all_day, tzn) if fields["rrule"] else ""
    elif base.get("rrule") and bool(base.get("all_day")) != all_day:
        out["rrule"] = recur.clean_rule(base["rrule"], all_day, tzn)
    if "reminders" in fields:
        out["reminders"] = json.dumps(_clean_reminders(fields["reminders"], all_day))
    if "exdates" in fields:
        out["exdates"] = json.dumps(sorted(set(str(x) for x in fields["exdates"] or [])))
    rule = out.get("rrule", base.get("rrule", "")) if not base.get("parent_id") else ""
    s, e = recur.span(start, end, all_day, tzn, rule)
    out["span_start"], out["span_end"] = s, e
    return out


def _mark_dirty(ctx, cal, *event_ids):
    """To send. ``updated_at`` moves too: a sync that was sending the older version leaves the row marked, and the
    account knows it has a change made since its last attempt."""
    if cal["kind"] in SYNCED:
        now = now_ts()
        for eid in event_ids:
            ctx.db.execute("UPDATE events SET dirty = 1, updated_at = ? WHERE id = ?", (now, eid))


def push_soon(ctx, *calendar_ids):
    """After a change in a synced calendar (one it can write to), start the ``sync`` job now, in the background (core
    API 1.7): the change reaches the server within seconds instead of at the next regular sync. The request does not
    wait; a failure is left to the regular sync (the rows stay marked)."""
    ids = [int(c) for c in calendar_ids if c]
    if not ids:
        return
    marks = ",".join("?" for _ in ids)
    row = ctx.db.execute(f"SELECT 1 FROM calendars WHERE id IN ({marks}) AND kind IN ('caldav', 'google') "
                         f"AND account_id IS NOT NULL AND read_only = 0 LIMIT 1", ids).fetchone()
    run = getattr(ctx, "run_job", None)
    if row is None or run is None:
        return
    try:
        run("sync")
    except Exception:                    # never fail the change itself: the regular sync sends it
        log.exception("calendar: could not start the sync job")


def new_uid() -> str:
    return f"{uuid.uuid4()}@oustal"


def create_event(ctx, calendar_id, fields, label=None) -> dict:
    ev = _create_event(ctx, calendar_id, fields, label)
    push_soon(ctx, ev["calendar_id"])
    return ev


def _create_event(ctx, calendar_id, fields, label=None) -> dict:
    cal = get_calendar(ctx, calendar_id, "edit")
    cols = clean_fields(fields)
    cols.setdefault("title", "")
    if not cols["title"]:
        raise ValueError("an event needs a title")
    cols.setdefault("reminders", "[]")
    now = now_ts()
    cols.update({"calendar_id": cal["id"], "uid": new_uid(), "created_by": ctx.user.id, "updated_by": ctx.user.id,
                 "created_at": now, "updated_at": now, "dirty": 1 if cal["kind"] in SYNCED else 0})
    with ctx.db:
        cur = ctx.db.execute(f"INSERT INTO events({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})", tuple(cols.values()))
    eid = cur.lastrowid
    if label is not None:
        set_label(ctx, eid, label)
    return get_event(ctx, eid)[0]


def _update_row(ctx, eid, cols):
    cols = {**cols, "updated_at": now_ts(), "updated_by": ctx.user.id if ctx.user else None}
    ctx.db.execute(f"UPDATE events SET {', '.join(k + ' = ?' for k in cols)} WHERE id = ?", (*cols.values(), eid))


def _occurrence_times(master, stamp):
    """Start and end of one occurrence of a series (by its stamp)."""
    start = recur.parse_stamp(stamp, recur.zone(master["tz"]))
    if master["all_day"] and isinstance(start, datetime):
        start = start.date()
    return start, start + (master["end"] - master["start"])


def find_override(ctx, master_id, stamp):
    row = ctx.db.execute("SELECT * FROM events WHERE parent_id = ? AND recurrence_id = ?", (master_id, stamp)).fetchone()
    return _event(row) if row else None


def update_event(ctx, eid, fields, scope="all", stamp=None, label=...) -> dict:
    """Change an event (see ``_update_event``), then send it to its server at once when its calendar is synced."""
    before = get_event(ctx, eid, "edit")[1]["id"]
    out = _update_event(ctx, eid, fields, scope, stamp, label)
    push_soon(ctx, before, out["calendar_id"])
    return out


def _update_event(ctx, eid, fields, scope="all", stamp=None, label=...) -> dict:
    """Change an event. For a series, ``scope`` says what: ``this`` (one occurrence, named by ``stamp``: an override
    row), ``following`` (the series is cut in two at ``stamp``) or ``all`` (the whole series; a change of time moves
    every occurrence by the same amount, deleted and edited occurrences follow). Returns the row that was written."""
    ev, cal = get_event(ctx, eid, "edit")
    if "calendar_id" in fields and fields["calendar_id"] and int(fields["calendar_id"]) != cal["id"]:
        return _move_calendar(ctx, ev, cal, fields, label)
    master = master_of(ctx, ev)
    if ev["parent_id"]:
        stamp = stamp or ev["recurrence_id"]
    if not master["rrule"] or ev["parent_id"] and scope == "this":
        scope = "single" if not master["rrule"] else "this"
    if scope == "this":
        if not stamp or not (find_override(ctx, master["id"], stamp) or
                             recur.is_occurrence(master["start"], master["all_day"], master["tz"], master["rrule"], stamp)):
            raise ValueError("no such occurrence")
        return _edit_occurrence(ctx, master, cal, stamp, fields, label)
    if scope == "following" and stamp:
        first = recur.stamp_of(master["start"], master["all_day"])
        if stamp != first:
            return _edit_following(ctx, master, cal, stamp, fields, label)
    target = master
    if scope == "all" and stamp and ("start" in fields or "end" in fields):
        # Times given for one occurrence: move the series by the same amount.
        occ_start, occ_end = _occurrence_times(master, stamp)
        ov = find_override(ctx, master["id"], stamp)
        if ov:
            occ_start, occ_end = ov["start"], ov["end"]
        new_start = fields.get("start", occ_start)
        new_end = fields.get("end", occ_end)
        fields = {**fields, "start": _shift_like(master["start"], occ_start, new_start, fields.get("all_day", master["all_day"]), master["tz"]),
                  "end": None}
        fields["end"] = _add_duration(fields["start"], new_start, new_end)
    cols = clean_fields(fields, target)
    with ctx.db:
        if ev["parent_id"]:
            # Edited from an occurrence that already has its own version: it takes the new words too.
            same = {k: cols[k] for k in ("title", "notes", "location", "reminders") if k in cols}
            if same:
                _update_row(ctx, ev["id"], same)
                _mark_dirty(ctx, cal, ev["id"])
        if target["rrule"] and "start_at" in cols and cols["start_at"] != target["start_at"] and not target["parent_id"]:
            _shift_exceptions(ctx, target, cols)
        _update_row(ctx, target["id"], cols)
        _mark_dirty(ctx, cal, target["id"])
    if label is not ...:
        set_label(ctx, target["id"], label)
    return get_event(ctx, target["id"])[0]


def _shift_like(master_start, occ_start, new_start, all_day, tzn):
    """The series start moved by what an occurrence moved (in local wall-clock time, so 9:00 → 10:00 everywhere)."""
    if all_day:
        ns = new_start.date() if isinstance(new_start, datetime) else new_start
        os_ = occ_start.date() if isinstance(occ_start, datetime) else occ_start
        ms = master_start.date() if isinstance(master_start, datetime) else master_start
        if isinstance(ms, datetime):
            ms = ms.date()
        return ms + (ns - os_)
    tz = recur.zone(tzn)
    if not isinstance(master_start, datetime):
        master_start = recur.local_dt(master_start, "09:00", tz)
    if not isinstance(occ_start, datetime):
        occ_start = recur.local_dt(occ_start, "09:00", tz)
    if not isinstance(new_start, datetime):
        new_start = recur.local_dt(new_start, "09:00", tz)
    a, b = occ_start.astimezone(tz).replace(tzinfo=None), new_start.astimezone(tz).replace(tzinfo=None)
    m = master_start.astimezone(tz).replace(tzinfo=None) + (b - a)
    return m.replace(tzinfo=tz).astimezone(recur.UTC)


def _add_duration(start, new_start, new_end):
    return start + (new_end - new_start)


def _shift_exceptions(ctx, master, cols):
    """The series moved: deleted occurrences and overrides keep pointing at the same occurrences."""
    new_start = recur.parse_stored(cols["start_at"], bool(cols["all_day"]))
    if bool(cols["all_day"]) != master["all_day"]:
        ctx.db.execute("DELETE FROM events WHERE parent_id = ?", (master["id"],))
        cols["exdates"] = "[]"
        return
    delta = new_start - master["start"]
    if not isinstance(delta, timedelta) or not delta:
        return
    cols["exdates"] = json.dumps([recur.shift_stamp(s, delta, master["all_day"]) for s in master["exdates"]])
    for row in ctx.db.execute("SELECT id, recurrence_id FROM events WHERE parent_id = ?", (master["id"],)).fetchall():
        ctx.db.execute("UPDATE events SET recurrence_id = ?, dirty = 1 WHERE id = ?",
                       (recur.shift_stamp(row["recurrence_id"], delta, master["all_day"]), row["id"]))


def _edit_occurrence(ctx, master, cal, stamp, fields, label):
    ov = find_override(ctx, master["id"], stamp)
    if ov is None:
        occ_start, occ_end = _occurrence_times(master, stamp)
        base = {**master, "start": occ_start, "end": occ_end, "rrule": "", "parent_id": master["id"]}
        cols = clean_fields({k: v for k, v in fields.items() if k != "rrule"}, base)
        for key in ("title", "notes", "location", "reminders"):
            cols.setdefault(key, master[key] if key != "reminders" else json.dumps(master["reminders"]))
        cols.pop("rrule", None)
        now = now_ts()
        cols.update({"calendar_id": master["calendar_id"], "uid": master["uid"], "parent_id": master["id"],
                     "recurrence_id": stamp, "rrule": "", "exdates": "[]", "created_by": ctx.user.id,
                     "updated_by": ctx.user.id, "created_at": now, "updated_at": now})
        with ctx.db:
            cur = ctx.db.execute(f"INSERT INTO events({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})", tuple(cols.values()))
            oid = cur.lastrowid
            _mark_dirty(ctx, cal, oid, master["id"])
    else:
        cols = clean_fields({k: v for k, v in fields.items() if k != "rrule"}, {**ov, "parent_id": master["id"]})
        cols.pop("rrule", None)
        oid = ov["id"]
        with ctx.db:
            _update_row(ctx, oid, cols)
            _mark_dirty(ctx, cal, oid, master["id"])
    if label is not ...:
        set_label(ctx, master["id"], label)
    return get_event(ctx, oid)[0]


def _edit_following(ctx, master, cal, stamp, fields, label):
    occ_start, occ_end = _occurrence_times(master, stamp)
    ov = find_override(ctx, master["id"], stamp)
    if ov:
        occ_start, occ_end = ov["start"], ov["end"]
    new_rule = fields.get("rrule", None)
    tail_rule = recur.remaining_rule(master["rrule"], master["start"], master["all_day"], master["tz"], stamp)
    base = {**master, "start": occ_start, "end": occ_end, "rrule": tail_rule, "parent_id": None}
    data = dict(fields)
    if new_rule is None:
        data["rrule"] = tail_rule
    cols = clean_fields(data, base)
    for key in ("title", "notes", "location"):
        cols.setdefault(key, master[key])
    cols.setdefault("reminders", json.dumps(master["reminders"]))
    head_rule = recur.truncate_before(master["rrule"], master["start"], master["all_day"], master["tz"], stamp)
    new_start = recur.parse_stored(cols["start_at"], bool(cols["all_day"]))
    same_time = (new_start == occ_start) and bool(cols["all_day"]) == master["all_day"]
    later_ex = [s for s in master["exdates"] if s >= stamp]
    now = now_ts()
    uid = new_uid()
    cols.update({"calendar_id": master["calendar_id"], "uid": uid, "parent_id": None, "recurrence_id": "",
                 "exdates": json.dumps(later_ex if same_time else []), "created_by": ctx.user.id,
                 "updated_by": ctx.user.id, "created_at": now, "updated_at": now,
                 "dirty": 1 if cal["kind"] in SYNCED else 0})
    with ctx.db:
        head_span = recur.span(master["start"], master["end"], master["all_day"], master["tz"], head_rule)
        _update_row(ctx, master["id"], {"rrule": head_rule, "exdates": json.dumps([s for s in master["exdates"] if s < stamp]),
                                         "span_start": head_span[0], "span_end": head_span[1]})
        cur = ctx.db.execute(f"INSERT INTO events({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})", tuple(cols.values()))
        nid = cur.lastrowid
        later = ctx.db.execute("SELECT id FROM events WHERE parent_id = ? AND recurrence_id >= ?", (master["id"], stamp)).fetchall()
        for row in later:
            if same_time and row["id"] != (ov or {}).get("id"):
                ctx.db.execute("UPDATE events SET parent_id = ?, uid = ?, dirty = 1 WHERE id = ?", (nid, uid, row["id"]))
            else:
                _drop_row(ctx, cal, row["id"])
        _mark_dirty(ctx, cal, master["id"])
    lab = label_of(ctx, master["id"]) if label is ... else label
    if lab:
        set_label(ctx, nid, lab)
    return get_event(ctx, nid)[0]


def _move_calendar(ctx, ev, cal, fields, label):
    """Moving to another calendar moves the whole series (a new event there, the old one deleted)."""
    target = get_calendar(ctx, fields["calendar_id"], "edit")
    master = master_of(ctx, ev)
    data = {k: v for k, v in fields.items() if k != "calendar_id"}
    base = {k: master[k] for k in ("title", "notes", "location", "all_day", "start", "end", "tz", "rrule")}
    base["reminders"] = master["reminders"]
    base["exdates"] = master["exdates"]
    if ev["parent_id"]:
        data.pop("start", None)
        data.pop("end", None)
    merged = {**base, **data}
    lab = label_of(ctx, master["id"]) if label is ... else label
    created = _create_event(ctx, target["id"], merged, label=lab)
    with ctx.db:
        for row in ctx.db.execute("SELECT * FROM events WHERE parent_id = ?", (master["id"],)).fetchall():
            o = _event(row)
            ocols = {k: row[k] for k in ("title", "notes", "location", "all_day", "start_at", "end_at", "tz", "reminders",
                                          "recurrence_id", "span_start", "span_end")}
            ocols.update({"calendar_id": target["id"], "uid": created["uid"], "parent_id": created["id"], "rrule": "",
                          "exdates": "[]", "created_by": o["created_by"], "updated_by": ctx.user.id,
                          "created_at": now_ts(), "updated_at": now_ts(), "dirty": 1 if target["kind"] in SYNCED else 0})
            ctx.db.execute(f"INSERT INTO events({', '.join(ocols)}) VALUES ({', '.join('?' for _ in ocols)})", tuple(ocols.values()))
        _drop_row(ctx, cal, master["id"])
    return created


def _drop_row(ctx, cal, eid):
    """Delete a row, or keep a tombstone until the server has been told (synced calendars)."""
    row = ctx.db.execute("SELECT remote_href, parent_id FROM events WHERE id = ?", (eid,)).fetchone()
    if row is None:
        return
    if cal["kind"] in SYNCED and (row["remote_href"] or (row["parent_id"] and cal["kind"] == "google")):
        ctx.db.execute("UPDATE events SET deleted = 1, dirty = 1, updated_at = ? WHERE id = ?", (now_ts(), eid))
        ctx.db.execute("UPDATE events SET deleted = 1, dirty = 1 WHERE parent_id = ?", (eid,))
    else:
        ctx.db.execute("DELETE FROM events WHERE id = ?", (eid,))


def delete_event(ctx, eid, scope="all", stamp=None) -> dict:
    """Delete an event, one occurrence (``this``), it and the following ones (``following``) or the series (``all``).
    Returns a small description for the toast. A synced calendar is told at once."""
    out, cal = _delete_event(ctx, eid, scope, stamp)
    push_soon(ctx, cal["id"])
    return out


def _delete_event(ctx, eid, scope="all", stamp=None):
    ev, cal = get_event(ctx, eid, "edit")
    master = master_of(ctx, ev)
    if ev["parent_id"]:
        stamp = stamp or ev["recurrence_id"]
    title = ev["title"]
    with ctx.db:
        if master["rrule"] and scope == "this" and stamp:
            ov = find_override(ctx, master["id"], stamp)
            if ov:
                if cal["kind"] == "google" and ov["remote_href"]:
                    ctx.db.execute("UPDATE events SET deleted = 1, dirty = 1 WHERE id = ?", (ov["id"],))
                else:
                    ctx.db.execute("DELETE FROM events WHERE id = ?", (ov["id"],))
            ex = sorted(set(master["exdates"]) | {stamp})
            _update_row(ctx, master["id"], {"exdates": json.dumps(ex)})
            _mark_dirty(ctx, cal, master["id"])
        elif master["rrule"] and scope == "following" and stamp and stamp != recur.stamp_of(master["start"], master["all_day"]):
            head = recur.truncate_before(master["rrule"], master["start"], master["all_day"], master["tz"], stamp)
            sp = recur.span(master["start"], master["end"], master["all_day"], master["tz"], head)
            _update_row(ctx, master["id"], {"rrule": head, "exdates": json.dumps([s for s in master["exdates"] if s < stamp]),
                                             "span_start": sp[0], "span_end": sp[1]})
            for row in ctx.db.execute("SELECT id FROM events WHERE parent_id = ? AND recurrence_id >= ?", (master["id"], stamp)).fetchall():
                _drop_row(ctx, cal, row["id"])
            _mark_dirty(ctx, cal, master["id"])
        else:
            _drop_row(ctx, cal, master["id"])
    return {"title": title}, cal


def duplicate_event(ctx, eid) -> dict:
    ev, cal = get_event(ctx, eid, "read")
    target = cal if cal["can_edit"] else default_calendar(ctx)
    return create_event(ctx, target["id"], {k: ev[k] for k in ("title", "notes", "location", "all_day", "start", "end", "tz",
                                                                "reminders")} | {"rrule": "" if ev["parent_id"] else ev["rrule"]})


# --- Labels (core tags) -------------------------------------------------------------------------------------------------

def label_of(ctx, eid):
    row = ctx.db.execute("SELECT tag_id FROM event_labels WHERE event_id = ? AND user_id = ?", (eid, ctx.user.id)).fetchone()
    return row["tag_id"] if row else None


def set_label(ctx, eid, tag_id):
    """One label per person on an event (the whole series), taken from the person's core tags; theirs alone."""
    ev = ctx.db.execute("SELECT id, parent_id FROM events WHERE id = ?", (eid,)).fetchone()
    if ev is None:
        raise NotFound()
    target = ev["parent_id"] or ev["id"]
    with ctx.db:
        ctx.db.execute("DELETE FROM event_labels WHERE event_id = ? AND user_id = ?", (target, ctx.user.id))
        if tag_id:
            if int(tag_id) not in {t.id for t in ctx.tags()}:
                raise ValueError("not one of your labels")
            ctx.db.execute("INSERT INTO event_labels(event_id, user_id, tag_id) VALUES (?,?,?)", (target, ctx.user.id, int(tag_id)))


def labels_map(ctx, event_ids) -> dict:
    if not event_ids:
        return {}
    marks = ",".join("?" for _ in event_ids)
    rows = ctx.db.execute(f"SELECT event_id, tag_id FROM event_labels WHERE user_id = ? AND event_id IN ({marks})",
                          (ctx.user.id, *event_ids)).fetchall()
    return {r["event_id"]: r["tag_id"] for r in rows}


# --- Occurrences --------------------------------------------------------------------------------------------------------

def occurrences(ctx, start: datetime, end: datetime, calendar_ids=None, include_hidden=False, cals=None) -> list[dict]:
    """Every occurrence the person can see in ``[start, end)`` (UTC instants), sorted. Free/busy-only calendars give
    "busy" items without title, place or notes."""
    cals = cals if cals is not None else calendars(ctx)
    visible = {c["id"]: c for c in cals if (include_hidden or not c["hidden"]) and (calendar_ids is None or c["id"] in calendar_ids)}
    if not visible:
        return []
    a, b = recur.iso_utc(start), recur.iso_utc(end)
    marks = ",".join("?" for _ in visible)
    rows = ctx.db.execute(f"SELECT * FROM events WHERE deleted = 0 AND calendar_id IN ({marks}) AND span_start < ? AND span_end > ?",
                          (*visible, b, a)).fetchall()
    masters = [_event(r) for r in rows if not r["parent_id"]]
    ids = [m["id"] for m in masters if m["rrule"]]
    overrides = {}
    if ids:
        omarks = ",".join("?" for _ in ids)
        for r in ctx.db.execute(f"SELECT * FROM events WHERE deleted = 0 AND parent_id IN ({omarks})", ids).fetchall():
            overrides.setdefault(r["parent_id"], []).append(_event(r))
    labels = labels_map(ctx, [m["id"] for m in masters]) if ctx.user else {}
    tags = {t.id: t for t in ctx.tags()} if ctx.user else {}
    tzv = user_tz(ctx) if ctx.user else recur.zone(None)
    out = []
    for m in masters:
        cal = visible[m["calendar_id"]]
        own = overrides.get(m["id"], [])
        skip = {o["recurrence_id"] for o in own}
        for st, s, e in recur.occurrences(m["start"], m["end"], m["all_day"], m["tz"], m["rrule"], m["exdates"],
                                          start, end, skip):
            out.append(_occ(ctx, m, m, cal, st, s, e, labels, tags))
        for o in own:
            if o["recurrence_id"] in m["exdates"]:
                continue
            if _overlaps(o["start"], o["end"], o["all_day"], start, end, tzv):
                out.append(_occ(ctx, o, m, cal, o["recurrence_id"], o["start"], o["end"], labels, tags))
    out.sort(key=lambda x: (sort_instant(x, tzv), not x["all_day"], x["title"].lower()))
    return out


def _overlaps(s, e, all_day, start, end, tzv):
    if all_day:
        a = datetime.combine(s, datetime.min.time(), tzinfo=tzv)
        b = datetime.combine(e, datetime.min.time(), tzinfo=tzv)
        return a < end and b > start
    return s < end and e > start


def sort_instant(o, tzv):
    if o["all_day"]:
        return datetime.combine(o["start"], datetime.min.time(), tzinfo=tzv)
    return o["start"]


def _occ(ctx, row, master, cal, stamp, s, e, labels, tags) -> dict:
    busy = cal["role"] == "busy"
    tag = tags.get(labels.get(master["id"])) if not busy else None
    return {
        "key": f"{master['id']}:{stamp}", "id": row["id"], "master_id": master["id"], "stamp": stamp,
        "override": bool(row["parent_id"]), "recurring": bool(master["rrule"]),
        "start": s, "end": e, "all_day": row["all_day"], "tz": row["tz"],
        "title": ctx.t("cal.busy") if busy else row["title"], "location": "" if busy else row["location"],
        "notes": "" if busy else row["notes"], "busy": busy,
        "calendar_id": cal["id"], "calendar": cal["display_name"], "color_class": cal["color_class"],
        "label": tag, "can_edit": cal["can_edit"] and not busy, "reminders": row["reminders"], "kind": "event",
        "uid": master["uid"], "rrule": master["rrule"],
    }


def occurrence(ctx, eid, stamp=None) -> tuple[dict, dict, dict]:
    """One occurrence for the detail view: ``(occ, event row, calendar)``."""
    ev, cal = get_event(ctx, eid, "busy")
    master = master_of(ctx, ev)
    if stamp and master["rrule"] and not ev["parent_id"]:
        ov = find_override(ctx, master["id"], stamp)
        if ov is not None and not ov["deleted"]:
            ev = ov
        elif stamp in master["exdates"] or not recur.is_occurrence(master["start"], master["all_day"], master["tz"], master["rrule"], stamp):
            raise NotFound()
    if ev["parent_id"]:
        st, s, e = ev["recurrence_id"], ev["start"], ev["end"]
    elif stamp and master["rrule"]:
        st = stamp
        s, e = _occurrence_times(master, stamp)
    else:
        st, s, e = recur.stamp_of(ev["start"], ev["all_day"]), ev["start"], ev["end"]
    labels = labels_map(ctx, [master["id"]])
    tags = {t.id: t for t in ctx.tags()}
    return _occ(ctx, ev, master, cal, st, s, e, labels, tags), ev, cal


def search(ctx, query, limit=30) -> list[dict]:
    """Events whose title, place, notes or label (the person's own, decision 13) hold every word; case and accents do
    not matter, a leading ``#`` is a label word."""
    words = [w.lstrip("#") for w in fold(query or "").split()][:6]
    words = [w for w in words if w]
    if not words:
        return []
    cals = {c["id"]: c for c in calendars(ctx) if c["can_read"]}
    if not cals:
        return []
    ctx.db.create_function("cfold", 1, lambda v: fold(v or ""), deterministic=True)
    tags = ctx.tags() if ctx.user else []
    conds, params = [], []
    for w in words:
        tag_ids = [t.id for t in tags if w in fold(t.name)]
        label_sql = (" OR EXISTS (SELECT 1 FROM event_labels l WHERE l.event_id = events.id AND l.user_id = ? AND l.tag_id IN ("
                     + ",".join(str(int(x)) for x in tag_ids) + "))") if tag_ids else ""
        conds.append(f"(cfold(title) LIKE ? OR cfold(location) LIKE ? OR cfold(notes) LIKE ?{label_sql})")
        params += [f"%{w}%"] * 3 + ([ctx.user.id] if tag_ids else [])
    cond = " AND ".join(conds)
    marks = ",".join("?" for _ in cals)
    rows = ctx.db.execute(f"SELECT * FROM events WHERE deleted = 0 AND parent_id IS NULL AND calendar_id IN ({marks}) AND {cond} "
                          f"ORDER BY span_end DESC LIMIT ?", (*cals, *params, limit)).fetchall()
    out = []
    now = ctx.now().astimezone(recur.UTC)
    labels = labels_map(ctx, [r["id"] for r in rows]) if ctx.user else {}
    by_id = {t.id: t for t in tags} if tags else ({t.id: t for t in ctx.tags()} if labels else {})
    for r in rows:
        ev = _event(r)
        nxt = recur.occurrences(ev["start"], ev["end"], ev["all_day"], ev["tz"], ev["rrule"], ev["exdates"], now,
                                now + timedelta(days=400))
        st, s, e = nxt[0] if nxt else (recur.stamp_of(ev["start"], ev["all_day"]), ev["start"], ev["end"])
        busy = cals[ev["calendar_id"]]["role"] == "busy"
        out.append({**ev, "calendar": cals[ev["calendar_id"]], "occ_stamp": st, "occ_start": s, "occ_end": e,
                    "label": None if busy else by_id.get(labels.get(ev["id"]))})
    return out


def find_tag(ctx, name):
    """The person's tag called ``name`` (case, accents, a leading ``#`` and a final plural "s" do not matter), or
    None. For the assistant's ``tag`` filter."""
    want = fold(str(name or "")).strip().lstrip("#").strip()
    if not want:
        return None
    mine = ctx.tags()
    for shape in (lambda x: x, lambda x: x.rstrip("s")):
        hit = next((t for t in mine if shape(fold(t.name).strip()) == shape(want)), None)
        if hit is not None:
            return hit
    return None


# --- Subscribe links ---------------------------------------------------------------------------------------------------

def feed_token(ctx, create=False, reset=False):
    row = ctx.db.execute("SELECT token FROM feeds WHERE user_id = ?", (ctx.user.id,)).fetchone()
    if row and not reset:
        return row["token"]
    if not (create or reset):
        return None
    token = secrets.token_urlsafe(24)
    with ctx.db:
        ctx.db.execute("INSERT INTO feeds(user_id, token, created_at) VALUES (?,?,?) "
                       "ON CONFLICT(user_id) DO UPDATE SET token = excluded.token, created_at = excluded.created_at",
                       (ctx.user.id, token, now_ts()))
    return token


def drop_feed(ctx):
    with ctx.db:
        ctx.db.execute("DELETE FROM feeds WHERE user_id = ?", (ctx.user.id,))


def feed_user(db, token) -> int | None:
    if not token or len(token) > 100:
        return None
    row = db.execute("SELECT user_id FROM feeds WHERE token = ?", (token,)).fetchone()
    return row["user_id"] if row else None


# --- Reminders ------------------------------------------------------------------------------------------------------------

def reminder_calendars(ctx) -> list[dict]:
    """Calendars whose reminders this person gets: their own, and the shared calendars ("Family") they are on."""
    return [c for c in calendars(ctx) if c["is_owner"] or (c["is_group"] and c["role"] in ("read", "edit"))]


def due_reminders(ctx, start: datetime, end: datetime) -> list[tuple[dict, int, datetime]]:
    """``(occurrence, minutes, at)`` for every reminder due in ``[start, end]``. A reminder whose time had already
    passed when the event was written (or synced in) never rings."""
    cals = reminder_calendars(ctx)
    if not cals:
        return []
    occs = occurrences(ctx, start, end + timedelta(days=29), [c["id"] for c in cals], include_hidden=True, cals=cals)
    tzv = user_tz(ctx)
    out = []
    rows = {}
    for o in occs:
        if not o["reminders"]:
            continue
        if o["id"] not in rows:
            r = ctx.db.execute("SELECT updated_at FROM events WHERE id = ?", (o["id"],)).fetchone()
            rows[o["id"]] = r["updated_at"] if r else 0
        moment = (recur.local_dt(o["start"], "09:00", tzv) if o["all_day"] else o["start"])
        for minutes in o["reminders"]:
            at = moment - timedelta(minutes=minutes)
            if start <= at <= end and at.timestamp() >= rows[o["id"]] - 120:
                out.append((o, minutes, at))
    out.sort(key=lambda x: x[2])
    return out
