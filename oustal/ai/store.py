"""Conversations and messages (core database). A conversation belongs to one person and is never shared (the reference
app has no chat sharing between accounts). ``kind`` is ``chat`` (the chat page, listed in the sidebar) or ``ask`` (an
Ask AI thread of a page or an app, kept per person and per place, not listed until it is opened in the chat).

A temporary chat (decision 17) is deleted when its page is left; ``expires_at`` (24 h) is the safety net.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta

from ..db import all_, one

TEMP_TTL = 24 * 3600
TITLE_MAX = 80


class NotFound(Exception):
    pass


def provisional_title(text: str, limit: int = 40) -> str:
    """First line of the first message, cut at a word ("…")."""
    line = next((ln.strip() for ln in (text or "").splitlines() if ln.strip()), "")
    line = re.sub(r"\s+", " ", line)
    if len(line) <= limit:
        return line
    cut = line[:limit].rsplit(" ", 1)[0] or line[:limit]
    return cut.rstrip(" ,.;:") + "…"


def clean_title(text: str) -> str:
    s = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    s = re.sub(r"^(title|titre)\s*:\s*", "", s, flags=re.I)
    s = s.strip().strip("\"'«»“”*#`").strip()
    s = s.rstrip(".!?;:")
    return s[:TITLE_MAX]


def create(conn, user_id, kind="chat", scope="", model="", temporary=False, title="") -> int:
    now = time.time()
    cur = conn.execute("INSERT INTO conversations(user_id, kind, scope, title, model, temporary, expires_at, created_at, updated_at) "
                       "VALUES (?,?,?,?,?,?,?,?,?)",
                       (user_id, kind, scope, title, model, int(bool(temporary)), now + TEMP_TTL if temporary else None, now, now))
    return cur.lastrowid


def get(conn, user_id, conv_id):
    row = one(conn, "SELECT * FROM conversations WHERE id = ? AND user_id = ?", conv_id, user_id)
    if not row:
        raise NotFound(conv_id)
    if row["expires_at"] and row["expires_at"] < time.time():
        raise NotFound(conv_id)
    return row


def ask_thread(conn, user_id, scope):
    """The Ask AI thread of a place (created on the first question)."""
    return one(conn, "SELECT * FROM conversations WHERE user_id = ? AND kind = 'ask' AND scope = ? ORDER BY id DESC LIMIT 1",
               user_id, scope)


def touch(conn, conv_id):
    now = time.time()
    conn.execute("UPDATE conversations SET updated_at = ?, expires_at = CASE WHEN temporary = 1 THEN ? ELSE expires_at END "
                 "WHERE id = ?", (now, now + TEMP_TTL, conv_id))


def rename(conn, user_id, conv_id, title):
    get(conn, user_id, conv_id)
    title = re.sub(r"\s+", " ", (title or "")).strip()[:TITLE_MAX]
    conn.execute("UPDATE conversations SET title = ?, title_auto = 0 WHERE id = ?", (title, conv_id))
    return title


def set_auto_title(conn, conv_id, title):
    conn.execute("UPDATE conversations SET title = ? WHERE id = ? AND title_auto = 1", (title[:TITLE_MAX], conv_id))


def delete(conn, user_id, conv_id):
    get(conn, user_id, conv_id)
    conn.execute("DELETE FROM conversations WHERE id = ?", (conv_id,))


def set_web_mode(conn, user_id, conv_id, mode):
    get(conn, user_id, conv_id)
    conn.execute("UPDATE conversations SET web_mode = ? WHERE id = ?", (mode, conv_id))


def keep(conn, user_id, conv_id):
    """A temporary chat becomes a normal one."""
    get(conn, user_id, conv_id)
    conn.execute("UPDATE conversations SET temporary = 0, expires_at = NULL WHERE id = ?", (conv_id,))


def to_chat(conn, user_id, conv_id):
    """An Ask AI thread continues in the chat page (it then shows in the sidebar)."""
    get(conn, user_id, conv_id)
    conn.execute("UPDATE conversations SET kind = 'chat', scope = '', updated_at = ? WHERE id = ?", (time.time(), conv_id))


def purge_expired(conn, now=None) -> int:
    return conn.execute("DELETE FROM conversations WHERE expires_at IS NOT NULL AND expires_at < ?", (now or time.time(),)).rowcount


def add_message(conn, conv_id, role, content, model="", tools=None, status="done", error="", prompt_tokens=0,
                completion_tokens=0, sources=None) -> int:
    cur = conn.execute("INSERT INTO messages(conversation_id, role, content, tools, model, status, error, prompt_tokens, "
                       "completion_tokens, sources, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (conv_id, role, content, json.dumps(tools or [], default=str), model, status, error, prompt_tokens,
                        completion_tokens, json.dumps(sources or [], ensure_ascii=False), time.time()))
    touch(conn, conv_id)
    return cur.lastrowid


def _decode(conn, rows):
    """Tools and sources decoded, the attached files (``files``: rows of ``chat_files``) added."""
    from .files import of_messages
    attached = of_messages(conn, [r["id"] for r in rows if r["role"] == "user"])
    for r in rows:
        r["tools"] = json.loads(r["tools"] or "[]")
        r["sources"] = json.loads(r.get("sources") or "[]")
        r["files"] = attached.get(r["id"], [])
    return rows


def messages(conn, conv_id, limit=500):
    rows = all_(conn, "SELECT * FROM (SELECT * FROM messages WHERE conversation_id = ? ORDER BY id DESC LIMIT ?) ORDER BY id",
                conv_id, limit)
    return _decode(conn, rows)


def message(conn, user_id, message_id):
    row = one(conn, "SELECT m.*, c.user_id FROM messages m JOIN conversations c ON c.id = m.conversation_id "
                    "WHERE m.id = ? AND c.user_id = ?", message_id, user_id)
    if not row:
        raise NotFound(message_id)
    return _decode(conn, [row])[0]


def delete_from(conn, conv_id, message_id):
    """Delete a message and everything after it (regenerate, edit and resend)."""
    conn.execute("DELETE FROM messages WHERE conversation_id = ? AND id >= ?", (conv_id, message_id))


def recents(conn, user_id, tz, limit=60, now=None):
    """The sidebar list: (group key, rows) for today, the last 7 and the last 30 days (newest first)."""
    now = now or datetime.now(tz)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    bounds = [("today", start.timestamp()), ("week", (start - timedelta(days=7)).timestamp()),
              ("month", (start - timedelta(days=30)).timestamp())]
    rows = all_(conn, "SELECT c.id, c.title, c.updated_at FROM conversations c WHERE c.user_id = ? AND c.kind = 'chat' "
                      "AND c.temporary = 0 AND c.updated_at >= ? AND EXISTS (SELECT 1 FROM messages m WHERE m.conversation_id = c.id) "
                      "ORDER BY c.updated_at DESC LIMIT ?", user_id, bounds[-1][1], limit)
    groups = []
    for key, since in bounds:
        items = [r for r in rows if r["updated_at"] >= since and not any(r in g[1] for g in groups)]
        if items:
            groups.append((key, items))
    return groups


def search(conn, user_id, query="", since=None, until=None, limit=20):
    """Keyword search of the person's chats (title and messages, every word must match); with a period and no words,
    the chats active in that period. Returns rows with a snippet."""
    words = [w for w in re.split(r"\s+", (query or "").strip()) if w][:8]
    where = ["c.user_id = ?", "c.kind = 'chat'", "c.temporary = 0"]
    args: list = [user_id]
    if since is not None:
        where.append("EXISTS (SELECT 1 FROM messages p WHERE p.conversation_id = c.id AND p.created_at >= ?"
                     + (" AND p.created_at < ?" if until is not None else "") + ")")
        args += [since] + ([until] if until is not None else [])
    elif until is not None:
        where.append("EXISTS (SELECT 1 FROM messages p WHERE p.conversation_id = c.id AND p.created_at < ?)")
        args.append(until)
    for w in words:
        like = "%" + w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where.append("(c.title LIKE ? ESCAPE '\\' OR EXISTS (SELECT 1 FROM messages q WHERE q.conversation_id = c.id "
                     "AND q.content LIKE ? ESCAPE '\\'))")
        args += [like, like]
    rows = all_(conn, f"SELECT c.id, c.title, c.updated_at FROM conversations c WHERE {' AND '.join(where)} "
                      f"ORDER BY c.updated_at DESC LIMIT ?", *args, limit)
    for r in rows:
        r["snippet"] = ""
        if words:
            hit = one(conn, "SELECT content FROM messages WHERE conversation_id = ? AND content LIKE ? ESCAPE '\\' ORDER BY id LIMIT 1",
                      r["id"], "%" + words[0].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
            if hit:
                text = re.sub(r"\s+", " ", hit["content"])
                i = text.lower().find(words[0].lower())
                start = max(0, i - 40)
                r["snippet"] = ("…" if start else "") + text[start:start + 120] + ("…" if len(text) > start + 120 else "")
    return rows
