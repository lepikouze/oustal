"""The morning summary (decision 3): one message a day with the day ahead, in the inbox and on Telegram.

Set in the account (and from the Today card): ``settings.morning_summary = {"on": bool, "time": "HH:MM"}``, off by
default. The core's background loop calls :func:`send_due` every minute: a person whose time has come — within
:data:`WINDOW`, so a server that was down at 08:00 still sends at 10:00 but not at noon — is claimed for the day by
one ``INSERT`` into ``morning_sent`` (primary key ``user_id, day``), so restarts or overlapping passes never send
twice. The text is built without AI from what apps contribute (SDK ``day`` hook); a day with nothing on sends nothing.
"""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timedelta, timezone

from . import accounts, i18n, notify
from .db import all_

log = logging.getLogger("oustal.morning")
WINDOW = timedelta(hours=3)
DEFAULT_TIME = "08:00"
PREF = "morning_summary"
_CLOCK = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def clock(value) -> str:
    s = str(value or "").strip()
    return s if _CLOCK.match(s) else DEFAULT_TIME


def valid_clock(value) -> bool:
    return bool(_CLOCK.match(str(value or "").strip()))


def prefs(user) -> dict:
    p = (user.get("settings") or {}).get(PREF) or {}
    if not isinstance(p, dict):
        p = {}
    return {"on": bool(p.get("on", False)), "time": clock(p.get("time"))}


def set_prefs(core, user_id, on: bool, at: str) -> dict:
    with core.db.tx() as conn:
        accounts.set_pref(conn, user_id, PREF, {"on": bool(on), "time": clock(at)})
        return prefs(accounts.get(conn, user_id))


def compose(core, user, now=None):
    """(title, body) of the summary for ``user``, or None when the day has nothing on."""
    from . import today
    from .web import user_tz
    now = (now or datetime.now(timezone.utc)).astimezone(user_tz(user))
    t = i18n.Translator(i18n.pick(user, "", core.config.default_lang))
    parts = today.day_parts(core, user, now)
    if not parts["summary"]:
        return None
    title = " · ".join(parts["summary"])
    timed = [a for a in parts["agenda"] if a["at"] is not None and not a["done"]]
    upcoming = [a for a in timed if (a["end"] or a["at"]) >= now] or timed
    all_day = [a for a in parts["agenda"] if a["at"] is None and not a["done"]]
    if upcoming:
        body = t("morning.first_up", time=upcoming[0]["at"].strftime("%H:%M"), title=upcoming[0]["title"])
    elif all_day:
        body = t("morning.all_day", title=all_day[0]["title"])
    elif parts["highlights"]:
        names = parts["highlights"]
        body = ", ".join(names[:3]) + (t("morning.more", n=len(names) - 3) if len(names) > 3 else "")
    else:
        body = t("morning.open_today")
    if parts.get("headlines"):                  # core API 1.8: news titles (Daily), on a line of their own
        news = t("morning.headlines", titles=" · ".join(h[:120] for h in parts["headlines"][:3]))
        return title[:200], body[:300] + "\n" + news[:420]
    return title[:200], body[:300]


def claim(core, user_id, day: str) -> bool:
    """Mark ``day`` as sent for this person; True only for the one caller that did."""
    with core.db.tx() as conn:
        cur = conn.execute("INSERT OR IGNORE INTO morning_sent(user_id, day, sent_at) VALUES (?,?,?)",
                           (user_id, day, time.time()))
        return cur.rowcount == 1


def due(user, now_utc) -> str | None:
    """The local day to send for, when this person's time has come (within the catch-up window), else None."""
    from .web import user_tz
    p = prefs(user)
    if not p["on"]:
        return None
    local = now_utc.astimezone(user_tz(user))
    h, m = (int(x) for x in p["time"].split(":"))
    target = local.replace(hour=h, minute=m, second=0, microsecond=0)
    if target <= local < target + WINDOW:
        return local.date().isoformat()
    return None


def send(core, user, now=None) -> bool:
    """Compose and deliver now (inbox + Telegram). False when the day is empty."""
    text = compose(core, user, now)
    if text is None:
        return False
    notify.notify(core, user["id"], text[0], text[1], "/today", app_id="")
    return True


def send_due(core, now=None) -> int:
    """One pass of the scheduler: send to everyone whose time has come and who has not had today's yet."""
    now = now or datetime.now(timezone.utc)
    sent = 0
    with core.db.tx() as conn:
        users = [accounts.get(conn, r["id"]) for r in all_(conn, "SELECT id FROM users WHERE active = 1")]
    for user in users:
        day = due(user, now)
        if day is None or not claim(core, user["id"], day):
            continue
        try:
            if send(core, user, now):
                sent += 1
        except Exception:                       # one person's failure never stops the others
            log.exception("morning summary for user %s failed", user["id"])
    return sent
