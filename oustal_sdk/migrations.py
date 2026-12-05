"""Migrations of an app database, shared by the core and the app test harness.

An app keeps numbered scripts in ``migrations/``: ``0001_init.sql``, ``0002_add_colour.py``… The number is the schema
version reached once the script has run. The current version is ``PRAGMA user_version`` of the app database.

- ``.sql`` files are run statement by statement inside one transaction;
- ``.py`` files define ``migrate(conn)`` and run inside the same kind of transaction (do not commit in it).

Before migrating an existing database, :func:`apply` copies it with the SQLite backup API; when a script fails the
transaction is rolled back and the copy is put back, so the database is exactly as before.
"""
from __future__ import annotations

import importlib.util
import re
import shutil
import sqlite3
import time
from pathlib import Path

NAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.(sql|py)$")


class MigrationError(Exception):
    def __init__(self, message, version=None):
        super().__init__(message)
        self.version = version


def discover(folder) -> list[tuple[int, Path]]:
    """Numbered scripts of a migrations folder, in order. Numbers must be 1, 2, 3… without gaps."""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    found = []
    for path in sorted(folder.iterdir()):
        if path.name.startswith((".", "_")) or path.suffix not in (".sql", ".py"):
            continue
        m = NAME.match(path.name)
        if not m:
            raise MigrationError(f"badly named migration: {path.name}")
        found.append((int(m.group(1)), path))
    for expected, (number, path) in enumerate(found, start=1):
        if number != expected:
            raise MigrationError(f"migration {path.name}: expected number {expected:04d}")
    return found


def latest(folder) -> int:
    scripts = discover(folder)
    return scripts[-1][0] if scripts else 0


def connect(db_path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), isolation_level=None, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def version(db_path) -> int:
    if not Path(db_path).exists():
        return 0
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def backup(db_path, dest) -> Path:
    """Consistent copy of a live SQLite database."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(str(db_path))
    out = sqlite3.connect(str(dest))
    try:
        src.backup(out)
    finally:
        out.close()
        src.close()
    return dest


def restore(copy, db_path) -> None:
    """Put a copy made by :func:`backup` back in place (the WAL files of the replaced database are dropped)."""
    db_path = Path(db_path)
    for suffix in ("-wal", "-shm"):
        Path(str(db_path) + suffix).unlink(missing_ok=True)
    tmp = db_path.with_suffix(".restoring")
    shutil.copyfile(copy, tmp)
    tmp.replace(db_path)


def _statements(sql):
    buf = ""
    for line in sql.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            if buf.strip():
                yield buf
            buf = ""
    if buf.strip():
        raise MigrationError("incomplete SQL statement at the end of the script")


def _run_script(conn, path):
    if path.suffix == ".sql":
        for statement in _statements(path.read_text(encoding="utf-8")):
            conn.execute(statement)
        return
    spec = importlib.util.spec_from_file_location(f"_oustal_migration_{path.stem}_{time.time_ns()}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not hasattr(module, "migrate"):
        raise MigrationError(f"{path.name} has no migrate(conn)")
    module.migrate(conn)


def apply(db_path, folder, backup_dir=None, label="app") -> dict:
    """Bring ``db_path`` to the latest migration of ``folder``.

    Returns ``{"from": n, "to": m, "backup": path or None}``. Refuses a database newer than the scripts (data written
    by a later version). On failure everything is restored and :class:`MigrationError` is raised.
    """
    db_path = Path(db_path)
    scripts = discover(folder)
    target = scripts[-1][0] if scripts else 0
    current = version(db_path)
    if current > target:
        raise MigrationError(f"the data is at schema {current}, newer than this version ({target})", current)
    copy = None
    if current == target:
        return {"from": current, "to": target, "backup": None}
    if db_path.exists() and backup_dir is not None:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        copy = backup(db_path, Path(backup_dir) / f"{label}-schema{current}-{stamp}-{time.time_ns() % 10**6}.sqlite")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(db_path)
    try:
        for number, path in scripts:
            if number <= current:
                continue
            conn.execute("BEGIN")
            try:
                _run_script(conn, path)
                conn.execute(f"PRAGMA user_version = {number}")
                conn.execute("COMMIT")
            except Exception as exc:
                conn.execute("ROLLBACK")
                raise MigrationError(f"{path.name}: {exc}", number) from exc
    except MigrationError:
        conn.close()
        if copy is not None:
            restore(copy, db_path)
        elif current == 0:
            # A brand-new database that failed: leave nothing behind.
            for suffix in ("", "-wal", "-shm"):
                Path(str(db_path) + suffix).unlink(missing_ok=True)
        raise
    conn.close()
    return {"from": current, "to": target, "backup": str(copy) if copy else None}
