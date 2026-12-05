""""Pick up where you left off": the items a person opened lately, newest first.

Apps report opens with ``ctx.record_open(kind, id, title, link)``. An open seen again within :data:`DEBOUNCE` seconds
changes nothing; each person keeps the :data:`CAP` latest. On every read the core asks the app again (its ``recent``
hook): an item that is gone or no longer readable is dropped, a renamed one gets its new title. Items of an app the
person no longer has are not shown (and come back if they add it again).
"""
from __future__ import annotations

import time

from .db import all_
from .security import safe_link

CAP = 50
DEBOUNCE = 30
SHOWN = 12


def record(core, user_id, app_id, kind, entity_id, title, link, detail="", now=None):
    now = now or time.time()
    kind, entity_id = str(kind)[:40], str(entity_id)[:120]
    title, detail, link = (title or "").strip()[:200], (detail or "").strip()[:120], safe_link(link or "/")
    if not kind or not entity_id:
        raise ValueError("kind and entity_id are required")
    with core.db.tx() as conn:
        row = conn.execute("SELECT opened_at FROM recent_opens WHERE user_id = ? AND app_id = ? AND kind = ? AND entity_id = ?",
                           (user_id, app_id, kind, entity_id)).fetchone()
        if row and now - row[0] < DEBOUNCE:
            conn.execute("UPDATE recent_opens SET title = ?, link = ?, detail = ? WHERE user_id = ? AND app_id = ? AND kind = ? "
                         "AND entity_id = ?", (title, link, detail, user_id, app_id, kind, entity_id))
            return
        conn.execute("INSERT INTO recent_opens(user_id, app_id, kind, entity_id, title, link, detail, opened_at) VALUES (?,?,?,?,?,?,?,?) "
                     "ON CONFLICT(user_id, app_id, kind, entity_id) DO UPDATE SET title = excluded.title, link = excluded.link, "
                     "detail = excluded.detail, opened_at = excluded.opened_at",
                     (user_id, app_id, kind, entity_id, title, link, detail, now))
        conn.execute("DELETE FROM recent_opens WHERE user_id = ? AND rowid NOT IN (SELECT rowid FROM recent_opens WHERE user_id = ? "
                     "ORDER BY opened_at DESC LIMIT ?)", (user_id, user_id, CAP))


def listing(core, user, limit=SHOWN):
    """The person's recent items, access re-checked by their app, newest first."""
    with core.db.tx() as conn:
        rows = all_(conn, "SELECT * FROM recent_opens WHERE user_id = ? ORDER BY opened_at DESC LIMIT ?", user["id"], CAP)
    host = core.host
    out, gone, renamed = [], [], []
    from . import i18n
    lang = i18n.pick(user, "", core.config.default_lang)
    for r in rows:
        if len(out) >= limit:
            break
        state, item = host.resolve_recent(user, r["app_id"], r["kind"], r["entity_id"])
        if state == "hidden":
            continue
        if state == "gone":
            gone.append(r)
            continue
        loaded = host.loaded[r["app_id"]]
        info = loaded.info(lang)
        title, link, detail, icon = r["title"], r["link"], r["detail"], info["icon"]
        if state == "ok":
            from .appsys.host import _app_link
            new_link = _app_link(f"/apps/{r['app_id']}", item.link)
            if item.title != title or new_link != link:
                renamed.append((item.title[:200], new_link, r))
            title, link, detail, icon = item.title, new_link, item.detail or detail, item.icon or icon
        out.append({"app": r["app_id"], "kind": r["kind"], "id": r["entity_id"], "title": title or "…", "link": link,
                    "detail": detail or info["name"], "icon": icon, "opened_at": r["opened_at"]})
    if gone or renamed:
        with core.db.tx() as conn:
            for r in gone:
                conn.execute("DELETE FROM recent_opens WHERE user_id = ? AND app_id = ? AND kind = ? AND entity_id = ?",
                             (user["id"], r["app_id"], r["kind"], r["entity_id"]))
            for title, link, r in renamed:
                conn.execute("UPDATE recent_opens SET title = ?, link = ? WHERE user_id = ? AND app_id = ? AND kind = ? AND entity_id = ?",
                             (title, link, user["id"], r["app_id"], r["kind"], r["entity_id"]))
    return out


def clear(core, user_id):
    with core.db.tx() as conn:
        conn.execute("DELETE FROM recent_opens WHERE user_id = ?", (user_id,))


def forget(core, user_id, app_id, kind, entity_id):
    with core.db.tx() as conn:
        conn.execute("DELETE FROM recent_opens WHERE user_id = ? AND app_id = ? AND kind = ? AND entity_id = ?",
                     (user_id, app_id, kind, entity_id))
