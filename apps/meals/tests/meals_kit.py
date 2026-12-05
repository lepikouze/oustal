"""Test kit for Meals, imported by each test module (not a conftest.py, which would shadow the core's ``conftest``): a
throw-away core with the app installed from this folder (the same checks as an archive), the signed-in owner, helpers
to add accounts with their own browser session, the app's modules as loaded by the core, a fake web (an
``httpx.MockTransport`` answering from fixtures, recording every request — nothing reaches the network) with a fake
name resolver, and the fake model server of the core's tests."""
from __future__ import annotations

import importlib
import io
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
APP = "/apps/meals"
VERSION = re.search(r'^version = "([^"]+)"', (APP_DIR / "oustal-app.toml").read_text(), re.M).group(1)
PUBLIC_IP = "93.184.216.34"


def fixture(name) -> bytes:
    return (FIX / name).read_bytes()


def jpeg(w=800, h=600, exif=True, color=(200, 120, 60), orientation=None) -> bytes:
    """A JPEG made with Pillow, with GPS and camera EXIF (and an orientation) to check they are dropped."""
    from PIL import Image
    im = Image.new("RGB", (w, h), color)
    out = io.BytesIO()
    kw = {}
    if exif:
        ex = Image.Exif()
        ex[0x010F] = "SecretCam"                   # Make
        ex[0x0110] = "Model X"                     # Model
        ex[0x8825] = {1: "N", 2: (48.0, 51.0, 24.0), 3: "E", 4: (2.0, 21.0, 3.0)}   # GPS
        if orientation:
            ex[0x0112] = orientation
        kw["exif"] = ex.tobytes()
    im.save(out, "JPEG", quality=90, comment=b"secret comment", **kw)
    return out.getvalue()


class Web:
    """URL -> (status, body, headers). Unknown addresses answer 404. ``requests`` keeps every URL asked, with its
    User-Agent."""

    def __init__(self):
        self.routes: dict[str, tuple] = {}
        self.requests: list[tuple[str, str]] = []

    def add(self, url, body, status=200, ctype="text/html; charset=utf-8", headers=None):
        self.routes[url] = (status, body if isinstance(body, (bytes, type(iter([])))) or callable(body) else body.encode(),
                            {"content-type": ctype, **(headers or {})})
        return self

    def handler(self, request: httpx.Request):
        url = str(request.url)
        self.requests.append((url, request.headers.get("user-agent", "")))
        if url in self.routes:
            status, body, headers = self.routes[url]
            if callable(body):
                return body(request)
            return httpx.Response(status, content=body, headers=headers)
        return httpx.Response(404, content=b"not found")

    def asked(self, part=""):
        return [u for u, _ in self.requests if part in u]


class Meals:
    def __init__(self, tmp_path, apps=()):
        from oustal_sdk.testing import AppHarness
        self.h = AppHarness(APP_DIR, tmp_path / "data")
        self.core = self.h.core
        self.app = self.h.app
        self.client = self.h.client
        self.user = self.h.user
        for app in apps:
            self.core.store.install_from_folder(ROOT / "apps" / app, actor=self.user)
            with self.core.db.tx() as conn:
                conn.execute("INSERT OR IGNORE INTO user_apps(user_id, app_id, position) VALUES (?, ?, 1)", (self.user["id"], app))
        self.web = Web()
        self.names = {}
        f = self.mod("fetch")
        f.TRANSPORT = httpx.MockTransport(self.web.handler)
        f.RESOLVE = lambda host: [self.names.get(host, PUBLIC_IP)]

    def mod(self, name):
        return importlib.import_module(self.core.host.loaded["meals"].module_name + "." + name)

    def headers(self, client=None):
        page = (client or self.client).get("/account")
        token = re.search(r'<meta name="csrf" content="([^"]+)"', page.text).group(1)
        return {"X-CSRF-Token": token, "X-Requested-With": "fetch"}

    def post(self, path, data=None, client=None, files=None, **kw):
        return (client or self.client).post(APP + path, data=data or {}, files=files, headers=self.headers(client), **kw)

    def form(self, path, data=None, client=None, files=None):
        """A plain form post (no JavaScript): the CSRF field, no fetch header; the redirect is not followed."""
        c = client or self.client
        token = re.search(r'<meta name="csrf" content="([^"]+)"', c.get("/account").text).group(1)
        return c.post(APP + path, data={"_csrf": token, **(data or {})}, files=files, follow_redirects=False)

    def add_user(self, username, password=password_for("member"), add_app=True):
        from fastapi.testclient import TestClient
        from oustal import accounts
        with self.core.db.tx() as conn:
            uid = accounts.create(conn, username, password, role="member", display_name=username.title(), email=f"{username}@example.org")
            if add_app:
                conn.execute("INSERT OR IGNORE INTO user_apps(user_id, app_id, position) VALUES (?, 'meals', 0)", (uid,))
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
        return self.core.host.context("meals", self.row(user))

    def run(self, name, user=None, **args):
        return self.core.host.run_ai_action(self.row(user), "meals__" + name, args)

    def conn(self):
        import sqlite3
        c = sqlite3.connect(str(self.core.host.db_path("meals")))
        c.row_factory = sqlite3.Row
        return c

    def recipe(self, title="Crêpes", ingredients="250 g de farine\n4 œufs\n50 cl de lait\n1 pincée de sel", steps="Mélanger.\nCuire.",
               servings=4, **extra):
        r = self.post("/new", {"title": title, "ingredients": ingredients, "steps": steps, "servings": str(servings), **extra})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def setup_ai(self, fake):
        from ai_kit import add_provider
        add_provider(self.core, fake.url)
        self.core.ai.queue_timeout = 20
        self.core.ai.timeouts = {"connect": 2.0, "idle": 5.0, "total": 30.0, "busy": 10.0}


@pytest.fixture
def ml(tmp_path):
    m = Meals(tmp_path)
    yield m
    m.core.close()


@pytest.fixture
def llm():
    from fake_llm import FakeLLM
    fake = FakeLLM().start()
    yield fake
    fake.stop()


def pure(name):
    """A module of the app imported on its own (pure functions), under a private package name."""
    import types
    pkg = "oustal_meals_pure"
    if pkg not in sys.modules:
        mod = types.ModuleType(pkg)
        mod.__path__ = [str(APP_DIR / "meals")]
        sys.modules[pkg] = mod
    return importlib.import_module(f"{pkg}.{name}")
