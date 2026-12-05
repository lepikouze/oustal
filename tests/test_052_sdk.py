"""Core API 1.7: ``ctx.run_job(name)`` starts one of the app's jobs now, in the background: the call returns at once,
runs never overlap, a call during a run gives exactly one more run, an unknown job is refused; the regular schedule
is unchanged."""
from __future__ import annotations

import threading
import time

import oustal_sdk
from conftest import admin_user, write_app

PROBE = '''
import threading
from oustal_sdk import AppSpec, Job

STATE = {"runs": 0, "now": 0, "max": 0, "gate": threading.Event(), "entered": threading.Event()}
LOCK = threading.Lock()

def work(ctx):
    assert ctx.user is None
    with LOCK:
        STATE["now"] += 1
        STATE["max"] = max(STATE["max"], STATE["now"])
    STATE["entered"].set()
    STATE["gate"].wait(10)
    with LOCK:
        STATE["now"] -= 1
        STATE["runs"] += 1

APP = AppSpec(jobs=[Job("work", work, every=60)])
'''


def wait(cond, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError("condition not met")


def test_sdk_1_7():
    assert tuple(int(x) for x in oustal_sdk.API_VERSION.split(".")) >= (1, 7, 0)
    assert hasattr(oustal_sdk.AppContext, "run_job")


def test_run_job_in_the_background_coalesced_never_twice_at_once(core, tmp_path):
    admin = admin_user(core)
    core.store.install_from_folder(write_app(tmp_path / "probe", init_py=PROBE, core_api=">=1.7,<2"), actor=admin)
    import importlib
    state = importlib.import_module(core.host.loaded["probe"].module_name).STATE
    core.sync_notifications = False                       # the real worker pool
    with core.host.context("probe", admin) as ctx:
        assert ctx.run_job("nope") is False
        started = time.monotonic()
        assert ctx.run_job("work") is True
        assert time.monotonic() - started < 1             # returned at once
        assert state["entered"].wait(5)
        assert ctx.run_job("work") is True                # while it runs: once more afterwards…
        assert ctx.run_job("work") is True                # …however many times it is asked meanwhile
    assert core.host.run_jobs(wait=False) == []           # the scheduler does not start a second one either
    state["gate"].set()
    wait(lambda: not core.host.job_state[("probe", "work")]["running"])
    assert state["runs"] == 2 and state["max"] == 1
    # The schedule is its own: run_jobs starts it as usual.
    assert core.host.run_jobs(wait=True) == ["probe.work"]
    assert state["runs"] == 3
