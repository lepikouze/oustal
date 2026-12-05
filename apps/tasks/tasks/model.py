"""The data of Tasks & reminders and who may see it.

Every read and write goes through this module, and every function takes the AppContext of the person acting:
a list is visible to its owner and to the accounts it is shared with (``list_members``); a task is visible when its
list is. Nothing else in the app touches the database, so access is checked in one place (pages, API, search, Today,
recents, palette commands, reminders and AI actions all call these functions).

Only the owner of a list renames, recolours, shares or deletes it. A member either reads only (``role = 'read'``: no
change of any kind, the pages show no edit control) or reads and writes (``'write'``, the default), and can leave it.
Tags are the core's tags, personal to each account like Notes' labels (``task_tags``).
"""
from __future__ import annotations

import json
import secrets
import time
from datetime import date, datetime, timedelta

from oustal_sdk.when import fold

from . import recur

LIST_COLORS = ["#3B7DD8", "#E2725B", "#4E9F5B", "#7B6CD9", "#D9902F", "#C2557A", "#2C9CC8", "#8A6F5A"]
COLOR_NAMES = ["blue", "terracotta", "green", "purple", "amber", "berry", "sky", "brown"]
LIST_EMOJIS = ["🛒", "🏠", "💼", "📚", "🎓", "💪", "🏃", "🍽️", "🧹", "🧺", "🔧", "🚗", "✈️", "🏖️", "🎁", "🎉", "💰", "🧾",
               "💡", "📞", "💊", "🩺", "🐶", "🐱", "🌱", "👶", "❤️", "⭐", "🎯", "🎬", "🎵", "🎮", "⚽", "🧘", "📅", "✏️",
               "💻", "📦", "🔑"]
# Starting lists of a person (names translated at creation): key, emoji, colour.
TEMPLATE = [("inbox", "📥", "#8A6F5A"), ("personal", "🙂", "#3B7DD8"), ("home", "🏠", "#4E9F5B"),
            ("work", "💼", "#7B6CD9"), ("shopping", "🛒", "#D9902F")]
ALERTS_TIMED = [0, 10, 30, 60, 120, 1440, 2880, 10080]
ALERTS_ALLDAY = [0, 1440, 2880, 10080]
MAX_ALERTS = 5
MAX_TAGS = 20
DEFAULT_PREFS = {"default_time": "09:00", "alert_timed": True, "week_start": 0}
UNDO_KEEP = 50
UNDO_TTL = 86400


class NotFound(Exception):
    """The item does not exist or this person may not see it (both look the same from outside)."""


class Forbidden(Exception):
    """The person sees the item but may not do that (e.g. a member renaming a shared list, a read-only member changing a
    task)."""


ROLES = ("read", "write")


# --- Small helpers ---------------------------------------------------------------------------------------------------

def _now() -> float:
    return time.time()


def today(ctx) -> date:
    return ctx.now().date()


def _j(value, default):
    try:
        return json.loads(value) if value else default
    except (TypeError, ValueError):
        return default


def _iso_day(value):
    if value in (None, ""):
        return None
    if isinstance(value, date):
        return value.isoformat()
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        raise ValueError("bad date")


def _clock(value):
    if value in (None, ""):
        return None
    value = str(value).strip()
    try:
        h, m = value.split(":")[:2]
        h, m = int(h), int(m)
    except ValueError:
        raise ValueError("bad time")
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError("bad time")
    return f"{h:02d}:{m:02d}"


def clean_tags(tags) -> list:
    out = []
    for raw in tags or []:
        tag = str(raw).strip().lstrip("#@").strip()[:40]
        if tag and tag.lower() not in {t.lower() for t in out}:
            out.append(tag)
    return out[:MAX_TAGS]


def clean_alerts(alerts) -> list:
    out = set()
    for a in alerts or []:
        try:
            a = int(a)
        except (TypeError, ValueError):
            continue
        if 0 <= a <= 86400:
            out.add(a)
    return sorted(out)[:MAX_ALERTS]


# --- Preferences -------------------------------------------------------------------------------------------------------

def prefs(ctx, user_id=None) -> dict:
    uid = user_id if user_id is not None else ctx.user.id
    row = ctx.db.execute("SELECT data FROM prefs WHERE user_id = ?", (uid,)).fetchone()
    out = dict(DEFAULT_PREFS)
    out.update({k: v for k, v in _j(row["data"] if row else "", {}).items() if k in DEFAULT_PREFS})
    return out


def save_prefs(ctx, **changes) -> dict:
    current = prefs(ctx)
    if "default_time" in changes:
        current["default_time"] = _clock(changes["default_time"]) or "09:00"
    if "alert_timed" in changes:
        current["alert_timed"] = bool(changes["alert_timed"])
    if "week_start" in changes:
        current["week_start"] = 6 if int(changes["week_start"] or 0) == 6 else 0
    with ctx.db:
        ctx.db.execute("INSERT INTO prefs(user_id, data) VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET data = excluded.data",
                       (ctx.user.id, json.dumps(current)))
    return current


# --- Lists ---------------------------------------------------------------------------------------------------------------

def ensure_lists(ctx):
    """A person's starting lists, created the first time they use the app (names in their language)."""
    uid = ctx.user.id
    if ctx.db.execute("SELECT 1 FROM lists WHERE owner_id = ? AND is_inbox = 1", (uid,)).fetchone():
        return
    now = _now()
    with ctx.db:
        for i, (key, emoji, color) in enumerate(TEMPLATE):
            ctx.db.execute("INSERT OR IGNORE INTO lists(owner_id, name, emoji, color, position, is_inbox, created_at) VALUES (?,?,?,?,?,?,?)",
                           (uid, ctx.t(f"tasks.list.{key}"), emoji, color, i, 1 if key == "inbox" else 0, now))


def _list_row(row, uid):
    d = dict(row)
    d["is_owner"] = d["owner_id"] == uid
    d["is_inbox"] = bool(d["is_inbox"])
    d["shared"] = bool(d.get("members_count"))
    d["role"] = "owner" if d["is_owner"] else (d.get("my_role") or "write")
    d["can_edit"] = d["role"] in ("owner", "write")
    return d


_LIST_SELECT = ("SELECT l.*, (SELECT COUNT(*) FROM list_members m WHERE m.list_id = l.id) AS members_count, "
                "(SELECT COUNT(*) FROM tasks t WHERE t.list_id = l.id AND t.done = 0) AS open_count, "
                "COALESCE(me.position, l.position) AS my_position, me.role AS my_role FROM lists l "
                "LEFT JOIN list_members me ON me.list_id = l.id AND me.user_id = :uid ")


def lists(ctx) -> list[dict]:
    """The lists this person can see: their Inbox first, then their own and shared ones in their order."""
    ensure_lists(ctx)
    uid = ctx.user.id
    rows = ctx.db.execute(_LIST_SELECT + "WHERE l.owner_id = :uid OR me.user_id IS NOT NULL "
                          "ORDER BY (l.owner_id = :uid AND l.is_inbox = 1) DESC, my_position, l.id", {"uid": uid}).fetchall()
    return [_list_row(r, uid) for r in rows]


def visible_list_ids(ctx) -> list[int]:
    uid = ctx.user.id
    rows = ctx.db.execute("SELECT id FROM lists WHERE owner_id = ? UNION SELECT list_id FROM list_members WHERE user_id = ?",
                          (uid, uid)).fetchall()
    return [r[0] for r in rows]


def get_list(ctx, list_id) -> dict:
    try:
        list_id = int(list_id)
    except (TypeError, ValueError):
        raise NotFound()
    uid = ctx.user.id
    row = ctx.db.execute(_LIST_SELECT + "WHERE l.id = :id AND (l.owner_id = :uid OR me.user_id IS NOT NULL)",
                         {"uid": uid, "id": list_id}).fetchone()
    if row is None:
        raise NotFound()
    return _list_row(row, uid)


def inbox(ctx) -> dict:
    ensure_lists(ctx)
    row = ctx.db.execute("SELECT id FROM lists WHERE owner_id = ? AND is_inbox = 1", (ctx.user.id,)).fetchone()
    return get_list(ctx, row["id"])


def members(ctx, list_id) -> list[int]:
    get_list(ctx, list_id)
    return [r[0] for r in ctx.db.execute("SELECT user_id FROM list_members WHERE list_id = ? ORDER BY added_at", (list_id,))]


def member_roles(ctx, list_id) -> dict[int, str]:
    """``{user id: "read" | "write"}`` of a list's members."""
    lst = get_list(ctx, list_id)
    return {r[0]: r[1] for r in ctx.db.execute("SELECT user_id, role FROM list_members WHERE list_id = ?", (lst["id"],))}


def writable_list(ctx, list_id) -> dict:
    """A list the person may change the tasks of (owner, or a member who reads and writes)."""
    lst = get_list(ctx, list_id)
    if not lst["can_edit"]:
        raise Forbidden()
    return lst


def _clean_list_fields(name, emoji, color):
    name = (name or "").strip()[:80]
    if not name:
        raise ValueError("name")
    emoji = (emoji or "").strip()
    emoji = emoji if emoji in LIST_EMOJIS or emoji in {e for _, e, _ in TEMPLATE} else ""
    color = color if color in LIST_COLORS else None
    return name, emoji, color


def create_list(ctx, name, emoji="", color=None, share_with=(), roles=None) -> dict:
    name, emoji, color = _clean_list_fields(name, emoji, color)
    ensure_lists(ctx)
    uid = ctx.user.id
    count = ctx.db.execute("SELECT COUNT(*) FROM lists WHERE owner_id = ?", (uid,)).fetchone()[0]
    if count >= 100:
        raise ValueError("too many lists")
    if color is None:
        color = LIST_COLORS[count % len(LIST_COLORS)]
    top = ctx.db.execute("SELECT COALESCE(MAX(position), 0) FROM lists WHERE owner_id = ?", (uid,)).fetchone()[0]
    with ctx.db:
        cur = ctx.db.execute("INSERT INTO lists(owner_id, name, emoji, color, position, is_inbox, created_at) VALUES (?,?,?,?,?,0,?)",
                             (uid, name, emoji, color, top + 1, _now()))
    lid = cur.lastrowid
    if share_with:
        set_members(ctx, lid, share_with, roles)
    return get_list(ctx, lid)


def update_list(ctx, list_id, name, emoji="", color=None) -> dict:
    lst = get_list(ctx, list_id)
    if not lst["is_owner"]:
        raise Forbidden()
    name, emoji, color = _clean_list_fields(name, emoji, color)
    with ctx.db:
        ctx.db.execute("UPDATE lists SET name = ?, emoji = ?, color = ? WHERE id = ?", (name, emoji, color or lst["color"], lst["id"]))
    return get_list(ctx, list_id)


def set_members(ctx, list_id, user_ids, roles=None) -> list[int]:
    """Share a list with these accounts (decision 12: chosen among the other accounts of Oustal), each reading only or
    reading and writing (``roles``: ``{user id: "read" | "write"}``, "write" when not given). Owner only; the Inbox
    is never shared. Removed members lose access at once."""
    lst = get_list(ctx, list_id)
    if not lst["is_owner"]:
        raise Forbidden()
    if lst["is_inbox"]:
        raise ValueError("the Inbox is private")
    allowed = {p.id for p in ctx.people()}
    wanted = []
    for raw in user_ids or []:
        try:
            uid = int(raw)
        except (TypeError, ValueError):
            continue
        if uid in allowed and uid not in wanted:
            wanted.append(uid)
    now = _now()
    with ctx.db:
        if wanted:
            ctx.db.execute(f"DELETE FROM list_members WHERE list_id = ? AND user_id NOT IN ({','.join('?' * len(wanted))})",
                           (lst["id"], *wanted))
        else:
            ctx.db.execute("DELETE FROM list_members WHERE list_id = ?", (lst["id"],))
        roles = {int(k): v for k, v in (roles or {}).items() if str(k).lstrip("-").isdigit()}
        for uid in wanted:
            role = roles.get(uid) if roles.get(uid) in ROLES else None
            top = ctx.db.execute("SELECT COALESCE(MAX(position), 0) FROM lists WHERE owner_id = ?", (uid,)).fetchone()[0]
            ctx.db.execute("INSERT OR IGNORE INTO list_members(list_id, user_id, position, added_at, role) VALUES (?,?,?,?,?)",
                           (lst["id"], uid, top + 100, now, role or "write"))
            if role:
                ctx.db.execute("UPDATE list_members SET role = ? WHERE list_id = ? AND user_id = ?", (role, lst["id"], uid))
    return wanted


def leave_list(ctx, list_id):
    lst = get_list(ctx, list_id)
    if lst["is_owner"]:
        raise Forbidden()
    with ctx.db:
        ctx.db.execute("DELETE FROM list_members WHERE list_id = ? AND user_id = ?", (lst["id"], ctx.user.id))


def delete_list(ctx, list_id) -> dict:
    """Delete a list (owner only, never the Inbox): its tasks move to the owner's Inbox. Returns an undo token."""
    lst = get_list(ctx, list_id)
    if not lst["is_owner"]:
        raise Forbidden()
    if lst["is_inbox"]:
        raise ValueError("the Inbox cannot be deleted")
    box = inbox(ctx)
    snap = _snapshot_tasks(ctx, [r[0] for r in ctx.db.execute("SELECT id FROM tasks WHERE list_id = ?", (lst["id"],))])
    snap["lists"] = [dict(ctx.db.execute("SELECT * FROM lists WHERE id = ?", (lst["id"],)).fetchone())]
    snap["members"] = [dict(r) for r in ctx.db.execute("SELECT * FROM list_members WHERE list_id = ?", (lst["id"],))]
    with ctx.db:
        ctx.db.execute("UPDATE tasks SET list_id = ? WHERE list_id = ?", (box["id"], lst["id"]))
        ctx.db.execute("DELETE FROM lists WHERE id = ?", (lst["id"],))
    return {"list": lst, "moved": lst["open_count"], "undo": _save_undo(ctx, snap)}


def reorder_lists(ctx, ids):
    """The person's own order of their lists (shared ones included, kept per member)."""
    uid = ctx.user.id
    visible = set(visible_list_ids(ctx))
    with ctx.db:
        for pos, raw in enumerate(ids or []):
            try:
                lid = int(raw)
            except (TypeError, ValueError):
                continue
            if lid not in visible:
                continue
            ctx.db.execute("UPDATE lists SET position = ? WHERE id = ? AND owner_id = ? AND is_inbox = 0", (pos + 1, lid, uid))
            ctx.db.execute("UPDATE list_members SET position = ? WHERE list_id = ? AND user_id = ?", (pos + 1, lid, uid))


# --- Tasks -----------------------------------------------------------------------------------------------------------------

_TASK_SELECT = ("SELECT t.*, l.name AS list_name, l.emoji AS list_emoji, l.color AS list_color, l.is_inbox AS list_inbox, "
                "l.owner_id AS list_owner, (SELECT COUNT(*) FROM steps s WHERE s.task_id = t.id) AS steps_total, "
                "(l.owner_id = :uid OR EXISTS (SELECT 1 FROM list_members w WHERE w.list_id = l.id AND w.user_id = :uid "
                "AND w.role = 'write')) AS can_edit, "
                "(SELECT COUNT(*) FROM steps s WHERE s.task_id = t.id AND s.done = 1) AS steps_done "
                "FROM tasks t JOIN lists l ON l.id = t.list_id ")
_VISIBLE = "(l.owner_id = :uid OR EXISTS (SELECT 1 FROM list_members m WHERE m.list_id = l.id AND m.user_id = :uid))"


def _task(row) -> dict:
    d = dict(row)
    d["alerts"] = _j(d["alerts"], [])
    d["repeat"] = _j(d["repeat"], None)
    d["tags"] = _j(d["tags"], [])
    d["done"] = bool(d["done"])
    d["list_inbox"] = bool(d["list_inbox"])
    d["can_edit"] = bool(d.get("can_edit"))
    return d


def tasks(ctx, where="1", params=None, order="t.position, t.id", limit=None) -> list[dict]:
    """Visible tasks matching a SQL condition on ``t`` / ``l`` (named parameters), with this person's tags."""
    migrate_tags(ctx)
    p = {"uid": ctx.user.id, **(params or {})}
    sql = _TASK_SELECT + f"WHERE {_VISIBLE} AND ({where}) ORDER BY {order}" + (f" LIMIT {int(limit)}" if limit else "")
    found = [_task(r) for r in ctx.db.execute(sql, p).fetchall()]
    _decorate_tags(ctx, found)
    return found


def writable_task(ctx, task_id) -> dict:
    """A task the person may change (its list is theirs, or shared with them to read and write)."""
    t = get_task(ctx, task_id)
    if not t["can_edit"]:
        raise Forbidden()
    return t


def get_task(ctx, task_id) -> dict:
    try:
        task_id = int(task_id)
    except (TypeError, ValueError):
        raise NotFound()
    found = tasks(ctx, "t.id = :id", {"id": task_id})
    if not found:
        raise NotFound()
    return found[0]


def steps(ctx, task_id) -> list[dict]:
    get_task(ctx, task_id)
    return [dict(r, done=bool(r["done"])) for r in
            ctx.db.execute("SELECT * FROM steps WHERE task_id = ? ORDER BY position, id", (task_id,))]


def sort_key(t):
    """Date, time (all day last), priority (high first), manual order."""
    return (t["due"] or "9999-99-99", t["time"] or "99:99", -int(t["priority"] or 0), t["position"], t["id"])


def create_task(ctx, title, list_id=None, due=None, time_=None, repeat=None, priority=0, tags=(), notes="",
                alerts=None, steps_=(), tag_ids=None) -> dict:
    title = (title or "").strip()[:500]
    if not title:
        raise ValueError("title")
    lst = writable_list(ctx, list_id) if list_id else inbox(ctx)
    due = _iso_day(due)
    time_ = _clock(time_) if due else None
    rep = recur.clean(repeat) if due or repeat else None
    if rep and not due:
        due = recur.first_due(rep, today(ctx)).isoformat()
    if alerts is None:
        alerts = [0] if (time_ and prefs(ctx)["alert_timed"]) else []
    alerts = clean_alerts(alerts) if due else []
    now = _now()
    top = ctx.db.execute("SELECT COALESCE(MIN(position), 0) FROM tasks WHERE list_id = ?", (lst["id"],)).fetchone()[0]
    with ctx.db:
        cur = ctx.db.execute(
            "INSERT INTO tasks(list_id, created_by, title, notes, due, time, alerts, repeat, priority, tags, position, created_at, "
            "updated_at, scheduled_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (lst["id"], ctx.user.id, title, (notes or "")[:10000], due, time_, json.dumps(alerts),
             json.dumps(rep) if rep else None, max(0, min(3, int(priority or 0))), "[]",
             top - 1, now, now, now))
        tid = cur.lastrowid
        for i, s in enumerate(list(steps_ or [])[:100]):
            s = str(s).strip()[:300]
            if s:
                ctx.db.execute("INSERT INTO steps(task_id, title, done, position) VALUES (?,?,0,?)", (tid, s, i))
    if tags or tag_ids:
        _set_tags(ctx, tid, resolve_tags(ctx, tags, tag_ids))
    return get_task(ctx, tid)


SCHEDULE_FIELDS = ("due", "time", "alerts", "repeat")


def update_task(ctx, task_id, **fields) -> dict:
    """Change some fields (only those given). Clearing the day clears the time, the reminders and the repeat (like the
    reference). Moving to another list needs access to it."""
    t = writable_task(ctx, task_id)
    new = {}
    if "title" in fields:
        title = (fields["title"] or "").strip()[:500]
        if title:
            new["title"] = title
    if "notes" in fields:
        new["notes"] = (fields["notes"] or "")[:10000]
    if "list_id" in fields and fields["list_id"] not in (None, ""):
        new["list_id"] = writable_list(ctx, fields["list_id"])["id"]
    if "priority" in fields:
        new["priority"] = max(0, min(3, int(fields["priority"] or 0)))
    tags_changed = False
    if "tags" in fields or "tag_ids" in fields:
        _set_tags(ctx, t["id"], resolve_tags(ctx, fields.get("tags"), fields.get("tag_ids")))
        tags_changed = True
    due = t["due"]
    if "due" in fields:
        due = _iso_day(fields["due"])
        new["due"] = due
    time_ = t["time"]
    if "time" in fields:
        time_ = _clock(fields["time"])
    if "repeat" in fields:
        rep = recur.clean(fields["repeat"])
        if rep and not due:
            due = recur.first_due(rep, today(ctx)).isoformat()
            new["due"] = due
        new["repeat"] = json.dumps(rep) if rep else None
    alerts = t["alerts"]
    if "alerts" in fields:
        alerts = clean_alerts(fields["alerts"])
    if not due:
        time_, alerts = None, []
        new["repeat"] = None
    elif "time" in fields and time_ and not t["time"] and "alerts" not in fields and prefs(ctx)["alert_timed"] and 0 not in alerts:
        alerts = clean_alerts(alerts + [0])
    if time_ != t["time"]:
        new["time"] = time_
    if alerts != t["alerts"]:
        new["alerts"] = json.dumps(alerts)
    if not new:
        return get_task(ctx, t["id"]) if tags_changed else t
    now = _now()
    new["updated_at"] = now
    before = {k: t[k] for k in SCHEDULE_FIELDS}
    after = dict(before)
    for k in SCHEDULE_FIELDS:
        if k in new:
            after[k] = _j(new[k], None) if k in ("alerts", "repeat") else new[k]
    if after != before:
        new["scheduled_at"] = now
    if "list_id" in new and new["list_id"] != t["list_id"]:
        new["position"] = ctx.db.execute("SELECT COALESCE(MIN(position), 0) FROM tasks WHERE list_id = ?", (new["list_id"],)).fetchone()[0] - 1
    with ctx.db:
        ctx.db.execute(f"UPDATE tasks SET {', '.join(f'{k} = ?' for k in new)} WHERE id = ?", (*new.values(), t["id"]))
    return get_task(ctx, t["id"])


def complete(ctx, task_id) -> dict:
    """Tick a task off. A repeat with a next occurrence stays open, moves to that day and has its steps unticked;
    otherwise it is done. Every completion goes to the log. Returns ``{"task", "next", "undo"}``."""
    t = writable_task(ctx, task_id)
    if t["done"]:
        return {"task": t, "next": None, "undo": None}
    snap = _snapshot_tasks(ctx, [t["id"]])
    now = _now()
    day = today(ctx).isoformat()
    nxt = recur.next_due(t["repeat"], t["due"], day) if t["repeat"] else None
    with ctx.db:
        cur = ctx.db.execute("INSERT INTO log(task_id, list_id, title, user_id, at, due, repeat) VALUES (?,?,?,?,?,?,?)",
                             (t["id"], t["list_id"], t["title"], ctx.user.id, now, t["due"], 1 if t["repeat"] else 0))
        snap["log_delete"] = [cur.lastrowid]
        if nxt:
            ctx.db.execute("UPDATE tasks SET due = ?, updated_at = ?, scheduled_at = ? WHERE id = ?", (nxt, now, now, t["id"]))
            ctx.db.execute("UPDATE steps SET done = 0 WHERE task_id = ?", (t["id"],))
        else:
            ctx.db.execute("UPDATE tasks SET done = 1, done_at = ?, done_by = ?, updated_at = ? WHERE id = ?",
                           (now, ctx.user.id, now, t["id"]))
    return {"task": get_task(ctx, t["id"]), "next": nxt, "undo": _save_undo(ctx, snap)}


def reopen(ctx, task_id) -> dict:
    """Untick a done task: open again, its last log entry removed."""
    t = writable_task(ctx, task_id)
    if not t["done"]:
        return {"task": t, "undo": None}
    snap = _snapshot_tasks(ctx, [t["id"]])
    last = ctx.db.execute("SELECT * FROM log WHERE task_id = ? ORDER BY at DESC, id DESC LIMIT 1", (t["id"],)).fetchone()
    now = _now()
    with ctx.db:
        if last:
            snap["log_restore"] = [dict(last)]
            ctx.db.execute("DELETE FROM log WHERE id = ?", (last["id"],))
        ctx.db.execute("UPDATE tasks SET done = 0, done_at = NULL, done_by = NULL, updated_at = ?, scheduled_at = ? WHERE id = ?",
                       (now, now, t["id"]))
    return {"task": get_task(ctx, t["id"]), "undo": _save_undo(ctx, snap)}


def move(ctx, task_ids, day) -> dict:
    """Give tasks another day (one undo for all). ``day``: a date, or None for "no date"."""
    day = _iso_day(day)
    found = [writable_task(ctx, i) for i in task_ids]
    snap = _snapshot_tasks(ctx, [t["id"] for t in found])
    now = _now()
    with ctx.db:
        for t in found:
            if day:
                ctx.db.execute("UPDATE tasks SET due = ?, updated_at = ?, scheduled_at = ? WHERE id = ?", (day, now, now, t["id"]))
            else:
                ctx.db.execute("UPDATE tasks SET due = NULL, time = NULL, alerts = '[]', repeat = NULL, updated_at = ?, "
                               "scheduled_at = ? WHERE id = ?", (now, now, t["id"]))
    return {"count": len(found), "undo": _save_undo(ctx, snap)}


def delete_tasks(ctx, task_ids) -> dict:
    found = [writable_task(ctx, i) for i in task_ids]
    snap = _snapshot_tasks(ctx, [t["id"] for t in found])
    with ctx.db:
        for t in found:
            ctx.db.execute("DELETE FROM tasks WHERE id = ?", (t["id"],))
    return {"tasks": found, "undo": _save_undo(ctx, snap)}


def clear_completed(ctx, list_id) -> dict:
    lst = writable_list(ctx, list_id)
    ids = [r[0] for r in ctx.db.execute("SELECT id FROM tasks WHERE list_id = ? AND done = 1", (lst["id"],))]
    return {"count": len(ids), **delete_tasks(ctx, ids)}


def reorder_tasks(ctx, list_id, ids):
    lst = writable_list(ctx, list_id)
    with ctx.db:
        for pos, raw in enumerate(ids or []):
            try:
                tid = int(raw)
            except (TypeError, ValueError):
                continue
            ctx.db.execute("UPDATE tasks SET position = ? WHERE id = ? AND list_id = ?", (pos, tid, lst["id"]))


# --- Steps -------------------------------------------------------------------------------------------------------------------

def add_step(ctx, task_id, title) -> dict:
    t = writable_task(ctx, task_id)
    title = (title or "").strip()[:300]
    if not title:
        raise ValueError("title")
    count, top = ctx.db.execute("SELECT COUNT(*), COALESCE(MAX(position), 0) FROM steps WHERE task_id = ?", (t["id"],)).fetchone()
    if count >= 100:
        raise ValueError("too many steps")
    with ctx.db:
        cur = ctx.db.execute("INSERT INTO steps(task_id, title, done, position) VALUES (?,?,0,?)", (t["id"], title, top + 1))
        ctx.db.execute("UPDATE tasks SET updated_at = ? WHERE id = ?", (_now(), t["id"]))
    return {"id": cur.lastrowid, "title": title}


def _step(ctx, task_id, step_id):
    t = writable_task(ctx, task_id)
    row = ctx.db.execute("SELECT * FROM steps WHERE id = ? AND task_id = ?", (int(step_id), t["id"])).fetchone()
    if row is None:
        raise NotFound()
    return t, dict(row)


def update_step(ctx, task_id, step_id, title=None, done=None) -> dict:
    t, s = _step(ctx, task_id, step_id)
    new_title = (title or "").strip()[:300] if title is not None else s["title"]
    new_done = (1 if done else 0) if done is not None else s["done"]
    with ctx.db:
        ctx.db.execute("UPDATE steps SET title = ?, done = ? WHERE id = ?", (new_title or s["title"], new_done, s["id"]))
        ctx.db.execute("UPDATE tasks SET updated_at = ? WHERE id = ?", (_now(), t["id"]))
    return {"id": s["id"], "title": new_title or s["title"], "done": bool(new_done)}


def delete_step(ctx, task_id, step_id) -> dict:
    t, s = _step(ctx, task_id, step_id)
    snap = _snapshot_tasks(ctx, [t["id"]])
    with ctx.db:
        ctx.db.execute("DELETE FROM steps WHERE id = ?", (s["id"],))
    return {"step": s, "undo": _save_undo(ctx, snap)}


def reorder_steps(ctx, task_id, ids):
    t = writable_task(ctx, task_id)
    with ctx.db:
        for pos, raw in enumerate(ids or []):
            ctx.db.execute("UPDATE steps SET position = ? WHERE id = ? AND task_id = ?", (pos, int(raw), t["id"]))


# --- Log (completions) -------------------------------------------------------------------------------------------------------

def log_since(ctx, since_ts) -> list[dict]:
    """Completions in visible lists since a time, newest first."""
    ids = visible_list_ids(ctx)
    if not ids:
        return []
    rows = ctx.db.execute(f"SELECT g.*, l.name AS list_name, l.emoji AS list_emoji, l.color AS list_color, l.is_inbox AS list_inbox, "
                          f"t.done AS task_done, t.id AS task_exists FROM log g JOIN lists l ON l.id = g.list_id "
                          f"LEFT JOIN tasks t ON t.id = g.task_id WHERE g.list_id IN ({','.join('?' * len(ids))}) AND g.at >= ? "
                          f"ORDER BY g.at DESC, g.id DESC LIMIT 500", (*ids, since_ts)).fetchall()
    return [dict(r) for r in rows]


def log_count(ctx) -> int:
    ids = visible_list_ids(ctx)
    if not ids:
        return 0
    return ctx.db.execute(f"SELECT COUNT(*) FROM log WHERE list_id IN ({','.join('?' * len(ids))})", ids).fetchone()[0]


def start_of_day(ctx, day: date | None = None) -> float:
    now = ctx.now()
    d = day or now.date()
    return datetime(d.year, d.month, d.day, tzinfo=now.tzinfo).timestamp()


# --- Search -----------------------------------------------------------------------------------------------------------------

def search(ctx, query, limit=100, tag_id=None, include_done=True) -> list[dict]:
    """Keyword search (decision 10) in titles, notes and tag names of visible tasks: every word must match (case and
    accents do not matter, a leading ``#`` is a tag word); open first. ``tag_id``: only the tasks carrying that tag
    of the person (then the query may be empty)."""
    words = [w.lstrip("#") for w in fold(query or "").split()][:8]
    words = [w for w in words if w]
    if not words and not tag_id:
        return []
    ctx.db.create_function("tfold", 1, lambda v: fold(v or ""), deterministic=True)
    where, params = [], {}
    tags = ctx.tags() if words else []
    for i, w in enumerate(words):
        params[f"w{i}"] = "%" + w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        tag_ids = [tg.id for tg in tags if w in fold(tg.name)]
        tag_sql = (" OR EXISTS (SELECT 1 FROM task_tags g WHERE g.task_id = t.id AND g.user_id = :uid AND g.tag_id IN (" +
                   ",".join(str(int(x)) for x in tag_ids) + "))") if tag_ids else ""
        where.append(f"(tfold(t.title) LIKE :w{i} ESCAPE '\\' OR tfold(t.notes) LIKE :w{i} ESCAPE '\\'{tag_sql})")
    if tag_id:
        where.append("EXISTS (SELECT 1 FROM task_tags g WHERE g.task_id = t.id AND g.user_id = :uid AND g.tag_id = :tag)")
        params["tag"] = int(tag_id)
    if not include_done:
        where.append("t.done = 0")
    return tasks(ctx, " AND ".join(where), params, order="t.done, t.due IS NULL, t.due, t.position", limit=limit)


def find_tag(ctx, name):
    """The person's tag called ``name`` (case, accents, a leading ``#`` and a final plural "s" do not matter), or
    None. For the assistant's ``tag`` filter."""
    want = fold(str(name or "")).strip().lstrip("#").strip()
    if not want:
        return None
    mine = ctx.tags()
    for shape in (lambda x: x, lambda x: x.rstrip("s")):
        hit = next((tg for tg in mine if shape(fold(tg.name).strip()) == shape(want)), None)
        if hit is not None:
            return hit
    return None


# --- Tags (the core's tags, personal to each account, decision 13) ------------------------------------------------------

def resolve_tags(ctx, names=None, ids=None) -> list[int]:
    """Tag ids of this person from tag ids (theirs only) and names (created in the core when missing)."""
    mine = {tg.id for tg in ctx.tags()}
    out = []
    for raw in ids or []:
        try:
            tid = int(raw)
        except (TypeError, ValueError):
            continue
        if tid in mine and tid not in out:
            out.append(tid)
    for name in clean_tags(names if isinstance(names, (list, tuple)) else
                           [x for x in str(names or "").replace("#", " ").replace(",", " ").split() if x]):
        tid = ctx.tag_create(name).id
        if tid not in out:
            out.append(tid)
    return out[:MAX_TAGS]


def _set_tags(ctx, task_id, tag_ids):
    with ctx.db:
        ctx.db.execute("DELETE FROM task_tags WHERE task_id = ? AND user_id = ?", (task_id, ctx.user.id))
        ctx.db.executemany("INSERT OR IGNORE INTO task_tags(task_id, user_id, tag_id) VALUES (?,?,?)",
                           [(task_id, ctx.user.id, t) for t in tag_ids])


def _decorate_tags(ctx, found):
    """``tag_ids``, ``tag_items`` (id, name, tone) and ``tags`` (names) of this person on each task."""
    if not found:
        return
    ids = [t["id"] for t in found]
    by_task: dict[int, list[int]] = {}
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        for r in ctx.db.execute(f"SELECT task_id, tag_id FROM task_tags WHERE user_id = ? AND task_id IN ({','.join('?' * len(part))})",
                                (ctx.user.id, *part)):
            by_task.setdefault(r[0], []).append(r[1])
    tags = {tg.id: tg for tg in ctx.tags()} if by_task else {}
    for t in found:
        items = sorted((tags[x] for x in by_task.get(t["id"], []) if x in tags), key=lambda tg: tg.name.lower())
        t["tag_ids"] = [tg.id for tg in items]
        t["tag_items"] = [{"id": tg.id, "name": tg.name, "tone": tg.tone} for tg in items]
        t["tags"] = [tg.name for tg in items]


def tag_counts(ctx) -> dict[int, int]:
    rows = ctx.db.execute(f"SELECT g.tag_id, COUNT(*) FROM task_tags g JOIN tasks t ON t.id = g.task_id JOIN lists l ON l.id = t.list_id "
                          f"WHERE g.user_id = :uid AND t.done = 0 AND {_VISIBLE} GROUP BY g.tag_id", {"uid": ctx.user.id})
    return {r[0]: r[1] for r in rows}


def migrate_tags(ctx):
    """The text tags of tasks 1.2 (``tasks.tags``) become this person's core tags, once per person, for every task they
    can see. Shared lists' members each get the tags as their own, as everybody saw them before."""
    uid = ctx.user.id
    if ctx.db.execute("SELECT 1 FROM tag_migration WHERE user_id = ?", (uid,)).fetchone():
        return
    rows = ctx.db.execute(f"SELECT t.id, t.tags FROM tasks t JOIN lists l ON l.id = t.list_id WHERE {_VISIBLE} "
                          f"AND t.tags NOT IN ('', '[]')", {"uid": uid}).fetchall()
    made: dict[str, int] = {}
    pairs = []
    for r in rows:
        for name in clean_tags(_j(r["tags"], [])):
            key = name.lower()
            if key not in made:
                made[key] = ctx.tag_create(name).id
            pairs.append((r["id"], uid, made[key]))
    with ctx.db:
        ctx.db.executemany("INSERT OR IGNORE INTO task_tags(task_id, user_id, tag_id) VALUES (?,?,?)", pairs)
        ctx.db.execute("INSERT OR IGNORE INTO tag_migration(user_id, done_at) VALUES (?, ?)", (uid, _now()))


# --- Undo ----------------------------------------------------------------------------------------------------------------------

def _snapshot_tasks(ctx, ids) -> dict:
    ids = list(ids)
    if not ids:
        return {"tasks": [], "steps": []}
    marks = ",".join("?" * len(ids))
    return {"tasks": [dict(r) for r in ctx.db.execute(f"SELECT * FROM tasks WHERE id IN ({marks})", ids)],
            "steps": [dict(r) for r in ctx.db.execute(f"SELECT * FROM steps WHERE task_id IN ({marks})", ids)],
            "task_tags": [dict(r) for r in ctx.db.execute(f"SELECT * FROM task_tags WHERE task_id IN ({marks})", ids)]}


def _save_undo(ctx, snap) -> str:
    token = secrets.token_urlsafe(12)
    now = _now()
    with ctx.db:
        ctx.db.execute("INSERT INTO undo(token, user_id, created_at, data) VALUES (?,?,?,?)",
                       (token, ctx.user.id, now, json.dumps(snap)))
        ctx.db.execute("DELETE FROM undo WHERE created_at < ? OR (user_id = ? AND token NOT IN "
                       "(SELECT token FROM undo WHERE user_id = ? ORDER BY created_at DESC LIMIT ?))",
                       (now - UNDO_TTL, ctx.user.id, ctx.user.id, UNDO_KEEP))
    return token


def _insert(ctx, table, row):
    cols = list(row)
    ctx.db.execute(f"INSERT OR REPLACE INTO {table}({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", [row[c] for c in cols])


def undo(ctx, token) -> bool:
    """Put back what an action changed (only its author can, once). Lists come back before their tasks; tasks the
    person can no longer see or change are left alone."""
    row = ctx.db.execute("SELECT data FROM undo WHERE token = ? AND user_id = ?", (str(token), ctx.user.id)).fetchone()
    if row is None:
        raise NotFound()
    snap = json.loads(row["data"])
    with ctx.db:
        for lst in snap.get("lists", []):
            _insert(ctx, "lists", lst)
        for m in snap.get("members", []):
            _insert(ctx, "list_members", m)
    visible = {lst["id"] for lst in lists(ctx) if lst["can_edit"]}      # a read-only member changes nothing, even by undo
    with ctx.db:
        for t in snap.get("tasks", []):
            if t["list_id"] not in visible:
                continue
            ctx.db.execute("DELETE FROM steps WHERE task_id = ?", (t["id"],))
            _insert(ctx, "tasks", t)
        kept = {t["id"] for t in snap.get("tasks", []) if t["list_id"] in visible}
        for s in snap.get("steps", []):
            if s["task_id"] in kept:
                _insert(ctx, "steps", s)
        for g in snap.get("task_tags", []):
            if g["task_id"] in kept:
                _insert(ctx, "task_tags", g)
        for lid in snap.get("log_delete", []):
            ctx.db.execute("DELETE FROM log WHERE id = ?", (lid,))
        for g in snap.get("log_restore", []):
            _insert(ctx, "log", g)
        ctx.db.execute("DELETE FROM undo WHERE token = ?", (str(token),))
    return True


# --- Reminders -------------------------------------------------------------------------------------------------------------

def moment(t, default_time, tz) -> datetime | None:
    if not t["due"]:
        return None
    d = date.fromisoformat(t["due"])
    h, m = (int(x) for x in (t["time"] or default_time or "09:00").split(":"))
    return datetime(d.year, d.month, d.day, h, m, tzinfo=tz)


def due_reminders(ctx, start: datetime, end: datetime) -> list[tuple[dict, int, datetime]]:
    """``(task, minutes before, when)`` for the alerts of visible open tasks falling in [start, end]. An alert that was
    already in the past when the task was last scheduled is never sent (setting a past time does not ring at once)."""
    p = prefs(ctx)
    tz = ctx.now().tzinfo
    lo = (start.astimezone(tz).date() - timedelta(days=1)).isoformat()
    hi = (end.astimezone(tz).date() + timedelta(days=8)).isoformat()
    out = []
    for t in tasks(ctx, "t.done = 0 AND t.due IS NOT NULL AND t.due BETWEEN :lo AND :hi AND t.alerts != '[]'", {"lo": lo, "hi": hi}):
        m = moment(t, p["default_time"], tz)
        for mins in t["alerts"]:
            at = m - timedelta(minutes=mins)
            if start <= at <= end and at.timestamp() >= t["scheduled_at"] - 1:
                out.append((t, mins, at))
    out.sort(key=lambda item: item[2])
    return out
