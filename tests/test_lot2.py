"""Lot 2 on the core side: SDK 1.2.0 (ctx.people, oustal_sdk.when with repeats and parts of the day, the page script
API), the Tasks & reminders app through the store (check, package, install, update, rollback from a local registry),
and the apps workflow publishing from main with the registry secrets."""
from __future__ import annotations

import re
import shutil
import sqlite3
import subprocess
import sys
from datetime import date

import pytest

import oustal_sdk
from conftest import ROOT, admin_user, make_member, token
from oustal.appsys.store import publish_local
from oustal_sdk.when import parse

TASKS = ROOT / "apps" / "tasks"
SCHEMA = len(list((TASKS / "migrations").glob("0*")))      # the app's current schema version
TOOL = ROOT / "tools" / "oustal_apps.py"
SAT = date(2026, 11, 28)


def test_api_version_and_person():
    assert tuple(int(x) for x in oustal_sdk.API_VERSION.split(".")) >= (1, 2, 0)           # 1.3.0 since lot 3 (additive)
    assert "Person" in oustal_sdk.__all__
    from oustal.appsys import manifest
    m = manifest.load(TASKS)
    assert m.compatible() and not m.compatible("1.1.0")             # needs 1.5 since Tasks 1.2.0 (lot 5)


def test_people_lists_the_other_active_accounts(core):
    from oustal import accounts
    make_member(core, "claire", email="claire@example.org")
    gone = make_member(core, "ancien", email="ancien@example.org")
    with core.db.tx() as conn:
        accounts.update(conn, gone["id"], active=0)
    core.store.install("hello", "1.2.0", actor=admin_user(core))
    with core.host.context("hello", admin_user(core)) as ctx:
        people = ctx.people()
        assert [(p.username, p.name, p.initials) for p in people] == [("claire", "Claire", "C")]
        assert {p.username for p in ctx.people(include_self=True)} == {"claire", "louis"}


@pytest.mark.parametrize("text,rest,day,clock,freq", [
    ("x demain matin", "x", date(2026, 11, 29), "09:00", None),
    ("x ce soir 8h", "x", SAT, "20:00", None),
    ("x this evening at 8", "x", SAT, "20:00", None),
    ("x tonight", "x", SAT, "19:00", None),
    ("x at 5", "x", None, "17:00", None),
    ("x semaine prochaine", "x", date(2026, 11, 30), None, None),
    ("x next month", "x", date(2026, 12, 1), None, None),
    ("x dans 2 mois", "x", date(2027, 1, 28), None, None),
    ("x le 15", "x", date(2026, 12, 15), None, None),
    ("x en mars", "x", date(2027, 3, 1), None, None),
    ("x tous les lundis", "x", None, None, "weekly"),
    ("x every other day", "x", None, None, "daily"),
    ("x le 1er de chaque mois", "x", None, None, "monthly"),
])
def test_when_reads_more(text, rest, day, clock, freq):
    w = parse(text, SAT, repeats=True)
    assert (w.rest, w.day, w.time) == (rest, day, clock)
    assert (w.repeat.freq if w.repeat else None) == freq


def test_when_without_repeats_keeps_the_words():
    w = parse("x tous les lundis", SAT)
    assert w.repeat is None and "tous les" in w.rest


def test_page_script_api():
    js = (ROOT / "oustal" / "static" / "oustal.js").read_text()
    assert "window.oustal = { toast: toast, sendJSON: sendJSON" in js and "opts.action" in js


TASKS_VERSION = re.search(r'^version = "([^"]+)"', (TASKS / "oustal-app.toml").read_text(), re.M).group(1)
NEXT_VERSION = ".".join(TASKS_VERSION.split(".")[:2] + [str(int(TASKS_VERSION.split(".")[2]) + 1)])


def run(*args):
    return subprocess.run([sys.executable, str(TOOL), *map(str, args)], capture_output=True, text=True, cwd=ROOT)


def test_tasks_checks_and_packages(tmp_path):
    r = run("check", TASKS)
    assert r.returncode == 0 and r.stdout.strip() == f"tasks {TASKS_VERSION}: ok (schema {SCHEMA})"
    r = run("package", TASKS, "-o", tmp_path)
    assert r.returncode == 0, r.stderr
    import tarfile
    with tarfile.open(tmp_path / f"tasks-{TASKS_VERSION}.tar.gz") as tar:
        names = tar.getnames()
    assert "oustal-app.toml" in names and "tasks/__init__.py" in names and "static/tasks.js" in names
    assert not any(n.startswith("tests") for n in names)


def bump(tmp_path, version):
    """A copy of the app with another version and one more migration (an update with a schema change)."""
    folder = tmp_path / f"tasks-{version}"
    shutil.copytree(TASKS, folder, ignore=shutil.ignore_patterns("tests", "__pycache__"))
    toml = folder / "oustal-app.toml"
    toml.write_text(toml.read_text().replace(f'version = "{TASKS_VERSION}"', f'version = "{version}"'))
    (folder / "migrations" / f"{SCHEMA + 1:04d}_probe.sql").write_text("ALTER TABLE lists ADD COLUMN probe TEXT NOT NULL DEFAULT '';\n")
    return folder


def test_install_update_rollback_through_the_store(make_app, tmp_path, registry):
    publish_local(TASKS, registry)
    publish_local(bump(tmp_path, NEXT_VERSION), registry)
    app = make_app()
    core = app.state.core
    from fastapi.testclient import TestClient

    from conftest import ADMIN, login
    client = TestClient(app)
    login(client, *ADMIN)
    cat = core.store.catalogue(refresh=True)
    assert cat["tasks"]["versions"] == [NEXT_VERSION, TASKS_VERSION]
    assert core.store.install("tasks", TASKS_VERSION, actor=admin_user(core))["kind"] == "installed"
    h = {"X-CSRF-Token": token(client), "X-Requested-With": "fetch"}
    assert client.post("/apps/tasks/add", data={"text": "avant la mise à jour"}, headers=h).status_code == 200
    r = core.store.install("tasks", NEXT_VERSION, actor=admin_user(core))
    assert r["kind"] == "updated" and r["schema"]["from"] == SCHEMA and r["schema"]["to"] == SCHEMA + 1
    assert "avant la mise à jour" in client.get("/apps/tasks/lists").text
    assert client.post("/apps/tasks/add", data={"text": "après"}, headers=h).status_code == 200
    r = core.store.rollback("tasks", actor=admin_user(core))
    page = client.get("/apps/tasks/lists").text
    assert "avant la mise à jour" in page and 'class="tk-title">après<' not in page        # the database copy from before the update
    db = sqlite3.connect(core.host.db_path("tasks"))
    assert db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA
    # Removing keeps the data; installing again picks it up.
    core.store.remove("tasks", actor=admin_user(core))
    assert client.get("/apps/tasks/lists", follow_redirects=False).status_code == 404
    core.store.install("tasks", TASKS_VERSION, actor=admin_user(core))
    assert "avant la mise à jour" in client.get("/apps/tasks/lists").text


def test_apps_workflow_publishes_from_v3_with_the_registry_secrets():
    path = ROOT / ".forgejo" / "workflows" / "apps.yml"
    if not path.is_file():
        pytest.skip("no Forgejo workflows in this copy (the GitHub repository has its own CI)")
    wf = path.read_text()
    assert "branches: [main]" in wf
    assert "REGISTRY_USER: ${{ secrets.REGISTRY_USER }}" in wf and "REGISTRY_TOKEN: ${{ secrets.REGISTRY_TOKEN }}" in wf
    import importlib.util
    spec = importlib.util.spec_from_file_location("oustal_apps_tool2", TOOL)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    assert "FORGEJO_TOKEN" not in wf.split("name: apps")[1]          # the automatic job token cannot write packages
    assert tool.credentials({"REGISTRY_USER": "louis", "REGISTRY_TOKEN": "t"}) == ("louis", "t")
    assert tool.credentials({"REGISTRY_USER": "louis", "REGISTRY_TOKEN": "t", "FORGEJO_TOKEN": "auto"}) == ("louis", "t")
    assert tool.credentials({"REGISTRY_TOKEN": "t", "OUSTAL_PACKAGES_TOKEN": "o"}) == ("", "o")
    assert tool.credentials({"FORGEJO_TOKEN": "local"}) == ("", "local")
    assert tool.credentials({}) == ("", "")


def test_publish_with_basic_auth(monkeypatch):
    import importlib.util

    import httpx
    spec = importlib.util.spec_from_file_location("oustal_apps_tool3", TOOL)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    seen = []

    def handler(request):
        seen.append(request.headers.get("authorization"))
        return httpx.Response(201 if request.method == "PUT" else 404)
    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    assert tool.publish_forgejo(TASKS, "https://git.example.org", "louis", "tok", "louis").startswith(f"tasks {TASKS_VERSION}: published")
    import base64
    assert set(seen) == {"Basic " + base64.b64encode(b"louis:tok").decode()}
