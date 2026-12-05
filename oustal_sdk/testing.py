"""Test harness for apps: boots a throw-away Oustal core with one app installed from its source folder.

    from oustal_sdk.testing import AppHarness

    def test_home(tmp_path):
        h = AppHarness("apps/hello", tmp_path)
        assert h.client.get("/apps/hello/").status_code == 200
        with h.context() as ctx:                     # the AppContext of the signed-in test user
            assert ctx.db.execute("SELECT COUNT(*) FROM greetings").fetchone()[0] == 0

The app goes through the same checks as a real install (manifest, core API, smoke import, migrations), so a passing
harness means the archive would install. The harness needs the Oustal core importable (true in the monorepo and in
CI); the app itself still only imports ``oustal_sdk``.
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from pathlib import Path

USERNAME = "tester"
PASSWORD = "Test-pass-1234!"


class AppHarness:
    def __init__(self, app_dir, data_dir):
        from fastapi.testclient import TestClient

        from oustal import accounts
        from oustal.config import Config
        from oustal.main import create_app

        self.app = create_app(Config.from_env(data=Path(data_dir), reminders_loop=False,
                                              bootstrap_admin=f"{USERNAME}:{PASSWORD}"))
        self.core = self.app.state.core
        self.core.sync_notifications = True
        with self.core.db.tx() as conn:
            self.user = accounts.by_username(conn, USERNAME)
        self.install = self.core.store.install_from_folder(Path(app_dir), actor=self.user)
        self.app_id = self.install["id"]
        self.client = TestClient(self.app)
        page = self.client.get("/auth/login")
        token = re.search(r'name="_csrf" value="([^"]+)"', page.text).group(1)
        self.client.post("/auth/login", data={"_csrf": token, "username": USERNAME, "password": PASSWORD})

    def csrf(self) -> str:
        page = self.client.get("/account")
        return re.search(r'<meta name="csrf" content="([^"]+)"', page.text).group(1)

    @contextmanager
    def context(self):
        """The AppContext the core would give the app for the test user (outside a request)."""
        from oustal import accounts
        with self.core.db.tx() as conn:
            user = accounts.get(conn, self.user["id"])
        with self.core.host.context(self.app_id, user) as ctx:
            yield ctx

    def notifications(self):
        from oustal import notify
        items, _ = notify.inbox(self.core, self.user["id"], limit=100)
        return items
