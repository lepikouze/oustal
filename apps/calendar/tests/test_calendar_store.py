"""Credentials encrypted at rest (the core's key, a key per app), and the app's life in the store: package, publish
to a local registry, install, update with a migration, roll back, remove (data kept), install again."""
from __future__ import annotations

import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile

from cal_kit import APP, APP_DIR, ROOT, cal, radicale  # noqa: F401
from oustal_sdk.testing import password_for

VERSION = re.search(r'^version = "([^"]+)"', (APP_DIR / "oustal-app.toml").read_text(), re.M).group(1)


def test_passwords_and_tokens_are_sealed_in_the_database(cal, radicale):
    radicale.make_calendar("Perso")
    r = cal.client.post(APP + "/accounts/caldav", data={"kind": "caldav", "url": radicale.url, "username": "alice", "password": password_for("alice")},
                        headers=cal.headers())
    assert r.status_code == 200
    raw = cal.core.host.db_path("calendar").read_bytes()
    assert password_for("alice").encode() not in raw
    with cal.ctx() as ctx:
        sealed = ctx.db.execute("SELECT secret FROM accounts").fetchone()["secret"]
        assert sealed and ctx.unseal(sealed) == password_for("alice")
    # Another app cannot read it (its own derived key), nor can a core with another key.
    from oustal import accounts
    with cal.core.db.tx() as conn:
        user = accounts.get(conn, cal.user["id"])
    from oustal.appsys.host import CoreAppContext
    other = CoreAppContext(cal.core.host, cal.core.host.loaded["calendar"], user)
    other.app_id = "notes"
    assert other.unseal(sealed) == ""
    # Never sent back to a page.
    assert password_for("alice") not in cal.client.get(APP + "/settings").text


def run(*args):
    return subprocess.run([sys.executable, str(ROOT / "tools" / "oustal_apps.py"), *map(str, args)], capture_output=True, text=True, cwd=ROOT)


def test_checks_and_packages(tmp_path):
    r = run("check", APP_DIR)
    assert r.returncode == 0 and r.stdout.strip() == f"calendar {VERSION}: ok (schema 2)", r.stdout + r.stderr
    r = run("package", APP_DIR, "-o", tmp_path)
    assert r.returncode == 0, r.stderr
    with tarfile.open(tmp_path / f"calendar-{VERSION}.tar.gz") as tar:
        names = tar.getnames()
    assert {"oustal-app.toml", "calendar/__init__.py", "static/calendar.js", "static/calendar.css", "locales/fr.json", "migrations/0001_init.sql", "migrations/0002_last_attempt.sql"} <= set(names)
    assert not any(n.startswith("tests") for n in names)


def bump(tmp_path, version):
    folder = tmp_path / f"calendar-{version}"
    shutil.copytree(APP_DIR, folder, ignore=shutil.ignore_patterns("tests", "__pycache__"))
    toml = folder / "oustal-app.toml"
    toml.write_text(toml.read_text().replace(f'version = "{VERSION}"', f'version = "{version}"'))
    (folder / "migrations" / "0003_probe.sql").write_text("ALTER TABLE calendars ADD COLUMN probe TEXT NOT NULL DEFAULT '';\n")
    return folder


def test_install_update_rollback_from_a_local_registry(tmp_path):
    from fastapi.testclient import TestClient

    from oustal.appsys.store import publish_local
    from oustal.config import Config
    from oustal.main import create_app
    from oustal import accounts
    registry = tmp_path / "registry"
    publish_local(APP_DIR, registry)
    nxt = ".".join(VERSION.split(".")[:2] + [str(int(VERSION.split(".")[2]) + 1)])
    publish_local(bump(tmp_path, nxt), registry)
    app = create_app(Config.from_env(data=tmp_path / "data", store_dir=str(registry), reminders_loop=False, bootstrap_admin="admin:" + password_for("admin")))
    core = app.state.core
    try:
        with core.db.tx() as conn:
            admin = accounts.by_username(conn, "admin")
        client = TestClient(app)
        page = client.get("/auth/login")
        token = re.search(r'name="_csrf" value="([^"]+)"', page.text).group(1)
        client.post("/auth/login", data={"_csrf": token, "username": "admin", "password": password_for("admin")})
        h = {"X-CSRF-Token": re.search(r'<meta name="csrf" content="([^"]+)"', client.get("/account").text).group(1), "X-Requested-With": "fetch"}
        cat = core.store.catalogue(refresh=True)
        assert cat["calendar"]["versions"] == [nxt, VERSION]
        assert core.store.install("calendar", VERSION, actor=admin)["kind"] == "installed"
        with core.db.tx() as conn:
            conn.execute("INSERT OR IGNORE INTO user_apps(user_id, app_id, position) VALUES (?, 'calendar', 0)", (admin["id"],))
        assert client.post(APP + "/quick", data={"text": "avant la mise à jour demain 10h"}, headers=h).status_code == 200
        r = core.store.install("calendar", nxt, actor=admin)
        assert r["kind"] == "updated" and r["schema"]["from"] == 2 and r["schema"]["to"] == 3
        assert "avant la mise à jour" in client.get(APP + "/search?q=avant").text
        assert client.post(APP + "/quick", data={"text": "nouveau rendez-vous demain 11h"}, headers=h).status_code == 200
        assert "nouveau rendez-vous" in client.get(APP + "/search?q=nouveau").text.split("cal-searchpage")[1]
        core.store.rollback("calendar", actor=admin)
        page = client.get(APP + "/search?q=nouveau").text
        assert "avant la mise à jour" in client.get(APP + "/search?q=avant").text and "nouveau rendez-vous" not in page.split("cal-searchpage")[1]
        assert sqlite3.connect(core.host.db_path("calendar")).execute("PRAGMA user_version").fetchone()[0] == 2
        core.store.remove("calendar", actor=admin)
        assert client.get(APP + "/", follow_redirects=False).status_code == 404
        core.store.install("calendar", VERSION, actor=admin)
        assert "avant la mise à jour" in client.get(APP + "/search?q=avant").text
    finally:
        core.close()
