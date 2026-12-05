"""Trips and the other apps, only through their public actions (``ctx.call_action``), never by importing them.

* Calendar: the trip's dates become real events in a calendar chosen in the trip's settings (one all-day event for
  the whole trip, and when asked one event per flight or train at its true moment). The job ``calendar`` keeps them
  up to date: a change marks the trip (``cal_dirty``) and starts the job; the job acts as the person whose calendar it
  is (``ctx.for_user``), so a change made by someone the trip is shared with reaches that calendar too. A deleted trip
  (or a calendar switched off) removes its events.
* Tasks: "Envoyer en tâches" puts what is left to do in one list of the person ("Voyage — Lisbonne"); sending again
  updates that list instead of adding copies (``task_links``), and ticks off what no longer needs doing.
* Notes: "Créer une note du voyage" makes a note labelled with the trip's name, linked from the trip's header."""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import date, timedelta

from . import airports, logic, model, views
from . import tz as tzm

log = logging.getLogger("oustal.apps.trips")
CAL_ACTIONS = ("calendar__create_event", "calendar__move_event", "calendar__update_event", "calendar__delete_event")
DOC_TASK = {"todo": "trips.tasks.doc_todo", "applied": "trips.tasks.doc_applied"}


def _sig(payload) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


# --- Calendar ----------------------------------------------------------------------------------------------------------------

def calendars(ctx) -> list[dict]:
    """The person's calendars they may write to (for the trip's settings); [] when the Calendar is not on their page."""
    if "calendar__calendars" not in _actions(ctx):
        return []
    try:
        got = ctx.call_action("calendar__calendars")
    except Exception:
        return []
    return [c for c in (got or {}).get("calendars", []) if c.get("can_edit")]


def _actions(ctx):
    try:
        return set(ctx.actions())
    except Exception:
        return set()


def wanted_events(uctx, data) -> dict:
    """{ref: arguments of calendar__create_event} for a trip, in the language of the calendar's owner."""
    lg = views.lang(uctx)
    out = {}
    if not data.get("start_date") or data.get("cal_calendar_id") is None:
        return out
    places = ", ".join(d["name"] for d in data["destinations"])
    notes = [uctx.t("trips.cal.notes_trip", n=views.nights(data["start_date"], data["end_date"]))]
    out["trip"] = {"title": f"{data['emoji']} {data['title']}".strip(), "start": data["start_date"], "end": data["end_date"] or data["start_date"],
                   "all_day": True, "location": places, "notes": "\n".join(notes), "calendar_id": data["cal_calendar_id"], "reminders": []}
    if data.get("cal_journeys"):
        fallback = uctx.now().tzinfo
        for b in data["bookings"]:
            if b["type"] not in ("flight", "train") or not logic.active(b) or not b.get("start_local"):
                continue
            a = tzm.instant(b["start_local"], b.get("start_tz"), fallback)
            z = tzm.instant(b.get("end_local"), b.get("end_tz") or b.get("start_tz"), fallback) if b.get("end_local") else None
            if z is None or z <= a:
                z = a + timedelta(hours=1)
            word = uctx.t("trips.cal.flight" if b["type"] == "flight" else "trips.cal.train")
            icon = "✈️" if b["type"] == "flight" else "🚆"
            where = (airports.city(b.get("from_code"), lg) or b.get("from_place") or b.get("from_code") or "")
            if b.get("terminal"):
                where = f"{where} · T{b['terminal']}" if where else f"T{b['terminal']}"
            lines = [uctx.t("trips.cal.local", start=views.local_time(b["start_local"], b.get("start_tz")),
                            end=views.local_time(b.get("end_local"), b.get("end_tz") or b.get("start_tz")) or "—")]
            if b.get("confirmation"):
                lines.append(uctx.t("trips.cal.ref", ref=b["confirmation"]))
            if b.get("seat"):
                lines.append(uctx.t("trips.cal.seat", seat=b["seat"]))
            out[f"b{b['id']}"] = {"title": f"{icon} {word} {logic.booking_label(b, lg)}", "start": a.isoformat(timespec="minutes"),
                                  "end": z.isoformat(timespec="minutes"), "all_day": False, "location": where, "notes": "\n".join(lines),
                                  "calendar_id": data["cal_calendar_id"], "reminders": []}
    return out


def _delete(uctx, event_id):
    try:
        uctx.call_action("calendar__delete_event", id=int(event_id))
    except Exception:            # already gone, or the Calendar left the person's page
        pass


def sync_trip(ctx, conn, tid):
    """Bring the trip's events in line with the trip (in a job context, without user)."""
    row = conn.execute("SELECT * FROM trips WHERE id = ?", (tid,)).fetchone()
    existing = {r["ref"]: dict(r) for r in conn.execute("SELECT * FROM cal_events WHERE trip_id = ?", (tid,))}
    wanted, owner_ctx = {}, None
    if row is not None and row["cal_user_id"] and row["cal_calendar_id"] is not None:
        owner_ctx = ctx.for_user(row["cal_user_id"])
        try:
            trip = model.trip_for(conn, row["cal_user_id"], tid) if owner_ctx is not None else None
        except model.NotFound:
            trip = None
        if trip is not None and set(CAL_ACTIONS) <= _actions(owner_ctx):
            wanted = wanted_events(owner_ctx, model.load(conn, trip))
        elif trip is not None:
            return                             # the Calendar is not on their page: leave everything as it is
    for ref, ev in existing.items():
        if ref not in wanted or ev["calendar_id"] != (row["cal_calendar_id"] if row is not None else None) or ev["user_id"] != (row["cal_user_id"] if row else None):
            uctx = owner_ctx if owner_ctx is not None and ev["user_id"] == row["cal_user_id"] else ctx.for_user(ev["user_id"])
            if uctx is not None:
                _delete(uctx, ev["event_id"])
            with conn:
                conn.execute("DELETE FROM cal_events WHERE trip_id = ? AND ref = ?", (tid, ref))
    existing = {r["ref"]: dict(r) for r in conn.execute("SELECT * FROM cal_events WHERE trip_id = ?", (tid,))}
    for ref, args in wanted.items():
        sig = _sig(args)
        ev = existing.get(ref)
        if ev and ev["sig"] == sig:
            continue
        event_id = None
        if ev:
            try:
                owner_ctx.call_action("calendar__move_event", id=ev["event_id"], start=args["start"], end=args["end"])
                owner_ctx.call_action("calendar__update_event", id=ev["event_id"], title=args["title"], location=args["location"],
                                      notes=args["notes"])
                event_id = ev["event_id"]
            except (KeyError, ValueError):
                event_id = None                # deleted in the Calendar meanwhile: made again
        if event_id is None:
            try:
                got = owner_ctx.call_action("calendar__create_event", **args)
                event_id = int(got["created"]["id"])
            except Exception as exc:
                log.warning("trip %s: event %s not written: %s", tid, ref, exc)
                continue
        with conn:
            conn.execute("INSERT INTO cal_events(trip_id, ref, user_id, calendar_id, event_id, sig) VALUES (?,?,?,?,?,?) "
                         "ON CONFLICT(trip_id, ref) DO UPDATE SET user_id = excluded.user_id, calendar_id = excluded.calendar_id, "
                         "event_id = excluded.event_id, sig = excluded.sig", (tid, ref, row["cal_user_id"], row["cal_calendar_id"], event_id, sig))


def calendar_job(ctx):
    """Job: every trip marked as changed, and the events of deleted trips."""
    conn = ctx.db
    tids = [r[0] for r in conn.execute("SELECT id FROM trips WHERE cal_dirty = 1")]
    tids += [r[0] for r in conn.execute("SELECT DISTINCT trip_id FROM cal_events WHERE trip_id NOT IN (SELECT id FROM trips)")]
    done = 0
    for tid in dict.fromkeys(tids):
        try:
            sync_trip(ctx, conn, tid)
        except Exception as exc:               # one trip never stops the others
            log.warning("trip %s: calendar sync failed: %s", tid, exc)
            continue
        with conn:
            conn.execute("UPDATE trips SET cal_dirty = 0 WHERE id = ?", (tid,))
        done += 1
    return done


def kick(ctx):
    """After a change: the calendar job runs now (it only does something for trips linked to a calendar)."""
    try:
        conn = ctx.db
        linked = "(cal_user_id IS NOT NULL OR id IN (SELECT trip_id FROM cal_events))"
        if conn.execute(f"SELECT 1 FROM trips WHERE cal_dirty = 1 AND {linked} UNION ALL "
                        "SELECT 1 FROM cal_events WHERE trip_id NOT IN (SELECT id FROM trips) LIMIT 1").fetchone():
            ctx.run_job("calendar")
        else:
            with conn:
                conn.execute(f"UPDATE trips SET cal_dirty = 0 WHERE cal_dirty = 1 AND NOT {linked}")
    except Exception as exc:
        log.warning("calendar job not started: %s", exc)


def set_calendar(conn, uid, tid, calendar_id, journeys) -> None:
    """Choose the calendar of the trip's events (None: no events; the existing ones are removed)."""
    model.trip_for(conn, uid, tid, write=True)
    with conn:
        conn.execute("UPDATE trips SET cal_user_id = ?, cal_calendar_id = ?, cal_journeys = ?, cal_dirty = 1 WHERE id = ?",
                     (uid if calendar_id is not None else None, calendar_id, 1 if journeys else 0, tid))


# --- Tasks -------------------------------------------------------------------------------------------------------------------

def todo_items(ctx, data, with_packing=False) -> dict:
    """{key: {title, due, notes, steps}} of what is left to do for the trip."""
    lg = views.lang(ctx)
    names = logic.traveller_names(data)
    out = {}
    start = data.get("start_date")
    today = ctx.now().date()
    default_due = None
    if start:
        d = date.fromisoformat(start) - timedelta(days=21)
        default_due = max(d, today).isoformat()
    for doc in data["documents"]:
        if doc["status"] not in ("todo", "applied"):
            continue
        what = doc["title"] or ctx.t(f"trips.doc.type.{doc['type']}")
        who = names.get(doc["traveller_id"])
        title = ctx.t(DOC_TASK[doc["status"]], what=f"{what} ({who})" if who else what)
        out[f"doc{doc['id']}"] = {"title": title, "due": doc.get("remind_on") or default_due, "notes": doc.get("url") or ""}
    for it in data["items"]:
        if it["book_ahead"] and it["status"] not in ("booked", "done"):
            due = None
            if it.get("day"):
                due = max(date.fromisoformat(it["day"]) - timedelta(days=14), today).isoformat()
            out[f"idea{it['id']}"] = {"title": ctx.t("trips.tasks.book", what=it["title"]), "due": due, "notes": it.get("url") or ""}
    for b in data["bookings"]:
        if b["status"] == "pending":
            out[f"book{b['id']}"] = {"title": ctx.t("trips.tasks.confirm", what=logic.booking_label(b, lg)), "due": None, "notes": b.get("url") or ""}
    if with_packing:
        left = [p for p in data["packing"] if not p["packed"]]
        if left:
            due = (date.fromisoformat(start) - timedelta(days=1)).isoformat() if start else None
            steps = [p["name"] + (f" ({names[p['traveller_id']]})" if p["traveller_id"] in names else "") for p in left][:100]
            out["packing"] = {"title": ctx.t("trips.tasks.packing"), "due": due, "notes": "", "steps": steps}
    return out


def send_to_tasks(ctx, conn, data, with_packing=False) -> dict:
    """Make or update the person's task list of the trip. Returns {added, updated, closed, list}."""
    uid = ctx.user.id
    want = todo_items(ctx, data, with_packing)
    list_name = ctx.t("trips.tasks.list", title=data["title"])
    links = {r["key"]: dict(r) for r in conn.execute("SELECT * FROM task_links WHERE trip_id = ? AND user_id = ?", (data["id"], uid))}
    added = updated = closed = 0
    for key, link in links.items():
        if key not in want:
            try:
                ctx.call_action("tasks__complete_tasks", ids=[link["task_id"]])
                closed += 1
            except Exception:
                pass
            with conn:
                conn.execute("DELETE FROM task_links WHERE trip_id = ? AND user_id = ? AND key = ?", (data["id"], uid, key))
    new = []
    for key, item in want.items():
        sig = _sig(item)
        link = links.get(key)
        if link and link["sig"] == sig:
            continue
        if link and key != "packing":
            try:
                args = {"id": link["task_id"], "title": item["title"], "notes": item["notes"]}
                if item.get("due"):
                    args["due"] = item["due"]
                ctx.call_action("tasks__update_task", **args)
                with conn:
                    conn.execute("UPDATE task_links SET sig = ? WHERE trip_id = ? AND user_id = ? AND key = ?", (sig, data["id"], uid, key))
                updated += 1
                continue
            except (KeyError, ValueError):
                pass                        # deleted in Tasks meanwhile: added again
        elif link:                          # the packing task: its steps changed, a fresh one replaces it
            try:
                ctx.call_action("tasks__complete_tasks", ids=[link["task_id"]])
            except Exception:
                pass
        new.append((key, item, sig))
    if new:
        tasks = []
        for _key, item, _sig_ in new:
            t = {"title": item["title"], "list": list_name}
            if item.get("due"):
                t["due"] = item["due"]
            if item.get("notes"):
                t["notes"] = item["notes"]
            if item.get("steps"):
                t["steps"] = item["steps"]
            tasks.append(t)
        got = ctx.call_action("tasks__add_tasks", tasks=tasks)
        for (key, _item, sig), t in zip(new, (got or {}).get("added", [])):
            with conn:
                conn.execute("INSERT INTO task_links(trip_id, user_id, key, task_id, sig) VALUES (?,?,?,?,?) ON CONFLICT(trip_id, user_id, key) "
                             "DO UPDATE SET task_id = excluded.task_id, sig = excluded.sig", (data["id"], uid, key, int(t["id"]), sig))
            added += 1
    return {"added": added, "updated": updated, "closed": closed, "list": list_name, "total": len(want)}


# --- Notes -------------------------------------------------------------------------------------------------------------------

def note_of(conn, uid, tid):
    r = conn.execute("SELECT note_id FROM trip_notes WHERE trip_id = ? AND user_id = ?", (tid, uid)).fetchone()
    return r[0] if r else None


def trip_note(ctx, conn, data) -> str:
    """The person's note of the trip in Notes (made the first time, labelled with the trip's name). Returns its id."""
    uid = ctx.user.id
    nid = note_of(conn, uid, data["id"])
    if nid:
        try:
            ctx.call_action("notes__read_note", id=nid)
            return nid
        except (KeyError, ValueError):
            pass                            # deleted in Notes: a new one
    lg = views.lang(ctx)
    lines = [views.range_label(data["start_date"], data["end_date"], lg) if data.get("start_date") else "",
             ", ".join(d["name"] for d in data["destinations"]), "", ctx.t("trips.note.body")]
    args = {"title": ctx.t("trips.note.title", title=data["title"]), "text": "\n".join(x for x in lines if x is not None).strip()}
    try:
        got = ctx.call_action("notes__create_note", **args, tags=[data["title"]])
    except ValueError:                      # Notes before 1.7.0 takes no labels: the note without one
        got = ctx.call_action("notes__create_note", **args)
    nid = str(got["id"])
    with conn:
        conn.execute("INSERT INTO trip_notes(trip_id, user_id, note_id) VALUES (?,?,?) ON CONFLICT(trip_id, user_id) DO UPDATE SET note_id = excluded.note_id",
                     (data["id"], uid, nid))
    return nid
