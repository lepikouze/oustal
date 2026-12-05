"""Tags common to every app and personal to each account (decision 13).

The core keeps each account's tags (name, colour) in ``core.sqlite``; apps keep which of their items carry which tag
ids in their own database. A rename or a new colour therefore shows in every app at once, and deleting a tag only
leaves ids that apps ignore. Apps reach this module through ``ctx.tags()``, ``ctx.tag_create()``, ``ctx.tag_update()``
and ``ctx.tag_delete()`` (core API 1.3).
"""
from __future__ import annotations

import time

import oustal_sdk

from .db import all_, one

MAX_NAME = 40
MAX_TAGS = 500


def clean_name(name) -> str:
    name = " ".join(str(name or "").split()).lstrip("#").strip()
    if not name:
        raise ValueError("empty tag name")
    if len(name) > MAX_NAME:
        raise ValueError("tag name too long")
    return name


def clean_color(color) -> str:
    color = str(color or "").strip().lower()
    return color if color in oustal_sdk.TAG_COLORS else ""


def tone(name: str, color: str) -> int:
    """Index of the tag's colour in TAG_COLORS: its own, else one picked steadily from its name."""
    if color in oustal_sdk.TAG_COLORS:
        return oustal_sdk.TAG_COLORS.index(color)
    h = 0
    for ch in name.lower():
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    return h % len(oustal_sdk.TAG_COLORS)


def _tag(row) -> oustal_sdk.Tag:
    return oustal_sdk.Tag(id=row["id"], name=row["name"], color=row["color"], tone=tone(row["name"], row["color"]))


def list_for(conn, user_id) -> list:
    rows = all_(conn, "SELECT id, name, color FROM tags WHERE user_id = ? ORDER BY lower(name), id", user_id)
    return [_tag(r) for r in rows]


def create(conn, user_id, name, color="") -> oustal_sdk.Tag:
    name = clean_name(name)
    found = one(conn, "SELECT id, name, color FROM tags WHERE user_id = ? AND name = ? COLLATE NOCASE", user_id, name)
    if found:
        return _tag(found)
    if one(conn, "SELECT COUNT(*) AS n FROM tags WHERE user_id = ?", user_id)["n"] >= MAX_TAGS:
        raise ValueError("too many tags")
    cur = conn.execute("INSERT INTO tags(user_id, name, color, created_at) VALUES (?,?,?,?)",
                       (user_id, name, clean_color(color), time.time()))
    return _tag({"id": cur.lastrowid, "name": name, "color": clean_color(color)})


def update(conn, user_id, tag_id, name=None, color=None) -> oustal_sdk.Tag:
    row = one(conn, "SELECT id, name, color FROM tags WHERE id = ? AND user_id = ?", tag_id, user_id)
    if row is None:
        raise KeyError(tag_id)
    if name is not None:
        name = clean_name(name)
        clash = one(conn, "SELECT id FROM tags WHERE user_id = ? AND name = ? COLLATE NOCASE AND id != ?", user_id, name, tag_id)
        if clash:
            raise ValueError("a tag with that name exists")
        row["name"] = name
    if color is not None:
        row["color"] = clean_color(color)
    conn.execute("UPDATE tags SET name = ?, color = ? WHERE id = ?", (row["name"], row["color"], tag_id))
    return _tag(row)


def delete(conn, user_id, tag_id) -> None:
    conn.execute("DELETE FROM tags WHERE id = ? AND user_id = ?", (tag_id, user_id))
