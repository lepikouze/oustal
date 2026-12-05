"""Trips' data: a trip belongs to the account that created it and is shared with other accounts to read, or to read
and write (decision 12). Every route, hook and action checks access here: ``trip_for(conn, uid, id, write)``.

Each change that can be taken back keeps an undo record: a copy of the trip's rows (the tables the change touches) as
they were before it, put back only by the person who made the change, within a day. Booking times are local wall
times with their zone (``tz.py``); amounts are integers in the minor unit of their own currency."""
from __future__ import annotations

import json
import re
import secrets
import time
from datetime import date, timedelta

from . import airports, packing as packing_mod
from . import tz as tzm
from .text import block, fold, line

NOW = None                    # tests: a fixed timestamp
UNDO_HOURS = 24
ROLES = ("read", "write")
STATUSES = ("planning", "booked", "done")
BOOKING_TYPES = ("flight", "stay", "car", "train", "bus", "ferry", "tour", "ticket", "insurance", "other")
TRANSPORT = ("flight", "train", "bus", "ferry")
BOOKING_STATUSES = ("confirmed", "pending", "cancelled")
ITEM_TYPES = ("activity", "food", "transport", "stay", "flight", "note")
ITEM_STATUSES = ("idea", "planned", "booked", "done")
PRIORITIES = ("must", "want", "maybe")
DOC_TYPES = ("passport", "id_card", "visa", "eta", "insurance", "vaccination", "driving_permit", "other")
DOC_STATUSES = ("todo", "applied", "done")
TRAVELLER_KINDS = ("adult", "child", "baby")
CATEGORIES = ("flights", "stays", "transport", "food", "activities", "shopping", "insurance", "fees", "other")
EMOJIS = ["✈️", "🏝️", "🏔️", "🗽", "🏛️", "🚆", "🚗", "⛵", "🏕️", "🎿", "🌴", "🗼", "🍷", "🌍"]
COLORS = 8
SNAP_TABLES = ("trips", "trip_members", "destinations", "travellers", "bookings", "days", "items", "packing", "expenses",
               "settlements", "documents", "rates")


def ts() -> float:
    return float(NOW) if NOW is not None else time.time()


class NotFound(Exception):
    pass


class Forbidden(Exception):
    pass


def _int(value, default=None, lo=None, hi=None):
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    if lo is not None and n < lo:
        n = lo
    if hi is not None and n > hi:
        n = hi
    return n


def _bool(value) -> bool:
    return str(value).strip().lower() in ("1", "true", "on", "yes", "oui")


def _url(value) -> str:
    v = line(value, 500)
    return v if re.match(r"^https?://", v, re.I) else ""


# --- Access ----------------------------------------------------------------------------------------------------------------

def _trip_row(conn, uid, tid):
    row = conn.execute("SELECT t.*, m.role AS my_role FROM trips t LEFT JOIN trip_members m ON m.trip_id = t.id AND m.user_id = ? "
                       "WHERE t.id = ?", (uid, _int(tid, -1))).fetchone()
    if row is None:
        raise NotFound(tid)
    d = dict(row)
    if d["owner_id"] == uid:
        d["role"] = "owner"
    elif d["my_role"]:
        d["role"] = d["my_role"]
    else:
        raise NotFound(tid)              # someone else's trip: as if it did not exist
    d["is_owner"] = d["role"] == "owner"
    d["can_edit"] = d["role"] in ("owner", "write")
    d["budget"] = json.loads(d.get("budget") or "{}")
    return d


def trip_for(conn, uid, tid, write=False) -> dict:
    """The trip ``tid`` as ``uid`` sees it (role, can_edit). NotFound when it does not exist or is not shared with them;
    Forbidden when ``write`` and they may only read it."""
    t = _trip_row(conn, uid, tid)
    if write and not t["can_edit"]:
        raise Forbidden(tid)
    return t


def trips_for(conn, uid) -> list[dict]:
    rows = conn.execute("SELECT t.*, m.role AS my_role FROM trips t LEFT JOIN trip_members m ON m.trip_id = t.id AND m.user_id = ? "
                        "WHERE t.owner_id = ? OR m.user_id IS NOT NULL ORDER BY COALESCE(t.start_date, '9999'), t.id", (uid, uid)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["role"] = "owner" if d["owner_id"] == uid else (d["my_role"] or "read")
        d["is_owner"] = d["role"] == "owner"
        d["can_edit"] = d["role"] in ("owner", "write")
        d["budget"] = json.loads(d.get("budget") or "{}")
        out.append(d)
    return out


def members(conn, tid) -> dict[int, str]:
    return {r[0]: r[1] for r in conn.execute("SELECT user_id, role FROM trip_members WHERE trip_id = ?", (tid,))}


def people_with_access(conn, tid) -> list[int]:
    row = conn.execute("SELECT owner_id FROM trips WHERE id = ?", (tid,)).fetchone()
    if row is None:
        return []
    return [row[0]] + [u for u in members(conn, tid) if u != row[0]]


# --- Undo ------------------------------------------------------------------------------------------------------------------

def snapshot(conn, tid, tables=SNAP_TABLES) -> dict:
    out = {}
    for t in tables:
        col = "id" if t == "trips" else "trip_id"
        out[t] = [dict(r) for r in conn.execute(f"SELECT * FROM {t} WHERE {col} = ?", (tid,))]
    return out


def save_undo(conn, uid, tid, kind, snap) -> str:
    token = secrets.token_urlsafe(12)
    with conn:
        conn.execute("DELETE FROM undo WHERE created_at < ?", (ts() - UNDO_HOURS * 3600,))
        conn.execute("INSERT INTO undo(token, user_id, trip_id, kind, payload, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                     (token, uid, tid, kind, json.dumps(snap), ts()))
    return token


class Change:
    """``with Change(conn, uid, tid, "kind", tables) as ch:`` takes the copy before the change; ``ch.token`` is the undo
    token afterwards (only when the body ran without error)."""

    def __init__(self, conn, uid, tid, kind, tables=SNAP_TABLES):
        self.conn, self.uid, self.tid, self.kind, self.tables = conn, uid, tid, kind, tables
        self.token = ""

    def __enter__(self):
        self.snap = snapshot(self.conn, self.tid, self.tables)
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            touch(self.conn, self.tid)
            self.token = save_undo(self.conn, self.uid, self.tid, self.kind, self.snap)
        return False


def apply_undo(conn, uid, token):
    """Put the trip's rows back as they were before the change of ``token``. Returns (kind, trip id), or None when the
    token is unknown, expired, used, someone else's, or the trip may no longer be changed by this person."""
    row = conn.execute("SELECT * FROM undo WHERE token = ?", (str(token or ""),)).fetchone()
    if row is None or row["user_id"] != uid or row["created_at"] < ts() - UNDO_HOURS * 3600:
        return None
    tid = row["trip_id"]
    exists = conn.execute("SELECT 1 FROM trips WHERE id = ?", (tid,)).fetchone()
    if exists:
        try:
            trip_for(conn, uid, tid, write=True)
        except (NotFound, Forbidden):
            return None
    snap = json.loads(row["payload"])
    with conn:
        for table, rows in snap.items():
            if table not in SNAP_TABLES:
                continue
            col = "id" if table == "trips" else "trip_id"
            conn.execute(f"DELETE FROM {table} WHERE {col} = ?", (tid,))
            for r in rows:
                cols = list(r)
                conn.execute(f"INSERT INTO {table}({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", [r[c] for c in cols])
        conn.execute("UPDATE trips SET cal_dirty = 1 WHERE id = ?", (tid,))
        conn.execute("DELETE FROM undo WHERE token = ?", (token,))
    return row["kind"], tid


def touch(conn, tid):
    with conn:
        conn.execute("UPDATE trips SET updated_at = ?, cal_dirty = 1 WHERE id = ?", (ts(), tid))


# --- Loading a whole trip --------------------------------------------------------------------------------------------------

def load(conn, trip: dict) -> dict:
    """Everything of one trip, ready for ``logic``: the trip's fields plus destinations, travellers, bookings, days,
    items (activities and ideas), packing, expenses, settlements, documents and rates."""
    tid = trip["id"]
    q = lambda sql: [dict(r) for r in conn.execute(sql, (tid,))]   # noqa: E731
    data = dict(trip)
    data["destinations"] = q("SELECT * FROM destinations WHERE trip_id = ? ORDER BY position, id")
    data["travellers"] = q("SELECT * FROM travellers WHERE trip_id = ? ORDER BY position, id")
    data["bookings"] = q("SELECT * FROM bookings WHERE trip_id = ? ORDER BY start_local, id")
    for b in data["bookings"]:
        b["traveller_ids"] = json.loads(b.get("travellers") or "[]")
    data["days"] = {r["day"]: r for r in q("SELECT * FROM days WHERE trip_id = ?")}
    data["items"] = q("SELECT * FROM items WHERE trip_id = ? ORDER BY day, position, id")
    data["packing"] = q("SELECT * FROM packing WHERE trip_id = ? ORDER BY position, id")
    data["expenses"] = q("SELECT * FROM expenses WHERE trip_id = ? ORDER BY day DESC, id DESC")
    for e in data["expenses"]:
        e["shares"] = {int(k): v for k, v in json.loads(e.get("shares") or "{}").items()}
    data["settlements"] = q("SELECT * FROM settlements WHERE trip_id = ? ORDER BY day, id")
    data["documents"] = q("SELECT * FROM documents WHERE trip_id = ? ORDER BY traveller_id, type, id")
    data["rates"] = {r["currency"]: r for r in q("SELECT * FROM rates WHERE trip_id = ?")}
    return data


# --- Trips -----------------------------------------------------------------------------------------------------------------

def _dates(start, end):
    s, e = tzm.norm_day(start), tzm.norm_day(end)
    if s and e and e < s:
        s, e = e, s
    if s and not e:
        e = s
    return s or None, e or None


def create_trip(conn, uid, data, people=None) -> tuple[int, str]:
    """A new trip from the new-trip form or an action: title (else the first destination), emoji, dates, destinations
    ([{name, tz, country}]), travellers: the person when they go too (``me``), Oustal accounts (``accounts``: ids,
    added as travellers and shared with to read and write), free names (``names``), currency. Returns (id, undo)."""
    people = {p.id: p for p in (people or [])}
    dests = []
    for d in data.get("destinations") or []:
        d = d if isinstance(d, dict) else {"name": d}
        name = line(d.get("name"), 120)
        if name:
            zone = tzm.valid_zone(d.get("tz")) or airports.guess_zone(name)
            dests.append({"name": name, "tz": zone, "country": line(d.get("country"), 60)})
    title = line(data.get("title"), 120) or (dests[0]["name"] if dests else "")
    if not title:
        raise ValueError("title")
    start, end = _dates(data.get("start"), data.get("end"))
    emoji = line(data.get("emoji"), 8) or "✈️"
    currency = tzm.norm_currency(data.get("currency"), "EUR")
    now = ts()
    with conn:
        cur = conn.execute("INSERT INTO trips(owner_id, title, emoji, color, start_date, end_date, status, notes, currency, created_by, "
                           "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                           (uid, title, emoji, _int(data.get("color"), 0, 0, COLORS - 1) or (abs(hash(title)) % COLORS), start, end,
                            data.get("status") if data.get("status") in STATUSES else "planning", block(data.get("notes")), currency,
                            uid, now, now))
        tid = cur.lastrowid
        for i, d in enumerate(dests):
            conn.execute("INSERT INTO destinations(trip_id, position, name, country, tz) VALUES (?,?,?,?,?)",
                         (tid, i, d["name"], d["country"], d["tz"]))
        pos = 0
        if data.get("me", True):
            me = people.get(uid)
            conn.execute("INSERT INTO travellers(trip_id, position, name, user_id) VALUES (?,?,?,?)",
                         (tid, pos, (me.name if me else data.get("my_name")) or "Moi", uid))
            pos += 1
        shared = set()
        for a in data.get("accounts") or []:
            a = _int(a)
            if a is None or a == uid or a not in people or a in shared:
                continue
            shared.add(a)
            conn.execute("INSERT INTO travellers(trip_id, position, name, user_id) VALUES (?,?,?,?)", (tid, pos, people[a].name, a))
            pos += 1
        for s in data.get("share") or []:
            s = _int(s)
            if s is not None and s != uid and s in people:
                shared.add(s)
        for a in shared:
            conn.execute("INSERT OR IGNORE INTO trip_members(trip_id, user_id, role, added_at) VALUES (?,?,?,?)", (tid, a, "write", now))
        for n in data.get("names") or []:
            for name in re.split(r"[,;\n]", str(n)):
                name = line(name, 60)
                if name:
                    conn.execute("INSERT INTO travellers(trip_id, position, name) VALUES (?,?,?)", (tid, pos, name))
                    pos += 1
    token = save_undo(conn, uid, tid, "trip_created", {t: [] for t in SNAP_TABLES})
    return tid, token


def update_trip(conn, uid, tid, data) -> str:
    trip = trip_for(conn, uid, tid, write=True)
    fields = {}
    if "title" in data and line(data["title"], 120):
        fields["title"] = line(data["title"], 120)
    if "emoji" in data and line(data["emoji"], 8):
        fields["emoji"] = line(data["emoji"], 8)
    if "start" in data or "end" in data:
        s, e = _dates(data.get("start", trip["start_date"]), data.get("end", trip["end_date"]))
        fields["start_date"], fields["end_date"] = s, e
    if data.get("status") in STATUSES:
        fields["status"] = data["status"]
    if "notes" in data:
        fields["notes"] = block(data["notes"])
    if "currency" in data:
        fields["currency"] = tzm.norm_currency(data["currency"], trip["currency"])
    if "passport_months" in data:
        fields["passport_months"] = _int(data["passport_months"], 6, 0, 24)
    if "color" in data:
        fields["color"] = _int(data["color"], 0, 0, COLORS - 1)
    if not fields:
        return ""
    with Change(conn, uid, tid, "trip_updated", ("trips",)) as ch:
        with conn:
            conn.execute(f"UPDATE trips SET {', '.join(k + ' = ?' for k in fields)} WHERE id = ?", [*fields.values(), tid])
    return ch.token


def delete_trip(conn, uid, tid) -> str:
    trip = trip_for(conn, uid, tid, write=True)
    if not trip["is_owner"]:
        raise Forbidden(tid)
    with Change(conn, uid, tid, "trip_deleted") as ch:
        with conn:
            for t in SNAP_TABLES:
                conn.execute(f"DELETE FROM {t} WHERE {'id' if t == 'trips' else 'trip_id'} = ?", (tid,))
    return ch.token


def duplicate_trip(conn, uid, tid, start=None, title=None) -> tuple[int, str]:
    """A copy to prepare the next trip: places, travellers, the programme (moved to ``start``), ideas and the packing
    list (nothing packed); not the bookings, the money or the documents."""
    src = load(conn, trip_for(conn, uid, tid))
    shift = 0
    s = tzm.norm_day(start)
    if s and src["start_date"]:
        shift = (date.fromisoformat(s) - date.fromisoformat(src["start_date"])).days
    mv = lambda d: (date.fromisoformat(d) + timedelta(days=shift)).isoformat() if d else d   # noqa: E731
    now = ts()
    with conn:
        cur = conn.execute("INSERT INTO trips(owner_id, title, emoji, color, start_date, end_date, status, notes, currency, budget, "
                           "passport_months, created_by, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (uid, line(title, 120) or src["title"], src["emoji"], src["color"], mv(src["start_date"]), mv(src["end_date"]),
                            "planning", src["notes"], src["currency"], json.dumps(src["budget"]), src["passport_months"], uid, now, now))
        new = cur.lastrowid
        for d in src["destinations"]:
            conn.execute("INSERT INTO destinations(trip_id, position, name, country, tz, start_date, end_date, notes) VALUES (?,?,?,?,?,?,?,?)",
                         (new, d["position"], d["name"], d["country"], d["tz"], mv(d["start_date"]), mv(d["end_date"]), d["notes"]))
        ids = {}
        for t in src["travellers"]:
            ids[t["id"]] = conn.execute("INSERT INTO travellers(trip_id, position, name, user_id, kind, passport_country) VALUES (?,?,?,?,?,?)",
                                        (new, t["position"], t["name"], t["user_id"], t["kind"], t["passport_country"])).lastrowid
        if src["owner_id"] != uid:
            conn.execute("INSERT OR IGNORE INTO trip_members(trip_id, user_id, role, added_at) VALUES (?,?,?,?)", (new, src["owner_id"], "write", now))
        for m, role in members(conn, tid).items():
            if m != uid:
                conn.execute("INSERT OR IGNORE INTO trip_members(trip_id, user_id, role, added_at) VALUES (?,?,?,?)", (new, m, role, now))
        for d in src["days"].values():
            conn.execute("INSERT INTO days(trip_id, day, theme, notes, tz) VALUES (?,?,?,?,?)", (new, mv(d["day"]), d["theme"], d["notes"], d["tz"]))
        for it in src["items"]:
            it = dict(it)
            it.update(id=None, trip_id=new, day=mv(it["day"]), booking_id=None, created_at=now,
                      status="planned" if it["status"] in ("booked", "done") else it["status"])
            it.pop("id")
            cols = list(it)
            conn.execute(f"INSERT INTO items({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", [it[c] for c in cols])
        for p in src["packing"]:
            conn.execute("INSERT INTO packing(trip_id, position, name, category, traveller_id, qty, packed, essential) VALUES (?,?,?,?,?,?,0,?)",
                         (new, p["position"], p["name"], p["category"], ids.get(p["traveller_id"]), p["qty"], p["essential"]))
    token = save_undo(conn, uid, new, "trip_created", {t: [] for t in SNAP_TABLES})
    return new, token


def set_sharing(conn, uid, tid, roles: dict) -> str:
    """Owner only: ``roles`` = {user id: "read" | "write"} for everyone the trip is shared with (others lose access)."""
    trip = trip_for(conn, uid, tid, write=True)
    if not trip["is_owner"]:
        raise Forbidden(tid)
    with Change(conn, uid, tid, "sharing", ("trip_members",)) as ch:
        with conn:
            conn.execute("DELETE FROM trip_members WHERE trip_id = ?", (tid,))
            for u, role in roles.items():
                u = _int(u)
                if u is not None and u != uid and role in ROLES:
                    conn.execute("INSERT INTO trip_members(trip_id, user_id, role, added_at) VALUES (?,?,?,?)", (tid, u, role, ts()))
    return ch.token


# --- Destinations and travellers --------------------------------------------------------------------------------------------

def save_destinations(conn, uid, tid, rows) -> str:
    trip_for(conn, uid, tid, write=True)
    clean = []
    for d in rows or []:
        name = line(d.get("name"), 120)
        if not name:
            continue
        s, e = _dates(d.get("start"), d.get("end")) if (d.get("start") or d.get("end")) else (None, None)
        clean.append((name, line(d.get("country"), 60), tzm.valid_zone(d.get("tz")) or airports.guess_zone(name), s, e,
                      block(d.get("notes"), 1000)))
    with Change(conn, uid, tid, "destinations", ("destinations",)) as ch:
        with conn:
            conn.execute("DELETE FROM destinations WHERE trip_id = ?", (tid,))
            for i, (name, country, zone, s, e, notes) in enumerate(clean):
                conn.execute("INSERT INTO destinations(trip_id, position, name, country, tz, start_date, end_date, notes) VALUES (?,?,?,?,?,?,?,?)",
                             (tid, i, name, country, zone, s, e, notes))
    return ch.token


def add_traveller(conn, uid, tid, name, user_id=None, kind="adult") -> tuple[int, str]:
    trip_for(conn, uid, tid, write=True)
    name = line(name, 60)
    if not name:
        raise ValueError("name")
    with Change(conn, uid, tid, "traveller", ("travellers",)) as ch:
        with conn:
            pos = (conn.execute("SELECT MAX(position) FROM travellers WHERE trip_id = ?", (tid,)).fetchone()[0] or 0) + 1
            new = conn.execute("INSERT INTO travellers(trip_id, position, name, user_id, kind) VALUES (?,?,?,?,?)",
                               (tid, pos, name, _int(user_id), kind if kind in TRAVELLER_KINDS else "adult")).lastrowid
    return new, ch.token


def update_traveller(conn, uid, tid, trav_id, data) -> str:
    trip_for(conn, uid, tid, write=True)
    t = conn.execute("SELECT * FROM travellers WHERE id = ? AND trip_id = ?", (_int(trav_id, -1), tid)).fetchone()
    if t is None:
        raise NotFound(trav_id)
    fields = {}
    if line(data.get("name"), 60):
        fields["name"] = line(data["name"], 60)
    if data.get("kind") in TRAVELLER_KINDS:
        fields["kind"] = data["kind"]
    if "passport_country" in data:
        fields["passport_country"] = line(data["passport_country"], 60)
    with Change(conn, uid, tid, "traveller", ("travellers",)) as ch:
        with conn:
            if fields:
                conn.execute(f"UPDATE travellers SET {', '.join(k + ' = ?' for k in fields)} WHERE id = ?", [*fields.values(), t["id"]])
            if "is_me" in data:
                if _bool(data["is_me"]):
                    conn.execute("UPDATE travellers SET user_id = NULL WHERE trip_id = ? AND user_id = ?", (tid, uid))
                    conn.execute("UPDATE travellers SET user_id = ? WHERE id = ?", (uid, t["id"]))
                elif t["user_id"] == uid:
                    conn.execute("UPDATE travellers SET user_id = NULL WHERE id = ?", (t["id"],))
    return ch.token


def remove_traveller(conn, uid, tid, trav_id) -> str:
    """A traveller leaves the trip; their expenses go to nobody (shown as "not counted") and their own packing lines and
    documents go with them."""
    trip_for(conn, uid, tid, write=True)
    t = conn.execute("SELECT id FROM travellers WHERE id = ? AND trip_id = ?", (_int(trav_id, -1), tid)).fetchone()
    if t is None:
        raise NotFound(trav_id)
    with Change(conn, uid, tid, "traveller_removed") as ch:
        with conn:
            conn.execute("DELETE FROM travellers WHERE id = ?", (t["id"],))
            conn.execute("DELETE FROM packing WHERE trip_id = ? AND traveller_id = ?", (tid, t["id"]))
            conn.execute("DELETE FROM documents WHERE trip_id = ? AND traveller_id = ?", (tid, t["id"]))
    return ch.token


def my_traveller(data: dict, uid) -> dict | None:
    return next((t for t in data["travellers"] if t["user_id"] == uid), None)


# --- Bookings --------------------------------------------------------------------------------------------------------------

def _local(data, key):
    """A local date-time from "start" (ISO) or "start_date" + "start_time" (two form fields)."""
    if data.get(key):
        return tzm.norm_local(data[key])
    d = tzm.norm_day(data.get(f"{key}_date"))
    if not d:
        return ""
    return tzm.norm_local(f"{d}T{tzm.norm_hhmm(data.get(f'{key}_time')) or '00:00'}")


def booking_fields(data: dict, trip: dict, before: dict | None = None) -> tuple[dict, list[str]]:
    """Columns of a booking from a form or an action, checked: type and status known, local times readable, the zone of
    each end filled from the airport code or the trip (a warning says so), amounts in minor units. Returns (columns,
    warnings); raises ValueError for what cannot be saved."""
    b = dict(before or {})
    warn = []
    btype = data.get("type", b.get("type") or "other")
    if btype not in BOOKING_TYPES:
        btype = "other"
    out = {"type": btype}
    for key, n in (("title", 160), ("provider", 120), ("number", 40), ("from_place", 160), ("to_place", 160), ("terminal", 20),
                   ("seat", 40), ("cabin", 40), ("address", 300), ("confirmation", 60), ("phone", 60)):
        if key in data:
            out[key] = line(data[key], n)
    if "number" in out:
        out["number"] = out["number"].upper().replace(" ", "") if btype == "flight" else out["number"]
    for key in ("from_code", "to_code"):
        if key in data:
            code = line(data[key], 8).upper()
            out[key] = code if re.fullmatch(r"[A-Z]{3}", code) else ""
    if "notes" in data:
        out["notes"] = block(data["notes"], 2000)
    if "url" in data:
        out["url"] = _url(data["url"])
    if data.get("status") in BOOKING_STATUSES:
        out["status"] = data["status"]
    if "paid" in data:
        out["paid"] = 1 if _bool(data["paid"]) else 0
    for edge in ("start", "end"):
        if data.get(edge) or data.get(f"{edge}_date"):
            local = _local(data, edge)
            if not local:
                raise ValueError(f"{edge}: unreadable date or time")
            out[f"{edge}_local"] = local
        elif f"{edge}_date" in data and not data.get(f"{edge}_date"):
            out[f"{edge}_local"] = ""
    if "start_local" not in out and not b.get("start_local"):
        raise ValueError("start: a date is needed")
    merged = {**b, **out}
    for edge, code_key in (("start", "from_code"), ("end", "to_code")):
        given = data.get(f"{edge}_tz")
        if given:
            zone = tzm.valid_zone(given)
            if not zone:
                raise ValueError(f"{edge}_tz: unknown time zone {given!r}")
            out[f"{edge}_tz"] = zone
        elif code_key in out or not merged.get(f"{edge}_tz"):
            zone = airports.zone_of(merged.get(code_key)) if btype == "flight" else ""
            if not zone and merged.get(f"{edge}_local"):
                from . import logic
                zone = logic.day_zone(trip, tzm.day_of(merged[f"{edge}_local"])) if "destinations" in trip else ""
                if btype == "flight" and merged.get(code_key):
                    warn.append(f"unknown_airport:{merged.get(code_key)}")
            if zone or f"{edge}_tz" not in merged:
                out[f"{edge}_tz"] = zone
    cur = tzm.norm_currency(data.get("currency"), b.get("currency") or trip.get("currency") or "EUR")
    out["currency"] = cur
    if "cost" in data:
        out["cost"] = tzm.to_minor(data["cost"], cur) if str(data["cost"]).strip() != "" else None
    if "travellers" in data:
        ids = {t["id"] for t in trip.get("travellers", [])}
        out["travellers"] = json.dumps([i for i in (_int(x) for x in (data["travellers"] or [])) if i in ids])
    merged = {**b, **out}
    if btype in TRANSPORT and merged.get("end_local") and merged.get("start_local"):
        d = tzm.duration(merged["start_local"], merged.get("start_tz"), merged["end_local"], merged.get("end_tz"))
        if d is not None and d < timedelta(0):
            warn.append("arrives_before")
    return out, warn


def add_booking(conn, uid, tid, data, source="manual", token_change=True) -> tuple[int, list, str]:
    trip = load(conn, trip_for(conn, uid, tid, write=True))
    cols, warn = booking_fields(data, trip)
    cols.setdefault("status", "confirmed")
    cols.update(trip_id=tid, source=source, created_at=ts(), updated_at=ts())
    with Change(conn, uid, tid, "booking_added", ("bookings",)) as ch:
        with conn:
            bid = conn.execute(f"INSERT INTO bookings({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(cols.values())).lastrowid
    return bid, warn, ch.token


def update_booking(conn, uid, tid, bid, data) -> tuple[list, str]:
    trip = load(conn, trip_for(conn, uid, tid, write=True))
    before = next((b for b in trip["bookings"] if b["id"] == _int(bid)), None)
    if before is None:
        raise NotFound(bid)
    cols, warn = booking_fields(data, trip, before)
    cols["updated_at"] = ts()
    with Change(conn, uid, tid, "booking_updated", ("bookings",)) as ch:
        with conn:
            conn.execute(f"UPDATE bookings SET {', '.join(k + ' = ?' for k in cols)} WHERE id = ?", [*cols.values(), before["id"]])
    return warn, ch.token


def delete_booking(conn, uid, tid, bid) -> str:
    trip_for(conn, uid, tid, write=True)
    if conn.execute("SELECT 1 FROM bookings WHERE id = ? AND trip_id = ?", (_int(bid, -1), tid)).fetchone() is None:
        raise NotFound(bid)
    with Change(conn, uid, tid, "booking_deleted", ("bookings", "items", "expenses")) as ch:
        with conn:
            conn.execute("DELETE FROM bookings WHERE id = ?", (int(bid),))
            conn.execute("UPDATE items SET booking_id = NULL WHERE trip_id = ? AND booking_id = ?", (tid, int(bid)))
            conn.execute("UPDATE expenses SET booking_id = NULL WHERE trip_id = ? AND booking_id = ?", (tid, int(bid)))
    return ch.token


def find_same_booking(trip, cols):
    """A booking the same as ``cols`` (same flight/train number on the same day, or same confirmation and type): a
    pasted confirmation read twice updates it instead of adding a copy."""
    day = tzm.day_of(cols.get("start_local"))
    for b in trip["bookings"]:
        if b["type"] != cols.get("type"):
            continue
        if cols.get("number") and b["number"] == cols["number"] and tzm.day_of(b["start_local"]) == day:
            return b
        if cols.get("confirmation") and b["confirmation"] == cols["confirmation"] and tzm.day_of(b["start_local"]) == day:
            return b
    return None


# --- Days, activities and ideas -----------------------------------------------------------------------------------------------

def item_fields(data: dict, trip: dict, before: dict | None = None) -> dict:
    out = {}
    if "title" in data:
        out["title"] = line(data["title"], 160)
        if not out["title"]:
            raise ValueError("title")
    elif not before:
        raise ValueError("title")
    for key, n in (("place", 160), ("address", 300), ("area", 80), ("travel_after", 80), ("hours", 120)):
        if key in data:
            out[key] = line(data[key], n)
    if "notes" in data:
        out["notes"] = block(data["notes"], 2000)
    if "url" in data:
        out["url"] = _url(data["url"])
    if "time" in data:
        out["time"] = tzm.norm_hhmm(data["time"])
    if "duration_min" in data:
        out["duration_min"] = _int(data["duration_min"], None, 0, 24 * 60) or None
    if data.get("type") in ITEM_TYPES:
        out["type"] = data["type"]
    if data.get("status") in ITEM_STATUSES:
        out["status"] = data["status"]
    if "priority" in data:
        out["priority"] = data["priority"] if data["priority"] in PRIORITIES else ""
    if "book_ahead" in data:
        out["book_ahead"] = 1 if _bool(data["book_ahead"]) else 0
    cur = tzm.norm_currency(data.get("currency"), (before or {}).get("currency") or trip.get("currency") or "EUR")
    out["currency"] = cur
    if "cost" in data:
        out["cost"] = tzm.to_minor(data["cost"], cur) if str(data["cost"]).strip() != "" else None
    if "booking_id" in data:
        bid = _int(data["booking_id"])
        out["booking_id"] = bid if bid in {b["id"] for b in trip.get("bookings", [])} else None
    if "day" in data:
        out["day"] = tzm.norm_day(data["day"]) or None
    return out


def _next_pos(conn, tid, day):
    if day:
        r = conn.execute("SELECT MAX(position) FROM items WHERE trip_id = ? AND day = ?", (tid, day)).fetchone()
    else:
        r = conn.execute("SELECT MAX(position) FROM items WHERE trip_id = ? AND day IS NULL", (tid,)).fetchone()
    return (r[0] or 0) + 1


def add_items(conn, uid, tid, rows, kind="items_added", replace_day=None) -> tuple[list[int], str]:
    """Activities (with a day) or ideas (without) in one change. ``replace_day``: the day's activities are replaced,
    except those booked or done."""
    trip = load(conn, trip_for(conn, uid, tid, write=True))
    clean = []
    for r in rows:
        cols = item_fields(r, trip)
        cols.setdefault("status", "planned" if cols.get("day") else "idea")
        if not cols.get("day") and cols["status"] == "planned":
            cols["status"] = "idea"
        clean.append(cols)
    ids = []
    with Change(conn, uid, tid, kind, ("items", "days")) as ch:
        with conn:
            if replace_day:
                conn.execute("DELETE FROM items WHERE trip_id = ? AND day = ? AND status NOT IN ('booked', 'done')", (tid, replace_day))
            for cols in clean:
                cols.update(trip_id=tid, created_at=ts(), position=_next_pos(conn, tid, cols.get("day")))
                ids.append(conn.execute(f"INSERT INTO items({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(cols.values())).lastrowid)
    return ids, ch.token


def get_item(conn, tid, item_id):
    r = conn.execute("SELECT * FROM items WHERE id = ? AND trip_id = ?", (_int(item_id, -1), tid)).fetchone()
    if r is None:
        raise NotFound(item_id)
    return dict(r)


def update_item(conn, uid, tid, item_id, data) -> str:
    trip = load(conn, trip_for(conn, uid, tid, write=True))
    before = get_item(conn, tid, item_id)
    cols = item_fields(data, trip, before)
    if "day" in cols and cols["day"] != before["day"]:
        cols["position"] = _next_pos(conn, tid, cols["day"])
        if before["status"] == "idea" and cols["day"]:
            cols.setdefault("status", "planned")
        if not cols["day"] and before["status"] in ("planned",):
            cols["status"] = "idea"
    with Change(conn, uid, tid, "item_updated", ("items",)) as ch:
        with conn:
            conn.execute(f"UPDATE items SET {', '.join(k + ' = ?' for k in cols)} WHERE id = ?", [*cols.values(), before["id"]])
    return ch.token


def place_item(conn, uid, tid, item_id, day) -> str:
    """"Placer le…": an activity or an idea goes to a day (``day`` = YYYY-MM-DD) or back to the ideas (``day`` = "")."""
    return update_item(conn, uid, tid, item_id, {"day": day or ""})


def move_item(conn, uid, tid, item_id, direction) -> str:
    trip_for(conn, uid, tid, write=True)
    it = get_item(conn, tid, item_id)
    if it["day"]:
        rows = conn.execute("SELECT id, position FROM items WHERE trip_id = ? AND day = ? ORDER BY position, id", (tid, it["day"])).fetchall()
    else:
        rows = conn.execute("SELECT id, position FROM items WHERE trip_id = ? AND day IS NULL ORDER BY position, id", (tid,)).fetchall()
    order = [r["id"] for r in rows]
    i = order.index(it["id"])
    j = i - 1 if direction == "up" else i + 1
    if j < 0 or j >= len(order):
        return ""
    order[i], order[j] = order[j], order[i]
    with Change(conn, uid, tid, "item_moved", ("items",)) as ch:
        with conn:
            for pos, iid in enumerate(order, 1):
                conn.execute("UPDATE items SET position = ? WHERE id = ?", (pos, iid))
    return ch.token


def sort_day(conn, uid, tid, day) -> str:
    """"Trier par heure": timed activities in time order, those without a time keep their place after them."""
    trip_for(conn, uid, tid, write=True)
    rows = conn.execute("SELECT id, time, position FROM items WHERE trip_id = ? AND day = ? ORDER BY position, id", (tid, day)).fetchall()
    order = sorted(rows, key=lambda r: (r["time"] == "", r["time"] or "", r["position"]))
    with Change(conn, uid, tid, "day_sorted", ("items",)) as ch:
        with conn:
            for pos, r in enumerate(order, 1):
                conn.execute("UPDATE items SET position = ? WHERE id = ?", (pos, r["id"]))
    return ch.token


def delete_item(conn, uid, tid, item_id) -> str:
    trip_for(conn, uid, tid, write=True)
    it = get_item(conn, tid, item_id)
    with Change(conn, uid, tid, "item_deleted", ("items",)) as ch:
        with conn:
            conn.execute("DELETE FROM items WHERE id = ?", (it["id"],))
    return ch.token


def set_day(conn, uid, tid, day, data) -> str:
    trip_for(conn, uid, tid, write=True)
    day = tzm.norm_day(day)
    if not day:
        raise ValueError("day")
    row = conn.execute("SELECT * FROM days WHERE trip_id = ? AND day = ?", (tid, day)).fetchone()
    cur = dict(row) if row else {"theme": "", "notes": "", "tz": ""}
    if "theme" in data:
        cur["theme"] = line(data["theme"], 120)
    if "notes" in data:
        cur["notes"] = block(data["notes"], 2000)
    if "tz" in data:
        cur["tz"] = tzm.valid_zone(data["tz"])
    with Change(conn, uid, tid, "day_updated", ("days",)) as ch:
        with conn:
            conn.execute("INSERT INTO days(trip_id, day, theme, notes, tz) VALUES (?,?,?,?,?) ON CONFLICT(trip_id, day) DO UPDATE SET "
                         "theme = excluded.theme, notes = excluded.notes, tz = excluded.tz", (tid, day, cur["theme"], cur["notes"], cur["tz"]))
    return ch.token


# --- Packing ---------------------------------------------------------------------------------------------------------------

def add_packing(conn, uid, tid, template="", items=None, lang="fr", travellers=None) -> tuple[int, str]:
    """Lines of a template (one per traveller for personal things; ``travellers``: only these ids) and/or items
    ([{name, category, traveller_id, qty, essential}] or names). A line already on the list for the same person is
    not added twice."""
    data = load(conn, trip_for(conn, uid, tid, write=True))
    people = [t["id"] for t in data["travellers"] if not travellers or t["id"] in set(travellers)]
    have = {(fold(p["name"]), p["traveller_id"]) for p in data["packing"]}
    rows = []
    for name, cat, per, qty, ess in packing_mod.entries(template, lang):
        targets = people if per else [None]
        for who in targets or [None]:
            rows.append((name, cat, who, qty, ess))
    valid = {t["id"] for t in data["travellers"]}
    for it in items or []:
        it = it if isinstance(it, dict) else {"name": it}
        name = line(it.get("name"), 120)
        if not name:
            continue
        who = _int(it.get("traveller_id"))
        cat = it.get("category") if it.get("category") in packing_mod.CATEGORIES else "other"
        rows.append((name, cat, who if who in valid else None, _int(it.get("qty"), 1, 1, 99), bool(it.get("essential"))))
    n = 0
    with Change(conn, uid, tid, "packing_added", ("packing",)) as ch:
        with conn:
            pos = (conn.execute("SELECT MAX(position) FROM packing WHERE trip_id = ?", (tid,)).fetchone()[0] or 0)
            for name, cat, who, qty, ess in rows:
                if (fold(name), who) in have:
                    continue
                have.add((fold(name), who))
                pos += 1
                conn.execute("INSERT INTO packing(trip_id, position, name, category, traveller_id, qty, essential) VALUES (?,?,?,?,?,?,?)",
                             (tid, pos, name, cat, who, qty, 1 if ess else 0))
                n += 1
    return n, ch.token


def set_packed(conn, uid, tid, ids, packed=True) -> tuple[int, str]:
    trip_for(conn, uid, tid, write=True)
    ids = [i for i in (_int(x) for x in ids or []) if i is not None]
    with Change(conn, uid, tid, "packed", ("packing",)) as ch:
        with conn:
            if ids:
                n = conn.execute(f"UPDATE packing SET packed = ? WHERE trip_id = ? AND id IN ({','.join('?' * len(ids))})",
                                 [1 if packed else 0, tid, *ids]).rowcount
            else:
                n = conn.execute("UPDATE packing SET packed = ? WHERE trip_id = ?", (1 if packed else 0, tid)).rowcount
    return n, ch.token


def update_packing_item(conn, uid, tid, pid, data) -> str:
    trip = load(conn, trip_for(conn, uid, tid, write=True))
    row = next((p for p in trip["packing"] if p["id"] == _int(pid)), None)
    if row is None:
        raise NotFound(pid)
    fields = {}
    if line(data.get("name"), 120):
        fields["name"] = line(data["name"], 120)
    if data.get("category") in packing_mod.CATEGORIES:
        fields["category"] = data["category"]
    if "qty" in data:
        fields["qty"] = _int(data["qty"], 1, 1, 99)
    if "essential" in data:
        fields["essential"] = 1 if _bool(data["essential"]) else 0
    if "traveller_id" in data:
        who = _int(data["traveller_id"])
        fields["traveller_id"] = who if who in {t["id"] for t in trip["travellers"]} else None
    with Change(conn, uid, tid, "packing_updated", ("packing",)) as ch:
        with conn:
            if fields:
                conn.execute(f"UPDATE packing SET {', '.join(k + ' = ?' for k in fields)} WHERE id = ?", [*fields.values(), row["id"]])
    return ch.token


def delete_packing(conn, uid, tid, ids) -> tuple[int, str]:
    trip_for(conn, uid, tid, write=True)
    ids = [i for i in (_int(x) for x in ids or []) if i is not None]
    with Change(conn, uid, tid, "packing_deleted", ("packing",)) as ch:
        with conn:
            n = conn.execute(f"DELETE FROM packing WHERE trip_id = ? AND id IN ({','.join('?' * len(ids)) or 'NULL'})", [tid, *ids]).rowcount
    return n, ch.token


# --- Money -----------------------------------------------------------------------------------------------------------------

def rate_of(data, code):
    code = tzm.norm_currency(code, data["currency"])
    if code == data["currency"]:
        return 1.0
    r = data["rates"].get(code)
    return float(r["per_home"]) if r else None


def expense_fields(data: dict, trip: dict, before: dict | None = None) -> dict:
    b = before or {}
    out = {}
    if "label" in data or not before:
        out["label"] = line(data.get("label"), 160)
        if not out["label"]:
            raise ValueError("label")
    cur = tzm.norm_currency(data.get("currency"), b.get("currency") or trip["currency"])
    out["currency"] = cur
    if "amount" in data or not before:
        amount = tzm.to_minor(data.get("amount"), cur)
        if amount is None or amount <= 0:
            raise ValueError("amount")
        out["amount"] = amount
    if "day" in data or not before:
        out["day"] = tzm.norm_day(data.get("day")) or date.fromtimestamp(ts()).isoformat()
    if data.get("category") in CATEGORIES:
        out["category"] = data["category"]
    elif not before:
        out["category"] = "other"
    ids = [t["id"] for t in trip["travellers"]]
    if "paid_by" in data:
        p = _int(data["paid_by"])
        out["paid_by"] = p if p in ids else None
    if "booking_id" in data:
        bid = _int(data["booking_id"])
        out["booking_id"] = bid if bid in {x["id"] for x in trip["bookings"]} else None
    split = data.get("split") if data.get("split") in ("equal", "exact") else b.get("split", "equal")
    if "split" in data or "shares" in data or "among" in data or not before:
        out["split"] = split
        shares = {}
        if split == "exact":
            raw = data.get("shares") or {}
            for k, v in (raw.items() if isinstance(raw, dict) else []):
                k = _int(k)
                m = tzm.to_minor(v, cur)
                if k in ids and m:
                    shares[k] = m
            if not shares:
                out["split"] = "equal"
        if out["split"] == "equal":
            among = [i for i in (_int(x) for x in (data.get("among") or [])) if i in ids]
            shares = {i: 1 for i in among}
        out["shares"] = json.dumps({str(k): v for k, v in shares.items()})
    if cur != trip["currency"] and ("currency" in data or not before or "amount" in data):
        out["rate"] = rate_of(trip, cur) if not before or cur != b.get("currency") else b.get("rate")
    elif cur == trip["currency"]:
        out["rate"] = 1.0
    return out


def add_expense(conn, uid, tid, data) -> tuple[int, str]:
    trip = load(conn, trip_for(conn, uid, tid, write=True))
    cols = expense_fields(data, trip)
    if "paid_by" not in cols:
        me = my_traveller(trip, uid)
        cols["paid_by"] = me["id"] if me else (trip["travellers"][0]["id"] if len(trip["travellers"]) == 1 else None)
    cols.update(trip_id=tid, created_by=uid, created_at=ts())
    with Change(conn, uid, tid, "expense_added", ("expenses",)) as ch:
        with conn:
            eid = conn.execute(f"INSERT INTO expenses({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(cols.values())).lastrowid
    return eid, ch.token


def update_expense(conn, uid, tid, eid, data) -> str:
    trip = load(conn, trip_for(conn, uid, tid, write=True))
    before = next((e for e in trip["expenses"] if e["id"] == _int(eid)), None)
    if before is None:
        raise NotFound(eid)
    cols = expense_fields(data, trip, before)
    with Change(conn, uid, tid, "expense_updated", ("expenses",)) as ch:
        with conn:
            conn.execute(f"UPDATE expenses SET {', '.join(k + ' = ?' for k in cols)} WHERE id = ?", [*cols.values(), before["id"]])
    return ch.token


def delete_expense(conn, uid, tid, eid) -> str:
    trip_for(conn, uid, tid, write=True)
    if conn.execute("SELECT 1 FROM expenses WHERE id = ? AND trip_id = ?", (_int(eid, -1), tid)).fetchone() is None:
        raise NotFound(eid)
    with Change(conn, uid, tid, "expense_deleted", ("expenses",)) as ch:
        with conn:
            conn.execute("DELETE FROM expenses WHERE id = ?", (int(eid),))
    return ch.token


def add_settlement(conn, uid, tid, from_id, to_id, amount_minor, day=None) -> tuple[int, str]:
    trip = load(conn, trip_for(conn, uid, tid, write=True))
    ids = {t["id"] for t in trip["travellers"]}
    f, t = _int(from_id), _int(to_id)
    amount = _int(amount_minor)
    if f not in ids or t not in ids or f == t or not amount or amount <= 0:
        raise ValueError("settlement")
    with Change(conn, uid, tid, "settlement", ("settlements",)) as ch:
        with conn:
            sid = conn.execute("INSERT INTO settlements(trip_id, day, from_id, to_id, amount, created_at) VALUES (?,?,?,?,?,?)",
                               (tid, tzm.norm_day(day) or date.fromtimestamp(ts()).isoformat(), f, t, amount, ts())).lastrowid
    return sid, ch.token


def set_rates(conn, uid, tid, rates: dict, today: str) -> str:
    """Rates typed by hand: {currency: units for 1 unit of the trip's currency}; an empty value removes the rate.
    Expenses already noted keep the rate of their day."""
    trip = trip_for(conn, uid, tid, write=True)
    with Change(conn, uid, tid, "rates", ("rates",)) as ch:
        with conn:
            for code, value in (rates or {}).items():
                code = tzm.norm_currency(code, "")
                if not code or code == trip["currency"]:
                    continue
                try:
                    v = float(str(value).replace(",", ".").strip()) if str(value).strip() else 0
                except ValueError:
                    continue
                if v > 0:
                    conn.execute("INSERT INTO rates(trip_id, currency, per_home, updated) VALUES (?,?,?,?) ON CONFLICT(trip_id, currency) "
                                 "DO UPDATE SET per_home = excluded.per_home, updated = excluded.updated", (tid, code, v, today))
                    conn.execute("UPDATE expenses SET rate = ? WHERE trip_id = ? AND currency = ? AND rate IS NULL", (v, tid, code))
                else:
                    conn.execute("DELETE FROM rates WHERE trip_id = ? AND currency = ?", (tid, code))
    return ch.token


def set_budget(conn, uid, tid, lines: dict) -> str:
    trip = trip_for(conn, uid, tid, write=True)
    out = {}
    for cat, v in (lines or {}).items():
        if cat in CATEGORIES:
            m = tzm.to_minor(v, trip["currency"]) if str(v).strip() != "" else None
            if m:
                out[cat] = m
    with Change(conn, uid, tid, "budget", ("trips",)) as ch:
        with conn:
            conn.execute("UPDATE trips SET budget = ? WHERE id = ?", (json.dumps(out), tid))
    return ch.token


# --- Documents -------------------------------------------------------------------------------------------------------------

def document_fields(data, trip, before=None) -> dict:
    out = {}
    if data.get("type") in DOC_TYPES:
        out["type"] = data["type"]
    elif not before:
        out["type"] = "other"
    for key, n in (("title", 120), ("country", 60)):
        if key in data:
            out[key] = line(data[key], n)
    if "number" in data or "number_end" in data:
        raw = re.sub(r"[^0-9A-Za-z]", "", str(data.get("number") or data.get("number_end") or ""))
        out["number_end"] = raw[-4:].upper()                   # never more than the last 4 characters
    for key in ("issued", "expires", "remind_on"):
        if key in data:
            out[key] = tzm.norm_day(data[key]) or None
    if data.get("status") in DOC_STATUSES:
        out["status"] = data["status"]
    if "url" in data:
        out["url"] = _url(data["url"])
    if "notes" in data:
        out["notes"] = block(data["notes"], 1000)
    if "traveller_id" in data:
        who = _int(data["traveller_id"])
        out["traveller_id"] = who if who in {t["id"] for t in trip["travellers"]} else None
    return out


def add_document(conn, uid, tid, data) -> tuple[int, str]:
    trip = load(conn, trip_for(conn, uid, tid, write=True))
    cols = document_fields(data, trip)
    cols["trip_id"] = tid
    with Change(conn, uid, tid, "document_added", ("documents",)) as ch:
        with conn:
            did = conn.execute(f"INSERT INTO documents({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(cols.values())).lastrowid
    return did, ch.token


def update_document(conn, uid, tid, did, data) -> str:
    trip = load(conn, trip_for(conn, uid, tid, write=True))
    before = next((d for d in trip["documents"] if d["id"] == _int(did)), None)
    if before is None:
        raise NotFound(did)
    cols = document_fields(data, trip, before)
    with Change(conn, uid, tid, "document_updated", ("documents",)) as ch:
        with conn:
            if cols:
                conn.execute(f"UPDATE documents SET {', '.join(k + ' = ?' for k in cols)} WHERE id = ?", [*cols.values(), before["id"]])
    return ch.token


def delete_document(conn, uid, tid, did) -> str:
    trip_for(conn, uid, tid, write=True)
    if conn.execute("SELECT 1 FROM documents WHERE id = ? AND trip_id = ?", (_int(did, -1), tid)).fetchone() is None:
        raise NotFound(did)
    with Change(conn, uid, tid, "document_deleted", ("documents",)) as ch:
        with conn:
            conn.execute("DELETE FROM documents WHERE id = ?", (int(did),))
    return ch.token


# --- Tags (the core's, per person) -----------------------------------------------------------------------------------------

def tag_ids(conn, uid, kind, ref_id) -> list[int]:
    return [r[0] for r in conn.execute("SELECT tag_id FROM tags WHERE kind = ? AND ref_id = ? AND user_id = ? ORDER BY tag_id", (kind, ref_id, uid))]


def set_tags(conn, uid, kind, ref_id, ids):
    with conn:
        conn.execute("DELETE FROM tags WHERE kind = ? AND ref_id = ? AND user_id = ?", (kind, ref_id, uid))
        for t in dict.fromkeys(i for i in (_int(x) for x in ids or []) if i is not None):
            conn.execute("INSERT INTO tags(kind, ref_id, user_id, tag_id) VALUES (?,?,?,?)", (kind, ref_id, uid, t))


def trips_with_tag(conn, uid, tag_id) -> set[int]:
    return {r[0] for r in conn.execute("SELECT ref_id FROM tags WHERE kind = 'trip' AND user_id = ? AND tag_id = ?", (uid, tag_id))}


# --- Several at once (actions of the assistant, a pasted confirmation): one change, one Undo ------------------------------

def add_bookings(conn, uid, tid, rows, source="ai") -> dict:
    """Bookings in one change. One that is already there (same number or confirmation on the same day) is updated
    instead of copied. Rows that cannot be read are skipped with the reason. Returns {added, updated, skipped,
    warnings, undo}."""
    trip = load(conn, trip_for(conn, uid, tid, write=True))
    added, updated, skipped, warnings = [], [], [], []
    plan = []
    for i, r in enumerate(rows or []):
        try:
            cols, warn = booking_fields(r if isinstance(r, dict) else {}, trip)
        except ValueError as exc:
            skipped.append({"index": i, "why": str(exc)})
            continue
        same = find_same_booking(trip, cols)
        if same is not None:
            cols, warn = booking_fields(r, trip, same)
        plan.append((same, cols))
        warnings += [f"{i}:{w}" for w in warn]
    with Change(conn, uid, tid, "bookings_added", ("bookings",)) as ch:
        with conn:
            for same, cols in plan:
                cols["updated_at"] = ts()
                if same is not None:
                    conn.execute(f"UPDATE bookings SET {', '.join(k + ' = ?' for k in cols)} WHERE id = ?", [*cols.values(), same["id"]])
                    updated.append(same["id"])
                else:
                    cols.setdefault("status", "confirmed")
                    cols.update(trip_id=tid, source=source, created_at=ts())
                    added.append(conn.execute(f"INSERT INTO bookings({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                                              list(cols.values())).lastrowid)
    return {"added": added, "updated": updated, "skipped": skipped, "warnings": warnings, "undo": ch.token}


def add_expenses(conn, uid, tid, rows) -> dict:
    trip = load(conn, trip_for(conn, uid, tid, write=True))
    me = my_traveller(trip, uid)
    plan, skipped = [], []
    for i, r in enumerate(rows or []):
        try:
            cols = expense_fields(r if isinstance(r, dict) else {}, trip)
        except ValueError as exc:
            skipped.append({"index": i, "why": str(exc)})
            continue
        if "paid_by" not in cols:
            cols["paid_by"] = me["id"] if me else (trip["travellers"][0]["id"] if len(trip["travellers"]) == 1 else None)
        cols.update(trip_id=tid, created_by=uid, created_at=ts())
        plan.append(cols)
    ids = []
    with Change(conn, uid, tid, "expenses_added", ("expenses",)) as ch:
        with conn:
            for cols in plan:
                ids.append(conn.execute(f"INSERT INTO expenses({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(cols.values())).lastrowid)
    return {"added": ids, "skipped": skipped, "undo": ch.token}


def add_documents(conn, uid, tid, rows) -> dict:
    trip = load(conn, trip_for(conn, uid, tid, write=True))
    plan = [document_fields(r if isinstance(r, dict) else {}, trip) for r in rows or []]
    ids = []
    with Change(conn, uid, tid, "documents_added", ("documents",)) as ch:
        with conn:
            for cols in plan:
                cols["trip_id"] = tid
                ids.append(conn.execute(f"INSERT INTO documents({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(cols.values())).lastrowid)
    return {"added": ids, "undo": ch.token}


def plan_days(conn, uid, tid, days, replace=False) -> dict:
    """Several days of the programme in one change: [{date, theme, items: [...]}]; ``replace`` empties those days first
    (activities booked or done stay)."""
    trip = load(conn, trip_for(conn, uid, tid, write=True))
    clean = []
    for d in days or []:
        day = tzm.norm_day((d or {}).get("date"))
        if not day:
            continue
        items = []
        for it in d.get("items") or []:
            it = dict(it or {}, day=day)
            try:
                items.append(item_fields(it, trip))
            except ValueError:
                continue
        clean.append((day, line(d.get("theme"), 120) if d.get("theme") else None, items))
    ids = []
    with Change(conn, uid, tid, "days_planned", ("items", "days")) as ch:
        with conn:
            for day, theme, items in clean:
                if replace:
                    conn.execute("DELETE FROM items WHERE trip_id = ? AND day = ? AND status NOT IN ('booked', 'done')", (tid, day))
                if theme is not None:
                    conn.execute("INSERT INTO days(trip_id, day, theme) VALUES (?,?,?) ON CONFLICT(trip_id, day) DO UPDATE SET theme = excluded.theme",
                                 (tid, day, theme))
                for cols in items:
                    cols.setdefault("status", "planned")
                    cols.update(trip_id=tid, created_at=ts(), position=_next_pos(conn, tid, day))
                    ids.append(conn.execute(f"INSERT INTO items({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", list(cols.values())).lastrowid)
    return {"added": ids, "days": [d for d, _t, _i in clean], "undo": ch.token}
