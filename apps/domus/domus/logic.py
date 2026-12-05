"""Calculations of Domus, without the database or the AI: room shapes (points in centimetres, area, centre, where the
pins of a room's items go), warranty ends and their state, the next date of a planned upkeep, the deadlines of the
coming days (upkeep due, warranties that end), the address of a thing ("Cave › Étagère du fond › Carton 3")."""
from __future__ import annotations

import calendar
import json
import math
from datetime import date, timedelta

GRID = 50                       # cm: one square of the plan
MAX_POINTS = 64
WARRANTY_SOON = 90              # days: "ends soon" in lists
WARRANTY_REMIND = 30            # days before the end: the reminder (decision 6)
WARRANTY_MIN_MONTHS = 6         # no reminder for shorter warranties
CATEGORY_ICON = {"appliances": "washing-machine", "heating": "flame", "plumbing": "droplets", "electricity": "plug", "media": "monitor",
                 "computing": "laptop", "furniture": "armchair", "tools": "hammer", "garden": "trees", "sport": "dumbbell", "vehicle": "car",
                 "decoration": "frame", "clothing": "shirt", "other": "package", "": "package"}


def _d(value):
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


# --- Shapes ------------------------------------------------------------------------------------------------------------------

def points(raw) -> list[list[float]]:
    try:
        pts = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return []
    return clean_points(pts)


def clean_points(raw) -> list[list[float]]:
    """[[x, y], …] in cm, rounded to the centimetre, 3 to 64 points (else []), within ±100 m."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    out = []
    for p in raw or []:
        try:
            x, y = float(p[0]), float(p[1])
        except (TypeError, ValueError, IndexError, KeyError):
            return []
        if not (math.isfinite(x) and math.isfinite(y)) or abs(x) > 10000 or abs(y) > 10000:
            return []
        q = [round(x), round(y)]
        if not out or out[-1] != q:
            out.append(q)
    if len(out) > 1 and out[0] == out[-1]:
        out.pop()
    return out if 3 <= len(out) <= MAX_POINTS else []


def area_cm2(pts) -> float:
    """Area of a simple polygon (shoelace formula)."""
    n = len(pts)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2


def room_area(room) -> float | None:
    """m² of a room: from its shape when drawn, else the area typed, else None."""
    pts = room.get("pts") if "pts" in room else points(room.get("points"))
    if pts:
        return round(area_cm2(pts) / 10000, 2)
    if room.get("area_typed"):
        return round(room["area_typed"] / 100, 2)
    return None


def centroid(pts):
    a = 0.0
    cx = cy = 0.0
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        cr = x1 * y2 - x2 * y1
        a += cr
        cx += (x1 + x2) * cr
        cy += (y1 + y2) * cr
    if abs(a) < 1e-9:
        return (sum(p[0] for p in pts) / n, sum(p[1] for p in pts) / n) if n else (0, 0)
    return cx / (3 * a), cy / (3 * a)


def inside(pt, pts) -> bool:
    x, y = pt
    hit = False
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


def bbox(pts):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def label_spot(pts):
    """Where the name of a room goes: its centre when it is inside (an L-shaped room's centre may not be), else the
    inside point nearest to it on a 25 cm grid."""
    c = centroid(pts)
    if inside(c, pts):
        return c
    x0, y0, x1, y1 = bbox(pts)
    best, dist = None, None
    y = y0 + 12.5
    while y < y1:
        x = x0 + 12.5
        while x < x1:
            if inside((x, y), pts):
                d = (x - c[0]) ** 2 + (y - c[1]) ** 2
                if dist is None or d < dist:
                    best, dist = (x, y), d
            x += 25
        y += 25
    return best or c


LABEL_CHAR = {"": 15, "sm": 10, "xs": 7.5}      # about the width of a letter of a room's name, in cm, per size


def label_size(room) -> str:
    """"" (26 px), "sm" or "xs": the size of a room's name on the plan so that it fits its width."""
    pts = room.get("pts") or []
    if not pts:
        return ""
    width = max(p[0] for p in pts) - min(p[0] for p in pts)
    n = len(room.get("name") or "")
    for size in ("", "sm"):
        if n * LABEL_CHAR[size] <= width - 16:
            return size
    return "xs"


def pins(room, items, step=55):
    """{item id: (x, y)} of a room's items on the plan: the position saved for an item (when still inside the room),
    else a free spot in a grid around the room's centre, under its name (inside the shape)."""
    pts = room["pts"]
    out = {}
    if not pts:
        return out
    def kept(it):                    # a position saved inside the room (a reshaped room may have left it outside)
        return it.get("pos_x") is not None and it.get("pos_y") is not None and inside((it["pos_x"], it["pos_y"]), pts)
    free = [it for it in items if not kept(it)]
    for it in items:
        if kept(it):
            out[it["id"]] = (it["pos_x"], it["pos_y"])
    if not free:
        return out
    cx, cy = label_spot(pts)
    size = label_size(room)
    half = max(50, len(room.get("name") or "") * LABEL_CHAR[size] / 2 + 24)     # the name and the area stay readable
    spots = []
    for avoid_label, gap in ((True, step), (False, step), (False, 32)):        # a small room: over the name, then closer
        for ring in range(0, 12):
            for dy in range(-ring, ring + 1):
                for dx in range(-ring, ring + 1):
                    if max(abs(dx), abs(dy)) != ring:
                        continue
                    p = (cx + dx * gap, cy + 80 + dy * gap)
                    if avoid_label and -40 <= p[1] - cy <= 62 and abs(p[0] - cx) < half:
                        continue
                    if all(inside((p[0] + ox, p[1] + oy), pts) for ox, oy in ((0, 0), (-18, 0), (18, 0), (0, -18), (0, 18))) \
                            and all(math.dist(p, q) > gap * 0.8 for q in list(out.values()) + spots):
                        spots.append(p)
            if len(spots) >= len(free):
                break
        if len(spots) >= len(free):
            break
    for it, p in zip(free, spots + [(cx, cy + 45)] * len(free)):
        out[it["id"]] = p
    return out


def level_box(rooms, level, pad=100):
    """The viewBox of a level (cm): its rooms' shapes and its background picture, with a margin; a default 10 × 8 m."""
    xs, ys = [], []
    for r in rooms:
        for x, y in r["pts"]:
            xs.append(x)
            ys.append(y)
    if level and level.get("bg_scale") and level.get("bg_w"):
        xs += [level["bg_x"], level["bg_x"] + level["bg_w"] * level["bg_scale"]]
        ys += [level["bg_y"], level["bg_y"] + level["bg_h"] * level["bg_scale"]]
    if not xs:
        return [0, 0, 1000, 800]
    x0, y0, x1, y1 = min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad
    return [round(x0), round(y0), round(max(x1 - x0, 300)), round(max(y1 - y0, 300))]


def edges(pts):
    """(x1, y1, x2, y2, length in m, label x, label y) of each side, for the dimensions shown along the walls."""
    out = []
    n = len(pts)
    width = max(p[0] for p in pts) - min(p[0] for p in pts)
    height = max(p[1] for p in pts) - min(p[1] for p in pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        length = math.dist((x1, y1), (x2, y2))
        if length < 40:
            continue
        if width < 170 or height < 170:
            continue                                                   # a small room: no room for them next to its name
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2
        nx, ny = -(y2 - y1) / length, (x2 - x1) / length              # across the wall, towards the inside of the room
        if not inside((mx + nx * 30, my + ny * 30), pts):
            nx, ny = -nx, -ny
        off = 22 if abs(ny) > abs(nx) else 40                          # a vertical wall: room for the text's width
        out.append((x1, y1, x2, y2, round(length / 100, 2), mx + nx * off, my + ny * off))
    return out


# --- Dates ---------------------------------------------------------------------------------------------------------------------

def add_months(day, months):
    d = _d(day)
    if d is None or not months:
        return None
    m = d.month - 1 + int(months)
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1])).isoformat()


def months_between(a, b) -> int:
    a, b = _d(a), _d(b)
    if a is None or b is None:
        return 0
    return (b.year - a.year) * 12 + (b.month - a.month) - (1 if b.day < a.day else 0)


def _on(year, month_day):
    mo, dd = int(month_day[:2]), int(month_day[3:5])
    return date(year, mo, min(dd, calendar.monthrange(year, mo)[1]))


def next_due(last_done, every_months, month_day, today: date, done_today=False) -> str:
    """The next date of a planned upkeep: once a year on ``month_day`` (MM-DD), the first such day after the last time
    (or from today when never done); else ``every_months`` after the last time; never done: due today."""
    last = _d(last_done)
    if month_day:
        try:
            start = last + timedelta(days=1) if last else today
            d = _on(start.year, month_day)
            if d < start:
                d = _on(start.year + 1, month_day)
            if done_today and last and (d - last).days < 60:          # done just before the day: that year's is done
                d = _on(d.year + 1, month_day)
            return d.isoformat()
        except (ValueError, IndexError):
            pass
    if last is None:
        return today.isoformat()
    return add_months(last, every_months or 12)


def warranty_end(item) -> str | None:
    if item.get("warranty_end"):
        return item["warranty_end"]
    return add_months(item.get("bought_on"), item.get("warranty_months"))


def warranty_state(item, today: date) -> str:
    """"" (no warranty known), "running", "soon" (ends within 90 days), "ended"."""
    end = _d(warranty_end(item))
    if end is None:
        return ""
    if end < today:
        return "ended"
    if (end - today).days <= WARRANTY_SOON:
        return "soon"
    return "running"


def warranty_remindable(item) -> bool:
    """Decision 6: a reminder only for warranties of 6 months or more."""
    if item.get("state") in ("given", "thrown"):
        return False
    months = item.get("warranty_months")
    if not months and item.get("bought_on") and item.get("warranty_end"):
        months = months_between(item["bought_on"], item["warranty_end"])
    if not months and item.get("warranty_end") and not item.get("bought_on"):
        return True                     # an end typed without a purchase date: assume a real warranty
    return bool(months) and months >= WARRANTY_MIN_MONTHS


def upkeep_state(u, today: date) -> str:
    """"late", "today", "soon" (within 30 days), "later", or "off"."""
    if not u.get("active"):
        return "off"
    d = _d(u.get("next_due"))
    if d is None:
        return "later"
    if d < today:
        return "late"
    if d == today:
        return "today"
    return "soon" if (d - today).days <= 30 else "later"


def deadlines(data, today: date, horizon=30, past=True) -> list[dict]:
    """Upkeep due (late ones too when ``past``) and warranties that end within ``horizon`` days of one place, by date:
    {kind: "upkeep" | "warranty", date, title, id, item_id, late}."""
    out = []
    end = today + timedelta(days=horizon)
    for u in data["upkeep"]:
        d = _d(u.get("next_due"))
        if not u["active"] or d is None or d > end or (d < today and not past):
            continue
        item = data["item_by_id"].get(u.get("item_id")) if u.get("item_id") else None
        out.append({"kind": "upkeep", "date": d.isoformat(), "title": u["title"], "id": u["id"], "item_id": u.get("item_id"),
                    "item": item["name"] if item else "", "late": d < today, "required": bool(u.get("required"))})
    for it in data["items"]:
        if it["kind"] != "thing" or it["state"] in ("given", "thrown"):
            continue
        d = _d(warranty_end(it))
        if d is None or d < today or d > end:
            continue
        out.append({"kind": "warranty", "date": d.isoformat(), "title": it["name"], "id": it["id"], "item_id": it["id"], "item": it["name"],
                    "late": False, "required": False})
    out.sort(key=lambda x: (x["date"], x["kind"] != "upkeep", x["title"].lower()))
    return out


# --- Addresses -----------------------------------------------------------------------------------------------------------------

def where(data, item, with_place=True, sep=" › ") -> str:
    """"Cave › Étagère du fond › Carton 3": the place, the room, the spot of an item."""
    bits = [data["name"]] if with_place else []
    r = data["room_by_id"].get(item.get("room_id"))
    s = data["spot_by_id"].get(item.get("spot_id"))
    if r:
        bits.append(r["name"])
    if s:
        bits.append(s["name"])
    return sep.join(bits)


def title_from_file(name) -> str:
    base = str(name or "").rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    if "." in base:
        base = base.rsplit(".", 1)[0]
    base = " ".join(base.replace("_", " ").replace("-", " ").split())
    return (base[:1].upper() + base[1:])[:120] if base else "Document"
