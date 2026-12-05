"""Test kit for the Calendar, imported by each test module (not a conftest.py, which would shadow the core's
``conftest`` module): a throw-away core with the app installed from this folder (the same checks as an archive), the
signed-in owner, helpers to add accounts with their own browser session, and the app's modules as loaded by the core
(the package is named ``calendar`` like the standard module, so it is never put on ``sys.path``)."""
from __future__ import annotations

import importlib
import re
import sys
from datetime import datetime
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parent.parent
ROOT = APP_DIR.parent.parent
sys.path.insert(0, str(ROOT))
from oustal_sdk.testing import password_for  # noqa: E402
APP = "/apps/calendar"


class Cal:
    def __init__(self, tmp_path, extra_apps=()):
        from oustal_sdk.testing import AppHarness
        self.h = AppHarness(APP_DIR, tmp_path / "data")
        self.core = self.h.core
        self.app = self.h.app
        self.client = self.h.client
        self.user = self.h.user
        for folder in extra_apps:
            self.core.store.install_from_folder(Path(folder), actor=self.user)

    def mod(self, name):
        return importlib.import_module(self.core.host.loaded["calendar"].module_name + "." + name)

    def headers(self, client=None):
        page = (client or self.client).get("/account")
        token = re.search(r'<meta name="csrf" content="([^"]+)"', page.text).group(1)
        return {"X-CSRF-Token": token, "X-Requested-With": "fetch"}

    def add_user(self, username, password=password_for("member"), add_app=True, apps=("calendar",)):
        from fastapi.testclient import TestClient
        from oustal import accounts
        with self.core.db.tx() as conn:
            uid = accounts.create(conn, username, password, role="member", display_name=username.title(),
                                  email=f"{username}@example.org")
            if add_app:
                for i, a in enumerate(apps):
                    conn.execute("INSERT OR IGNORE INTO user_apps(user_id, app_id, position) VALUES (?, ?, ?)", (uid, a, i))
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
        return self.core.host.context("calendar", row)

    def hold_push(self):
        """Changes made here wait for a sync instead of being sent at once (as when the immediate push could not reach
        the server): what the tests of the conflict policy need, to change both sides between two syncs. The app
        module is imported afresh for each test core, so this never leaks into another test."""
        self.mod("model").push_soon = lambda *a, **k: None

    def bg(self):
        """The context a background job gets (no user)."""
        return self.core.host.context("calendar", None)

    def tz(self):
        with self.ctx() as ctx:
            return ctx.now().tzinfo

    def local(self, y, mo, d, h=0, mi=0):
        return datetime(y, mo, d, h, mi, tzinfo=self.tz())

    def quick(self, text, client=None):
        r = (client or self.client).post(APP + "/quick", data={"text": text}, headers=self.headers(client))
        assert r.status_code == 200, r.text
        return r.json()

    def create(self, client=None, **fields):
        data = {"title": "Test", "start_date": "2026-12-03", "start_time": "10:00", "end_date": "2026-12-03", "end_time": "11:00",
                "reminders_sent": "1", **fields}
        r = (client or self.client).post(APP + "/events", data=data, headers=self.headers(client))
        assert r.status_code == 200, r.text
        return r.json()["id"]


@pytest.fixture
def cal(tmp_path):
    c = Cal(tmp_path)
    yield c
    c.core.close()


def pure(name):
    """A module of the app imported on its own (pure functions: recur, quick, ical…), under a private package name."""
    import types
    pkg = "oustal_calendar_pure"
    if pkg not in sys.modules:
        mod = types.ModuleType(pkg)
        mod.__path__ = [str(APP_DIR / "calendar")]
        sys.modules[pkg] = mod
    return importlib.import_module(f"{pkg}.{name}")


# --- A real CalDAV server for the sync tests: Radicale in a temporary folder ------------------------------------------------

def _free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Radicale:
    def __init__(self, folder):
        import subprocess
        import time
        import urllib.request
        folder.mkdir(parents=True, exist_ok=True)
        self.port = _free_port()
        self.url = f"http://127.0.0.1:{self.port}/"
        (folder / "users").write_text(f"alice:{password_for('alice')}\nbob:{password_for('bob')}\n")
        (folder / "config").write_text(
            f"[server]\nhosts = 127.0.0.1:{self.port}\n[auth]\ntype = htpasswd\nhtpasswd_filename = {folder / 'users'}\n"
            f"htpasswd_encryption = plain\n[storage]\nfilesystem_folder = {folder / 'collections'}\n[rights]\ntype = owner_only\n"
            "[logging]\nlevel = warning\n")
        self.log = open(folder / "log", "w")
        self.proc = subprocess.Popen([sys.executable, "-m", "radicale", "--config", str(folder / "config")],
                                     stdout=self.log, stderr=subprocess.STDOUT)
        for _ in range(100):
            try:
                urllib.request.urlopen(self.url + ".web/", timeout=1)
                break
            except OSError:
                time.sleep(0.1)
        else:
            self.proc.kill()
            raise RuntimeError("Radicale did not start")

    def client(self, user="alice", password=None):
        dav = pure("caldav")
        return dav.Client(self.url, user, password or password_for(user))

    def make_calendar(self, name, user="alice", color="#3FA66B"):
        url = f"{self.url}{user}/{name.lower()}/"
        with self.client(user) as c:
            c.mkcalendar(url, name, color)
        return url

    def stop(self):
        self.proc.terminate()
        self.proc.wait(10)
        self.log.close()


@pytest.fixture
def radicale(tmp_path):
    r = Radicale(tmp_path / "radicale")
    yield r
    r.stop()
