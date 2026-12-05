"""Notifications (decision 2): an inbox inside Oustal, and the same message on Telegram when it is set up.

Apps call ``ctx.notify(...)``; core code calls :func:`notify`. The Telegram bot token is a server setting (one bot for
the house) that an account may override; each account sets its own chat id.
"""
from __future__ import annotations

import logging
import time

import httpx

from . import accounts
from .db import all_, one
from .security import safe_link

log = logging.getLogger("oustal.notify")
TELEGRAM_API = "https://api.telegram.org"


def notify(core, user_id: int, title: str, body: str = "", link: str = "", app_id: str = "") -> int:
    """Store the notification in the user's inbox and send it to Telegram when configured. Returns its id."""
    title, body, link = (title or "").strip()[:200] or "Oustal", (body or "").strip()[:2000], safe_link(link)
    with core.db.tx() as conn:
        if not one(conn, "SELECT id FROM users WHERE id = ? AND active = 1", user_id):
            raise ValueError("unknown user")
        cur = conn.execute("INSERT INTO notifications(user_id, app_id, title, body, link, created_at) VALUES (?,?,?,?,?,?)",
                           (user_id, app_id, title, body, link, time.time()))
        nid = cur.lastrowid
        target = telegram_target(core, conn, user_id)
    if target:
        text = title + ("\n" + body if body else "")
        if link.startswith("/"):
            base = core.public_url()                 # without a public address a relative link is useless there
            if base:
                text += "\n" + base + link
        elif link:
            text += "\n" + link
        core.background(_deliver, core, nid, target, text)
    return nid


def telegram_target(core, conn, user_id):
    """(bot token, chat id) for this account, or None."""
    mine = accounts.get_integration(conn, core.sealer, user_id, "telegram")
    chat_id = str(mine.get("chat_id") or "").strip()
    token = mine.get("bot_token") or core.settings.get("telegram", conn)["bot_token"]
    return (token, chat_id) if token and chat_id else None


def send_telegram(core, token: str, chat_id: str, text: str):
    with httpx.Client(**core.http_kwargs(timeout=10)) as client:
        r = client.post(f"{TELEGRAM_API}/bot{token}/sendMessage",
                        json={"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": True})
    if r.status_code != 200 or not r.json().get("ok"):
        raise RuntimeError(f"Telegram answered {r.status_code}")


def _deliver(core, nid, target, text):
    token, chat_id = target
    try:
        send_telegram(core, token, chat_id, text)
        status = "sent"
    except Exception as exc:                 # network, bad token, blocked bot: the inbox copy is what counts
        status = "error: " + str(exc)[:150]
        log.warning("telegram delivery failed: %s", exc)
    with core.db.tx() as conn:
        conn.execute("UPDATE notifications SET telegram = ? WHERE id = ?", (status, nid))


def inbox(core, user_id, limit=30):
    with core.db.tx() as conn:
        items = all_(conn, "SELECT * FROM notifications WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT ?",
                     user_id, limit)
        unread = conn.execute("SELECT COUNT(*) FROM notifications WHERE user_id = ? AND read_at IS NULL",
                              (user_id,)).fetchone()[0]
    return items, unread


def unread_count(conn, user_id) -> int:
    return conn.execute("SELECT COUNT(*) FROM notifications WHERE user_id = ? AND read_at IS NULL", (user_id,)).fetchone()[0]


def mark_read(core, user_id, notification_id=None):
    with core.db.tx() as conn:
        if notification_id is None:
            conn.execute("UPDATE notifications SET read_at = ? WHERE user_id = ? AND read_at IS NULL", (time.time(), user_id))
        else:
            conn.execute("UPDATE notifications SET read_at = ? WHERE user_id = ? AND id = ? AND read_at IS NULL",
                         (time.time(), user_id, notification_id))
