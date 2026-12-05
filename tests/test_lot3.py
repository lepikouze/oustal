"""Lot 3 on the core side: SDK 1.3.0 (tags common to every app and personal to each account, another app's public
actions through ctx.call_action), the Notes app through the store (check, package, install, update, rollback from a
local registry), and the earlier apps still loading."""
from __future__ import annotations

import shutil
import sqlite3
import subprocess
import sys
import tarfile

import pytest

import oustal_sdk
from conftest import ADMIN, ROOT, admin_user, login, make_member, token
from oustal.appsys import manifest
from oustal.appsys.store import publish_local

NOTES = ROOT / "apps" / "notes"
SCHEMA = len(list((NOTES / "migrations").glob("0*")))      # the app's current schema version
TASKS = ROOT / "apps" / "tasks"
TOOL = ROOT / "tools" / "oustal_apps.py"


def test_api_version_and_exports():
    assert tuple(int(x) for x in oustal_sdk.API_VERSION.split(".")) >= (1, 3, 0)            # 1.4.0 since lot 4 (additive)
    assert {"Tag", "TAG_COLORS"} <= set(oustal_sdk.__all__) and len(oustal_sdk.TAG_COLORS) == 10
    m = manifest.load(NOTES)
    assert m.compatible() and not m.compatible("1.2.0")       # needs 1.5 since Notes 1.1.0 (lot 5)
    # Earlier apps keep working with 1.3.
    assert manifest.load(TASKS).compatible() and manifest.load(ROOT / "apps" / "hello").compatible()


def test_tags_are_personal_and_shared_by_apps(core):
    claire = make_member(core, "claire", email="claire@example.org")
    core.store.install("hello", "1.2.0", actor=admin_user(core))
    with core.host.context("hello", admin_user(core)) as ctx:
        t = ctx.tag_create("#Maison", oustal_sdk.TAG_COLORS[3])
        assert (t.name, t.color, t.tone) == ("Maison", "#047857", 3)
        assert ctx.tag_create("maison").id == t.id                     # case-insensitive, the same tag
        other = ctx.tag_create("Travail")
        assert 0 <= other.tone <= 9 and other.color == ""              # a steady tone picked from the name
        assert [x.name for x in ctx.tags()] == ["Maison", "Travail"]
        renamed = ctx.tag_update(t.id, name="Foyer", color="#be123c")
        assert (renamed.name, renamed.tone) == ("Foyer", 8)
        with pytest.raises(ValueError):
            ctx.tag_update(other.id, name="foyer")
        with pytest.raises(ValueError):
            ctx.tag_create("   ")
        with pytest.raises(ValueError):
            ctx.tag_create("x" * 41)
        assert ctx.tag_update(t.id, color="not-a-colour").color == ""
    # Another account has its own tags; it cannot touch these ones.
    with core.host.context("hello", claire) as ctx:
        assert ctx.tags() == []
        with pytest.raises(KeyError):
            ctx.tag_update(t.id, name="à moi")
        ctx.tag_delete(t.id)                                           # silently nothing
    # Any other app of the same person sees the same tags (decision 13).
    core.store.install_from_folder(NOTES, actor=admin_user(core))
    with core.host.context("notes", admin_user(core)) as ctx:
        assert [x.name for x in ctx.tags()] == ["Foyer", "Travail"]
        ctx.tag_delete(other.id)
        assert [x.name for x in ctx.tags()] == ["Foyer"]
    db = sqlite3.connect(core.config.data / "core.sqlite")
    assert db.execute("PRAGMA user_version").fetchone()[0] >= 3


def test_call_action_reaches_another_app_as_the_same_person(core):
    admin = admin_user(core)
    core.store.install_from_folder(NOTES, actor=admin)
    with core.host.context("notes", admin) as ctx:
        assert "tasks__add_tasks" not in ctx.actions()
        with pytest.raises(KeyError):
            ctx.call_action("tasks__add_tasks", tasks=[{"title": "x"}])
    core.store.install_from_folder(TASKS, actor=admin)
    with core.host.context("notes", admin) as ctx:
        assert {"tasks__add_tasks", "notes__create_note"} <= set(ctx.actions())
        r = ctx.call_action("tasks__add_tasks", tasks=[{"title": "Depuis Notes"}])
        assert r["added"][0]["title"] == "Depuis Notes"
        with pytest.raises(ValueError):
            ctx.call_action("tasks__add_tasks", tasks="pas une liste")
        with pytest.raises(ValueError):
            ctx.call_action("tasks__add_tasks", tasks=[], intrus=1)
    # Someone without Tasks on their page cannot reach it through another app.
    claire = make_member(core, "claire", email="claire@example.org")
    with core.db.tx() as conn:
        conn.execute("INSERT INTO user_apps(user_id, app_id, position) VALUES (?, 'notes', 0)", (claire["id"],))
    with core.host.context("notes", claire) as ctx:
        assert "tasks__add_tasks" not in ctx.actions()
        with pytest.raises(KeyError):
            ctx.call_action("tasks__add_tasks", tasks=[{"title": "x"}])


def run(*args):
    return subprocess.run([sys.executable, str(TOOL), *map(str, args)], capture_output=True, text=True, cwd=ROOT)


def test_notes_checks_and_packages(tmp_path):
    r = run("check", NOTES)
    v = manifest.load(NOTES).version
    assert r.returncode == 0 and r.stdout.strip() == f"notes {v}: ok (schema {SCHEMA})", r.stdout + r.stderr
    r = run("package", NOTES, "-o", tmp_path)
    assert r.returncode == 0, r.stderr
    with tarfile.open(tmp_path / f"notes-{v}.tar.gz") as tar:
        names = tar.getnames()
    assert {"oustal-app.toml", "notes/__init__.py", "static/notes.js", "static/notes.css", "templates/_editor.html",
            "migrations/0001_init.sql", "locales/fr.json", "CHANGELOG.md"} <= set(names)
    assert not any(n.startswith("tests") or "__pycache__" in n for n in names)


CURRENT = manifest.load(NOTES).version
NEXT = ".".join(CURRENT.split(".")[:2] + [str(int(CURRENT.split(".")[2]) + 1)])


def bump(tmp_path, version):
    """A copy of the app with another version and one more migration (an update with a schema change)."""
    folder = tmp_path / f"notes-{version}"
    shutil.copytree(NOTES, folder, ignore=shutil.ignore_patterns("tests", "__pycache__"))
    toml = folder / "oustal-app.toml"
    toml.write_text(toml.read_text().replace(f'version = "{CURRENT}"', f'version = "{version}"'))
    (folder / "migrations" / f"{SCHEMA + 1:04d}_probe.sql").write_text("ALTER TABLE notes ADD COLUMN probe TEXT NOT NULL DEFAULT '';\n")
    return folder


def test_install_update_rollback_through_the_store(make_app, tmp_path, registry):
    publish_local(NOTES, registry)
    publish_local(bump(tmp_path, NEXT), registry)
    app = make_app()
    core = app.state.core
    from fastapi.testclient import TestClient
    client = TestClient(app)
    login(client, *ADMIN)
    cat = core.store.catalogue(refresh=True)
    assert cat["notes"]["versions"] == [NEXT, CURRENT]
    assert core.store.install("notes", CURRENT, actor=admin_user(core))["kind"] == "installed"
    h = {"X-CSRF-Token": token(client), "X-Requested-With": "fetch"}
    assert client.post("/apps/notes/notes", json={"title": "avant la mise à jour"}, headers=h).status_code == 200
    r = core.store.install("notes", NEXT, actor=admin_user(core))
    assert r["kind"] == "updated" and r["schema"]["from"] == SCHEMA and r["schema"]["to"] == SCHEMA + 1
    assert "avant la mise à jour" in client.get("/apps/notes/").text
    assert client.post("/apps/notes/notes", json={"title": "après"}, headers=h).status_code == 200
    core.store.rollback("notes", actor=admin_user(core))
    page = client.get("/apps/notes/").text
    assert "avant la mise à jour" in page and ">après<" not in page            # the database copy from before the update
    db = sqlite3.connect(core.host.db_path("notes"))
    assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA
    # Removing keeps the data; installing again picks it up.
    core.store.remove("notes", actor=admin_user(core))
    assert client.get("/apps/notes/", follow_redirects=False).status_code == 404
    core.store.install("notes", CURRENT, actor=admin_user(core))
    assert "avant la mise à jour" in client.get("/apps/notes/").text
