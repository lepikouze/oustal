"""Meals' data, shared by the household: recipes (with their structured ingredients and steps), the menu of each day
(one meal per slot: a recipe or a free text), the shopping list (identical foods merged, sorted by aisle) and the aisle
table. Favourites and the core's tags on a recipe belong to one person. Every change that can be taken back keeps an
undo record (the rows as they were, the rows it created), applied only by the person who made the change."""
from __future__ import annotations

import json
import re
import secrets
import time
from datetime import date, timedelta

from . import aisles as aisles_mod
from . import ingredients as ing_mod

SLOTS = ["breakfast", "lunch", "snack", "dinner"]
DEFAULT_SLOTS = ["lunch", "dinner"]
SLOT_TIMES = {"breakfast": "08:00", "lunch": "12:30", "snack": "16:30", "dinner": "19:30"}
MAX_TITLE = 200
UNDO_HOURS = 24
TRASH_DAYS = 30
NOW = None                    # tests: a fixed timestamp


def ts() -> float:
    return float(NOW) if NOW is not None else time.time()


class NotFound(Exception):
    pass


def db(ctx):
    """The app's connection, with ``fold()`` (lower case without accents) for searches."""
    conn = ctx.db
    if not getattr(ctx, "_meals_fold", False):
        conn.create_function("fold", 1, lambda s: ing_mod.fold(s or ""), deterministic=True)
        try:
            ctx._meals_fold = True
        except AttributeError:
            pass
    return conn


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


def _clean_line(value, n=MAX_TITLE) -> str:
    return " ".join(str(value or "").replace("\r", " ").replace("\n", " ").split())[:n].strip()


# --- Settings (household) ---------------------------------------------------------------------------------------------

def setting(conn, key, default=None):
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def set_setting(conn, key, value):
    with conn:
        conn.execute("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                     (key, json.dumps(value)))


def slots(conn) -> list[str]:
    """The meal slots the household plans, in the day's order (lunch and dinner by default)."""
    chosen = setting(conn, "slots", DEFAULT_SLOTS) or DEFAULT_SLOTS
    out = [s for s in SLOTS if s in chosen]
    return out or list(DEFAULT_SLOTS)


def set_slots(conn, chosen) -> list[str]:
    chosen = [s for s in SLOTS if s in (chosen or [])]
    set_setting(conn, "slots", chosen or list(DEFAULT_SLOTS))
    return slots(conn)


def allow_private(conn) -> bool:
    return bool(setting(conn, "allow_private", False))


# --- Undo ---------------------------------------------------------------------------------------------------------------

_TABLES = {"shopping": "id", "plan": "id", "recipes": "id", "aisle_map": "food_key", "shopping_links": "id"}


def _rows(conn, table, ids):
    key = _TABLES[table]
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    return [dict(r) for r in conn.execute(f"SELECT * FROM {table} WHERE {key} IN ({marks})", list(ids))]


def save_undo(conn, uid, kind, payload) -> str:
    token = secrets.token_urlsafe(12)
    with conn:
        conn.execute("DELETE FROM undo WHERE created_at < ?", (ts() - UNDO_HOURS * 3600,))
        conn.execute("INSERT INTO undo(token, user_id, kind, payload, created_at) VALUES (?, ?, ?, ?, ?)",
                     (token, uid, kind, json.dumps(payload, default=_blob), ts()))
    return token


def _blob(value):
    if isinstance(value, (bytes, bytearray)):
        return {"__hex__": bytes(value).hex()}
    raise TypeError(type(value))


def _unblob(row):
    return {k: (bytes.fromhex(v["__hex__"]) if isinstance(v, dict) and "__hex__" in v else v) for k, v in row.items()}


def apply_undo(conn, uid, token) -> str:
    """Put back what the change of ``token`` did; returns its kind ("" when the token is unknown, expired, used or
    someone else's)."""
    row = conn.execute("SELECT * FROM undo WHERE token = ?", (str(token or ""),)).fetchone()
    if row is None or row["user_id"] != uid or row["created_at"] < ts() - UNDO_HOURS * 3600:
        return ""
    payload = json.loads(row["payload"])
    with conn:
        for op in payload.get("ops", []):
            table = op["table"]
            if table not in _TABLES:
                continue
            key = _TABLES[table]
            for created in op.get("created", []):
                conn.execute(f"DELETE FROM {table} WHERE {key} = ?", (created,))
                if table == "recipes":
                    _forget_recipe(conn, created)
            for before in op.get("before", []):
                before = _unblob(before)
                cols = list(before)
                conn.execute(f"INSERT OR REPLACE INTO {table}({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                             [before[c] for c in cols])
            for extra in op.get("ingredients", []):
                conn.execute("DELETE FROM ingredients WHERE recipe_id = ?", (extra["recipe_id"],))
                for ing in extra["rows"]:
                    cols = list(ing)
                    conn.execute(f"INSERT INTO ingredients({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", [ing[c] for c in cols])
        conn.execute("DELETE FROM undo WHERE token = ?", (token,))
    return row["kind"]


def _forget_recipe(conn, rid):
    conn.execute("DELETE FROM ingredients WHERE recipe_id = ?", (rid,))
    conn.execute("DELETE FROM recipe_tags WHERE recipe_id = ?", (rid,))
    conn.execute("DELETE FROM favourites WHERE recipe_id = ?", (rid,))


# --- Recipes ------------------------------------------------------------------------------------------------------------

def _steps_in(value) -> list[dict]:
    """Steps from a text area (one step per line or paragraph; a line ending with ":" starts a section) or a list."""
    if isinstance(value, list):
        out = []
        for s in value:
            if isinstance(s, dict):
                text = str(s.get("text") or "").strip()
                if text:
                    out.append({"section": _clean_line(s.get("section"), 80), "text": text[:3000]})
            elif str(s or "").strip():
                out.append({"section": "", "text": str(s).strip()[:3000]})
        return out[:100]
    out, section = [], ""
    for line in str(value or "").replace("\r", "").split("\n"):
        line = line.strip()
        if not line:
            continue
        head = ing_mod.is_section(line)
        if head and len(line) <= 60:
            section = head
            continue
        line = re.sub(r"^\s*(?:\d+[.)]|[-•*])\s*", "", line)
        if line:
            out.append({"section": section, "text": line[:3000]})
    return out[:100]


def steps_text(steps) -> str:
    """The steps back as the text area writes them."""
    lines, section = [], ""
    for s in steps:
        if s.get("section") and s["section"] != section:
            section = s["section"]
            lines.append(f"{section} :")
        lines.append(s["text"])
    return "\n".join(lines)


def ingredients_text(ings) -> str:
    lines, section = [], ""
    for i in ings:
        if i.section and i.section != section:
            section = i.section
            lines.append(f"{section} :")
        lines.append(i.original)
    return "\n".join(lines)


def _minutes(value):
    n = _int(value)
    return n if n is not None and 0 < n <= 100000 else None


def _fields(data: dict) -> dict:
    out = {}
    if "title" in data:
        out["title"] = _clean_line(data.get("title")) or "Recette"
    if "description" in data:
        out["description"] = str(data.get("description") or "").strip()[:4000]
    if "servings" in data:
        out["servings"] = _int(data.get("servings"), 4, 1, 100)
    if "yield_text" in data:
        out["yield_text"] = _clean_line(data.get("yield_text"), 80)
    for k in ("prep_min", "cook_min", "total_min"):
        if k in data:
            out[k] = _minutes(data.get(k))
    if "prep_min" in out or "cook_min" in out:
        if not data.get("total_min"):
            total = (out.get("prep_min") or 0) + (out.get("cook_min") or 0)
            out["total_min"] = total or None
    if "steps" in data:
        out["steps"] = json.dumps(_steps_in(data.get("steps")), ensure_ascii=False)
    if "keywords" in data:
        out["keywords"] = _clean_line(data.get("keywords"), 400)
    if "source_url" in data:
        url = str(data.get("source_url") or "").strip()
        out["source_url"] = url[:1000] if re.match(r"^https?://[^\s<>\"']+$", url, re.I) else ""
    if "notes" in data:
        out["notes"] = str(data.get("notes") or "").strip()[:4000]
    if "origin" in data and data.get("origin") in ("manual", "import", "ai", "copy"):
        out["origin"] = data["origin"]
    return out


def _write_ingredients(conn, rid, value):
    ings = value if isinstance(value, list) and value and isinstance(value[0], ing_mod.Ingredient) else ing_mod.parse_lines(value)
    conn.execute("DELETE FROM ingredients WHERE recipe_id = ?", (rid,))
    for pos, i in enumerate(ings[:150]):
        conn.execute("INSERT INTO ingredients(recipe_id, position, section, original, qty, qty2, unit, food, note, food_key, lang) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (rid, pos, i.section[:80], i.original[:300], i.qty, i.qty2, i.unit, i.food[:200], i.note[:200], i.key, i.lang))


def create(conn, uid, data: dict) -> int:
    f = _fields({"title": "", "servings": 4, **data})
    now = ts()
    cols = list(f) + ["created_by", "updated_by", "created_at", "updated_at"]
    vals = list(f.values()) + [uid, uid, now, now]
    with conn:
        cur = conn.execute(f"INSERT INTO recipes({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", vals)
        rid = cur.lastrowid
        _write_ingredients(conn, rid, data.get("ingredients") or "")
        if data.get("photo"):
            conn.execute("UPDATE recipes SET photo = ?, photo_rev = photo_rev + 1 WHERE id = ?", (data["photo"], rid))
    return rid


def update(conn, uid, rid, data: dict):
    get(conn, rid)
    f = _fields(data)
    f["updated_by"], f["updated_at"] = uid, ts()
    with conn:
        conn.execute(f"UPDATE recipes SET {', '.join(k + ' = ?' for k in f)} WHERE id = ?", [*f.values(), rid])
        if "ingredients" in data:
            _write_ingredients(conn, rid, data.get("ingredients") or "")


def set_photo(conn, rid, data: bytes | None):
    get(conn, rid)
    with conn:
        conn.execute("UPDATE recipes SET photo = ?, photo_rev = photo_rev + 1 WHERE id = ?", (data, rid))


def photo(conn, rid) -> bytes | None:
    row = conn.execute("SELECT photo FROM recipes WHERE id = ? AND deleted_at IS NULL", (rid,)).fetchone()
    return row["photo"] if row and row["photo"] else None


def _ingredient_rows(conn, rid) -> list[ing_mod.Ingredient]:
    return [ing_mod.Ingredient(r["original"], r["qty"], r["qty2"], r["unit"], r["food"], r["note"], r["section"], r["food_key"], r["lang"])
            for r in conn.execute("SELECT * FROM ingredients WHERE recipe_id = ? ORDER BY position", (rid,))]


def get(conn, rid, deleted=False) -> dict:
    rid = _int(rid)
    row = conn.execute("SELECT id, title, description, servings, yield_text, prep_min, cook_min, total_min, steps, keywords, "
                       "source_url, notes, origin, photo_rev, photo IS NOT NULL AS has_photo, created_by, updated_by, created_at, "
                       "updated_at, deleted_at FROM recipes WHERE id = ?", (rid,)).fetchone() if rid else None
    if row is None or (row["deleted_at"] is not None and not deleted):
        raise NotFound(rid)
    r = dict(row)
    r["steps"] = json.loads(r["steps"] or "[]")
    r["ingredients"] = _ingredient_rows(conn, rid)
    r["has_photo"] = bool(r["has_photo"])
    return r


def exists(conn, rid) -> bool:
    try:
        get(conn, rid)
        return True
    except NotFound:
        return False


def tag_ids(conn, uid, rid) -> list[int]:
    return [r["tag_id"] for r in conn.execute("SELECT tag_id FROM recipe_tags WHERE recipe_id = ? AND user_id = ?", (rid, uid))]


def set_tags(conn, uid, rid, ids):
    get(conn, rid)
    clean = sorted({int(i) for i in ids if str(i).isdigit()})[:30]
    with conn:
        conn.execute("DELETE FROM recipe_tags WHERE recipe_id = ? AND user_id = ?", (rid, uid))
        for t in clean:
            conn.execute("INSERT OR IGNORE INTO recipe_tags(recipe_id, user_id, tag_id) VALUES (?, ?, ?)", (rid, uid, t))
    return clean


def is_favourite(conn, uid, rid) -> bool:
    return conn.execute("SELECT 1 FROM favourites WHERE recipe_id = ? AND user_id = ?", (rid, uid)).fetchone() is not None


def set_favourite(conn, uid, rid, on: bool) -> bool:
    get(conn, rid)
    with conn:
        if on:
            conn.execute("INSERT OR IGNORE INTO favourites(recipe_id, user_id, created_at) VALUES (?, ?, ?)", (rid, uid, ts()))
        else:
            conn.execute("DELETE FROM favourites WHERE recipe_id = ? AND user_id = ?", (rid, uid))
    return on


def recipes(conn, uid, query="", tag=None, favourites=False, tag_names=None, limit=500) -> list[dict]:
    """The household's recipes, newest first: every word of ``query`` must appear in the title, the description's
    keywords, an ingredient or one of the person's tag names (``tag_names``: id → name); ``tag`` keeps the recipes the
    person tagged with it; ``favourites`` their favourites."""
    rows = conn.execute(
        "SELECT r.id, r.title, r.servings, r.prep_min, r.cook_min, r.total_min, r.keywords, r.photo_rev, r.origin, "
        "r.photo IS NOT NULL AS has_photo, r.updated_at, "
        "(SELECT group_concat(food, ' | ') FROM ingredients i WHERE i.recipe_id = r.id) AS foods, "
        "(SELECT group_concat(tag_id) FROM recipe_tags t WHERE t.recipe_id = r.id AND t.user_id = ?) AS tags, "
        "EXISTS(SELECT 1 FROM favourites f WHERE f.recipe_id = r.id AND f.user_id = ?) AS fav "
        "FROM recipes r WHERE r.deleted_at IS NULL ORDER BY r.updated_at DESC, r.id DESC", (uid, uid)).fetchall()
    tag_names = tag_names or {}
    words = [w.lstrip("#") for w in ing_mod.fold(query).split() if w.lstrip("#")][:10]
    out = []
    for r in rows:
        d = dict(r)
        d["tag_ids"] = [int(x) for x in (d.pop("tags") or "").split(",") if x.isdigit()]
        d["fav"] = bool(d["fav"])
        d["has_photo"] = bool(d["has_photo"])
        if favourites and not d["fav"]:
            continue
        if tag is not None and tag not in d["tag_ids"]:
            continue
        if words:
            hay = ing_mod.fold(" ".join([d["title"], d["keywords"] or "", d["foods"] or "",
                                         " ".join(tag_names.get(t, "") for t in d["tag_ids"])]))
            hay_singular = " ".join(ing_mod._singular(w) for w in re.split(r"[^a-z0-9]+", hay) if w)
            if not all(w in hay or ing_mod._singular(w) in hay_singular for w in words):
                continue
        out.append(d)
        if len(out) >= limit:
            break
    return out


def duplicate(conn, uid, rid, suffix=" (copie)") -> int:
    r = get(conn, rid)
    raw = conn.execute("SELECT photo FROM recipes WHERE id = ?", (rid,)).fetchone()
    data = {k: r[k] for k in ("description", "servings", "yield_text", "prep_min", "cook_min", "total_min", "keywords",
                              "source_url", "notes")}
    data.update(title=(r["title"] + suffix)[:MAX_TITLE], steps=r["steps"], ingredients=r["ingredients"], origin="copy",
                photo=raw["photo"] if raw else None)
    new = create(conn, uid, data)
    with conn:
        for t in tag_ids(conn, uid, rid):
            conn.execute("INSERT OR IGNORE INTO recipe_tags(recipe_id, user_id, tag_id) VALUES (?, ?, ?)", (new, uid, t))
    return new


def delete(conn, uid, rid) -> str:
    """Delete a recipe (kept 30 days for Undo, out of every list at once). Returns the undo token."""
    get(conn, rid)
    before = _rows(conn, "recipes", [rid])
    with conn:
        conn.execute("UPDATE recipes SET deleted_at = ?, updated_by = ? WHERE id = ?", (ts(), uid, rid))
    return save_undo(conn, uid, "recipe_delete", {"ops": [{"table": "recipes", "before": before}]})


def purge(conn) -> int:
    """Forget recipes deleted more than TRASH_DAYS ago, and expired undo records."""
    old = [r["id"] for r in conn.execute("SELECT id FROM recipes WHERE deleted_at IS NOT NULL AND deleted_at < ?",
                                         (ts() - TRASH_DAYS * 86400,))]
    with conn:
        for rid in old:
            conn.execute("DELETE FROM recipes WHERE id = ?", (rid,))
            _forget_recipe(conn, rid)
        conn.execute("DELETE FROM undo WHERE created_at < ?", (ts() - UNDO_HOURS * 3600,))
    return len(old)


def created_undo(conn, uid, rid, kind="recipe_create") -> str:
    """Undo for a recipe just created (duplicate, kept AI suggestion, import): deletes it."""
    return save_undo(conn, uid, kind, {"ops": [{"table": "recipes", "created": [rid]}]})


# --- Menu (plan) -------------------------------------------------------------------------------------------------------

def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def parse_day(value) -> date | None:
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def plan_between(conn, a: date, b: date) -> list[dict]:
    """Meals from day ``a`` to day ``b`` excluded, with the recipe's current title (when it still exists)."""
    rows = conn.execute("SELECT p.*, r.title AS recipe_title, r.servings AS recipe_servings, r.total_min, r.photo_rev, "
                        "r.photo IS NOT NULL AS has_photo, r.deleted_at FROM plan p LEFT JOIN recipes r ON r.id = p.recipe_id "
                        "WHERE p.day >= ? AND p.day < ? ORDER BY p.day", (a.isoformat(), b.isoformat())).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        live = d["recipe_id"] is not None and d["recipe_title"] is not None and d["deleted_at"] is None
        d["live"] = live
        d["name"] = d["recipe_title"] if live else d["title"]
        d["has_photo"] = bool(d["has_photo"]) and live
        out.append(d)
    order = {s: i for i, s in enumerate(SLOTS)}
    out.sort(key=lambda d: (d["day"], order.get(d["slot"], 9)))
    return out


def set_meal(conn, uid, day, slot, recipe_id=None, title="", servings=None) -> tuple[int, str]:
    """Put a recipe (or a free text) in a slot of a day, replacing what was there. Returns (row id, undo token).
    Raises ValueError for a bad day, slot or empty meal, NotFound for a recipe that does not exist."""
    d = parse_day(day)
    if d is None:
        raise ValueError("day")
    if slot not in SLOTS:
        raise ValueError("slot")
    title = _clean_line(title, 120)
    rid = _int(recipe_id)
    if rid:
        r = get(conn, rid)
        title = r["title"]
        servings = _int(servings, r["servings"], 1, 100)
    elif not title:
        raise ValueError("empty")
    else:
        rid, servings = None, None
    before = [dict(x) for x in conn.execute("SELECT * FROM plan WHERE day = ? AND slot = ?", (d.isoformat(), slot))]
    with conn:
        conn.execute("DELETE FROM plan WHERE day = ? AND slot = ?", (d.isoformat(), slot))
        cur = conn.execute("INSERT INTO plan(day, slot, recipe_id, title, servings, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                           (d.isoformat(), slot, rid, title, servings, uid, ts()))
    pid = cur.lastrowid
    token = save_undo(conn, uid, "plan", {"ops": [{"table": "plan", "created": [pid], "before": before}]})
    return pid, token


def clear_meal(conn, uid, day, slot) -> str:
    d = parse_day(day)
    if d is None or slot not in SLOTS:
        raise ValueError("day")
    before = [dict(x) for x in conn.execute("SELECT * FROM plan WHERE day = ? AND slot = ?", (d.isoformat(), slot))]
    if not before:
        raise NotFound("meal")
    with conn:
        conn.execute("DELETE FROM plan WHERE day = ? AND slot = ?", (d.isoformat(), slot))
    return save_undo(conn, uid, "plan", {"ops": [{"table": "plan", "before": before}]})


def move_meal(conn, uid, from_day, from_slot, day, slot) -> str:
    """Move a meal to another slot (what was there is replaced); one undo puts both back."""
    a, b = parse_day(from_day), parse_day(day)
    if a is None or b is None or from_slot not in SLOTS or slot not in SLOTS:
        raise ValueError("day")
    src = conn.execute("SELECT * FROM plan WHERE day = ? AND slot = ?", (a.isoformat(), from_slot)).fetchone()
    if src is None:
        raise NotFound("meal")
    if (a, from_slot) == (b, slot):
        return ""
    before = [dict(src)] + [dict(x) for x in conn.execute("SELECT * FROM plan WHERE day = ? AND slot = ?", (b.isoformat(), slot))]
    with conn:
        conn.execute("DELETE FROM plan WHERE day = ? AND slot = ?", (b.isoformat(), slot))
        conn.execute("UPDATE plan SET day = ?, slot = ? WHERE id = ?", (b.isoformat(), slot, src["id"]))
    return save_undo(conn, uid, "plan", {"ops": [{"table": "plan", "before": before}]})


def fill_plan(conn, uid, entries) -> tuple[int, str]:
    """Several meals at once (the AI's week): ``[(day, slot, recipe_id)]`` put only in empty slots. Returns (count, undo
    token)."""
    created = []
    for day, slot, rid in entries:
        d = parse_day(day)
        if d is None or slot not in SLOTS or not exists(conn, rid):
            continue
        if conn.execute("SELECT 1 FROM plan WHERE day = ? AND slot = ?", (d.isoformat(), slot)).fetchone():
            continue
        r = get(conn, rid)
        with conn:
            cur = conn.execute("INSERT INTO plan(day, slot, recipe_id, title, servings, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                               (d.isoformat(), slot, rid, r["title"], r["servings"], uid, ts()))
        created.append(cur.lastrowid)
    token = save_undo(conn, uid, "plan", {"ops": [{"table": "plan", "created": created}]}) if created else ""
    return len(created), token


# --- Shopping list -------------------------------------------------------------------------------------------------------

def overrides(conn) -> dict:
    return {r["food_key"]: r["aisle"] for r in conn.execute("SELECT food_key, aisle FROM aisle_map")}


def shopping(conn) -> list[dict]:
    out = []
    for r in conn.execute("SELECT * FROM shopping ORDER BY checked, created_at, id"):
        d = dict(r)
        d["sources"] = json.loads(d["sources"] or "[]")
        out.append(d)
    return out


def _merge_target(conn, ing: ing_mod.Ingredient):
    for row in conn.execute("SELECT * FROM shopping WHERE food_key = ? AND checked = 0 ORDER BY id", (ing.key,)):
        got = ing_mod.add_quantities(row["qty"], row["unit"], ing.qty, ing.unit)
        if got is not None:
            return row, got
    return None, None


def _add_items(conn, uid, items, manual=False):
    """The work of :func:`add_to_list`, inside the caller's transaction: returns (created ids, rows before the change by
    id, the item id each input went to — None when skipped)."""
    over = overrides(conn)
    created, touched_before, landed = [], {}, []
    for ing, source in items:
        if not ing.food.strip():
            landed.append(None)
            continue
        ing.key = ing.key or ing_mod.food_key(ing.food)
        qty = ing.qty2 if ing.qty2 is not None else ing.qty            # a range buys the upper bound
        probe = ing_mod.Ingredient(ing.original, qty, None, ing.unit, ing.food, ing.note, key=ing.key, lang=ing.lang)
        row, got = _merge_target(conn, probe)
        if row is not None:
            if row["id"] not in touched_before and row["id"] not in created:
                touched_before[row["id"]] = dict(row)
            srcs = json.loads(row["sources"] or "[]")
            if source and source not in srcs:
                srcs.append(source)
            note = row["note"]
            if ing.note and ing.note not in note:
                note = (note + ", " if note else "") + ing.note
            conn.execute("UPDATE shopping SET qty = ?, unit = ?, sources = ?, note = ?, manual = MAX(manual, ?) WHERE id = ?",
                         (got[0], got[1], json.dumps(srcs[:12], ensure_ascii=False), note[:200], 1 if manual else 0, row["id"]))
            landed.append(row["id"])
            continue
        aisle = aisles_mod.lookup(ing.food, over)
        cur = conn.execute("INSERT INTO shopping(food, food_key, qty, unit, note, lang, aisle, sources, manual, created_by, created_at) "
                           "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                           (ing.food[:200], ing.key, qty, ing.unit, ing.note[:200], ing.lang, aisle,
                            json.dumps([source] if source else [], ensure_ascii=False), 1 if manual else 0, uid, ts()))
        created.append(cur.lastrowid)
        landed.append(cur.lastrowid)
    return created, touched_before, landed


def add_to_list(conn, uid, items, manual=False) -> tuple[list[int], str]:
    """Add ingredients to the shopping list: ``[(Ingredient, source title or "")]``. An unticked item of the same food
    takes the quantity when the units can be added (2 × 200 g of flour = 400 g; 1 kg + 500 g = 1.5 kg; 1 tbsp + 1 tsp);
    otherwise a separate line. Returns (ids touched, undo token)."""
    with conn:
        created, touched_before, landed = _add_items(conn, uid, items, manual)
    touched = [i for i in landed if i is not None]
    token = save_undo(conn, uid, "shopping", {"ops": [{"table": "shopping", "created": created,
                                                        "before": list(touched_before.values())}]}) if touched else ""
    return touched, token


def _same_qty(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) < 1e-6


def add_plan_to_list(conn, uid, a: date) -> tuple[dict, str]:
    """The ingredients of the week from Monday ``a`` (scaled to the servings planned) on the shopping list, as many
    times as asked without counting them twice. Each item remembers what it took from which meal (week, day, slot,
    recipe, ingredient): adding the week again skips what is already there, changes the quantity of a meal whose
    servings changed, takes back what a meal no longer planned had added, and adds only what is new. A ticked item
    (already bought) is left alone; quantities typed in by hand are never touched. Returns ({added, updated, skipped,
    removed}, undo token)."""
    week = a.isoformat()
    wanted = {}
    for m in plan_between(conn, a, a + timedelta(days=7)):
        if not m["live"]:
            continue
        r = get(conn, m["recipe_id"])
        factor = (_int(m["servings"], r["servings"], 1, 100) / r["servings"]) if r["servings"] else 1
        for idx, ing in enumerate(r["ingredients"]):
            if ing.food.strip():
                wanted[(m["day"], m["slot"], m["recipe_id"], idx)] = (ing.scaled(factor), r["title"])
    links = {(l["day"], l["slot"], l["recipe_id"], l["idx"]): dict(l)
             for l in conn.execute("SELECT * FROM shopping_links WHERE week = ?", (week,))}
    # The recipe was edited since (an ingredient changed or moved): that link no longer names the same food, so its
    # quantity is taken back and the ingredient counted afresh.
    stale = {}
    for key, link in list(links.items()):
        row = conn.execute("SELECT food_key FROM shopping WHERE id = ?", (link["item_id"],)).fetchone()
        if key in wanted and row is not None and row["food_key"] != (wanted[key][0].key or ing_mod.food_key(wanted[key][0].food)):
            stale[key] = links.pop(key)
    stats = {"added": 0, "updated": 0, "skipped": 0, "removed": 0}
    items_before, links_before, links_created, created = {}, [], [], []

    def item(item_id):
        row = conn.execute("SELECT * FROM shopping WHERE id = ?", (item_id,)).fetchone()
        return dict(row) if row else None

    def keep(row):
        if row["id"] not in items_before and row["id"] not in created:
            items_before[row["id"]] = dict(row)

    with conn:
        new = []
        for key, (ing, title) in wanted.items():
            qty = ing.qty2 if ing.qty2 is not None else ing.qty
            link = links.get(key)
            row = item(link["item_id"]) if link else None
            if link and row:
                if row["checked"] or (_same_qty(link["qty"], qty) and link["unit"] == ing.unit):
                    stats["skipped"] += 1
                    continue
                # The meal's servings changed: take its old quantity off the item and put the new one on.
                base = (row["qty"], row["unit"]) if link["qty"] is None else \
                    ing_mod.add_quantities(row["qty"], row["unit"], -link["qty"], link["unit"])
                got = base and ing_mod.add_quantities(base[0], base[1], qty, ing.unit) if qty is not None else base
                if not got:
                    stats["skipped"] += 1
                    continue
                keep(row)
                links_before.append(link)
                conn.execute("UPDATE shopping SET qty = ?, unit = ? WHERE id = ?", (got[0], got[1], row["id"]))
                conn.execute("UPDATE shopping_links SET qty = ?, unit = ? WHERE id = ?", (qty, ing.unit, link["id"]))
                stats["updated"] += 1
                continue
            if link:                                                  # its item was deleted: start again
                links_before.append(link)
                conn.execute("DELETE FROM shopping_links WHERE id = ?", (link["id"],))
            new.append((key, ing, title, qty))
        # Meals no longer planned (or another recipe in their slot), ingredients changed: take back what they had added.
        for key, link in [*links.items(), *stale.items()]:
            if key in wanted and key not in stale:
                continue
            links_before.append(link)
            conn.execute("DELETE FROM shopping_links WHERE id = ?", (link["id"],))
            row = item(link["item_id"])
            if row is None or row["checked"]:
                continue
            others = conn.execute("SELECT COUNT(*) FROM shopping_links WHERE item_id = ?", (row["id"],)).fetchone()[0]
            left = None
            if link["qty"] is not None and row["qty"] is not None:
                left = ing_mod.add_quantities(row["qty"], row["unit"], -link["qty"], link["unit"])
            keep(row)
            if not row["manual"] and not others and (left is None or left[0] is None or left[0] <= 1e-6):
                conn.execute("DELETE FROM shopping WHERE id = ?", (row["id"],))
            elif left is not None and left[0] is not None and left[0] > 1e-6:
                conn.execute("UPDATE shopping SET qty = ?, unit = ? WHERE id = ?", (left[0], left[1], row["id"]))
            stats["removed"] += 1
        if new:
            made, before, landed = _add_items(conn, uid, [(ing, title) for _, ing, title, _ in new])
            created += made
            for rid, row in before.items():
                if rid not in items_before:
                    items_before[rid] = row
            for (key, ing, title, qty), item_id in zip(new, landed):
                if item_id is None:
                    continue
                cur = conn.execute("INSERT INTO shopping_links(item_id, week, day, slot, recipe_id, idx, qty, unit, created_at) "
                                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (item_id, week, *key, qty, ing.unit, ts()))
                links_created.append(cur.lastrowid)
                stats["added"] += 1
    changed = created or items_before or links_before or links_created
    token = save_undo(conn, uid, "shopping", {"ops": [
        {"table": "shopping", "created": created, "before": list(items_before.values())},
        {"table": "shopping_links", "created": links_created, "before": links_before}]}) if changed else ""
    return stats, token


def recipe_items(conn, rid, servings=None) -> list[tuple]:
    """The ingredients of a recipe scaled to ``servings`` (the recipe's own by default), ready for :func:`add_to_list`."""
    r = get(conn, rid)
    factor = (_int(servings, r["servings"], 1, 100) / r["servings"]) if r["servings"] else 1
    return [(i.scaled(factor), r["title"]) for i in r["ingredients"]]


def plan_items(conn, a: date, b: date) -> list[tuple]:
    """The ingredients of every recipe planned from ``a`` to ``b`` excluded, scaled to the servings planned."""
    out = []
    for m in plan_between(conn, a, b):
        if m["live"]:
            out += recipe_items(conn, m["recipe_id"], m["servings"])
    return out


def check_item(conn, item_id, checked: bool):
    row = conn.execute("SELECT id FROM shopping WHERE id = ?", (_int(item_id),)).fetchone()
    if row is None:
        raise NotFound(item_id)
    with conn:
        conn.execute("UPDATE shopping SET checked = ?, checked_at = ? WHERE id = ?", (1 if checked else 0, ts() if checked else None, row["id"]))


def set_aisle(conn, uid, item_id, aisle) -> str:
    """Move an item to another aisle; the household's table remembers it for that food."""
    if aisle not in aisles_mod.AISLES:
        raise ValueError("aisle")
    row = conn.execute("SELECT * FROM shopping WHERE id = ?", (_int(item_id),)).fetchone()
    if row is None:
        raise NotFound(item_id)
    with conn:
        conn.execute("UPDATE shopping SET aisle = ? WHERE food_key = ?", (aisle, row["food_key"]))
    set_aisle_rule(conn, uid, row["food"], aisle)
    return row["food"]


def set_aisle_rule(conn, uid, food, aisle) -> str:
    key = ing_mod.food_key(food)
    if not key or aisle not in aisles_mod.AISLES:
        raise ValueError("aisle")
    with conn:
        conn.execute("INSERT INTO aisle_map(food_key, aisle, updated_by, updated_at) VALUES (?, ?, ?, ?) "
                     "ON CONFLICT(food_key) DO UPDATE SET aisle = excluded.aisle, updated_by = excluded.updated_by, "
                     "updated_at = excluded.updated_at", (key, aisle, uid, ts()))
    return key


def delete_aisle_rule(conn, key):
    with conn:
        conn.execute("DELETE FROM aisle_map WHERE food_key = ?", (str(key or ""),))


def delete_items(conn, uid, ids) -> str:
    before = _rows(conn, "shopping", [i for i in (_int(x) for x in ids) if i])
    if not before:
        raise NotFound("items")
    links = []
    with conn:
        for r in before:
            links += [dict(x) for x in conn.execute("SELECT * FROM shopping_links WHERE item_id = ?", (r["id"],))]
            conn.execute("DELETE FROM shopping_links WHERE item_id = ?", (r["id"],))
            conn.execute("DELETE FROM shopping WHERE id = ?", (r["id"],))
    return save_undo(conn, uid, "shopping", {"ops": [{"table": "shopping", "before": before},
                                                      {"table": "shopping_links", "before": links}]})


def clear_checked(conn, uid) -> tuple[int, str]:
    ids = [r["id"] for r in conn.execute("SELECT id FROM shopping WHERE checked = 1")]
    if not ids:
        return 0, ""
    return len(ids), delete_items(conn, uid, ids)


def item_ingredient(row) -> ing_mod.Ingredient:
    return ing_mod.Ingredient(row["food"], row["qty"], None, row["unit"], row["food"], row["note"], key=row["food_key"], lang=row["lang"])


def grouped(conn, ui: str = "") -> list[dict]:
    """The list by aisle, in shop order: ``[{"aisle", "items": [row + "text"]}]``; ticked items last in each aisle."""
    groups: dict[str, list] = {}
    for row in shopping(conn):
        row["qty_text"] = ing_mod.qty_text(item_ingredient(row), ui=ui)
        row["text"] = ing_mod.line_text(item_ingredient(row), ui=ui)
        groups.setdefault(row["aisle"] if row["aisle"] in aisles_mod.AISLES else "other", []).append(row)
    return [{"aisle": a, "items": sorted(groups[a], key=lambda r: (r["checked"], ing_mod.fold(r["food"])))}
            for a in aisles_mod.AISLES if a in groups]
