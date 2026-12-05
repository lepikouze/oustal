"""Test kit for Tasks & reminders, imported by each test module (not a conftest.py, which would shadow the core's
``conftest`` module): a throw-away core with the app installed from this folder (the same checks as an archive), the
signed-in owner, and helpers to add more accounts with their own browser session."""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parent.parent
ROOT = APP_DIR.parent.parent
sys.path.insert(0, str(ROOT))
from oustal_sdk.testing import password_for  # noqa: E402
sys.path.insert(0, str(APP_DIR))          # pure modules (quick, recur) are tested directly


class Tasks:
    def __init__(self, tmp_path):
        from oustal_sdk.testing import AppHarness
        self.h = AppHarness(APP_DIR, tmp_path / "data")
        self.core = self.h.core
        self.app = self.h.app
        self.client = self.h.client
        self.user = self.h.user

    def headers(self, client=None):
        page = (client or self.client).get("/account")
        token = re.search(r'<meta name="csrf" content="([^"]+)"', page.text).group(1)
        return {"X-CSRF-Token": token, "X-Requested-With": "fetch"}

    def add_user(self, username, password=password_for("member"), add_app=True):
        """Another account, signed in in its own client, with the app on its Apps page."""
        from fastapi.testclient import TestClient
        from oustal import accounts
        with self.core.db.tx() as conn:
            uid = accounts.create(conn, username, password, role="member", display_name=username.title(),
                                  email=f"{username}@example.org")
            if add_app:
                conn.execute("INSERT OR IGNORE INTO user_apps(user_id, app_id, position) VALUES (?, 'tasks', 0)", (uid,))
            user = accounts.get(conn, uid)
        c = TestClient(self.app)
        page = c.get("/auth/login")
        token = re.search(r'name="_csrf" value="([^"]+)"', page.text).group(1)
        assert c.post("/auth/login", data={"_csrf": token, "username": username, "password": password},
                      follow_redirects=False).status_code == 303
        return user, c

    def ctx(self, user=None):
        """The AppContext of a user (the owner by default), outside a request."""
        from oustal import accounts
        with self.core.db.tx() as conn:
            row = accounts.get(conn, (user or self.user)["id"])
        return self.core.host.context("tasks", row)

    def add(self, text, client=None, **fields):
        r = (client or self.client).post("/apps/tasks/add", data={"text": text, **fields}, headers=self.headers(client))
        assert r.status_code == 200, r.text
        return r.json()["id"]


@pytest.fixture
def tk(tmp_path):
    t = Tasks(tmp_path)
    yield t
    t.core.close()
