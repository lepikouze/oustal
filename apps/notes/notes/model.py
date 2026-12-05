"""The data of Notes and who may see it.

Every read and write goes through this module, with the AppContext of the person acting. A note is visible to its
owner and to the accounts it is shared with (``note_members``); a note in the Trash only to its owner, read-only.
Anything else answers :class:`NotFound`, exactly like a missing note (the reference answers 404, never 403, so a
note's existence never leaks). Pages, API, search, Today, recents, palette commands and AI actions all call these
functions, so access is checked in one place.

Only the owner shares, deletes, restores and empties. A member reads only (``role = 'read'``: no change of the note,
its list or its pictures) or reads and writes (``'write'``, the default: title, text, list, colour, pictures), and can
leave. Pinning, archiving, the manual order, "seen", labels and reminders are personal (one row per person), so a
read-only member keeps them.
"""
from __future__ import annotations

import calendar
import json
import re
import time
import unicodedata
import uuid
from datetime import date, datetime, timedelta

from . import body as body_mod

KINDS = ("text", "list")
COLORS = ["default", "coral", "peach", "sand", "mint", "sage", "fog", "storm", "dusk", "blossom", "clay", "chalk"]
MAX_TITLE = 300
MAX_ITEMS = 1000
MAX_ITEM_TEXT = 1000
MAX_MEMBERS = 50
MAX_LABELS = 50
PREVIEW_ITEMS = 8
TRASH_DAYS = 30
ROLES = ("read", "write")
REPEATS = ("daily", "weekly", "monthly", "yearly")
ALL_DAY_TIME = "09:00"
DEFAULT_PREFS = {"view": "grid"}
ID = re.compile(r"^[0-9a-fA-F-]{8,40}$")


class NotFound(Exception):
    """The note does not exist or this person may not see it (both look the same from outside)."""


class Forbidden(Exception):
    """The person sees the note but may not do that (a member deleting it, anyone editing a note in the Trash)."""


class Stale(Exception):
    """The note changed elsewhere since the editor loaded it (title or text): carries the current note."""

    def __init__(self, note):
        super().__init__("stale")
        self.note = note


# --- Small helpers -----------------------------------------------------------------------------------------------------

def _now() -> float:
    return time.time()


def new_id() -> str:
    return str(uuid.uuid4())


def clean_id(value, allow_none=False):
    if value in (None, "") and allow_none:
        return None
    value = str(value or "").strip()
    if not ID.match(value):
        raise ValueError("bad id")
    return value.lower()


def norm(text) -> str:
    """Lower case without accents, for keyword search and matching names."""
    text = unicodedata.normalize("NFKD", str(text or "").lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def _like(word: str) -> str:
    return "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def display_title(n, untitled="") -> str:
    """The title, else the first non-empty line of the text (80 characters), else ``untitled``."""
    if (n.get("title") or "").strip():
        return n["title"].strip()
    for line in (n.get("body_text") or "").split("\n"):
        if line.strip():
            return line.strip()[:80]
    if n.get("kind") == "list" and n.get("first_item"):
        return n["first_item"][:80]
    return untitled


def _clean_title(value) -> str:
    return " ".join(str(value or "").replace("\r", " ").replace("\n", " ").split(" "))[:MAX_TITLE].strip()


def _clean_color(value) -> str:
    value = str(value or "default").strip().lower()
    if value not in COLORS:
        raise ValueError("bad colour")
    return value


def _clean_item_text(value) -> str:
    return str(value or "").replace("\r", "")[:MAX_ITEM_TEXT]


# --- Preferences -------------------------------------------------------------------------------------------------------

def prefs(ctx) -> dict:
    row = ctx.db.execute("SELECT data FROM prefs WHERE user_id = ?", (ctx.user.id,)).fetchone()
    out = dict(DEFAULT_PREFS)
    try:
        out.update({k: v for k, v in json.loads(row["data"] if row else "{}").items() if k in DEFAULT_PREFS})
    except ValueError:
        pass
    return out


def save_prefs(ctx, **changes) -> dict:
    current = prefs(ctx)
    if "view" in changes:
        if changes["view"] not in ("grid", "list"):
            raise ValueError("bad view")
        current["view"] = changes["view"]
    with ctx.db:
        ctx.db.execute("INSERT INTO prefs(user_id, data) VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET data = excluded.data",
                       (ctx.user.id, json.dumps(current)))
    return current


# --- Access -------------------------------------------------------------------------------------------------------------

VISIBLE = "(n.owner_id = :me OR EXISTS (SELECT 1 FROM note_members m WHERE m.note_id = n.id AND m.user_id = :me))"


def _row(ctx, note_id):
    try:
        note_id = clean_id(note_id)
    except ValueError:
        raise NotFound(note_id)
    row = ctx.db.execute(
        f"SELECT n.*, s.pinned AS s_pinned, s.archived_at AS s_archived, s.position AS s_position, s.seen_seq AS s_seen, "
        f"(SELECT role FROM note_members r WHERE r.note_id = n.id AND r.user_id = :me) AS my_role "
        f"FROM notes n LEFT JOIN note_user_state s ON s.note_id = n.id AND s.user_id = :me "
        f"WHERE n.id = :id AND {VISIBLE}", {"id": note_id, "me": ctx.user.id}).fetchone()
    if row is None:
        raise NotFound(note_id)
    n = dict(row)
    if n["trashed_at"] is not None and n["owner_id"] != ctx.user.id:
        raise NotFound(note_id)                 # members lose a trashed note at once
    return n


def _decorate(ctx, n):
    n["is_owner"] = n["owner_id"] == ctx.user.id
    n["role"] = "owner" if n["is_owner"] else (n.pop("my_role", None) or "write")
    n.pop("my_role", None)
    n["can_edit"] = n["role"] in ("owner", "write")
    n["trashed"] = n["trashed_at"] is not None
    n["pinned"] = bool(n.pop("s_pinned", 0) or 0)
    n["archived"] = n.pop("s_archived", None) is not None
    pos = n.pop("s_position", None)
    n["position"] = pos if pos is not None else -n["created_at"]
    n["seen_seq"] = n.pop("s_seen", 0) or 0
    return n


def get_note(ctx, note_id) -> dict:
    """A note this person can see (a trashed one only for its owner), with their own state."""
    return _decorate(ctx, _row(ctx, note_id))


def _editable(ctx, note_id) -> dict:
    """A note this person may change: not in the Trash, and theirs or shared with them to read and write."""
    n = get_note(ctx, note_id)
    if n["trashed"]:
        raise Forbidden("in the trash")
    if not n["can_edit"]:
        raise Forbidden("read only")
    return n


def member_roles(ctx, note_id) -> dict[int, str]:
    return {r[0]: r[1] for r in ctx.db.execute("SELECT user_id, role FROM note_members WHERE note_id = ?", (note_id,))}


def members(ctx, note_id) -> list[int]:
    return [r[0] for r in ctx.db.execute("SELECT user_id FROM note_members WHERE note_id = ? ORDER BY added_at, user_id",
                                         (note_id,)).fetchall()]


def _touch(ctx, note_id, text=False, fields=None):
    """Record a change: change_seq always (the "made changes" dot), revision for title / text / kind."""
    sets, args = ["change_seq = change_seq + 1", "updated_at = ?", "edited_by = ?"], [_now(), ctx.user.id]
    if text:
        sets.append("revision = revision + 1")
    for key, value in (fields or {}).items():
        sets.append(f"{key} = ?")
        args.append(value)
    ctx.db.execute(f"UPDATE notes SET {', '.join(sets)} WHERE id = ?", (*args, note_id))
    seq = ctx.db.execute("SELECT change_seq FROM notes WHERE id = ?", (note_id,)).fetchone()[0]
    _state(ctx, note_id, seen_seq=seq)          # my own change is not "new" to me


def _state(ctx, note_id, user_id=None, **fields):
    uid = user_id if user_id is not None else ctx.user.id
    row = ctx.db.execute("SELECT 1 FROM note_user_state WHERE note_id = ? AND user_id = ?", (note_id, uid)).fetchone()
    if row is None:
        created = ctx.db.execute("SELECT created_at FROM notes WHERE id = ?", (note_id,)).fetchone()
        ctx.db.execute("INSERT INTO note_user_state(note_id, user_id, position) VALUES (?,?,?)",
                       (note_id, uid, -(created[0] if created else _now())))
    if fields:
        cols = ", ".join(f"{k} = ?" for k in fields)
        ctx.db.execute(f"UPDATE note_user_state SET {cols} WHERE note_id = ? AND user_id = ?", (*fields.values(), note_id, uid))


# --- Notes ------------------------------------------------------------------------------------------------------------------

def create_note(ctx, note_id=None, kind="text", title="", body="", text=None, items=(), color="default", pinned=False,
                archived=False, labels=(), share=(), source="web", roles=None) -> dict:
    """A new note at the top of the person's order. ``note_id`` comes from the browser (a replayed creation returns
    the same note instead of a copy). ``body`` is HTML (cleaned), ``text`` plain text (one paragraph per line)."""
    nid = clean_id(note_id) if note_id else new_id()
    existing = ctx.db.execute("SELECT owner_id FROM notes WHERE id = ?", (nid,)).fetchone()
    if existing is not None:
        if existing[0] != ctx.user.id:
            raise ValueError("bad id")
        return get_note(ctx, nid)
    if kind not in KINDS:
        raise ValueError("bad kind")
    html, plain = body_mod.from_text(text) if text is not None else body_mod.clean(body)
    if kind == "list":
        html, plain = "", ""
    now = _now()
    with ctx.db:
        ctx.db.execute("INSERT INTO notes(id, owner_id, kind, title, body_html, body_text, color, source, created_at, updated_at, edited_by) "
                       "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (nid, ctx.user.id, kind, _clean_title(title), html, plain, _clean_color(color), str(source)[:20], now, now, ctx.user.id))
        ctx.db.execute("INSERT INTO note_user_state(note_id, user_id, pinned, archived_at, position, seen_seq) VALUES (?,?,?,?,?,1)",
                       (nid, ctx.user.id, int(bool(pinned) and not archived), now if archived else None, -now))
        if kind == "list":
            _insert_items(ctx, nid, items)
    if labels:
        set_labels(ctx, nid, labels)
    if share:
        add_members(ctx, nid, share, roles)
    return get_note(ctx, nid)


def _insert_items(ctx, nid, items):
    """Items of a new list: dicts (id, text, checked, parent_id or indent) or strings."""
    now = _now()
    last_top = None
    count = 0
    for i, raw in enumerate(items or []):
        if count >= MAX_ITEMS:
            break
        item = raw if isinstance(raw, dict) else {"text": str(raw)}
        text = _clean_item_text(item.get("text"))
        if not text.strip() and not item.get("keep_empty"):
            continue
        iid = clean_id(item["id"]) if item.get("id") else new_id()
        parent = None
        if item.get("indent") or item.get("parent_id"):
            parent = last_top
        checked = bool(item.get("checked"))
        ctx.db.execute("INSERT INTO note_items(id, note_id, parent_id, text, checked, checked_at, checked_by, position, created_by, created_at, updated_at) "
                       "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (iid, nid, parent, text, int(checked), now if checked else None, ctx.user.id if checked else None,
                        float(i + 1), ctx.user.id, now, now))
        if parent is None:
            last_top = iid
        count += 1


def update_note(ctx, note_id, base_revision=None, **fields) -> dict:
    """Change title, body (HTML), color, ticked_open. A title or body change made from an older revision than the
    current one raises :class:`Stale` (someone else — or another tab — saved in between): the editor shows the
    note as it is now and lets the person reload or keep their version (simple conflict protection, no merge)."""
    n = _editable(ctx, note_id)
    text_change = "title" in fields or "body" in fields
    if text_change and base_revision not in (None, "") and int(base_revision) != n["revision"]:
        raise Stale(n)
    sets = {}
    if "title" in fields:
        sets["title"] = _clean_title(fields["title"])
    if "body" in fields:
        if n["kind"] == "list":
            raise ValueError("a list has no text")
        sets["body_html"], sets["body_text"] = body_mod.clean(fields["body"])
    if "color" in fields:
        sets["color"] = _clean_color(fields["color"])
    if "ticked_open" in fields:
        sets["ticked_open"] = int(bool(fields["ticked_open"]))
    if not sets:
        return n
    changed_text = any(sets.get(k) != n.get(k) for k in ("title", "body_html") if k in sets)
    with ctx.db:
        _touch(ctx, n["id"], text=changed_text, fields=sets)
    return get_note(ctx, n["id"])


def set_kind(ctx, note_id, kind) -> dict:
    """Show checkboxes (text → list: each non-empty line becomes an item, the text is emptied) or hide them (list →
    text: items become lines, sub-items indented by two spaces, ticked ones too — nothing is lost)."""
    n = _editable(ctx, note_id)
    if kind not in KINDS:
        raise ValueError("bad kind")
    if kind == n["kind"]:
        return n
    with ctx.db:
        if kind == "list":
            _insert_items(ctx, n["id"], [{"text": line} for line in body_mod.lines(n["body_text"])])
            _touch(ctx, n["id"], text=True, fields={"kind": "list", "body_html": "", "body_text": ""})
        else:
            lines_ = []
            for it in ordered_items(ctx, n["id"]):
                lines_.append(("  " if it["parent_id"] else "") + it["text"])
            html, plain = body_mod.from_text("\n".join(lines_))
            ctx.db.execute("DELETE FROM note_items WHERE note_id = ?", (n["id"],))
            _touch(ctx, n["id"], text=True, fields={"kind": "text", "body_html": html, "body_text": plain})
    return get_note(ctx, n["id"])


def seen(ctx, note_id) -> None:
    """The person opened the note: the "made changes" dot goes."""
    n = get_note(ctx, note_id)
    with ctx.db:
        _state(ctx, n["id"], seen_seq=n["change_seq"])


# --- Items -----------------------------------------------------------------------------------------------------------------

def items(ctx, note_id) -> list[dict]:
    return [dict(r) for r in ctx.db.execute("SELECT * FROM note_items WHERE note_id = ? ORDER BY position, created_at, id",
                                            (note_id,)).fetchall()]


def ordered_items(ctx, note_id, rows=None) -> list[dict]:
    """Items in display order: each top-level item followed by its sub-items."""
    rows = rows if rows is not None else items(ctx, note_id)
    tops = [r for r in rows if not r["parent_id"]]
    ids = {r["id"] for r in tops}
    kids = {}
    for r in rows:
        if r["parent_id"]:
            if r["parent_id"] in ids:
                kids.setdefault(r["parent_id"], []).append(r)
            else:
                tops.append({**r, "parent_id": None})       # an orphan shows at the top level
    tops.sort(key=lambda r: (r["position"], r["created_at"]))
    out = []
    for r in tops:
        out.append(r)
        out.extend(kids.get(r["id"], []))
    return out


def _item(ctx, note_id, item_id) -> dict:
    try:
        item_id = clean_id(item_id)
    except ValueError:
        raise NotFound(item_id)
    row = ctx.db.execute("SELECT * FROM note_items WHERE id = ? AND note_id = ?", (item_id, note_id)).fetchone()
    if row is None:
        raise NotFound(item_id)
    return dict(row)


def _list_note(ctx, note_id):
    n = _editable(ctx, note_id)
    if n["kind"] != "list":
        raise ValueError("not a list")
    return n


def add_item(ctx, note_id, text="", item_id=None, after=None, parent_id=None, checked=False) -> dict:
    """A new item, right after ``after`` (an item id) or at the end; under ``parent_id`` (one level only)."""
    n = _list_note(ctx, note_id)
    rows = items(ctx, n["id"])
    if len(rows) >= MAX_ITEMS:
        raise ValueError("too many items")
    iid = clean_id(item_id) if item_id else new_id()
    if ctx.db.execute("SELECT note_id FROM note_items WHERE id = ?", (iid,)).fetchone():
        existing = ctx.db.execute("SELECT * FROM note_items WHERE id = ? AND note_id = ?", (iid, n["id"])).fetchone()
        if existing is None:
            raise ValueError("bad id")
        return dict(existing)                                   # a replayed add
    parent = None
    if parent_id:
        p = _item(ctx, n["id"], parent_id)
        parent = p["parent_id"] or p["id"]
    if after:
        a = _item(ctx, n["id"], after)
        siblings = sorted(r["position"] for r in rows if (r["parent_id"] or None) == parent)
        if parent is not None and a["id"] == parent:
            pos = siblings[0] / 2 if siblings else 1.0         # first sub-item, right under its parent
        else:
            if parent is None and a["parent_id"]:
                a = _item(ctx, n["id"], a["parent_id"])       # after a sub-item at top level: after its parent
            nxt = [p for p in siblings if p > a["position"]]
            pos = (a["position"] + nxt[0]) / 2 if nxt else a["position"] + 1
    else:
        same = [r["position"] for r in rows if (r["parent_id"] or None) == parent]
        pos = (max(same) + 1) if same else 1.0
    now = _now()
    with ctx.db:
        ctx.db.execute("INSERT INTO note_items(id, note_id, parent_id, text, checked, checked_at, checked_by, position, created_by, created_at, updated_at) "
                       "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (iid, n["id"], parent, _clean_item_text(text), int(bool(checked)), now if checked else None,
                        ctx.user.id if checked else None, pos, ctx.user.id, now, now))
        _touch(ctx, n["id"])
    return _item(ctx, n["id"], iid)


def update_item(ctx, note_id, item_id, text=None, checked=None, indent=None) -> dict:
    """Change the text, tick or untick, indent (under the previous top-level item) or outdent."""
    n = _list_note(ctx, note_id)
    it = _item(ctx, n["id"], item_id)
    sets = {}
    if text is not None:
        sets["text"] = _clean_item_text(text)
    if checked is not None:
        sets["checked"] = int(bool(checked))
        sets["checked_at"] = _now() if checked else None
        sets["checked_by"] = ctx.user.id if checked else None
    if indent is not None:
        if indent and not it["parent_id"]:
            if ctx.db.execute("SELECT 1 FROM note_items WHERE parent_id = ?", (it["id"],)).fetchone():
                raise ValueError("an item with sub-items cannot go under another")
            tops = [r for r in ordered_items(ctx, n["id"]) if not r["parent_id"] and r["position"] < it["position"]]
            if tops:
                above = tops[-1]
                kids = [r["position"] for r in items(ctx, n["id"]) if r["parent_id"] == above["id"]]
                sets["parent_id"] = above["id"]
                sets["position"] = (max(kids) + 1) if kids else 1.0
        elif not indent and it["parent_id"]:
            parent = _item(ctx, n["id"], it["parent_id"])
            later = [r["position"] for r in items(ctx, n["id"]) if not r["parent_id"] and r["position"] > parent["position"]]
            sets["parent_id"] = None
            sets["position"] = (parent["position"] + later[0]) / 2 if later else parent["position"] + 1
    if not sets:
        return it
    sets["updated_at"] = _now()
    with ctx.db:
        cols = ", ".join(f"{k} = ?" for k in sets)
        ctx.db.execute(f"UPDATE note_items SET {cols} WHERE id = ?", (*sets.values(), it["id"]))
        _touch(ctx, n["id"])
    return _item(ctx, n["id"], it["id"])


def delete_item(ctx, note_id, item_id) -> dict:
    """Remove an item; its sub-items move up to the top level, in its place."""
    n = _list_note(ctx, note_id)
    it = _item(ctx, n["id"], item_id)
    with ctx.db:
        kids = ctx.db.execute("SELECT id FROM note_items WHERE parent_id = ? ORDER BY position", (it["id"],)).fetchall()
        for i, k in enumerate(kids):
            ctx.db.execute("UPDATE note_items SET parent_id = NULL, position = ? WHERE id = ?", (it["position"] + (i + 1) / (len(kids) + 1), k[0]))
        ctx.db.execute("DELETE FROM note_items WHERE id = ?", (it["id"],))
        _touch(ctx, n["id"])
    return it


def set_items(ctx, note_id, texts) -> dict:
    """Replace the items of a checklist with ``texts``, in that order, all at the top level (another app keeping a list
    up to date: Meals' shopping list). An item whose words stay the same keeps its id and its tick; the others are
    added or removed. Returns {"kept", "added", "removed"}."""
    n = _list_note(ctx, note_id)
    texts = [_clean_item_text(t) for t in (texts or []) if str(t or "").strip()][:MAX_ITEMS]
    pool: dict[str, list] = {}
    for r in ordered_items(ctx, n["id"]):
        pool.setdefault(norm(r["text"]).strip(), []).append(r)
    now = _now()
    kept = added = 0
    with ctx.db:
        for pos, text in enumerate(texts, 1):
            same = pool.get(norm(text).strip())
            if same:
                r = same.pop(0)
                ctx.db.execute("UPDATE note_items SET text = ?, parent_id = NULL, position = ?, updated_at = ? WHERE id = ?",
                               (text, float(pos), now, r["id"]))
                kept += 1
            else:
                ctx.db.execute("INSERT INTO note_items(id, note_id, parent_id, text, checked, position, created_by, created_at, updated_at) "
                               "VALUES (?,?,NULL,?,0,?,?,?,?)", (new_id(), n["id"], text, float(pos), ctx.user.id, now, now))
                added += 1
        gone = [r["id"] for rows in pool.values() for r in rows]
        for iid in gone:
            ctx.db.execute("DELETE FROM note_items WHERE id = ?", (iid,))
        _touch(ctx, n["id"])
    return {"kept": kept, "added": added, "removed": len(gone)}


def reorder_items(ctx, note_id, order) -> None:
    """``order``: [[item_id, parent_id or None], …] in display order (from drag and drop). Unknown ids are ignored."""
    n = _list_note(ctx, note_id)
    known = {r["id"]: r for r in items(ctx, n["id"])}
    pos = 0
    last_top = None
    with ctx.db:
        for entry in order or []:
            iid = str(entry[0] if isinstance(entry, (list, tuple)) else entry).lower()
            want_child = bool(entry[1]) if isinstance(entry, (list, tuple)) and len(entry) > 1 else False
            if iid not in known:
                continue
            pos += 1
            parent = last_top if want_child and last_top and last_top != iid else None
            ctx.db.execute("UPDATE note_items SET position = ?, parent_id = ? WHERE id = ?", (float(pos), parent, iid))
            if parent is None:
                last_top = iid
        _touch(ctx, n["id"])


def bulk_items(ctx, note_id, op) -> int:
    """``untick_all``, ``delete_ticked`` or ``sort`` (A–Z, sub-items stay under their parent). Returns the count."""
    n = _list_note(ctx, note_id)
    rows = items(ctx, n["id"])
    with ctx.db:
        if op == "untick_all":
            count = ctx.db.execute("UPDATE note_items SET checked = 0, checked_at = NULL, checked_by = NULL WHERE note_id = ? AND checked = 1",
                                   (n["id"],)).rowcount
        elif op == "delete_ticked":
            ticked = [r["id"] for r in rows if r["checked"]]
            for iid in ticked:
                ctx.db.execute("UPDATE note_items SET parent_id = NULL WHERE parent_id = ?", (iid,))
                ctx.db.execute("DELETE FROM note_items WHERE id = ?", (iid,))
            count = len(ticked)
        elif op == "sort":
            tops = sorted([r for r in rows if not r["parent_id"]], key=lambda r: norm(r["text"]))
            for i, r in enumerate(tops):
                ctx.db.execute("UPDATE note_items SET position = ? WHERE id = ?", (float(i + 1), r["id"]))
            kids = {}
            for r in rows:
                if r["parent_id"]:
                    kids.setdefault(r["parent_id"], []).append(r)
            for group in kids.values():
                for i, r in enumerate(sorted(group, key=lambda r: norm(r["text"]))):
                    ctx.db.execute("UPDATE note_items SET position = ? WHERE id = ?", (float(i + 1), r["id"]))
            count = len(rows)
        else:
            raise ValueError("bad operation")
        _touch(ctx, n["id"])
    return count


# --- Personal state: pin, archive, order ------------------------------------------------------------------------------------

def set_state(ctx, note_id, pinned=None, archived=None) -> dict:
    """Pin / unpin, archive / unarchive (for this person only). Archiving unpins; pinning an archived note brings it
    back. Returns the state before, for Undo."""
    n = get_note(ctx, note_id)
    if n["trashed"]:
        raise Forbidden("in the trash")
    before = {"pinned": n["pinned"], "archived": n["archived"]}
    fields = {}
    if archived is not None:
        fields["archived_at"] = _now() if archived else None
        if archived:
            fields["pinned"] = 0
    if pinned is not None:
        fields["pinned"] = int(bool(pinned))
        if pinned:
            fields["archived_at"] = None
    if archived is not None and pinned is not None and archived:
        fields["pinned"] = 0
    with ctx.db:
        _state(ctx, n["id"], **fields)
    return before


def reorder(ctx, ids) -> None:
    """The person's manual order: ``ids`` of visible notes, first first (one section at a time). Other notes keep
    their place relative to each other."""
    wanted = []
    for raw in ids or []:
        try:
            wanted.append(get_note(ctx, raw)["id"])
        except NotFound:
            continue
    if not wanted:
        return
    positions = sorted(get_note(ctx, i)["position"] for i in wanted)
    with ctx.db:
        for nid, pos in zip(wanted, positions):
            _state(ctx, nid, position=pos)


# --- Labels (the core's tags, personal) ---------------------------------------------------------------------------------

def my_label_ids(ctx, note_id) -> list[int]:
    return [r[0] for r in ctx.db.execute("SELECT tag_id FROM note_labels WHERE note_id = ? AND user_id = ?",
                                         (note_id, ctx.user.id)).fetchall()]


def set_labels(ctx, note_id, tag_ids) -> list[int]:
    """Replace this person's labels on a note (tag ids of their own; unknown ids are ignored)."""
    n = get_note(ctx, note_id)
    mine = {t.id for t in ctx.tags()}
    ids = []
    for raw in tag_ids or []:
        try:
            tid = int(raw)
        except (TypeError, ValueError):
            continue
        if tid in mine and tid not in ids:
            ids.append(tid)
    ids = ids[:MAX_LABELS]
    with ctx.db:
        ctx.db.execute("DELETE FROM note_labels WHERE note_id = ? AND user_id = ?", (n["id"], ctx.user.id))
        ctx.db.executemany("INSERT INTO note_labels(note_id, user_id, tag_id) VALUES (?,?,?)", [(n["id"], ctx.user.id, t) for t in ids])
    return ids


def label_counts(ctx) -> dict[int, int]:
    """Visible, not trashed notes per label of this person."""
    rows = ctx.db.execute(f"SELECT l.tag_id, COUNT(*) FROM note_labels l JOIN notes n ON n.id = l.note_id "
                          f"WHERE l.user_id = :me AND n.trashed_at IS NULL AND {VISIBLE} GROUP BY l.tag_id",
                          {"me": ctx.user.id}).fetchall()
    return {r[0]: r[1] for r in rows}


def forget_tag(ctx, tag_id) -> None:
    with ctx.db:
        ctx.db.execute("DELETE FROM note_labels WHERE user_id = ? AND tag_id = ?", (ctx.user.id, int(tag_id)))


# --- Sharing -------------------------------------------------------------------------------------------------------------------

def add_members(ctx, note_id, user_ids, roles=None) -> list[int]:
    """Share with other accounts of this Oustal (owner only), each reading only or reading and writing (``roles``:
    ``{user id: "read" | "write"}``, "write" when not given; it also changes the role of current members). Each new
    member is told in their inbox. Returns the ids added."""
    n = _editable(ctx, note_id)
    if not n["is_owner"]:
        raise Forbidden("owner only")
    people = {p.id: p for p in ctx.people()}
    current = set(members(ctx, n["id"]))
    added = []
    for raw in user_ids or []:
        try:
            uid = int(raw)
        except (TypeError, ValueError):
            continue
        if uid in people and uid not in current and uid not in added and uid != ctx.user.id:
            added.append(uid)
    if len(current) + len(added) > MAX_MEMBERS:
        raise ValueError("too many people")
    now = _now()
    roles = {int(k): v for k, v in (roles or {}).items() if str(k).isdigit() and v in ROLES}
    with ctx.db:
        for uid, role in roles.items():
            if uid in current:
                ctx.db.execute("UPDATE note_members SET role = ? WHERE note_id = ? AND user_id = ?", (role, n["id"], uid))
        for uid in added:
            ctx.db.execute("INSERT INTO note_members(note_id, user_id, added_by, added_at, role) VALUES (?,?,?,?,?)",
                           (n["id"], uid, ctx.user.id, now, roles.get(uid, "write")))
            ctx.db.execute("INSERT OR REPLACE INTO note_user_state(note_id, user_id, pinned, archived_at, position, seen_seq) VALUES (?,?,0,NULL,?,?)",
                           (n["id"], uid, -now, n["change_seq"]))
        if added:
            _touch(ctx, n["id"])
    title = display_title(n, ctx.t("notes.untitled"))
    for uid in added:
        try:
            ctx.notify(ctx.t("notes.notify.shared", name=ctx.user.name, title=title), "", f"/n/{n['id']}", user_id=uid)
        except Exception:
            pass
    return added


def _drop_member(ctx, note_id, uid):
    ctx.db.execute("DELETE FROM note_members WHERE note_id = ? AND user_id = ?", (note_id, uid))
    ctx.db.execute("DELETE FROM note_user_state WHERE note_id = ? AND user_id = ?", (note_id, uid))
    ctx.db.execute("DELETE FROM note_labels WHERE note_id = ? AND user_id = ?", (note_id, uid))
    ctx.db.execute("DELETE FROM note_reminders WHERE note_id = ? AND user_id = ?", (note_id, uid))


def remove_member(ctx, note_id, user_id) -> None:
    n = get_note(ctx, note_id)
    if not n["is_owner"]:
        raise Forbidden("owner only")
    with ctx.db:
        _drop_member(ctx, n["id"], int(user_id))
        _touch(ctx, n["id"])


def leave(ctx, note_id) -> dict:
    """A member takes a shared note off their notes (the owner keeps it). The owner cannot leave: they delete."""
    n = get_note(ctx, note_id)
    if n["is_owner"]:
        raise Forbidden("the owner deletes instead")
    with ctx.db:
        _drop_member(ctx, n["id"], ctx.user.id)
    return n


# --- Trash -----------------------------------------------------------------------------------------------------------------------

def trash(ctx, note_id) -> dict:
    """Owner: to the Trash for 30 days (members lose it at once). Member: leave the note. Returns {"note", "left"}."""
    n = get_note(ctx, note_id)
    if not n["is_owner"]:
        return {"note": leave(ctx, note_id), "left": True}
    if n["trashed"]:
        return {"note": n, "left": False}
    with ctx.db:
        ctx.db.execute("UPDATE notes SET trashed_at = ?, trashed_by = ? WHERE id = ?", (_now(), ctx.user.id, n["id"]))
        _state(ctx, n["id"], pinned=0)
    return {"note": n, "left": False}


def restore(ctx, note_id) -> dict:
    n = get_note(ctx, note_id)
    if not n["is_owner"]:
        raise Forbidden("owner only")
    with ctx.db:
        ctx.db.execute("UPDATE notes SET trashed_at = NULL, trashed_by = NULL WHERE id = ?", (n["id"],))
        _state(ctx, n["id"], position=-_now(), archived_at=None)
    return get_note(ctx, n["id"])


def delete_forever(ctx, note_id) -> dict:
    n = get_note(ctx, note_id)
    if not n["is_owner"]:
        raise Forbidden("owner only")
    if not n["trashed"]:
        raise Forbidden("only from the trash")
    with ctx.db:
        ctx.db.execute("DELETE FROM notes WHERE id = ?", (n["id"],))
    return n


def empty_trash(ctx) -> int:
    with ctx.db:
        return ctx.db.execute("DELETE FROM notes WHERE owner_id = ? AND trashed_at IS NOT NULL", (ctx.user.id,)).rowcount


def purge(ctx) -> int:
    """Notes in this person's Trash for more than 30 days go for good (run before each list, no background job)."""
    with ctx.db:
        return ctx.db.execute("DELETE FROM notes WHERE owner_id = ? AND trashed_at IS NOT NULL AND trashed_at < ?",
                              (ctx.user.id, _now() - TRASH_DAYS * 86400)).rowcount


def copy(ctx, note_id) -> dict:
    """A new note of mine with the same words, list, colour and my labels."""
    n = get_note(ctx, note_id)
    its = ordered_items(ctx, n["id"])
    return create_note(ctx, kind=n["kind"], title=n["title"], body=n["body_html"], color=n["color"],
                       items=[{"text": i["text"], "checked": i["checked"], "indent": bool(i["parent_id"])} for i in its],
                       labels=my_label_ids(ctx, n["id"]), source="copy")


# --- Lists of notes ------------------------------------------------------------------------------------------------------------

def notes(ctx, view="home", label=None, query="", kind="", color="", shared=False, limit=1000) -> list[dict]:
    """The notes of a view, in display order. ``view``: home (not archived), archive, trash, label (archived ones
    too, the page splits them), all (everything not trashed). Filters: keywords (every word must match the title,
    text, an item or one of my label names), kind "list", shared only, colour, label."""
    where = [VISIBLE]
    args = {"me": ctx.user.id}
    if view == "trash":
        where = ["n.owner_id = :me", "n.trashed_at IS NOT NULL"]
    else:
        where.append("n.trashed_at IS NULL")
    if view == "home":
        where.append("s.archived_at IS NULL")
    elif view == "archive":
        where.append("s.archived_at IS NOT NULL")
    if label is not None:
        where.append("EXISTS (SELECT 1 FROM note_labels l WHERE l.note_id = n.id AND l.user_id = :me AND l.tag_id = :label)")
        args["label"] = int(label)
    if kind == "list":
        where.append("n.kind = 'list'")
    if shared:
        where.append("(n.owner_id != :me OR EXISTS (SELECT 1 FROM note_members m2 WHERE m2.note_id = n.id))")
    if color:
        where.append("n.color = :color")
        args["color"] = color
    words = [w.lstrip("#") for w in norm(query).split()[:8] if w.lstrip("#")]      # "#recettes" is a label word
    if words:
        tag_names = {t.id: norm(t.name) for t in ctx.tags()}
        for i, w in enumerate(words):
            matching_tags = [tid for tid, name in tag_names.items() if w in name]
            tag_sql = ""
            if matching_tags:
                tag_sql = (" OR EXISTS (SELECT 1 FROM note_labels l2 WHERE l2.note_id = n.id AND l2.user_id = :me AND l2.tag_id IN (" +
                           ",".join(str(int(t)) for t in matching_tags) + "))")
            where.append(f"(nfold(n.title) LIKE :w{i} ESCAPE '\\' OR nfold(n.body_text) LIKE :w{i} ESCAPE '\\' OR "
                         f"EXISTS (SELECT 1 FROM note_items i{i} WHERE i{i}.note_id = n.id AND nfold(i{i}.text) LIKE :w{i} ESCAPE '\\'){tag_sql})")
            args[f"w{i}"] = _like(w)
    ctx.db.create_function("nfold", 1, norm, deterministic=True)
    order = "n.trashed_at DESC" if view == "trash" else "COALESCE(s.pinned, 0) DESC, COALESCE(s.position, -n.created_at), n.id"
    sql = (f"SELECT n.*, s.pinned AS s_pinned, s.archived_at AS s_archived, s.position AS s_position, s.seen_seq AS s_seen, "
           f"(SELECT role FROM note_members r WHERE r.note_id = n.id AND r.user_id = :me) AS my_role "
           f"FROM notes n LEFT JOIN note_user_state s ON s.note_id = n.id AND s.user_id = :me "
           f"WHERE {' AND '.join(where)} ORDER BY {order} LIMIT {int(limit)}")
    return [_decorate(ctx, dict(r)) for r in ctx.db.execute(sql, args).fetchall()]


def search(ctx, query, limit=10, include_archived=True) -> list[dict]:
    """Keyword search (decision 10) in the notes this person can see, outside the Trash; title matches first."""
    words = [w.lstrip("#") for w in norm(query).split() if w.lstrip("#")]
    if not words:
        return []
    found = notes(ctx, "all" if include_archived else "home", query=query)
    found.sort(key=lambda n: (not all(w in norm(n["title"]) for w in words), n["archived"]))
    return found[:limit]


def items_by_note(ctx, ids) -> dict[str, list[dict]]:
    if not ids:
        return {}
    out = {}
    marks = ",".join("?" for _ in ids)
    for r in ctx.db.execute(f"SELECT * FROM note_items WHERE note_id IN ({marks}) ORDER BY position, created_at, id", list(ids)).fetchall():
        out.setdefault(r["note_id"], []).append(dict(r))
    return out


def members_by_note(ctx, ids) -> dict[str, list[int]]:
    if not ids:
        return {}
    out = {}
    marks = ",".join("?" for _ in ids)
    for r in ctx.db.execute(f"SELECT note_id, user_id FROM note_members WHERE note_id IN ({marks}) ORDER BY added_at", list(ids)).fetchall():
        out.setdefault(r[0], []).append(r[1])
    return out


def labels_by_note(ctx, ids) -> dict[str, list[int]]:
    if not ids:
        return {}
    out = {}
    marks = ",".join("?" for _ in ids)
    for r in ctx.db.execute(f"SELECT note_id, tag_id FROM note_labels WHERE user_id = ? AND note_id IN ({marks})",
                            [ctx.user.id, *ids]).fetchall():
        out.setdefault(r[0], []).append(r[1])
    return out


def colors_used(ctx) -> list[str]:
    rows = ctx.db.execute(f"SELECT DISTINCT n.color FROM notes n WHERE n.trashed_at IS NULL AND {VISIBLE}", {"me": ctx.user.id}).fetchall()
    used = {r[0] for r in rows}
    return [c for c in COLORS if c in used and c != "default"]


def has_kind(ctx) -> dict:
    row = ctx.db.execute(
        f"SELECT SUM(n.kind = 'list'), SUM(n.owner_id != :me OR EXISTS (SELECT 1 FROM note_members m2 WHERE m2.note_id = n.id)) "
        f"FROM notes n WHERE n.trashed_at IS NULL AND {VISIBLE}", {"me": ctx.user.id}).fetchone()
    return {"lists": bool(row[0]), "shared": bool(row[1])}


def export(ctx) -> list[dict]:
    """The notes this person owns, with items, members and their own state and labels (``Download``)."""
    tags = {t.id: t.name for t in ctx.tags()}
    out = []
    for n in notes(ctx, "all") + notes(ctx, "trash"):
        if not n["is_owner"]:
            continue
        out.append({"id": n["id"], "kind": n["kind"], "title": n["title"], "text": n["body_text"], "html": n["body_html"],
                    "color": n["color"], "pinned": n["pinned"], "archived": n["archived"], "trashed": n["trashed"],
                    "created_at": n["created_at"], "updated_at": n["updated_at"],
                    "items": [{"text": i["text"], "checked": bool(i["checked"]), "sub": bool(i["parent_id"])} for i in ordered_items(ctx, n["id"])],
                    "labels": [tags[t] for t in my_label_ids(ctx, n["id"]) if t in tags],
                    "shared_with": members(ctx, n["id"]),
                    "images": [{"id": i["id"], "mime": i["mime"], "file": f"images/{n['id']}/{i['id']}.{sniff_ext(i['mime'])}"}
                               for i in images(ctx, n["id"])]})
    return out


# --- Reminders ("Remind me": personal, delivered by the core once per occurrence) --------------------------------------

def _clock(value):
    if value in (None, ""):
        return None
    try:
        h, m = (int(x) for x in str(value).strip().split(":")[:2])
    except ValueError:
        raise ValueError("bad time")
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError("bad time")
    return f"{h:02d}:{m:02d}"


def _add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _step(d: date, repeat: str, base: date, n: int) -> date:
    if repeat == "daily":
        return base + timedelta(days=n)
    if repeat == "weekly":
        return base + timedelta(weeks=n)
    if repeat == "monthly":
        return _add_months(base, n)
    return _add_months(base, 12 * n)                       # yearly (29 Feb → 28 Feb)


def occurrences(r, tz, start: datetime, end: datetime) -> list[datetime]:
    """The moments of a reminder between ``start`` and ``end`` (aware datetimes), in the person's time zone."""
    at = next_moment(r, tz, start)
    if not r["repeat"]:
        return [at] if start <= at <= end else []
    out = []
    while at <= end and len(out) < 50:
        out.append(at)
        at = next_moment(r, tz, at + timedelta(seconds=1))
    return out


def next_moment(r, tz, now: datetime):
    """The next moment of a reminder from ``now`` (a repeat's next occurrence), or its past moment when it does not
    repeat (shown as overdue until removed)."""
    base = date.fromisoformat(r["due"])
    h, m = (int(x) for x in (r["time"] or ALL_DAY_TIME).split(":"))
    first = datetime(base.year, base.month, base.day, h, m, tzinfo=tz)
    if not r["repeat"] or first >= now:
        return first
    approx = {"daily": 1, "weekly": 7, "monthly": 28, "yearly": 365}[r["repeat"]]
    n = max(0, int((now - first).days // approx) - 1)
    for k in range(n, n + 800):
        d = _step(base, r["repeat"], base, k)
        at = datetime(d.year, d.month, d.day, h, m, tzinfo=tz)
        if at >= now:
            return at
    return first


def get_reminder(ctx, note_id):
    row = ctx.db.execute("SELECT * FROM note_reminders WHERE note_id = ? AND user_id = ?", (note_id, ctx.user.id)).fetchone()
    return dict(row) if row else None


def set_reminder(ctx, note_id, due, time_=None, repeat=None) -> dict:
    """This person's reminder on a note they can see (a read-only member too: reminders are personal)."""
    n = get_note(ctx, note_id)
    if n["trashed"]:
        raise Forbidden("in the trash")
    try:
        day = date.fromisoformat(str(due)[:10]).isoformat()
    except (TypeError, ValueError):
        raise ValueError("bad date")
    clock = _clock(time_)
    repeat = repeat if repeat in REPEATS else None
    tz = ctx.now().tzinfo
    r = {"due": day, "time": clock, "repeat": repeat}
    if not repeat and next_moment(r, tz, ctx.now()) < ctx.now() - timedelta(minutes=1):
        raise ValueError("in the past")
    with ctx.db:
        ctx.db.execute("INSERT INTO note_reminders(note_id, user_id, due, time, repeat, created_at) VALUES (?,?,?,?,?,?) "
                       "ON CONFLICT(note_id, user_id) DO UPDATE SET due = excluded.due, time = excluded.time, "
                       "repeat = excluded.repeat, created_at = excluded.created_at", (n["id"], ctx.user.id, day, clock, repeat, _now()))
    return get_reminder(ctx, n["id"])


def remove_reminder(ctx, note_id) -> None:
    n = get_note(ctx, note_id)
    with ctx.db:
        ctx.db.execute("DELETE FROM note_reminders WHERE note_id = ? AND user_id = ?", (n["id"], ctx.user.id))


def my_reminders(ctx) -> list[dict]:
    """This person's reminders on notes they can still see (not in the Trash), with the note."""
    rows = ctx.db.execute(f"SELECT r.*, n.title AS n_title, n.body_text AS n_text, n.kind AS n_kind FROM note_reminders r "
                          f"JOIN notes n ON n.id = r.note_id WHERE r.user_id = :me AND n.trashed_at IS NULL AND {VISIBLE}",
                          {"me": ctx.user.id}).fetchall()
    return [dict(r) for r in rows]


def reminders_by_note(ctx, ids) -> dict[str, dict]:
    ids = list(ids)
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    return {r["note_id"]: dict(r) for r in ctx.db.execute(
        f"SELECT * FROM note_reminders WHERE user_id = ? AND note_id IN ({marks})", (ctx.user.id, *ids)).fetchall()}


# --- Pictures ------------------------------------------------------------------------------------------------------------

MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGES = 20
MAX_PIXELS = 60_000_000


class BadImage(ValueError):
    """Not a picture this app keeps (wrong type, too big, damaged)."""


def sniff(data: bytes):
    """(mime, extension) from the first bytes, or None: JPEG, PNG, GIF and WebP only (SVG never: it can carry script)."""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg", "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png", "png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif", "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    return None


def _size_of(data: bytes, mime: str):
    """(width, height) read from the headers (0, 0 when unknown)."""
    import struct
    try:
        if mime == "image/png":
            return struct.unpack(">II", data[16:24])
        if mime == "image/gif":
            return struct.unpack("<HH", data[6:10])
        if mime == "image/webp":
            chunk = data[12:16]
            if chunk == b"VP8X":
                return 1 + int.from_bytes(data[24:27], "little"), 1 + int.from_bytes(data[27:30], "little")
            if chunk == b"VP8 ":
                w, h = struct.unpack("<HH", data[26:30])
                return w & 0x3FFF, h & 0x3FFF
            if chunk == b"VP8L":
                b = data[21:25]
                return 1 + (((b[1] & 0x3F) << 8) | b[0]), 1 + (((b[3] & 0xF) << 10) | (b[2] << 2) | ((b[1] & 0xC0) >> 6))
        if mime == "image/jpeg":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    return w, h
                if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                    i += 2
                    continue
                i += 2 + struct.unpack(">H", data[i + 2:i + 4])[0]
    except (struct.error, IndexError):
        pass
    return 0, 0


def strip_metadata(data: bytes, mime: str) -> bytes:
    """Drop what a photo says about where and with what it was taken: JPEG APP1 (EXIF / XMP), APP13 and comments;
    PNG text and eXIf chunks; WebP EXIF and XMP chunks. Pixels are untouched. A file that does not parse is refused."""
    import struct
    if mime == "image/jpeg":
        out, i = bytearray(data[:2]), 2
        while i < len(data):
            if data[i] != 0xFF:
                raise BadImage("damaged")
            marker = data[i + 1]
            if marker == 0xDA:                                   # start of scan: the rest is image data
                out += data[i:]
                return bytes(out)
            if marker in (0x01,) or 0xD0 <= marker <= 0xD7:
                out += data[i:i + 2]
                i += 2
                continue
            length = struct.unpack(">H", data[i + 2:i + 4])[0]
            seg = data[i:i + 2 + length]
            if len(seg) < 2 + length:
                raise BadImage("damaged")
            if marker not in (0xE1, 0xED, 0xFE):                 # APP1 (EXIF, XMP), APP13 (IPTC), comments go
                out += seg                                       # keep APP0 (JFIF), APP2 (ICC), APP14 (Adobe), tables…
            i += 2 + length
        raise BadImage("damaged")
    if mime == "image/png":
        out, i = bytearray(data[:8]), 8
        while i + 8 <= len(data):
            length = struct.unpack(">I", data[i:i + 4])[0]
            kind = data[i + 4:i + 8]
            chunk = data[i:i + 12 + length]
            if len(chunk) < 12 + length:
                raise BadImage("damaged")
            if kind not in (b"tEXt", b"iTXt", b"zTXt", b"eXIf", b"tIME"):
                out += chunk
            i += 12 + length
            if kind == b"IEND":
                return bytes(out)
        raise BadImage("damaged")
    if mime == "image/webp":
        out, i = bytearray(), 12
        while i + 8 <= len(data):
            kind = data[i:i + 4]
            length = struct.unpack("<I", data[i + 4:i + 8])[0]
            chunk = data[i:i + 8 + length + (length & 1)]
            if kind == b"VP8X":
                chunk = chunk[:8] + bytes([chunk[8] & ~0x0C]) + chunk[9:]     # no EXIF / XMP flags any more
            if kind not in (b"EXIF", b"XMP "):
                out += chunk
            i += 8 + length + (length & 1)
        return b"RIFF" + struct.pack("<I", len(out) + 4) + b"WEBP" + bytes(out)
    return data


def sniff_ext(mime) -> str:
    return {"image/jpeg": "jpg", "image/png": "png", "image/gif": "gif", "image/webp": "webp"}.get(mime, "bin")


def images(ctx, note_id) -> list[dict]:
    n = get_note(ctx, note_id)
    return [dict(r) for r in ctx.db.execute("SELECT id, note_id, mime, size, width, height, position, added_by, created_at "
                                            "FROM note_images WHERE note_id = ? ORDER BY position, created_at", (n["id"],))]


def images_by_note(ctx, ids) -> dict[str, list[dict]]:
    ids = list(ids)
    out: dict[str, list[dict]] = {}
    if not ids:
        return out
    marks = ",".join("?" * len(ids))
    for r in ctx.db.execute(f"SELECT id, note_id, mime, width, height FROM note_images WHERE note_id IN ({marks}) "
                            f"ORDER BY position, created_at", ids):
        out.setdefault(r["note_id"], []).append(dict(r))
    return out


def add_image(ctx, note_id, data: bytes) -> dict:
    """Keep a picture on a note this person may change: checked by its first bytes (not by its name or the browser's
    type), at most 10 MB and 60 megapixels, metadata dropped."""
    n = _editable(ctx, note_id)
    if not data:
        raise BadImage("empty")
    if len(data) > MAX_IMAGE_BYTES:
        raise BadImage("too big")
    found = sniff(data)
    if not found:
        raise BadImage("not a picture")
    mime = found[0]
    width, height = _size_of(data, mime)
    if width * height > MAX_PIXELS:
        raise BadImage("too many pixels")
    data = strip_metadata(data, mime)
    count, top = ctx.db.execute("SELECT COUNT(*), COALESCE(MAX(position), 0) FROM note_images WHERE note_id = ?", (n["id"],)).fetchone()
    if count >= MAX_IMAGES:
        raise BadImage("too many pictures")
    iid = new_id()
    with ctx.db:
        ctx.db.execute("INSERT INTO note_images(id, note_id, added_by, mime, size, width, height, data, position, created_at) "
                       "VALUES (?,?,?,?,?,?,?,?,?,?)", (iid, n["id"], ctx.user.id, mime, len(data), width, height, data, top + 1, _now()))
        _touch(ctx, n["id"])
    return {"id": iid, "mime": mime, "width": width, "height": height, "size": len(data)}


def image_data(ctx, note_id, image_id):
    """(mime, bytes) of a picture of a note this person can see (the owner sees the Trash too)."""
    n = get_note(ctx, note_id)
    try:
        image_id = clean_id(image_id)
    except ValueError:
        raise NotFound(image_id)
    row = ctx.db.execute("SELECT mime, data FROM note_images WHERE id = ? AND note_id = ?", (image_id, n["id"])).fetchone()
    if row is None:
        raise NotFound(image_id)
    return row["mime"], bytes(row["data"])


def delete_image(ctx, note_id, image_id) -> None:
    n = _editable(ctx, note_id)
    with ctx.db:
        gone = ctx.db.execute("DELETE FROM note_images WHERE id = ? AND note_id = ?", (str(image_id), n["id"])).rowcount
        if not gone:
            raise NotFound(image_id)
        _touch(ctx, n["id"])
