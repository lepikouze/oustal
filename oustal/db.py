"""The core database (``core.sqlite``): accounts, settings, notifications, installed apps.

Plain ``sqlite3``. The schema is upgraded at start with the numbered steps of ``SCHEMA`` (``PRAGMA user_version``).
Each app has its own database elsewhere (see ``appsys``); the core never reads them.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

SCHEMA = [
    # 1 — first schema
    """
    CREATE TABLE users (
        id INTEGER PRIMARY KEY,
        username TEXT NOT NULL UNIQUE COLLATE NOCASE,
        email TEXT NOT NULL DEFAULT '',
        display_name TEXT NOT NULL DEFAULT '',
        role TEXT NOT NULL DEFAULT 'member' CHECK (role IN ('admin', 'member')),
        password_hash TEXT NOT NULL DEFAULT '',
        oidc_sub TEXT UNIQUE,
        lang TEXT NOT NULL DEFAULT '',
        theme TEXT NOT NULL DEFAULT 'system' CHECK (theme IN ('system', 'light', 'dark')),
        avatar_color TEXT NOT NULL DEFAULT '',
        sidebar_collapsed INTEGER NOT NULL DEFAULT 0,
        active INTEGER NOT NULL DEFAULT 1,
        must_change_password INTEGER NOT NULL DEFAULT 0,
        sessions_after REAL NOT NULL DEFAULT 0,
        settings TEXT NOT NULL DEFAULT '{}',
        created_at REAL NOT NULL,
        last_login_at REAL,
        last_seen_at REAL
    );
    CREATE TABLE settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    CREATE TABLE user_integrations (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,
        data TEXT NOT NULL DEFAULT '{}',
        updated_at REAL NOT NULL,
        PRIMARY KEY (user_id, kind)
    );
    CREATE TABLE security_events (
        id INTEGER PRIMARY KEY,
        user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
        username TEXT NOT NULL DEFAULT '',
        kind TEXT NOT NULL,
        ip TEXT NOT NULL DEFAULT '',
        user_agent TEXT NOT NULL DEFAULT '',
        by_admin INTEGER NOT NULL DEFAULT 0,
        detail TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL
    );
    CREATE INDEX security_events_user ON security_events(user_id, created_at);
    CREATE TABLE notifications (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        app_id TEXT NOT NULL DEFAULT '',
        title TEXT NOT NULL,
        body TEXT NOT NULL DEFAULT '',
        link TEXT NOT NULL DEFAULT '',
        telegram TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL,
        read_at REAL
    );
    CREATE INDEX notifications_user ON notifications(user_id, read_at, created_at);
    CREATE TABLE apps (
        id TEXT PRIMARY KEY,
        version TEXT NOT NULL,
        previous_version TEXT,
        rollback_backup TEXT,
        state TEXT NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'error', 'removed')),
        error TEXT NOT NULL DEFAULT '',
        manifest TEXT NOT NULL DEFAULT '{}',
        installed_at REAL NOT NULL,
        updated_at REAL NOT NULL
    );
    CREATE TABLE app_events (
        id INTEGER PRIMARY KEY,
        app_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        from_version TEXT NOT NULL DEFAULT '',
        to_version TEXT NOT NULL DEFAULT '',
        detail TEXT NOT NULL DEFAULT '',
        username TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL
    );
    CREATE TABLE user_apps (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        app_id TEXT NOT NULL,
        position INTEGER NOT NULL DEFAULT 0,
        pinned INTEGER NOT NULL DEFAULT 0,
        pin_position INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (user_id, app_id)
    );
    CREATE TABLE app_state (
        app_id TEXT NOT NULL,
        user_id INTEGER NOT NULL DEFAULT 0,
        key TEXT NOT NULL,
        value TEXT NOT NULL,
        PRIMARY KEY (app_id, user_id, key)
    );
    CREATE TABLE reminders_sent (
        app_id TEXT NOT NULL,
        user_id INTEGER NOT NULL,
        key TEXT NOT NULL,
        sent_at REAL NOT NULL,
        PRIMARY KEY (app_id, user_id, key)
    );
    """,
    # 2 — lot 1: "Pick up where you left off" and the once-a-day morning summary
    """
    CREATE TABLE recent_opens (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        app_id TEXT NOT NULL DEFAULT '',
        kind TEXT NOT NULL,
        entity_id TEXT NOT NULL,
        title TEXT NOT NULL DEFAULT '',
        link TEXT NOT NULL DEFAULT '',
        detail TEXT NOT NULL DEFAULT '',
        opened_at REAL NOT NULL,
        PRIMARY KEY (user_id, app_id, kind, entity_id)
    );
    CREATE INDEX recent_opens_user ON recent_opens(user_id, opened_at);
    CREATE TABLE morning_sent (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        day TEXT NOT NULL,
        sent_at REAL NOT NULL,
        PRIMARY KEY (user_id, day)
    );
    """,
    # 3 — lot 3: tags common to every app, personal to each account (decision 13); apps keep their own assignments
    """
    CREATE TABLE tags (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        color TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL
    );
    CREATE UNIQUE INDEX tags_user_name ON tags(user_id, name COLLATE NOCASE);
    """,
    # 4 — lot 5: conversations (chat and Ask AI), MCP tokens for Hermes, token usage, AI tasks and the prompt library
    """
    CREATE TABLE conversations (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        kind TEXT NOT NULL DEFAULT 'chat' CHECK (kind IN ('chat', 'ask')),
        scope TEXT NOT NULL DEFAULT '',
        title TEXT NOT NULL DEFAULT '',
        title_auto INTEGER NOT NULL DEFAULT 1,
        model TEXT NOT NULL DEFAULT '',
        temporary INTEGER NOT NULL DEFAULT 0,
        expires_at REAL,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    );
    CREATE INDEX conversations_user ON conversations(user_id, kind, updated_at);
    CREATE TABLE messages (
        id INTEGER PRIMARY KEY,
        conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
        content TEXT NOT NULL DEFAULT '',
        tools TEXT NOT NULL DEFAULT '[]',
        model TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'done',
        error TEXT NOT NULL DEFAULT '',
        prompt_tokens INTEGER NOT NULL DEFAULT 0,
        completion_tokens INTEGER NOT NULL DEFAULT 0,
        undone_at REAL,
        created_at REAL NOT NULL
    );
    CREATE INDEX messages_conversation ON messages(conversation_id, id);
    CREATE TABLE mcp_tokens (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        name TEXT NOT NULL DEFAULT '',
        prefix TEXT NOT NULL,
        token_hash TEXT NOT NULL UNIQUE,
        created_at REAL NOT NULL,
        last_used_at REAL,
        revoked_at REAL
    );
    CREATE TABLE ai_usage (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        model TEXT NOT NULL,
        day TEXT NOT NULL,
        requests INTEGER NOT NULL DEFAULT 0,
        prompt_tokens INTEGER NOT NULL DEFAULT 0,
        completion_tokens INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (user_id, model, day)
    );
    CREATE TABLE ai_tasks (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        prompt TEXT NOT NULL,
        model TEXT NOT NULL DEFAULT '',
        apps TEXT NOT NULL DEFAULT '[]',
        frequency TEXT NOT NULL DEFAULT 'daily',
        hour INTEGER,
        minute INTEGER NOT NULL DEFAULT 0,
        weekdays TEXT NOT NULL DEFAULT '[0]',
        day_of_month INTEGER,
        interval_minutes INTEGER,
        timezone TEXT NOT NULL DEFAULT 'Europe/Paris',
        enabled INTEGER NOT NULL DEFAULT 1,
        notify_mode TEXT NOT NULL DEFAULT 'failures',
        concurrency TEXT NOT NULL DEFAULT 'allow',
        retention_runs INTEGER NOT NULL DEFAULT 30,
        next_run_at REAL,
        last_run_at REAL,
        last_status TEXT NOT NULL DEFAULT '',
        failures INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    );
    CREATE INDEX ai_tasks_due ON ai_tasks(enabled, next_run_at);
    CREATE TABLE ai_task_runs (
        id INTEGER PRIMARY KEY,
        task_id INTEGER NOT NULL REFERENCES ai_tasks(id) ON DELETE CASCADE,
        title TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'pending',
        trigger TEXT NOT NULL DEFAULT 'schedule',
        slot REAL,
        model TEXT NOT NULL DEFAULT '',
        output TEXT NOT NULL DEFAULT '',
        error TEXT NOT NULL DEFAULT '',
        tools TEXT NOT NULL DEFAULT '[]',
        prompt_tokens INTEGER NOT NULL DEFAULT 0,
        completion_tokens INTEGER NOT NULL DEFAULT 0,
        started_at REAL,
        finished_at REAL,
        created_at REAL NOT NULL
    );
    CREATE INDEX ai_task_runs_task ON ai_task_runs(task_id, id);
    CREATE UNIQUE INDEX ai_task_runs_slot ON ai_task_runs(task_id, slot);
    CREATE TABLE ai_library (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('prompt', 'automation', 'tool')),
        phrases TEXT NOT NULL DEFAULT '[]',
        body TEXT NOT NULL DEFAULT '',
        target TEXT NOT NULL DEFAULT '',
        args TEXT NOT NULL DEFAULT '{}',
        reply TEXT NOT NULL DEFAULT '',
        enabled INTEGER NOT NULL DEFAULT 1,
        confirm INTEGER NOT NULL DEFAULT 0,
        shared INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    );
    CREATE TABLE ai_library_runs (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        item_id INTEGER REFERENCES ai_library(id) ON DELETE SET NULL,
        name TEXT NOT NULL DEFAULT '',
        source TEXT NOT NULL DEFAULT 'library',
        ok INTEGER NOT NULL DEFAULT 1,
        utterance TEXT NOT NULL DEFAULT '',
        detail TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL
    );
    CREATE INDEX ai_library_runs_user ON ai_library_runs(user_id, id);
    """,
    # 5 — lot 5.1: model providers (OpenAI-compatible, Anthropic, Gemini…) and custom models; the old single server
    # setting is moved into a provider by ``oustal.ai.providers.migrate_legacy`` at start
    """
    CREATE TABLE ai_providers (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        kind TEXT NOT NULL,
        base_url TEXT NOT NULL DEFAULT '',
        api_key TEXT NOT NULL DEFAULT '',
        enabled INTEGER NOT NULL DEFAULT 1,
        local INTEGER NOT NULL DEFAULT 0,
        catalogue TEXT NOT NULL DEFAULT '[]',
        selected TEXT,
        checked_at REAL NOT NULL DEFAULT 0,
        last_error TEXT NOT NULL DEFAULT '',
        position INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    );
    CREATE TABLE ai_custom_models (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        base TEXT NOT NULL,
        system_prompt TEXT NOT NULL DEFAULT '',
        enabled INTEGER NOT NULL DEFAULT 1,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    );
    """,
    # 6 (0.5.5): the news ("Nouveautés") of an app each person has opened, for the "New" dot after an update.
    """
    CREATE TABLE news_seen (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        app_id TEXT NOT NULL,
        version TEXT NOT NULL,
        seen_at REAL NOT NULL,
        PRIMARY KEY (user_id, app_id)
    );
    """,
    # 7 (0.6.0): several app registries, and the source of each installed app (``oustal.appsys.registries``)
    """
    CREATE TABLE registries (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL CHECK (kind IN ('forgejo', 'github', 'local')),
        address TEXT NOT NULL,
        token TEXT NOT NULL DEFAULT '',
        env TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL
    );
    ALTER TABLE apps ADD COLUMN source TEXT NOT NULL DEFAULT '';
    """,
    # 8 (0.6.1): files attached to chat messages (``oustal.ai.files``), web search per chat and the sources of an answer
    """
    CREATE TABLE chat_files (
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        conversation_id INTEGER REFERENCES conversations(id) ON DELETE CASCADE,
        message_id INTEGER REFERENCES messages(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        mime TEXT NOT NULL DEFAULT '',
        kind TEXT NOT NULL CHECK (kind IN ('image', 'text')),
        size INTEGER NOT NULL DEFAULT 0,
        path TEXT NOT NULL,
        text TEXT NOT NULL DEFAULT '',
        truncated INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL
    );
    CREATE INDEX chat_files_message ON chat_files(message_id);
    CREATE INDEX chat_files_user ON chat_files(user_id, conversation_id);
    ALTER TABLE conversations ADD COLUMN web_mode TEXT NOT NULL DEFAULT '';
    ALTER TABLE messages ADD COLUMN sources TEXT NOT NULL DEFAULT '[]';
    """,
]


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._local = threading.local()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), isolation_level=None, timeout=15, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    @contextmanager
    def tx(self):
        """One transaction: committed when the block ends, rolled back on error.

        Transactions never nest: a second one opened by the same thread would wait for the first forever, so it is
        refused at once (pass the connection down instead)."""
        if getattr(self._local, "open", False):
            raise RuntimeError("nested core transaction: pass the connection down instead")
        conn = self.connect()
        self._local.open = True
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            self._local.open = False
            conn.close()

    def upgrade(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = self.connect()
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            current = conn.execute("PRAGMA user_version").fetchone()[0]
            for number, script in enumerate(SCHEMA, start=1):
                if number <= current:
                    continue
                conn.execute("BEGIN")
                buf = ""
                for line in script.splitlines(keepends=True):
                    buf += line
                    if sqlite3.complete_statement(buf):
                        if buf.strip():
                            conn.execute(buf)
                        buf = ""
                conn.execute(f"PRAGMA user_version = {number}")
                conn.execute("COMMIT")
        finally:
            conn.close()


# --- Small helpers -----------------------------------------------------------------------------------------------

def one(conn, sql, *args):
    row = conn.execute(sql, args).fetchone()
    return dict(row) if row else None


def all_(conn, sql, *args):
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def get_setting(conn, key, default=None):
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def set_setting(conn, key, value):
    conn.execute("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 (key, json.dumps(value)))


def log_event(conn, kind, user=None, request=None, by_admin=False, detail="", username=None):
    """Security / account event, shown in "Recent activity" and in the admin journal."""
    ip, ua = "", ""
    if request is not None:
        ip = request.client.host if request.client else ""
        ua = (request.headers.get("user-agent") or "")[:200]
    conn.execute(
        "INSERT INTO security_events(user_id, username, kind, ip, user_agent, by_admin, detail, created_at) VALUES (?,?,?,?,?,?,?,?)",
        ((user or {}).get("id"), username or (user or {}).get("username", ""), kind, ip, ua, int(by_admin), detail[:300], time.time()))
