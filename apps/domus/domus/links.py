"""Domus and the other apps, only through their public actions (``ctx.call_action``), never by importing them.

* Calendar (optional, per place): the planned upkeep appears in a calendar chosen in the place's settings, one all-day
  event on each next date. The job ``calendar`` keeps them up to date: a change marks the place (``cal_dirty``) and
  starts the job; the job acts as the person whose calendar it is (``ctx.for_user``). A deleted place (or a calendar
  switched off, or an upkeep paused) removes its events.
* Tasks: "Créer une tâche" on an upkeep makes one task ("Appeler le chauffagiste") with the next date and a link back to
  the item. Never automatic."""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import date, timedelta

from . import model

log = logging.getLogger("oustal.apps.domus")
CAL_ACTIONS = ("calendar__create_event", "calendar__move_event", "calendar__update_event", "calendar__delete_event")


def _actions(ctx):
    try:
        return set(ctx.actions())
    except Exception:
        return set()


def _sig(payload) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


# --- Calendar ----------------------------------------------------------------------------------------------------------------

def calendars(ctx) -> list[dict]:
    """The person's calendars they may write to (for the place's settings); [] when the Calendar is not on their page."""
    if "calendar__calendars" not in _actions(ctx):
        return []
    try:
        got = ctx.call_action("calendar__calendars")
    except Exception:
        return []
    return [c for c in (got or {}).get("calendars", []) if c.get("can_edit")]


def wanted_events(uctx, data) -> dict:
    """{ref: arguments of calendar__create_event}: one all-day event per active upkeep with a next date."""
    out = {}
    if data.get("cal_calendar_id") is None:
        return out
    for u in data["upkeep"]:
        if not u["active"] or not u.get("next_due"):
            continue
        item = data["item_by_id"].get(u.get("item_id")) if u.get("item_id") else None
        notes = [uctx.t("domus.cal.notes", place=data["name"])]
        if item:
            notes.append(item["name"])
        if u.get("notes"):
            notes.append(u["notes"])
        out[f"u{u['id']}"] = {"title": f"🔧 {u['title']}", "start": u["next_due"], "end": u["next_due"], "all_day": True,
                              "location": data.get("address") or data["name"], "notes": "\n".join(notes),
                              "calendar_id": data["cal_calendar_id"], "reminders": []}
    return out


def _delete(uctx, event_id):
    try:
        uctx.call_action("calendar__delete_event", id=int(event_id))
    except Exception:
        pass


def sync_place(ctx, conn, pid):
    row = conn.execute("SELECT * FROM places WHERE id = ?", (pid,)).fetchone()
    existing = {r["ref"]: dict(r) for r in conn.execute("SELECT * FROM cal_events WHERE place_id = ?", (pid,))}
    wanted, owner_ctx = {}, None
    if row is not None and row["cal_user_id"] and row["cal_calendar_id"] is not None:
        owner_ctx = ctx.for_user(row["cal_user_id"])
        try:
            place = model.place_for(conn, row["cal_user_id"], pid) if owner_ctx is not None else None
        except model.NotFound:
            place = None
        if place is not None and set(CAL_ACTIONS) <= _actions(owner_ctx):
            wanted = wanted_events(owner_ctx, model.load(conn, place))
        elif place is not None:
            return
    for ref, ev in existing.items():
        same = row is not None and ev["calendar_id"] == row["cal_calendar_id"] and ev["user_id"] == row["cal_user_id"]
        if ref not in wanted or not same:
            uctx = owner_ctx if owner_ctx is not None and row is not None and ev["user_id"] == row["cal_user_id"] else ctx.for_user(ev["user_id"])
            if uctx is not None:
                _delete(uctx, ev["event_id"])
            with conn:
                conn.execute("DELETE FROM cal_events WHERE place_id = ? AND ref = ?", (pid, ref))
    existing = {r["ref"]: dict(r) for r in conn.execute("SELECT * FROM cal_events WHERE place_id = ?", (pid,))}
    for ref, args in wanted.items():
        sig = _sig(args)
        ev = existing.get(ref)
        if ev and ev["sig"] == sig:
            continue
        event_id = None
        if ev:
            try:
                owner_ctx.call_action("calendar__move_event", id=ev["event_id"], start=args["start"], end=args["end"])
                owner_ctx.call_action("calendar__update_event", id=ev["event_id"], title=args["title"], location=args["location"], notes=args["notes"])
                event_id = ev["event_id"]
            except (KeyError, ValueError):
                event_id = None
        if event_id is None:
            try:
                got = owner_ctx.call_action("calendar__create_event", **args)
                event_id = int(got["created"]["id"])
            except Exception as exc:
                log.warning("place %s: event %s not written: %s", pid, ref, exc)
                continue
        with conn:
            conn.execute("INSERT INTO cal_events(place_id, ref, user_id, calendar_id, event_id, sig) VALUES (?,?,?,?,?,?) "
                         "ON CONFLICT(place_id, ref) DO UPDATE SET user_id = excluded.user_id, calendar_id = excluded.calendar_id, "
                         "event_id = excluded.event_id, sig = excluded.sig", (pid, ref, row["cal_user_id"], row["cal_calendar_id"], event_id, sig))


def calendar_job(ctx):
    """Job: every place marked as changed, and the events of deleted places."""
    conn = ctx.db
    pids = [r[0] for r in conn.execute("SELECT id FROM places WHERE cal_dirty = 1")]
    pids += [r[0] for r in conn.execute("SELECT DISTINCT place_id FROM cal_events WHERE place_id NOT IN (SELECT id FROM places)")]
    done = 0
    for pid in dict.fromkeys(pids):
        try:
            sync_place(ctx, conn, pid)
        except Exception as exc:
            log.warning("place %s: calendar sync failed: %s", pid, exc)
            continue
        with conn:
            conn.execute("UPDATE places SET cal_dirty = 0 WHERE id = ?", (pid,))
        done += 1
    return done


def kick(ctx):
    """After a change: the calendar job runs now (it only does something for places linked to a calendar)."""
    try:
        conn = ctx.db
        linked = "(cal_user_id IS NOT NULL OR id IN (SELECT place_id FROM cal_events))"
        if conn.execute(f"SELECT 1 FROM places WHERE cal_dirty = 1 AND {linked} UNION ALL "
                        "SELECT 1 FROM cal_events WHERE place_id NOT IN (SELECT id FROM places) LIMIT 1").fetchone():
            ctx.run_job("calendar")
        else:
            with conn:
                conn.execute(f"UPDATE places SET cal_dirty = 0 WHERE cal_dirty = 1 AND NOT {linked}")
    except Exception as exc:
        log.warning("calendar job not started: %s", exc)


def set_calendar(conn, uid, pid, calendar_id) -> None:
    """Choose the calendar of the place's upkeep (None: no events; the existing ones are removed)."""
    model.place_for(conn, uid, pid, write=True)
    with conn:
        conn.execute("UPDATE places SET cal_user_id = ?, cal_calendar_id = ?, cal_dirty = 1 WHERE id = ?",
                     (uid if calendar_id is not None else None, calendar_id, pid))


# --- Tasks -------------------------------------------------------------------------------------------------------------------

def can_make_tasks(ctx) -> bool:
    return "tasks__add_tasks" in _actions(ctx)


def make_task(ctx, place, upkeep, item=None, title="") -> dict:
    """One task in Tasks for an upkeep ("Appeler le chauffagiste"), due a week before the next date (today at the
    earliest), with a link back to the item or the upkeep list. Raises KeyError when Tasks is not on the person's page."""
    today = ctx.now().date()
    due = None
    if upkeep.get("next_due"):
        due = max(date.fromisoformat(upkeep["next_due"]) - timedelta(days=7), today).isoformat()
    link = ctx.public_url(f"/p/{place['id']}/i/{item['id']}" if item else f"/p/{place['id']}/care")
    notes = ctx.t("domus.task.notes", title=upkeep["title"], place=place["name"]) + "\n" + link
    task = {"title": title or ctx.t("domus.task.title", title=upkeep["title"]), "notes": notes}
    if due:
        task["due"] = due
    got = ctx.call_action("tasks__add_tasks", tasks=[task])
    return got if isinstance(got, dict) else {}
