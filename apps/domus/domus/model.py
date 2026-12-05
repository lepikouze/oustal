"""Domus' data: a place belongs to the account that created it and is shared with other accounts to read, or to read
and write (decision 12). Everything in a place (levels, rooms, spots, items, papers, upkeep) follows its sharing.
Every route, hook and action checks access here: ``place_for(conn, uid, id, write)``.

Each change that can be taken back keeps an undo record: a copy of the place's rows (the tables the change touches)
as they were before it, put back only by the person who made the change, within a day. Files stay on disk for two
days after their row is gone (``files.cleanup``), so an undo finds them again."""
from __future__ import annotations

import json
import re
import secrets
import time
from datetime import date

from . import logic, names
from .text import block, fold, line

NOW = None                    # tests: a fixed timestamp
UNDO_HOURS = 24
ROLES = ("read", "write")
PLACE_KINDS = ("house", "flat", "second_home", "cellar", "garage", "box", "other")
PLACE_EMOJI = {"house": "🏠", "flat": "🏢", "second_home": "🏡", "cellar": "🍷", "garage": "🚗", "box": "📦", "other": "📍"}
EMOJIS = ["🏠", "🏡", "🏢", "🏖️", "🏔️", "🍷", "📦", "🚗", "🏚️", "⛺", "🌳", "🏰"]
CATEGORIES = ("appliances", "heating", "plumbing", "electricity", "media", "computing", "furniture", "tools", "garden", "sport",
              "vehicle", "decoration", "clothing", "other")
STATES = ("in_use", "broken", "lent", "given", "thrown")
PAPER_KINDS = ("invoice", "warranty", "manual", "quote", "contract", "diagnostic", "plan", "photo", "other")
CLOTHING_TYPES = ("sweater", "jeans", "trousers", "shirt", "tshirt", "jacket", "coat", "dress", "skirt", "shorts", "shoes",
                  "swimwear", "sportswear", "nightwear", "underwear", "accessory", "other")
STYLES = ("dressy", "casual", "sport", "winter", "summer", "all_seasons")
INTERVENTION_KINDS = ("upkeep", "repair", "other")
COLORS = 8
SNAP_TABLES = ("places", "place_members", "levels", "rooms", "spots", "items", "papers", "upkeep", "interventions", "item_tags")
# Upkeep offered as boxes to tick (decision 7 of the spec), each with its period in months and whether the law asks.
TEMPLATES = {"boiler": (12, True), "chimney": (12, True), "vmc": (6, False), "smoke": (12, False), "softener": (12, False),
             "aircon": (12, False)}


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


def norm_day(value) -> str:
    """YYYY-MM-DD of a real date (from "2026-12-04", "04/12/2026", "4.12.2026"), else ""."""
    s = str(value or "").strip()
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s) or None
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = re.fullmatch(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})", s)
        if not m:
            return ""
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000
    try:
        return date(y, mo, d).isoformat()
    except ValueError:
        return ""


def cents(value):
    """Cents of an amount typed by a person ("1 299,90", "1299.90 €", "45"), None when empty or not an amount."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(round(float(value) * 100)) if 0 <= value < 10_000_000 else None
    s = str(value).replace(" ", "").replace("\xa0", "").replace(" ", "").replace("€", "").replace("EUR", "").strip()
    if not s:
        return None
    if re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d{1,2})?", s):          # 1.299,90
        s = s.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d{1,2})?", s):        # 1,299.90
        s = s.replace(",", "")
    else:
        s = s.replace(",", ".")
    if not re.fullmatch(r"\d+(\.\d{1,2})?", s):
        return None
    n = int(round(float(s) * 100))
    return n if n < 1_000_000_000 else None


# --- Access ----------------------------------------------------------------------------------------------------------------

def _place_dict(row, uid):
    d = dict(row)
    if d["owner_id"] == uid:
        d["role"] = "owner"
    elif d.get("my_role"):
        d["role"] = d["my_role"]
    else:
        return None
    d["is_owner"] = d["role"] == "owner"
    d["can_edit"] = d["role"] in ("owner", "write")
    return d


def place_for(conn, uid, pid, write=False) -> dict:
    """The place ``pid`` as ``uid`` sees it (role, can_edit). NotFound when it does not exist or is not shared with them
    (someone else's place does not exist for them); Forbidden when ``write`` and they may only read it."""
    row = conn.execute("SELECT p.*, m.role AS my_role FROM places p LEFT JOIN place_members m ON m.place_id = p.id AND m.user_id = ? "
                       "WHERE p.id = ?", (uid, _int(pid, -1))).fetchone()
    d = _place_dict(row, uid) if row is not None else None
    if d is None:
        raise NotFound(pid)
    if write and not d["can_edit"]:
        raise Forbidden(pid)
    return d


def places_for(conn, uid) -> list[dict]:
    rows = conn.execute("SELECT p.*, m.role AS my_role FROM places p LEFT JOIN place_members m ON m.place_id = p.id AND m.user_id = ? "
                        "WHERE p.owner_id = ? OR m.user_id IS NOT NULL ORDER BY p.id", (uid, uid)).fetchall()
    return [d for d in (_place_dict(r, uid) for r in rows) if d is not None]


def members(conn, pid) -> dict[int, str]:
    return {r[0]: r[1] for r in conn.execute("SELECT user_id, role FROM place_members WHERE place_id = ?", (pid,))}


def people_with_access(conn, pid) -> list[int]:
    row = conn.execute("SELECT owner_id FROM places WHERE id = ?", (pid,)).fetchone()
    if row is None:
        return []
    return [row[0]] + [u for u in members(conn, pid) if u != row[0]]


# --- Undo ------------------------------------------------------------------------------------------------------------------

def snapshot(conn, pid, tables=SNAP_TABLES) -> dict:
    out = {}
    for t in tables:
        col = "id" if t == "places" else "place_id"
        out[t] = [dict(r) for r in conn.execute(f"SELECT * FROM {t} WHERE {col} = ?", (pid,))]
    return out


class Change:
    """``with Change(conn, uid, pid, "kind", tables) as ch:`` copies the place's rows before the change; ``ch.token`` is
    the undo token afterwards (only when the body ran without error). ``also`` adds other places (a move between
    places): the undo puts every one of them back."""

    def __init__(self, conn, uid, pid, kind, tables=SNAP_TABLES, also=()):
        self.conn, self.uid, self.pids, self.kind, self.tables = conn, uid, [pid] + [p for p in also if p != pid], kind, tables
        self.token = ""

    def __enter__(self):
        self.snap = {str(p): snapshot(self.conn, p, self.tables) for p in self.pids}
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            for p in self.pids:
                touch(self.conn, p)
            self.token = secrets.token_urlsafe(12)
            with self.conn:
                self.conn.execute("DELETE FROM undo WHERE created_at < ?", (ts() - UNDO_HOURS * 3600,))
                self.conn.execute("INSERT INTO undo(token, user_id, place_id, kind, payload, created_at) VALUES (?,?,?,?,?,?)",
                                  (self.token, self.uid, self.pids[0], self.kind, json.dumps(self.snap), ts()))
        return False


def apply_undo(conn, uid, token):
    """Put the places' rows back as they were before the change of ``token``. Returns (kind, place id), or None when the
    token is unknown, expired, someone else's, or a place may no longer be changed by this person."""
    row = conn.execute("SELECT * FROM undo WHERE token = ?", (str(token or ""),)).fetchone()
    if row is None or row["user_id"] != uid or row["created_at"] < ts() - UNDO_HOURS * 3600:
        return None
    snap = json.loads(row["payload"])
    for p in snap:
        if conn.execute("SELECT 1 FROM places WHERE id = ?", (int(p),)).fetchone():
            try:
                place_for(conn, uid, int(p), write=True)
            except (NotFound, Forbidden):
                return None
    with conn:
        for p, tables in snap.items():
            for table, rows in tables.items():
                if table not in SNAP_TABLES:
                    continue
                col = "id" if table == "places" else "place_id"
                conn.execute(f"DELETE FROM {table} WHERE {col} = ?", (int(p),))
                for r in rows:
                    cols = list(r)
                    conn.execute(f"INSERT OR REPLACE INTO {table}({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", [r[c] for c in cols])
            conn.execute("UPDATE places SET cal_dirty = 1 WHERE id = ?", (int(p),))
        conn.execute("DELETE FROM undo WHERE token = ?", (token,))
    return row["kind"], row["place_id"]


def touch(conn, pid):
    with conn:
        conn.execute("UPDATE places SET updated_at = ?, cal_dirty = 1 WHERE id = ?", (ts(), pid))


# --- Loading a place ---------------------------------------------------------------------------------------------------------

def load(conn, place: dict) -> dict:
    """Everything of one place, ready for ``logic`` and the pages: levels, rooms (with their area), spots, items, papers,
    upkeep and interventions."""
    pid = place["id"]
    q = lambda sql: [dict(r) for r in conn.execute(sql, (pid,))]   # noqa: E731
    data = dict(place)
    data["levels"] = q("SELECT * FROM levels WHERE place_id = ? ORDER BY position, id")
    data["rooms"] = q("SELECT * FROM rooms WHERE place_id = ? ORDER BY position, id")
    for r in data["rooms"]:
        r["pts"] = logic.points(r["points"])
        r["area"] = logic.room_area(r)
    data["spots"] = q("SELECT * FROM spots WHERE place_id = ? ORDER BY position, id")
    data["items"] = q("SELECT * FROM items WHERE place_id = ? ORDER BY lower(name), id")
    data["papers"] = q("SELECT * FROM papers WHERE place_id = ? AND pending = 0 ORDER BY COALESCE(doc_date, '') DESC, id DESC")
    data["upkeep"] = q("SELECT * FROM upkeep WHERE place_id = ? ORDER BY active DESC, COALESCE(next_due, '9999'), id")
    data["interventions"] = q("SELECT * FROM interventions WHERE place_id = ? ORDER BY day DESC, id DESC")
    data["room_by_id"] = {r["id"]: r for r in data["rooms"]}
    data["spot_by_id"] = {s["id"]: s for s in data["spots"]}
    data["level_by_id"] = {lv["id"]: lv for lv in data["levels"]}
    data["item_by_id"] = {i["id"]: i for i in data["items"]}
    return data


# --- Places ----------------------------------------------------------------------------------------------------------------

def create_place(conn, uid, data, people=None) -> tuple[int, str]:
    """A new place: name, kind, address, emoji, notes; ``share`` (account ids, read and write) — the form offers the
    other accounts ticked by default (decision 9 of the spec: a house is shared). A house or a flat gets a ground floor."""
    name = line(data.get("name"), 80)
    if not name:
        raise ValueError("name")
    kind = data.get("kind") if data.get("kind") in PLACE_KINDS else "house"
    emoji = line(data.get("emoji"), 8) or PLACE_EMOJI[kind]
    now = ts()
    known = {p.id for p in (people or [])}
    with conn:
        cur = conn.execute("INSERT INTO places(owner_id, name, kind, address, emoji, color, notes, created_by, created_at, updated_at) "
                           "VALUES (?,?,?,?,?,?,?,?,?,?)", (uid, name, kind, line(data.get("address"), 200), emoji,
                                                           sum(map(ord, name)) % COLORS, block(data.get("notes")), uid, now, now))
        pid = cur.lastrowid
        for raw in data.get("share") or []:
            u = _int(raw)
            if u is not None and u != uid and (not known or u in known):
                conn.execute("INSERT OR IGNORE INTO place_members(place_id, user_id, role, added_at) VALUES (?,?,?,?)", (pid, u, "write", now))
        for i, lv in enumerate(data.get("levels") or []):
            conn.execute("INSERT INTO levels(place_id, name, position) VALUES (?,?,?)", (pid, line(lv, 60), i))
    token = _creation_undo(conn, uid, pid, "place_created")
    return pid, token


def _creation_undo(conn, uid, pid, kind):
    """The undo of a creation: an empty snapshot of the place (its rows are removed)."""
    token = secrets.token_urlsafe(12)
    empty = {str(pid): {t: [] for t in SNAP_TABLES}}
    with conn:
        conn.execute("INSERT INTO undo(token, user_id, place_id, kind, payload, created_at) VALUES (?,?,?,?,?,?)",
                     (token, uid, pid, kind, json.dumps(empty), ts()))
    return token


def update_place(conn, uid, pid, data) -> str:
    p = place_for(conn, uid, pid, write=True)
    fields = {}
    if "name" in data:
        fields["name"] = line(data.get("name"), 80) or p["name"]
    if data.get("kind") in PLACE_KINDS:
        fields["kind"] = data["kind"]
    for k, n in (("address", 200), ("emoji", 8)):
        if k in data:
            fields[k] = line(data.get(k), n) if k != "emoji" else (line(data.get(k), 8) or p["emoji"])
    if "notes" in data:
        fields["notes"] = block(data.get("notes"))
    if not fields:
        return ""
    with Change(conn, uid, pid, "place_updated", ("places",)) as ch:
        with conn:
            conn.execute(f"UPDATE places SET {', '.join(k + ' = ?' for k in fields)} WHERE id = ?", [*fields.values(), pid])
    return ch.token


def set_members(conn, uid, pid, roles: dict, people=None) -> str:
    """The owner shares the place: ``roles`` {account id: "read" | "write" | ""} (empty: no access)."""
    p = place_for(conn, uid, pid)
    if not p["is_owner"]:
        raise Forbidden(pid)
    known = {x.id for x in (people or [])}
    with Change(conn, uid, pid, "sharing", ("place_members",)) as ch:
        with conn:
            for u, role in roles.items():
                u = _int(u)
                if u is None or u == uid or (known and u not in known):
                    continue
                if role in ROLES:
                    conn.execute("INSERT INTO place_members(place_id, user_id, role, added_at) VALUES (?,?,?,?) "
                                 "ON CONFLICT(place_id, user_id) DO UPDATE SET role = excluded.role", (pid, u, role, ts()))
                else:
                    conn.execute("DELETE FROM place_members WHERE place_id = ? AND user_id = ?", (pid, u))
    return ch.token


def delete_place(conn, uid, pid) -> str:
    p = place_for(conn, uid, pid)
    if not p["is_owner"]:
        raise Forbidden(pid)
    with Change(conn, uid, pid, "place_deleted") as ch:
        with conn:
            for t in SNAP_TABLES:
                conn.execute(f"DELETE FROM {t} WHERE {'id' if t == 'places' else 'place_id'} = ?", (pid,))
    return ch.token


# --- Levels ----------------------------------------------------------------------------------------------------------------

def add_level(conn, uid, pid, name) -> tuple[int, str]:
    """A new level. A name standing for a level already there ("RDC" next to "Rez-de-chaussée") gives that level's id
    and no undo token: Domus never makes the same floor twice."""
    place_for(conn, uid, pid, write=True)
    name = line(name, 60)
    if not name:
        raise ValueError("name")
    same = level_by_name(conn, pid, name)
    if same is not None:
        return same, ""
    with Change(conn, uid, pid, "level_added", ("levels",)) as ch:
        with conn:
            pos = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM levels WHERE place_id = ?", (pid,)).fetchone()[0]
            lid = conn.execute("INSERT INTO levels(place_id, name, position) VALUES (?,?,?)", (pid, name, pos)).lastrowid
    return lid, ch.token


def _level(conn, pid, lid):
    row = conn.execute("SELECT * FROM levels WHERE id = ? AND place_id = ?", (_int(lid, -1), pid)).fetchone()
    if row is None:
        raise NotFound(lid)
    return dict(row)


def update_level(conn, uid, pid, lid, data) -> str:
    place_for(conn, uid, pid, write=True)
    lv = _level(conn, pid, lid)
    fields = {}
    if "name" in data:
        fields["name"] = line(data.get("name"), 60) or lv["name"]
        same = level_by_name(conn, pid, fields["name"])
        if same is not None and same != lv["id"]:
            raise ValueError("level_exists")
    if "position" in data:
        fields["position"] = _int(data.get("position"), lv["position"])
    for k in ("bg_paper_id", "bg_w", "bg_h"):
        if k in data:
            fields[k] = _int(data.get(k))
    for k in ("bg_scale", "bg_x", "bg_y"):
        if k in data:
            try:
                v = float(data.get(k)) if data.get(k) not in (None, "") else None
            except (TypeError, ValueError):
                v = None
            if k == "bg_scale" and v is not None and not (0.001 <= v <= 1000):
                raise ValueError("scale")
            fields[k] = v if v is not None or k == "bg_scale" else 0
    if not fields:
        return ""
    with Change(conn, uid, pid, "level_updated", ("levels",)) as ch:
        with conn:
            conn.execute(f"UPDATE levels SET {', '.join(k + ' = ?' for k in fields)} WHERE id = ?", [*fields.values(), lv["id"]])
    return ch.token


def delete_level(conn, uid, pid, lid) -> str:
    place_for(conn, uid, pid, write=True)
    lv = _level(conn, pid, lid)
    with Change(conn, uid, pid, "level_deleted", ("levels", "rooms")) as ch:
        with conn:
            conn.execute("UPDATE rooms SET level_id = NULL WHERE level_id = ?", (lv["id"],))
            conn.execute("DELETE FROM levels WHERE id = ?", (lv["id"],))
    return ch.token


def merge_level(conn, uid, pid, lid, into) -> str:
    """"Fusionner avec…": the rooms of level ``lid`` (their shapes, and so their items, spots and markers) go to level
    ``into``, then ``lid`` is deleted. Its plan picture goes along when ``into`` has none."""
    place_for(conn, uid, pid, write=True)
    lv, to = _level(conn, pid, lid), _level(conn, pid, into)
    if lv["id"] == to["id"]:
        raise ValueError("same")
    with Change(conn, uid, pid, "level_merged", ("levels", "rooms")) as ch:
        with conn:
            pos = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM rooms WHERE place_id = ?", (pid,)).fetchone()[0]
            conn.execute("UPDATE rooms SET level_id = ?, position = position + ? WHERE level_id = ?", (to["id"], pos, lv["id"]))
            if lv["bg_paper_id"] and not to["bg_paper_id"]:
                conn.execute("UPDATE levels SET bg_paper_id = ?, bg_w = ?, bg_h = ?, bg_scale = ?, bg_x = ?, bg_y = ? WHERE id = ?",
                             (lv["bg_paper_id"], lv["bg_w"], lv["bg_h"], lv["bg_scale"], lv["bg_x"], lv["bg_y"], to["id"]))
            conn.execute("DELETE FROM levels WHERE id = ?", (lv["id"],))
    return ch.token


# --- Rooms -----------------------------------------------------------------------------------------------------------------

def _room(conn, pid, rid):
    row = conn.execute("SELECT * FROM rooms WHERE id = ? AND place_id = ?", (_int(rid, -1), pid)).fetchone()
    if row is None:
        raise NotFound(rid)
    return dict(row)


def _level_id(conn, pid, value):
    lid = _int(value)
    if lid is None:
        return None
    return lid if conn.execute("SELECT 1 FROM levels WHERE id = ? AND place_id = ?", (lid, pid)).fetchone() else None


def _area_typed(value):
    if value in (None, ""):
        return None
    c = cents(value)                     # "12,5" m² → 1250 hundredths
    return c if c is not None and 0 < c < 10_000_000 else None


def add_rooms(conn, uid, pid, rooms: list, kind="rooms_added") -> tuple[list[int], str]:
    """Rooms [{name, level_id | level (a name: created when missing), area (m²), notes, points}]."""
    place_for(conn, uid, pid, write=True)
    ids = []
    with Change(conn, uid, pid, kind, ("levels", "rooms")) as ch:
        with conn:
            pos = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM rooms WHERE place_id = ?", (pid,)).fetchone()[0]
            for r in rooms:
                name = line(r.get("name"), 60)
                if not name:
                    continue
                lid = _level_id(conn, pid, r.get("level_id"))
                if lid is None and line(r.get("level"), 60):
                    lid = level_by_name(conn, pid, line(r.get("level"), 60), create=True)
                pts = logic.clean_points(r.get("points"))
                rid = conn.execute("INSERT INTO rooms(place_id, level_id, name, points, color, area_typed, notes, position) VALUES (?,?,?,?,?,?,?,?)",
                                   (pid, lid, name, json.dumps(pts), _int(r.get("color"), (pos + len(ids)) % COLORS, 0, COLORS - 1),
                                    _area_typed(r.get("area")), block(r.get("notes")), pos + len(ids))).lastrowid
                ids.append(rid)
    if not ids:
        raise ValueError("name")
    return ids, ch.token


def level_by_name(conn, pid, name, create=False):
    """The level ``name`` stands for (same name, or the same floor written otherwise: "RDC", "Rez-de-chaussée",
    "Ground floor"…, ``names.level_key``), created when asked and missing."""
    found = names.find_level([dict(r) for r in conn.execute("SELECT id, name FROM levels WHERE place_id = ? ORDER BY position, id", (pid,))], name)
    if found is not None:
        return found["id"]
    if not create:
        return None
    pos = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM levels WHERE place_id = ?", (pid,)).fetchone()[0]
    return conn.execute("INSERT INTO levels(place_id, name, position) VALUES (?,?,?)", (pid, name, pos)).lastrowid


def update_room(conn, uid, pid, rid, data) -> str:
    place_for(conn, uid, pid, write=True)
    r = _room(conn, pid, rid)
    fields = {}
    if "name" in data:
        fields["name"] = line(data.get("name"), 60) or r["name"]
    if "level_id" in data:
        fields["level_id"] = _level_id(conn, pid, data.get("level_id"))
    if "area" in data:
        fields["area_typed"] = _area_typed(data.get("area"))
    if "notes" in data:
        fields["notes"] = block(data.get("notes"))
    if "color" in data:
        fields["color"] = _int(data.get("color"), r["color"], 0, COLORS - 1)
    if "points" in data:
        fields["points"] = json.dumps(logic.clean_points(data.get("points")))
    if not fields:
        return ""
    with Change(conn, uid, pid, "room_updated", ("rooms",)) as ch:
        with conn:
            conn.execute(f"UPDATE rooms SET {', '.join(k + ' = ?' for k in fields)} WHERE id = ?", [*fields.values(), r["id"]])
    return ch.token


def save_plan(conn, uid, pid, lid, shapes: list, pins: list | None = None) -> str:
    """The plan editor's save: shapes [{id, points}] of rooms of the place (put on level ``lid``), and optionally the
    pins of items [{id, x, y}] (x None: back to automatic). Rooms not named keep their shape."""
    place_for(conn, uid, pid, write=True)
    lv = _level(conn, pid, lid)
    with Change(conn, uid, pid, "plan_saved", ("rooms", "items")) as ch:
        with conn:
            for s in shapes or []:
                rid = _int(s.get("id"))
                if rid is None:
                    continue
                pts = logic.clean_points(s.get("points"))
                if pts:
                    conn.execute("UPDATE rooms SET points = ?, level_id = ? WHERE id = ? AND place_id = ?", (json.dumps(pts), lv["id"], rid, pid))
                else:
                    conn.execute("UPDATE rooms SET points = '[]' WHERE id = ? AND place_id = ?", (rid, pid))
            for p in pins or []:
                iid = _int(p.get("id"))
                try:
                    x = float(p["x"]) if p.get("x") is not None else None
                    y = float(p["y"]) if p.get("y") is not None else None
                except (TypeError, ValueError, KeyError):
                    continue
                if x is not None and (abs(x) > 1e6 or abs(y or 0) > 1e6):
                    continue
                conn.execute("UPDATE items SET pos_x = ?, pos_y = ? WHERE id = ? AND place_id = ?", (x, y, iid, pid))
    return ch.token


def place_item(conn, uid, pid, iid, x=None, y=None, level_id=None) -> tuple[dict | None, bool, str]:
    """An item's marker put down on the plan at (x, y) cm of level ``level_id``: the room under it (the one drawn last
    when shapes overlap) becomes the item's room (its spot is left when the room changes). x None: back to the automatic
    place in its room. Returns (room, moved to another room, undo). Raises ValueError("outside") when no room of that
    level is under the point."""
    place_for(conn, uid, pid, write=True)
    it = _item(conn, pid, iid)
    if x is None:
        with Change(conn, uid, pid, "pin_auto", ("items",)) as ch:
            with conn:
                conn.execute("UPDATE items SET pos_x = NULL, pos_y = NULL, updated_at = ? WHERE id = ?", (ts(), it["id"]))
        return None, False, ch.token
    try:
        x, y = round(float(x), 1), round(float(y), 1)
    except (TypeError, ValueError):
        raise ValueError("outside")
    if not (abs(x) < 1e6 and abs(y) < 1e6):
        raise ValueError("outside")
    lv = _level(conn, pid, level_id)
    room = None
    for r in conn.execute("SELECT * FROM rooms WHERE place_id = ? AND level_id = ? ORDER BY position, id", (pid, lv["id"])):
        pts = logic.points(r["points"])
        if len(pts) >= 3 and logic.inside((x, y), pts):
            room = dict(r)
    if room is None:
        raise ValueError("outside")
    moved = room["id"] != it["room_id"]
    with Change(conn, uid, pid, "item_moved" if moved else "pin_moved", ("items",)) as ch:
        with conn:
            if moved:
                conn.execute("UPDATE items SET room_id = ?, spot_id = NULL, pos_x = ?, pos_y = ?, updated_at = ? WHERE id = ?",
                             (room["id"], x, y, ts(), it["id"]))
            else:
                conn.execute("UPDATE items SET pos_x = ?, pos_y = ?, updated_at = ? WHERE id = ?", (x, y, ts(), it["id"]))
    return room, moved, ch.token


def delete_room(conn, uid, pid, rid) -> str:
    """The room goes; its spots too; what it held stays in the place, without a room."""
    place_for(conn, uid, pid, write=True)
    r = _room(conn, pid, rid)
    with Change(conn, uid, pid, "room_deleted", ("rooms", "spots", "items", "papers", "upkeep")) as ch:
        with conn:
            conn.execute("UPDATE items SET room_id = NULL, spot_id = NULL, pos_x = NULL, pos_y = NULL WHERE room_id = ?", (r["id"],))
            conn.execute("UPDATE papers SET room_id = NULL WHERE room_id = ?", (r["id"],))
            conn.execute("UPDATE upkeep SET room_id = NULL WHERE room_id = ?", (r["id"],))
            conn.execute("DELETE FROM spots WHERE room_id = ?", (r["id"],))
            conn.execute("DELETE FROM rooms WHERE id = ?", (r["id"],))
    return ch.token


# --- Spots -----------------------------------------------------------------------------------------------------------------

def _spot(conn, pid, sid):
    row = conn.execute("SELECT * FROM spots WHERE id = ? AND place_id = ?", (_int(sid, -1), pid)).fetchone()
    if row is None:
        raise NotFound(sid)
    return dict(row)


def add_spot(conn, uid, pid, rid, name, bulk=False, notes="") -> tuple[int, str]:
    place_for(conn, uid, pid, write=True)
    r = _room(conn, pid, rid)
    name = line(name, 60)
    if not name:
        raise ValueError("name")
    with Change(conn, uid, pid, "spot_added", ("spots",)) as ch:
        with conn:
            pos = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM spots WHERE room_id = ?", (r["id"],)).fetchone()[0]
            sid = conn.execute("INSERT INTO spots(place_id, room_id, name, notes, bulk, position) VALUES (?,?,?,?,?,?)",
                               (pid, r["id"], name, block(notes), 1 if bulk else 0, pos)).lastrowid
    return sid, ch.token


def update_spot(conn, uid, pid, sid, data) -> str:
    place_for(conn, uid, pid, write=True)
    s = _spot(conn, pid, sid)
    fields = {}
    if "name" in data:
        fields["name"] = line(data.get("name"), 60) or s["name"]
    if "notes" in data:
        fields["notes"] = block(data.get("notes"))
    if "bulk" in data:
        fields["bulk"] = 1 if _bool(data.get("bulk")) else 0
    if "room_id" in data:
        fields["room_id"] = _room(conn, pid, data.get("room_id"))["id"]
    if not fields:
        return ""
    with Change(conn, uid, pid, "spot_updated", ("spots", "items")) as ch:
        with conn:
            conn.execute(f"UPDATE spots SET {', '.join(k + ' = ?' for k in fields)} WHERE id = ?", [*fields.values(), s["id"]])
            if "room_id" in fields:
                conn.execute("UPDATE items SET room_id = ? WHERE spot_id = ?", (fields["room_id"], s["id"]))
    return ch.token


def delete_spot(conn, uid, pid, sid) -> str:
    """The spot goes; what it held stays in its room (loose things too)."""
    place_for(conn, uid, pid, write=True)
    s = _spot(conn, pid, sid)
    with Change(conn, uid, pid, "spot_deleted", ("spots", "items")) as ch:
        with conn:
            conn.execute("UPDATE items SET spot_id = NULL WHERE spot_id = ?", (s["id"],))
            conn.execute("DELETE FROM spots WHERE id = ?", (s["id"],))
    return ch.token


# --- Items -----------------------------------------------------------------------------------------------------------------

ITEM_TEXT = {"name": 120, "brand": 60, "model": 80, "serial": 80, "bought_at": 80, "colour": 40}


def item_fields(conn, pid, data: dict) -> dict:
    """Clean fields of an item from a form, an action or the AI (only the keys given). Raises ValueError for an empty
    name, NotFound for a room or a spot of another place."""
    f = {}
    for k, n in ITEM_TEXT.items():
        if k in data:
            f[k] = line(data.get(k), n)
    if "name" in f and not f["name"]:
        raise ValueError("name")
    if "notes" in data:
        f["notes"] = block(data.get("notes"))
    if "category" in data:
        f["category"] = data.get("category") if data.get("category") in CATEGORIES else ""
    if "state" in data:
        f["state"] = data.get("state") if data.get("state") in STATES else "in_use"
    if "kind" in data:
        f["kind"] = "loose" if data.get("kind") == "loose" else "thing"
    if "clothing_type" in data:
        f["clothing_type"] = data.get("clothing_type") if data.get("clothing_type") in CLOTHING_TYPES else ""
    if "style" in data:
        f["style"] = data.get("style") if data.get("style") in STYLES else ""
    if "qty" in data:
        f["qty"] = _int(data.get("qty"), 1, 1, 9999)
    if "price" in data:
        f["price"] = cents(data.get("price"))
    if "bought_on" in data:
        f["bought_on"] = norm_day(data.get("bought_on")) or None
    if "warranty_months" in data:
        f["warranty_months"] = _int(data.get("warranty_months"), None, 0, 600) if str(data.get("warranty_months") or "").strip() else None
    if "warranty_end" in data:
        f["warranty_end"] = norm_day(data.get("warranty_end")) or None
    if "spot_id" in data:
        sid = _int(data.get("spot_id"))
        if sid is None:
            f["spot_id"] = None
        else:
            s = _spot(conn, pid, sid)
            f["spot_id"], f["room_id"] = s["id"], s["room_id"]
    if "room_id" in data and "room_id" not in f:
        rid = _int(data.get("room_id"))
        f["room_id"] = _room(conn, pid, rid)["id"] if rid is not None else None
        if f["room_id"] is None or "spot_id" not in f:
            f.setdefault("spot_id", None)
    if "photo_paper_id" in data:
        f["photo_paper_id"] = _int(data.get("photo_paper_id"))
    return f


def _warranty(f: dict, current: dict | None = None):
    """Fill warranty_end from the purchase date and the length when the end was not typed."""
    cur = current or {}
    bought = f.get("bought_on", cur.get("bought_on"))
    months = f.get("warranty_months", cur.get("warranty_months"))
    typed_end = "warranty_end" in f and f["warranty_end"]
    if not typed_end and ("bought_on" in f or "warranty_months" in f):
        f["warranty_end"] = logic.add_months(bought, months) if bought and months else (None if months == 0 or not months else cur.get("warranty_end"))


def add_items(conn, uid, pid, rows: list, kind="items_added") -> tuple[list[int], str]:
    place_for(conn, uid, pid, write=True)
    ids = []
    with Change(conn, uid, pid, kind, ("items", "item_tags", "papers")) as ch:
        with conn:
            for data in rows:
                f = item_fields(conn, pid, data)
                if not f.get("name"):
                    continue
                _warranty(f)
                if f.get("category") == "clothing" and not f.get("kind"):
                    f["kind"] = "thing"
                f.update(place_id=pid, created_by=uid, created_at=ts(), updated_at=ts())
                iid = conn.execute(f"INSERT INTO items({','.join(f)}) VALUES ({','.join('?' * len(f))})", list(f.values())).lastrowid
                ids.append(iid)
                for paper in data.get("papers") or []:          # papers read by the AI before the item existed
                    pp = _int(paper)
                    if pp is not None:
                        conn.execute("UPDATE papers SET item_id = ?, pending = 0 WHERE id = ? AND place_id = ? AND pending = 1", (iid, pp, pid))
    if not ids:
        raise ValueError("name")
    return ids, ch.token


def _item(conn, pid, iid):
    row = conn.execute("SELECT * FROM items WHERE id = ? AND place_id = ?", (_int(iid, -1), pid)).fetchone()
    if row is None:
        raise NotFound(iid)
    return dict(row)


def update_item(conn, uid, pid, iid, data, kind="item_updated") -> str:
    place_for(conn, uid, pid, write=True)
    it = _item(conn, pid, iid)
    f = item_fields(conn, pid, data)
    _warranty(f, it)
    if not f:
        return ""
    f["updated_at"] = ts()
    with Change(conn, uid, pid, kind, ("items",)) as ch:
        with conn:
            conn.execute(f"UPDATE items SET {', '.join(k + ' = ?' for k in f)} WHERE id = ?", [*f.values(), it["id"]])
    return ch.token


def move_item(conn, uid, pid, iid, to_place=None, room_id=None, spot_id=None) -> tuple[int, str]:
    """"Déplacer vers…": another room or spot of the place, or another place the person may change (its papers, upkeep
    and history follow; tags too). Returns (place id where it is now, undo)."""
    place_for(conn, uid, pid, write=True)
    it = _item(conn, pid, iid)
    dest = _int(to_place, pid)
    if dest != pid:
        place_for(conn, uid, dest, write=True)
    data = {"room_id": room_id if room_id not in ("", None) else None}
    if spot_id not in ("", None):
        data["spot_id"] = spot_id
    f = item_fields(conn, dest, data)
    with Change(conn, uid, pid, "item_moved", ("items", "papers", "upkeep", "interventions", "item_tags"), also=(dest,)) as ch:
        with conn:
            conn.execute("UPDATE items SET place_id = ?, room_id = ?, spot_id = ?, pos_x = NULL, pos_y = NULL, updated_at = ? WHERE id = ?",
                         (dest, f.get("room_id"), f.get("spot_id"), ts(), it["id"]))
            if dest != pid:
                for t in ("papers", "upkeep", "interventions", "item_tags"):
                    conn.execute(f"UPDATE {t} SET place_id = ? WHERE item_id = ?", (dest, it["id"]))
                conn.execute("UPDATE papers SET place_id = ? WHERE id = ?", (dest, it["photo_paper_id"] or -1))
                conn.execute("UPDATE papers SET room_id = NULL WHERE item_id = ?", (it["id"],))
                conn.execute("UPDATE upkeep SET room_id = NULL WHERE item_id = ?", (it["id"],))
    return dest, ch.token


def delete_items(conn, uid, pid, ids) -> str:
    """Items go with their papers, upkeep and history (all back with Undo)."""
    place_for(conn, uid, pid, write=True)
    ids = [i for i in (_int(x) for x in ids) if i is not None]
    found = [r[0] for r in conn.execute(f"SELECT id FROM items WHERE place_id = ? AND id IN ({','.join('?' * len(ids))})", (pid, *ids))] if ids else []
    if not found:
        raise NotFound(ids)
    marks = ",".join("?" * len(found))
    with Change(conn, uid, pid, "items_deleted", ("items", "papers", "upkeep", "interventions", "item_tags")) as ch:
        with conn:
            photos = [r[0] for r in conn.execute(f"SELECT photo_paper_id FROM items WHERE id IN ({marks}) AND photo_paper_id IS NOT NULL", found)]
            for t in ("papers", "upkeep", "interventions", "item_tags"):
                conn.execute(f"DELETE FROM {t} WHERE item_id IN ({marks})", found)
            for p in photos:
                conn.execute("DELETE FROM papers WHERE id = ?", (p,))
            conn.execute(f"DELETE FROM items WHERE id IN ({marks})", found)
    return ch.token


def parse_loose(text) -> list[dict]:
    """The quick list of a catch-all spot, one thing per line: "2 valises", "guirlandes de Noël x3", "perceuse",
    "3 × pots de peinture". Returns [{name, qty}]."""
    out = []
    for raw in str(text or "").replace("\r", "\n").split("\n"):
        for piece in raw.split(";"):
            s = line(piece.strip().lstrip("-*•·").strip(), 120)
            if not s:
                continue
            qty = 1
            m = re.match(r"^(\d{1,4})\s*(?:[x×*]\s*)?(.+)$", s, re.I)
            if m and not re.match(r"^\d", m.group(2)):
                qty, s = int(m.group(1)), m.group(2).strip()
            else:
                m = re.match(r"^(.+?)\s*(?:[x×*]\s*(\d{1,4})|\((\d{1,4})\))$", s, re.I)
                if m:
                    qty, s = int(m.group(2) or m.group(3)), m.group(1).strip()
            if s:
                out.append({"name": s[:120], "qty": max(1, min(qty, 9999))})
    return out


def add_loose(conn, uid, pid, sid, things: list, kind="loose_added") -> tuple[list[int], str]:
    """Loose things in a spot (a box, a shelf): [{name, qty, category}]. A thing already there (same name) has its quantity
    raised instead of being written twice."""
    place_for(conn, uid, pid, write=True)
    s = _spot(conn, pid, sid)
    ids = []
    with Change(conn, uid, pid, kind, ("items",)) as ch:
        with conn:
            have = {fold(r["name"]): r for r in conn.execute("SELECT id, name, qty FROM items WHERE spot_id = ?", (s["id"],))}
            for th in things:
                name = line(th.get("name"), 120)
                if not name:
                    continue
                qty = _int(th.get("qty"), 1, 1, 9999)
                cat = th.get("category") if th.get("category") in CATEGORIES else ""
                old = have.get(fold(name))
                if old is not None:
                    conn.execute("UPDATE items SET qty = qty + ?, updated_at = ? WHERE id = ?", (qty, ts(), old["id"]))
                    ids.append(old["id"])
                    continue
                iid = conn.execute("INSERT INTO items(place_id, room_id, spot_id, kind, name, category, qty, created_by, created_at, updated_at) "
                                   "VALUES (?,?,?,?,?,?,?,?,?,?)", (pid, s["room_id"], s["id"], "loose", name, cat, qty, uid, ts(), ts())).lastrowid
                have[fold(name)] = {"id": iid, "name": name, "qty": qty}
                ids.append(iid)
    if not ids:
        raise ValueError("name")
    return ids, ch.token


def set_item_tags(conn, uid, pid, iid, tag_ids) -> str:
    place_for(conn, uid, pid, write=True)
    it = _item(conn, pid, iid)
    with Change(conn, uid, pid, "tags", ("item_tags",)) as ch:
        with conn:
            conn.execute("DELETE FROM item_tags WHERE item_id = ? AND user_id = ?", (it["id"], uid))
            for t in tag_ids:
                t = _int(t)
                if t is not None:
                    conn.execute("INSERT OR IGNORE INTO item_tags(place_id, item_id, user_id, tag_id) VALUES (?,?,?,?)", (pid, it["id"], uid, t))
    return ch.token


def item_tags(conn, uid, item_ids) -> dict[int, list[int]]:
    out: dict[int, list[int]] = {}
    ids = list(item_ids)
    if not ids:
        return out
    for r in conn.execute(f"SELECT item_id, tag_id FROM item_tags WHERE user_id = ? AND item_id IN ({','.join('?' * len(ids))})", (uid, *ids)):
        out.setdefault(r[0], []).append(r[1])
    return out


# --- Papers ----------------------------------------------------------------------------------------------------------------

def add_paper(conn, uid, pid, stored: dict, data: dict, pending=False, undo=True):
    """A paper whose file is already on disk (``stored``: {stored, mime, size, orig_name}). ``data``: kind, title, doc_date,
    amount, item_id, room_id. Returns (id, undo token or "")."""
    place_for(conn, uid, pid, write=True)
    item_id = _item(conn, pid, data["item_id"])["id"] if _int(data.get("item_id")) is not None else None
    room_id = _room(conn, pid, data["room_id"])["id"] if _int(data.get("room_id")) is not None and item_id is None else None
    kind = data.get("kind") if data.get("kind") in PAPER_KINDS else ("photo" if stored["mime"].startswith("image/") else "other")
    title = line(data.get("title"), 120) or logic.title_from_file(stored.get("orig_name"))
    row = (pid, item_id, room_id, kind, title, norm_day(data.get("doc_date")) or None, cents(data.get("amount")), stored["stored"],
           line(stored.get("orig_name"), 200), stored["mime"], int(stored.get("size") or 0), 1 if pending else 0, uid, ts())
    sql = ("INSERT INTO papers(place_id, item_id, room_id, kind, title, doc_date, amount, stored, orig_name, mime, size, pending, created_by, "
           "created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)")
    if not undo:
        with conn:
            return conn.execute(sql, row).lastrowid, ""
    with Change(conn, uid, pid, "paper_added", ("papers",)) as ch:
        with conn:
            ppid = conn.execute(sql, row).lastrowid
    return ppid, ch.token


def paper_for(conn, uid, pid, ppid) -> dict:
    """A paper the person may read (access through its place)."""
    place_for(conn, uid, pid)
    row = conn.execute("SELECT * FROM papers WHERE id = ? AND place_id = ?", (_int(ppid, -1), pid)).fetchone()
    if row is None:
        raise NotFound(ppid)
    return dict(row)


def update_paper(conn, uid, pid, ppid, data) -> str:
    place_for(conn, uid, pid, write=True)
    p = paper_for(conn, uid, pid, ppid)
    f = {}
    if "title" in data:
        f["title"] = line(data.get("title"), 120) or p["title"]
    if "kind" in data and data.get("kind") in PAPER_KINDS:
        f["kind"] = data["kind"]
    if "doc_date" in data:
        f["doc_date"] = norm_day(data.get("doc_date")) or None
    if "amount" in data:
        f["amount"] = cents(data.get("amount"))
    if "item_id" in data or "room_id" in data:
        iid = _int(data.get("item_id"))
        rid = _int(data.get("room_id"))
        f["item_id"] = _item(conn, pid, iid)["id"] if iid is not None else None
        f["room_id"] = _room(conn, pid, rid)["id"] if rid is not None and iid is None else None
    if not f:
        return ""
    with Change(conn, uid, pid, "paper_updated", ("papers",)) as ch:
        with conn:
            conn.execute(f"UPDATE papers SET {', '.join(k + ' = ?' for k in f)} WHERE id = ?", [*f.values(), p["id"]])
    return ch.token


def delete_paper(conn, uid, pid, ppid) -> str:
    place_for(conn, uid, pid, write=True)
    p = paper_for(conn, uid, pid, ppid)
    with Change(conn, uid, pid, "paper_deleted", ("papers", "items", "levels", "interventions")) as ch:
        with conn:
            conn.execute("UPDATE items SET photo_paper_id = NULL WHERE photo_paper_id = ?", (p["id"],))
            conn.execute("UPDATE levels SET bg_paper_id = NULL WHERE bg_paper_id = ?", (p["id"],))
            conn.execute("UPDATE interventions SET paper_id = NULL WHERE paper_id = ?", (p["id"],))
            conn.execute("DELETE FROM papers WHERE id = ?", (p["id"],))
    return ch.token


# --- Upkeep and what was done ------------------------------------------------------------------------------------------------

def _upkeep(conn, pid, kid):
    row = conn.execute("SELECT * FROM upkeep WHERE id = ? AND place_id = ?", (_int(kid, -1), pid)).fetchone()
    if row is None:
        raise NotFound(kid)
    return dict(row)


def upkeep_fields(conn, pid, data, current=None) -> dict:
    f = {}
    if "title" in data:
        f["title"] = line(data.get("title"), 120)
        if not f["title"]:
            raise ValueError("title")
    if "every_months" in data:
        f["every_months"] = _int(data.get("every_months"), 12, 1, 240)
    if "month_day" in data:
        md = str(data.get("month_day") or "").strip()
        day = norm_day(md) if len(md) > 5 else (norm_day(f"2000-{md}") if md else "")
        f["month_day"] = day[5:] if day else None
    if "last_done" in data:
        f["last_done"] = norm_day(data.get("last_done")) or None
    if "next_due" in data:
        f["next_due"] = norm_day(data.get("next_due")) or None
    if "remind_days" in data:
        f["remind_days"] = _int(data.get("remind_days"), 0, 0, 90)
    if "required" in data:
        f["required"] = 1 if _bool(data.get("required")) else 0
    if "active" in data:
        f["active"] = 1 if _bool(data.get("active")) else 0
    if "notes" in data:
        f["notes"] = block(data.get("notes"))
    if "item_id" in data:
        iid = _int(data.get("item_id"))
        f["item_id"] = _item(conn, pid, iid)["id"] if iid is not None else None
    if "room_id" in data:
        rid = _int(data.get("room_id"))
        f["room_id"] = _room(conn, pid, rid)["id"] if rid is not None else None
    return f


def add_upkeep(conn, uid, pid, rows: list, today: date, kind="upkeep_added") -> tuple[list[int], str]:
    """Planned upkeep [{title, every_months | month_day, last_done, next_due, remind_days, item_id, room_id, required,
    template}]. Without a next date, it is computed from the last time (else today: due now)."""
    place_for(conn, uid, pid, write=True)
    ids = []
    with Change(conn, uid, pid, kind, ("upkeep",)) as ch:
        with conn:
            for data in rows:
                f = upkeep_fields(conn, pid, {"title": data.get("title"), **data})
                f.setdefault("every_months", 12)
                if not f.get("next_due"):
                    f["next_due"] = logic.next_due(f.get("last_done"), f["every_months"], f.get("month_day"), today)
                f.update(place_id=pid, template=line(data.get("template"), 20), created_at=ts())
                ids.append(conn.execute(f"INSERT INTO upkeep({','.join(f)}) VALUES ({','.join('?' * len(f))})", list(f.values())).lastrowid)
    if not ids:
        raise ValueError("title")
    return ids, ch.token


def update_upkeep(conn, uid, pid, kid, data, today: date) -> str:
    place_for(conn, uid, pid, write=True)
    u = _upkeep(conn, pid, kid)
    f = upkeep_fields(conn, pid, data, u)
    if not f:
        return ""
    if ("every_months" in f or "month_day" in f or "last_done" in f) and "next_due" not in f:
        merged = {**u, **f}
        f["next_due"] = logic.next_due(merged.get("last_done"), merged["every_months"], merged.get("month_day"), today)
    with Change(conn, uid, pid, "upkeep_updated", ("upkeep",)) as ch:
        with conn:
            conn.execute(f"UPDATE upkeep SET {', '.join(k + ' = ?' for k in f)} WHERE id = ?", [*f.values(), u["id"]])
    return ch.token


def delete_upkeep(conn, uid, pid, kid) -> str:
    place_for(conn, uid, pid, write=True)
    u = _upkeep(conn, pid, kid)
    with Change(conn, uid, pid, "upkeep_deleted", ("upkeep", "interventions")) as ch:
        with conn:
            conn.execute("UPDATE interventions SET upkeep_id = NULL WHERE upkeep_id = ?", (u["id"],))
            conn.execute("DELETE FROM upkeep WHERE id = ?", (u["id"],))
    return ch.token


def mark_done(conn, uid, pid, kid, today: date, data=None) -> tuple[str, str]:
    """"Fait": the day (today by default), optionally the cost, who did it, notes and a paper; the next time is computed
    from that day. Returns (next date, undo)."""
    place_for(conn, uid, pid, write=True)
    u = _upkeep(conn, pid, kid)
    data = data or {}
    day = norm_day(data.get("day")) or today.isoformat()
    nxt = logic.next_due(day, u["every_months"], u["month_day"], today, done_today=True)
    paper = _int(data.get("paper_id"))
    with Change(conn, uid, pid, "upkeep_done", ("upkeep", "interventions")) as ch:
        with conn:
            conn.execute("UPDATE upkeep SET last_done = ?, next_due = ? WHERE id = ?", (day, nxt, u["id"]))
            conn.execute("INSERT INTO interventions(place_id, upkeep_id, item_id, kind, day, title, who, cost, notes, paper_id, created_by, created_at) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (pid, u["id"], u["item_id"], "upkeep", day, u["title"], line(data.get("who"), 80),
                                                             cents(data.get("cost")), block(data.get("notes")), paper, uid, ts()))
    return nxt, ch.token


def add_intervention(conn, uid, pid, data) -> tuple[int, str]:
    """A repair or something done outside the plan: day, title, item, who, cost, notes, paper."""
    place_for(conn, uid, pid, write=True)
    title = line(data.get("title"), 120)
    if not title:
        raise ValueError("title")
    iid = _int(data.get("item_id"))
    if iid is not None:
        iid = _item(conn, pid, iid)["id"]
    kind = data.get("kind") if data.get("kind") in INTERVENTION_KINDS else "repair"
    with Change(conn, uid, pid, "intervention_added", ("interventions",)) as ch:
        with conn:
            nid = conn.execute("INSERT INTO interventions(place_id, item_id, kind, day, title, who, cost, notes, paper_id, created_by, created_at) "
                               "VALUES (?,?,?,?,?,?,?,?,?,?,?)", (pid, iid, kind, norm_day(data.get("day")) or date.today().isoformat(), title,
                                                                  line(data.get("who"), 80), cents(data.get("cost")), block(data.get("notes")),
                                                                  _int(data.get("paper_id")), uid, ts())).lastrowid
    return nid, ch.token


def delete_intervention(conn, uid, pid, nid) -> str:
    place_for(conn, uid, pid, write=True)
    row = conn.execute("SELECT * FROM interventions WHERE id = ? AND place_id = ?", (_int(nid, -1), pid)).fetchone()
    if row is None:
        raise NotFound(nid)
    with Change(conn, uid, pid, "intervention_deleted", ("interventions",)) as ch:
        with conn:
            conn.execute("DELETE FROM interventions WHERE id = ?", (row["id"],))
    return ch.token
