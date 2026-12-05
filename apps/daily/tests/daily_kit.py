"""Test kit for Daily, imported by each test module (not a conftest.py, which would shadow the core's ``conftest``): a
throw-away core with the app installed from this folder (the same checks as an archive), the signed-in owner, helpers
to add accounts with their own browser session, the app's modules as loaded by the core, a fake web (an
``httpx.MockTransport`` answering from fixtures, recording every request — nothing reaches the network), a fake
clock for pacing and for the app, and the fake model server of the core's tests."""
from __future__ import annotations

import importlib
import re
import sys
from pathlib import Path

import httpx
import pytest

APP_DIR = Path(__file__).resolve().parent.parent
ROOT = APP_DIR.parent.parent
FIX = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(ROOT))
from oustal_sdk.testing import password_for  # noqa: E402
sys.path.insert(0, str(ROOT / "tests"))
APP = "/apps/daily"
T0 = 1796000000.0          # 2026-11-30 01:13 UTC, the tests' "now" unless they move it


def fixture(name) -> bytes:
    return (FIX / name).read_bytes()


class Web:
    """URL -> (status, body, headers). Unknown addresses answer 404. ``requests`` keeps every URL asked, with its
    User-Agent."""

    def __init__(self):
        self.routes: dict[str, tuple] = {}
        self.requests: list[tuple[str, str]] = []

    def add(self, url, body, status=200, ctype="application/xml", headers=None):
        self.routes[url] = (status, body if isinstance(body, bytes) else body.encode(), {"content-type": ctype, **(headers or {})})
        return self

    def handler(self, request: httpx.Request):
        url = str(request.url)
        self.requests.append((url, request.headers.get("user-agent", "")))
        for key in (url, url.split("?")[0]):
            if key in self.routes:
                status, body, headers = self.routes[key]
                return httpx.Response(status, content=body, headers=headers)
        return httpx.Response(404, content=b"not found")

    def asked(self, part=""):
        return [u for u, _ in self.requests if part in u]


class FakeTime:
    """Monotonic clock and sleep for the polite pacing: sleeping moves the clock, nothing waits."""

    def __init__(self):
        self.t = 1000.0
        self.sleeps: list[float] = []

    def clock(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(round(s, 3))
        self.t += s


class Daily:
    def __init__(self, tmp_path):
        from oustal_sdk.testing import AppHarness
        self.h = AppHarness(APP_DIR, tmp_path / "data")
        self.core = self.h.core
        self.app = self.h.app
        self.client = self.h.client
        self.user = self.h.user
        self.web = Web()
        self.time = FakeTime()
        f = self.mod("fetch")
        f.TRANSPORT = httpx.MockTransport(self.web.handler)
        f.SLEEP = self.time.sleep
        f.CLOCK = self.time.clock
        f._host_last.clear()
        self.set_now(T0)

    def mod(self, name):
        return importlib.import_module(self.core.host.loaded["daily"].module_name + "." + name)

    def set_now(self, ts):
        self.mod("clock").NOW = float(ts)

    def headers(self, client=None):
        page = (client or self.client).get("/account")
        token = re.search(r'<meta name="csrf" content="([^"]+)"', page.text).group(1)
        return {"X-CSRF-Token": token, "X-Requested-With": "fetch"}

    def post(self, path, data=None, client=None, **kw):
        return (client or self.client).post(APP + path, data=data or {}, headers=self.headers(client), **kw)

    def add_user(self, username, password=password_for("member"), add_app=True):
        from fastapi.testclient import TestClient
        from oustal import accounts
        with self.core.db.tx() as conn:
            uid = accounts.create(conn, username, password, role="member", display_name=username.title(), email=f"{username}@example.org")
            if add_app:
                conn.execute("INSERT OR IGNORE INTO user_apps(user_id, app_id, position) VALUES (?, 'daily', 0)", (uid,))
            user = accounts.get(conn, uid)
        c = TestClient(self.app)
        page = c.get("/auth/login")
        token = re.search(r'name="_csrf" value="([^"]+)"', page.text).group(1)
        assert c.post("/auth/login", data={"_csrf": token, "username": username, "password": password}, follow_redirects=False).status_code == 303
        return user, c

    def ctx(self, user=None):
        from oustal import accounts
        with self.core.db.tx() as conn:
            row = accounts.get(conn, (user or self.user)["id"])
        return self.core.host.context("daily", row)

    def bg(self):
        return self.core.host.context("daily", None)

    def conn(self):
        import sqlite3
        c = sqlite3.connect(str(self.core.host.db_path("daily")))
        c.row_factory = sqlite3.Row
        return c

    def collect(self):
        with self.bg() as ctx:
            return self.mod("collect").run(ctx)

    def digest(self):
        with self.bg() as ctx:
            return self.mod("digest").run(ctx)

    def purge(self):
        with self.bg() as ctx:
            return self.mod("collect").purge(ctx)

    def add_source(self, url, user=None, name="", topic=None, weight=1.0):
        with self.ctx(user) as ctx:
            m = self.mod("model")
            return m.add_source(m.db(ctx), (user or self.user)["id"], url, name, topic, weight)[0]

    def add_topic(self, name, keywords="", weight=1.0, user=None):
        with self.ctx(user) as ctx:
            m = self.mod("model")
            return m.add_topic(m.db(ctx), (user or self.user)["id"], name, weight, keywords)

    def standard_web(self):
        """The fixture feeds at their addresses."""
        self.web.add("https://news.example.org/feed.xml", fixture("rss.xml"))
        self.web.add("https://ai.example.net/atom.xml", fixture("atom.xml"), ctype="application/atom+xml")
        self.web.add("https://broken.example.com/rss", fixture("malformed.xml"))
        self.web.add("https://github.com/acme/widget/releases.atom", fixture("github.atom"), ctype="application/atom+xml")
        self.web.add("https://news.example.org/proxmox-9-2", fixture("article.html"), ctype="text/html; charset=utf-8")
        return self.web

    def setup_ai(self, fake):
        from ai_kit import add_provider
        add_provider(self.core, fake.url)
        self.core.ai.queue_timeout = 20
        self.core.ai.timeouts = {"connect": 2.0, "idle": 5.0, "total": 30.0, "busy": 10.0}


@pytest.fixture
def dl(tmp_path):
    d = Daily(tmp_path)
    yield d
    d.core.close()


@pytest.fixture
def llm():
    from fake_llm import FakeLLM
    fake = FakeLLM().start()
    yield fake
    fake.stop()


def pure(name):
    """A module of the app imported on its own (pure functions), under a private package name."""
    import types
    pkg = "oustal_daily_pure"
    if pkg not in sys.modules:
        mod = types.ModuleType(pkg)
        mod.__path__ = [str(APP_DIR / "daily")]
        sys.modules[pkg] = mod
    return importlib.import_module(f"{pkg}.{name}")
