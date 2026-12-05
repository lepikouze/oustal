"""Test kit for Trips, imported by each test module (not a conftest.py, which would shadow the core's ``conftest``): a
throw-away core with the app installed from this folder (the same checks as an archive), the signed-in owner, other
apps installed from the repository when a test needs them (Calendar, Tasks, Notes), helpers to add accounts with their
own browser session, and the app's modules as loaded by the core."""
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
sys.path.insert(0, str(ROOT / "tests"))
APP = "/apps/trips"
VERSION = re.search(r'^version = "([^"]+)"', (APP_DIR / "oustal-app.toml").read_text(), re.M).group(1)


class Trips:
    def __init__(self, tmp_path, apps=()):
        from oustal_sdk.testing import AppHarness
        self.h = AppHarness(APP_DIR, tmp_path / "data")
        self.core = self.h.core
        self.app = self.h.app
        self.client = self.h.client
        self.user = self.h.user
        self.apps = list(apps)
        for app in apps:
            self.core.store.install_from_folder(ROOT / "apps" / app, actor=self.user)
            self.add_app(self.user, app)

    def add_app(self, user, app):
        with self.core.db.tx() as conn:
            conn.execute("INSERT OR IGNORE INTO user_apps(user_id, app_id, position) VALUES (?, ?, 1)", (user["id"], app))

    def mod(self, name):
        return importlib.import_module(self.core.host.loaded["trips"].module_name + "." + name)

    def headers(self, client=None):
        page = (client or self.client).get("/account")
        token = re.search(r'<meta name="csrf" content="([^"]+)"', page.text).group(1)
        return {"X-CSRF-Token": token, "X-Requested-With": "fetch"}

    def post(self, path, data=None, client=None, **kw):
        return (client or self.client).post(APP + path, data=data or {}, headers=self.headers(client), **kw)

    def form(self, path, data=None, client=None):
        """A plain form post (no JavaScript): the CSRF field, no fetch header; the redirect is not followed."""
        c = client or self.client
        token = re.search(r'<meta name="csrf" content="([^"]+)"', c.get("/account").text).group(1)
        return c.post(APP + path, data={"_csrf": token, **(data or {})}, follow_redirects=False)

    def add_user(self, username, password=password_for("member"), add_app=True, apps=()):
        from fastapi.testclient import TestClient
        from oustal import accounts
        with self.core.db.tx() as conn:
            uid = accounts.create(conn, username, password, role="member", display_name=username.title(), email=f"{username}@example.org")
            if add_app:
                conn.execute("INSERT OR IGNORE INTO user_apps(user_id, app_id, position) VALUES (?, 'trips', 0)", (uid,))
            for a in apps:
                conn.execute("INSERT OR IGNORE INTO user_apps(user_id, app_id, position) VALUES (?, ?, 1)", (uid, a))
            user = accounts.get(conn, uid)
        c = TestClient(self.app)
        page = c.get("/auth/login")
        token = re.search(r'name="_csrf" value="([^"]+)"', page.text).group(1)
        assert c.post("/auth/login", data={"_csrf": token, "username": username, "password": password}, follow_redirects=False).status_code == 303
        return user, c

    def row(self, user=None):
        from oustal import accounts
        with self.core.db.tx() as conn:
            return accounts.get(conn, (user or self.user)["id"])

    def ctx(self, user=None):
        return self.core.host.context("trips", self.row(user))

    def run(self, name, user=None, **args):
        return self.core.host.run_ai_action(self.row(user), "trips__" + name, args)

    def call(self, name, user=None, **args):
        """Another app's action, as the person."""
        return self.core.host.run_ai_action(self.row(user), name, args)

    def conn(self):
        import sqlite3
        c = sqlite3.connect(str(self.core.host.db_path("trips")))
        c.row_factory = sqlite3.Row
        return c

    def trip(self, where="Lisbonne", start="2027-03-10", end="2027-03-14", **extra):
        r = self.post("/new", {"destinations": where, "start": start, "end": end, "me": "1", **extra})
        assert r.status_code == 200, r.text
        return int(re.search(r"/t/(\d+)/", r.json()["redirect"]).group(1))

    def booking(self, tid, **data):
        r = self.post(f"/t/{tid}/bookings", data)
        assert r.status_code == 200, r.text
        return int(re.search(r"b=(\d+)", r.json()["redirect"]).group(1))

    def run_jobs(self, name="calendar"):
        loaded = self.core.host.loaded["trips"]
        job = next(j for j in loaded.spec.jobs if j.name == name)
        with self.core.host.context("trips", None) as ctx:
            return job.run(ctx)


@pytest.fixture
def tp(tmp_path):
    t = Trips(tmp_path)
    yield t
    t.core.close()


@pytest.fixture
def tpx(tmp_path):
    """Trips with Calendar, Tasks and Notes on the owner's page."""
    t = Trips(tmp_path, apps=("calendar", "tasks", "notes"))
    yield t
    t.core.close()


def pure(name):
    """A module of the app imported on its own (pure functions), under a private package name."""
    import types
    pkg = "oustal_trips_pure"
    if pkg not in sys.modules:
        mod = types.ModuleType(pkg)
        mod.__path__ = [str(APP_DIR / "trips")]
        sys.modules[pkg] = mod
    return importlib.import_module(f"{pkg}.{name}")
