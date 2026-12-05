"""Manifest validation and app database migrations (PRAGMA user_version, backup, restore on failure)."""
import sqlite3

import pytest

from conftest import HELLO, write_app
from oustal.appsys import manifest as m
from oustal_sdk import migrations

GOOD = {"id": "tasks", "version": "1.4.0", "core_api": ">=1.0,<2", "name": {"fr": "Tâches", "en": "Tasks"},
        "entrypoint": "tasks:APP", "icon": "list-todo", "color": "#DB4C3F"}


def test_a_good_manifest():
    man = m.parse(GOOD)
    assert man.id == "tasks" and man.package == "tasks" and man.attribute == "APP" and man.compatible()
    assert m.parse({**GOOD, "name": "Tâches"}).name == {"fr": "Tâches", "en": "Tâches"}
    assert m.load(HELLO).version == "1.2.0"


@pytest.mark.parametrize("change", [
    {"id": "Tasks"}, {"id": "t"}, {"id": "store"}, {"id": "os"}, {"id": "../x"},
    {"version": "1.4"}, {"version": "v1.4.0"}, {"version": "1.4.0-beta"},
    {"core_api": "whatever"}, {"core_api": ""},
    {"entrypoint": "other:APP"}, {"entrypoint": "tasks"}, {"entrypoint": "tasks:not valid"},
    {"icon": "<svg>"}, {"color": "red"}, {"name": ""}, {"name": {"fr": 3}}, {"provides": "today"},
])
def test_bad_manifests_are_refused(change):
    with pytest.raises(m.ManifestError):
        m.parse({**GOOD, **change})


def test_missing_name_and_package(tmp_path):
    with pytest.raises(m.ManifestError):
        m.parse({k: v for k, v in GOOD.items() if k != "name"})
    folder = write_app(tmp_path / "a", "alpha")
    (folder / "alpha" / "__init__.py").unlink()
    with pytest.raises(m.ManifestError):
        m.load(folder)
    (tmp_path / "b").mkdir()
    with pytest.raises(m.ManifestError):
        m.load(tmp_path / "b")


def test_core_api_compatibility():
    assert m.parse({**GOOD, "core_api": ">=1.0,<2"}).compatible("1.5.0")
    assert not m.parse({**GOOD, "core_api": ">=1.6"}).compatible("1.5.0")
    assert not m.parse({**GOOD, "core_api": "<1"}).compatible("1.0.0")


def _mig(tmp_path, scripts):
    folder = tmp_path / "migrations"
    folder.mkdir(exist_ok=True)
    for name, body in scripts.items():
        (folder / name).write_text(body)
    return folder


def test_migrations_from_zero_then_incremental_with_backup(tmp_path):
    db = tmp_path / "app.sqlite"
    folder = _mig(tmp_path, {"0001_init.sql": "CREATE TABLE t (id INTEGER PRIMARY KEY, a TEXT);\nINSERT INTO t(a) VALUES ('x');"})
    first = migrations.apply(db, folder, tmp_path / "backups")
    assert first == {"from": 0, "to": 1, "backup": None}
    _mig(tmp_path, {"0002_b.py": "def migrate(conn):\n    conn.execute('ALTER TABLE t ADD COLUMN b TEXT')\n"})
    second = migrations.apply(db, folder, tmp_path / "backups", label="app-1.0.0")
    assert second["from"] == 1 and second["to"] == 2 and second["backup"]
    assert migrations.version(second["backup"]) == 1
    conn = sqlite3.connect(db)
    assert [r[1] for r in conn.execute("PRAGMA table_info(t)")] == ["id", "a", "b"]
    conn.close()
    assert migrations.apply(db, folder, tmp_path / "backups")["backup"] is None     # nothing to do, no copy


def test_failed_migration_restores_everything(tmp_path):
    db = tmp_path / "app.sqlite"
    folder = _mig(tmp_path, {"0001_init.sql": "CREATE TABLE t (a TEXT);\nINSERT INTO t VALUES ('keep');"})
    migrations.apply(db, folder, tmp_path / "backups")
    _mig(tmp_path, {"0002_ok.sql": "ALTER TABLE t ADD COLUMN b TEXT;",
                    "0003_bad.py": "def migrate(conn):\n    conn.execute('DELETE FROM t')\n    raise RuntimeError('nope')\n"})
    with pytest.raises(migrations.MigrationError) as exc:
        migrations.apply(db, folder, tmp_path / "backups")
    assert exc.value.version == 3
    assert migrations.version(db) == 1
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT a FROM t").fetchall() == [("keep",)]
    assert [r[1] for r in conn.execute("PRAGMA table_info(t)")] == ["a"]
    conn.close()


def test_failed_first_install_leaves_no_database(tmp_path):
    db = tmp_path / "app.sqlite"
    folder = _mig(tmp_path, {"0001_init.sql": "CREATE TABLE t (a TEXT);", "0002_bad.sql": "NOT SQL AT ALL;"})
    with pytest.raises(migrations.MigrationError):
        migrations.apply(db, folder, tmp_path / "backups")
    assert not db.exists()


def test_newer_data_is_refused(tmp_path):
    db = tmp_path / "app.sqlite"
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA user_version = 5")
    conn.close()
    folder = _mig(tmp_path, {"0001_init.sql": "CREATE TABLE t (a TEXT);"})
    with pytest.raises(migrations.MigrationError):
        migrations.apply(db, folder)


@pytest.mark.parametrize("names", [["0001_a.sql", "0003_c.sql"], ["0002_b.sql"], ["1_a.sql"], ["0001_A.sql"]])
def test_badly_numbered_migrations(tmp_path, names):
    folder = _mig(tmp_path, {n: "SELECT 1;" for n in names})
    with pytest.raises(migrations.MigrationError):
        migrations.discover(folder)


def test_the_core_database_is_versioned(core):
    with core.db.tx() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] >= 1
    with pytest.raises(RuntimeError):
        with core.db.tx():
            with core.db.tx():
                pass
