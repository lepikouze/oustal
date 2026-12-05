"""Lot 4 on the core side: SDK 1.4.0 — periodic jobs run by the core scheduler (in the worker pool, never overlapping,
an error isolated), secrets sealed with a key per app, ctx.public_url(), routes without sign-in under
/apps/<id>/public/, and the manifest's ``libraries`` (import names the core image must provide); earlier apps still
load; the Calendar app checks."""
from __future__ import annotations

import threading
import time

import pytest
from fastapi.testclient import TestClient

import oustal_sdk
from conftest import ROOT, admin_user, login, ADMIN
from oustal.appsys import manifest

PROBE = '''
import threading
from fastapi import APIRouter, Depends
from fastapi.responses import PlainTextResponse
from oustal_sdk import AppSpec, Job, context

RUNS = []
GATE = threading.Event()

def tick(ctx):
    RUNS.append(("tick", ctx.user))
    ctx.notify("Hello from a job", user_id=1)

def boom(ctx):
    RUNS.append(("boom", None))
    raise RuntimeError("broken job")

def slow(ctx):
    RUNS.append(("slow", None))
    GATE.wait(5)

public = APIRouter()

@public.get("/ping/{token}")
def ping(token: str, ctx=Depends(context)):
    return PlainTextResponse(f"pong {token} user={ctx.user}")

@public.post("/hook")
def hook():
    return PlainTextResponse("posted without csrf")

router = APIRouter()

@router.get("/")
def home(ctx=Depends(context)):
    sealed = ctx.seal("sealed-value")
    return PlainTextResponse(f"{ctx.public_url('/callback')}|{sealed != 'sealed-value'}|{ctx.unseal(sealed)}")

APP = AppSpec(router=router, public_router=public,
              jobs=[Job("tick", tick, every=15), Job("boom", boom, every=1), Job("slow", slow, every=1)])
'''


def probe_app(tmp_path, libraries=None):
    folder = tmp_path / "probe"
    (folder / "probe").mkdir(parents=True)
    (folder / "probe" / "__init__.py").write_text(PROBE)
    libs = "" if libraries is None else f"libraries = {libraries!r}\n".replace("'", '"')
    (folder / "oustal-app.toml").write_text('id = "probe"\nversion = "1.0.0"\ncore_api = ">=1.4,<2"\nname = "Probe"\n'
                                           'entrypoint = "probe:APP"\n' + libs)
    return folder


def test_api_version_and_exports():
    assert tuple(int(x) for x in oustal_sdk.API_VERSION.split(".")) >= (1, 4, 0)
    assert "Job" in oustal_sdk.__all__
    for app in ("hello", "tasks", "notes", "calendar"):
        assert manifest.load(ROOT / "apps" / app).compatible(), app
    m = manifest.load(ROOT / "apps" / "calendar")
    assert not m.compatible("1.3.0") and m.libraries == ["icalendar", "dateutil", "holidays"]


def test_manifest_libraries_are_checked_before_import(core, tmp_path):
    with pytest.raises(manifest.ManifestError):
        manifest.parse({"id": "x1", "version": "1.0.0", "core_api": ">=1.4", "name": "X", "libraries": ["not a name!"]})
    bad = probe_app(tmp_path, ["surely_missing_library_xyz"])
    with pytest.raises(Exception) as err:
        core.store.install_from_folder(bad, actor=admin_user(core))
    assert "surely_missing_library_xyz" in str(err.value) and "core image" in str(err.value)
    assert "probe" not in core.host.loaded


def test_jobs_run_without_user_never_overlap_and_errors_stay_isolated(core, tmp_path):
    core.store.install_from_folder(probe_app(tmp_path, ["httpx"]), actor=admin_user(core))
    mod = __import__("sys").modules[core.host.loaded["probe"].module_name]
    mod.GATE.set()
    started = core.host.run_jobs(now=1000.0, wait=True)
    assert sorted(started) == ["probe.boom", "probe.slow", "probe.tick"]
    assert ("tick", None) in mod.RUNS                                      # a context without a user
    assert core.host.job_state[("probe", "boom")]["last_error"] == "RuntimeError: broken job"
    assert core.host.job_state[("probe", "tick")]["last_error"] == ""
    # Not due again before its interval (tick every 15 min, the others every minute).
    assert sorted(core.host.run_jobs(now=1000.0 + 61, wait=True)) == ["probe.boom", "probe.slow"]
    assert sorted(core.host.run_jobs(now=1000.0 + 15 * 60, wait=True)) == ["probe.boom", "probe.slow", "probe.tick"]
    # A job still running is not started again (the real loop runs them in the worker pool).
    mod.GATE.clear()
    core.sync_notifications = False
    first = core.host.run_jobs(now=5000.0)
    assert "probe.slow" in first
    deadline = time.time() + 5
    while not core.host.job_state[("probe", "slow")]["running"] and time.time() < deadline:
        time.sleep(0.01)
    assert "probe.slow" not in core.host.run_jobs(now=5000.0 + 120)
    mod.GATE.set()
    while core.host.job_state[("probe", "slow")]["running"] and time.time() < deadline:
        time.sleep(0.01)
    assert "probe.slow" in core.host.run_jobs(now=5000.0 + 240)
    from oustal import notify
    items, _ = notify.inbox(core, 1, limit=50)
    assert any(i["title"] == "Hello from a job" for i in items)


def test_public_routes_seal_and_public_url(app, core, tmp_path):
    core.store.install_from_folder(probe_app(tmp_path), actor=admin_user(core))
    anon = TestClient(app)
    r = anon.get("/apps/probe/public/ping/abc", follow_redirects=False)
    assert r.status_code == 200 and r.text == "pong abc user=None"
    assert anon.post("/apps/probe/public/hook").text == "posted without csrf"          # no session, no CSRF
    assert anon.get("/apps/probe/", follow_redirects=False).status_code == 303          # the rest still needs sign-in
    assert anon.get("/apps/probe/public/nothing").status_code == 404
    c = TestClient(app)
    login(c, *ADMIN)
    url, sealed_differs, back = c.get("/apps/probe/").text.split("|")
    assert url == "http://testserver/apps/probe/callback" and sealed_differs == "True" and back == "sealed-value"
    from oustal.db import set_setting
    with core.db.tx() as conn:
        set_setting(conn, "public_url", "https://home.example.org")
    assert c.get("/apps/probe/").text.startswith("https://home.example.org/apps/probe/callback|")
    # A key per app: what one app sealed, another cannot read.
    with core.host.context("probe", admin_user(core)) as ctx:
        sealed = ctx.seal("token")
        assert ctx.unseal(sealed) == "token" and ctx.unseal("garbage") == ""
    core.store.install("hello", "1.2.0", actor=admin_user(core))
    with core.host.context("hello", admin_user(core)) as ctx:
        assert ctx.unseal(sealed) == ""


def test_background_loop_starts_app_jobs():
    import inspect
    from oustal import main
    assert "run_jobs" in inspect.getsource(main._background_loop)
