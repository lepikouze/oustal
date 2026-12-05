"""Shared fixtures: a fresh core per test (own data folder), a local app registry with hello 1.0.0 and 1.2.0."""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from oustal.appsys.store import publish_local  # noqa: E402
from oustal.config import Config  # noqa: E402
from oustal.main import create_app  # noqa: E402
from oustal_sdk.testing import password_for  # noqa: E402

HELLO = ROOT / "apps" / "hello"
HELLO_OLD = ROOT / "tests" / "fixtures" / "hello-1.0.0"
ADMIN = ("louis", password_for("louis"))


@pytest.fixture
def registry(tmp_path):
    reg = tmp_path / "registry"
    publish_local(HELLO_OLD, reg)
    publish_local(HELLO, reg)
    return reg


@pytest.fixture
def make_app(tmp_path, registry):
    made = []

    def make(data=None, **overrides):
        cfg = dict(data=data or tmp_path / "data", reminders_loop=False, store_dir=str(registry),
                   bootstrap_admin=f"{ADMIN[0]}:{ADMIN[1]}")
        cfg.update(overrides)
        app = create_app(Config.from_env(**cfg))
        app.state.core.sync_notifications = True
        made.append(app)
        return app
    yield make
    for app in made:
        app.state.core.close()


@pytest.fixture
def app(make_app):
    return make_app()


@pytest.fixture
def core(app):
    return app.state.core


def csrf_from(html):
    m = re.search(r'<meta name="csrf" content="([^"]+)"', html) or re.search(r'name="_csrf" value="([^"]+)"', html)
    assert m, "no CSRF token in the page"
    return m.group(1)


def login(client, username, password):
    page = client.get("/auth/login")
    return client.post("/auth/login", data={"_csrf": csrf_from(page.text), "username": username, "password": password},
                       follow_redirects=False)


def token(client):
    return csrf_from(client.get("/account").text)


@pytest.fixture
def client(app):
    c = TestClient(app)
    r = login(c, *ADMIN)
    assert r.status_code == 303, r.text
    return c


def admin_user(core):
    from oustal import accounts
    with core.db.tx() as conn:
        return accounts.by_username(conn, ADMIN[0])


def make_member(core, username="claire", password=password_for("member"), email="claire@example.org"):
    from oustal import accounts
    with core.db.tx() as conn:
        uid = accounts.create(conn, username, password, role="member", display_name=username.title(), email=email)
        return accounts.get(conn, uid)


@pytest.fixture
def member_client(app, core):
    make_member(core)
    c = TestClient(app)
    assert login(c, "claire", password_for("member")).status_code == 303
    return c


def write_app(folder: Path, app_id="probe", version="1.0.0", init_py="", migrations=None, core_api=">=1.0,<2",
              templates=None, extra_manifest=""):
    """Write a small app folder for tests (broken apps, reminders…)."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "oustal-app.toml").write_text(
        f'id = "{app_id}"\nversion = "{version}"\ncore_api = "{core_api}"\nname = "{app_id.title()}"\n'
        f'icon = "box"\ncolor = "#336699"\nentrypoint = "{app_id}:APP"\n{extra_manifest}', encoding="utf-8")
    pkg = folder / app_id
    pkg.mkdir(exist_ok=True)
    (pkg / "__init__.py").write_text(init_py or "from oustal_sdk import AppSpec\nAPP = AppSpec()\n", encoding="utf-8")
    mig = folder / "migrations"
    mig.mkdir(exist_ok=True)
    for name, body in (migrations or {}).items():
        (mig / name).write_text(body, encoding="utf-8")
    loc = folder / "locales"
    loc.mkdir(exist_ok=True)
    for lang in ("fr", "en"):
        (loc / f"{lang}.json").write_text("{}", encoding="utf-8")
    if templates:
        (folder / "templates").mkdir(exist_ok=True)
        for name, body in templates.items():
            (folder / "templates" / name).write_text(body, encoding="utf-8")
    return folder
