"""What's new ("Nouveautés"): each app's user-facing history, the core's own (shown in "À propos"), and the "New" dot
an app carries for one person after an update, until that person opens its news."""
from __future__ import annotations

import time
from functools import lru_cache
from pathlib import Path

from packaging.version import InvalidVersion, Version

from . import config
from .appsys import news as news_mod
from .db import all_, get_setting, one, set_setting

CORE_NEWS = Path(__file__).resolve().parent / news_mod.FILENAME


def _v(text):
    try:
        return Version(text)
    except (InvalidVersion, TypeError):
        return Version("0")


def core_news() -> list[dict]:
    """Oustal's own news up to the running version, newest first."""
    return list(_core_news())


@lru_cache(maxsize=1)
def _core_news():
    return news_mod.between(news_mod.safe_load(CORE_NEWS.parent), None, config.VERSION)


def unseen(core, user, app_ids) -> set[str]:
    """The apps among ``app_ids`` whose installed version brings news this person has not opened yet. An app counts
    when its news were opened for an older version, or never opened while the app was updated after the account was
    made (a fresh install or a new account shows no dot). Opens its own transaction (call it outside one)."""
    if not user or not app_ids:
        return set()
    tops = {}
    for app_id in app_ids:                         # reading the news may read the store's settings: not inside a tx
        loaded = core.host.loaded.get(app_id)
        releases = core.store.installed_news(app_id) if loaded is not None else []
        if releases:
            tops[app_id] = (releases[0]["version"], loaded.manifest.version)
    if not tops:
        return set()
    out = set()
    with core.db.tx() as conn:
        seen = {r["app_id"]: r["version"] for r in all_(conn, "SELECT app_id, version FROM news_seen WHERE user_id = ?", user["id"])}
        made = (one(conn, "SELECT created_at FROM users WHERE id = ?", user["id"]) or {}).get("created_at") or 0
        for app_id, (top, installed) in tops.items():
            if app_id in seen:
                if _v(top) > _v(seen[app_id]):
                    out.add(app_id)
            elif one(conn, "SELECT 1 AS x FROM app_events WHERE app_id = ? AND kind = 'updated' AND to_version = ? AND created_at > ?",
                     app_id, installed, made):
                out.add(app_id)
    return out


CORE_ID = "_core"                                   # news_seen row of the core's own news ("À propos")
CORE_KEY = "core_version"                           # settings: {"version", "updated_at"} of the running core


def record_core_version(conn, now=None):
    """At start: remember the running core version and when it changed. A database that already has accounts but no
    record was made by an older core (before 0.5.7), so this start is an update; a fresh one is not."""
    now = time.time() if now is None else now
    rec = get_setting(conn, CORE_KEY)
    if isinstance(rec, dict) and rec.get("version") == config.VERSION:
        return
    if isinstance(rec, dict) or one(conn, "SELECT 1 AS x FROM users LIMIT 1"):
        updated_at = now
    else:
        updated_at = 0
    set_setting(conn, CORE_KEY, {"version": config.VERSION, "updated_at": updated_at})


def core_unseen(conn, user) -> bool:
    """True when the core was updated and this person has not opened "À propos" since (the dot on the account button
    and on the menu entry). Same rule as the apps: an older version opened, or never opened while the core was updated
    after the account was made."""
    if not user or not news_mod.has(core_news(), config.VERSION):
        return False
    seen = one(conn, "SELECT version FROM news_seen WHERE user_id = ? AND app_id = ?", user["id"], CORE_ID)
    if seen:
        return _v(config.VERSION) > _v(seen["version"])
    rec = get_setting(conn, CORE_KEY) or {}
    made = (one(conn, "SELECT created_at FROM users WHERE id = ?", user["id"]) or {}).get("created_at") or 0
    return rec.get("version") == config.VERSION and (rec.get("updated_at") or 0) > made


def mark_core_seen(conn, user_id):
    conn.execute("INSERT INTO news_seen(user_id, app_id, version, seen_at) VALUES (?,?,?,?) "
                 "ON CONFLICT(user_id, app_id) DO UPDATE SET version = excluded.version, seen_at = excluded.seen_at",
                 (user_id, CORE_ID, config.VERSION, time.time()))


def mark_seen(core, conn, user_id, app_id):
    loaded = core.host.loaded.get(app_id)
    if loaded is None:
        return
    conn.execute("INSERT INTO news_seen(user_id, app_id, version, seen_at) VALUES (?,?,?,?) "
                 "ON CONFLICT(user_id, app_id) DO UPDATE SET version = excluded.version, seen_at = excluded.seen_at",
                 (user_id, app_id, loaded.manifest.version, time.time()))
