"""Test kit for Notes, imported by each test module (not a conftest.py, which would shadow the core's ``conftest``
module): a throw-away core with the app installed from this folder (the same checks as an archive), the signed-in
owner, and helpers to add more accounts with their own browser session."""
from __future__ import annotations

import importlib
import re
import sys
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parent.parent
ROOT = APP_DIR.parent.parent
sys.path.insert(0, str(ROOT))
from oustal_sdk.testing import password_for  # noqa: E402
sys.path.insert(0, str(APP_DIR))          # the pure module (body) is tested directly

APP = "/apps/notes"


class Notes:
    def __init__(self, tmp_path):
        from oustal_sdk.testing import AppHarness
        self.h = AppHarness(APP_DIR, tmp_path / "data")
        self.core = self.h.core
        self.app = self.h.app
        self.client = self.h.client
        self.user = self.h.user

    @property
    def model(self):
        return importlib.import_module(self.core.host.loaded["notes"].module_name + ".model")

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
                conn.execute("INSERT OR IGNORE INTO user_apps(user_id, app_id, position) VALUES (?, 'notes', 0)", (uid,))
            user = accounts.get(conn, uid)
        c = TestClient(self.app)
        page = c.get("/auth/login")
        token = re.search(r'name="_csrf" value="([^"]+)"', page.text).group(1)
        assert c.post("/auth/login", data={"_csrf": token, "username": username, "password": password},
                      follow_redirects=False).status_code == 303
        return user, c

    def ctx(self, user=None):
        from oustal import accounts
        with self.core.db.tx() as conn:
            row = accounts.get(conn, (user or self.user)["id"])
        return self.core.host.context("notes", row)

    def post(self, path, data=None, client=None, status=200, form=False):
        c = client or self.client
        if form:
            r = c.post(APP + path, data=data or {}, headers=self.headers(c))
        else:
            r = c.post(APP + path, json=data or {}, headers=self.headers(c))
        assert r.status_code == status, (path, r.status_code, r.text[:300])
        return r.json() if r.headers.get("content-type", "").startswith("application/json") else r

    def create(self, client=None, **fields):
        return self.post("/notes", fields, client=client)["id"]


@pytest.fixture
def nt(tmp_path):
    n = Notes(tmp_path)
    yield n
    n.core.close()
