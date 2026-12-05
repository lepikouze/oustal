"""Helpers of the lot 5 tests: an Oustal with Tasks, Notes and Calendar for two accounts, a fake model server set in
Settings → Models, and a reader of the chat's Server-Sent Events."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

import importlib.util as _ilu
import sys as _sys
from pathlib import Path as _Path

# The core tests' conftest, by path: run from an app's folder (``pytest apps/daily``, as CI does), the module named
# "conftest" is the repository root's one (the run's key and registry), not this folder's.
_kit = _sys.modules.get("oustal_tests_conftest")
if _kit is None:
    _spec = _ilu.spec_from_file_location("oustal_tests_conftest", _Path(__file__).with_name("conftest.py"))
    _kit = _ilu.module_from_spec(_spec)
    _sys.modules["oustal_tests_conftest"] = _kit
    _spec.loader.exec_module(_kit)
ADMIN, ROOT, admin_user, login, make_member, token = (_kit.ADMIN, _kit.ROOT, _kit.admin_user, _kit.login,
                                                     _kit.make_member, _kit.token)
from fake_llm import FakeLLM
from oustal_sdk.testing import password_for

APPS = ("tasks", "notes", "calendar")


@pytest.fixture
def llm_server():
    fake = FakeLLM().start()
    yield fake
    fake.stop()


@pytest.fixture
def hermes_server():
    fake = FakeLLM(hermes=True, token="hermes-secret").start()
    yield fake
    fake.stop()


def add_provider(core, url, kind="openai_compatible", name="Serveur local", key="", local=None):
    """A provider in Settings → Models, its catalogue read. Returns its id."""
    from oustal.ai import providers
    with core.db.tx() as conn:
        pid = providers.create(core, conn, kind, name, url, key, local=local)
    providers.refresh(core, pid)
    return pid


def ref(core, model, pid=None):
    """The reference of a model of the first provider (``p1:gemma…``)."""
    from oustal.ai import providers
    if pid is None:
        pid = providers.all_providers(core)[0]["id"]
    return providers.ref_for(pid, model)


def setup_ai(core, fake=None, apps=APPS):
    """Install the apps for the admin and Claire (a member), point Settings → Models at ``fake``."""
    from oustal.appsys.store import add_for_user
    admin = admin_user(core)
    claire = make_member(core)
    for app in apps:
        if app not in core.host.loaded:
            core.store.install_from_folder(ROOT / "apps" / app, actor=admin)
    with core.db.tx() as conn:
        for app in apps:
            add_for_user(conn, admin["id"], app)
            add_for_user(conn, claire["id"], app)
    if fake is not None:
        add_provider(core, fake.url)
    core.ai.queue_timeout = 20
    core.ai.timeouts = {"connect": 2.0, "idle": 5.0, "total": 30.0, "busy": 10.0}
    core.aitasks.wait = True
    return admin, claire


@pytest.fixture
def ai(make_app, llm_server):
    app = make_app()
    core = app.state.core
    admin, claire = setup_ai(core, llm_server)
    c = TestClient(app)
    assert login(c, *ADMIN).status_code == 303
    m = TestClient(app)
    assert login(m, "claire", password_for("member")).status_code == 303
    return type("AI", (), {"app": app, "core": core, "client": c, "member": m, "fake": llm_server, "admin": admin, "claire": claire})


def csrf(client):
    return token(client)


def post_json(client, url, data=None, method="POST"):
    return client.request(method, url, json=data or {}, headers={"X-CSRF-Token": csrf(client)})


def events(client, turn_id, on_event=None, after=0):
    """Read a turn's events until "end": a list of (type, data). ``on_event(type, data)`` is called as they come."""
    out = []
    with client.stream("GET", f"/api/chat/turns/{turn_id}/events?after={after}") as r:
        assert r.status_code == 200, r.read()
        kind = None
        for line in r.iter_lines():
            if line.startswith("event:"):
                kind = line[6:].strip()
            elif line.startswith("data:") and kind:
                data = json.loads(line[5:].strip())
                out.append((kind, data))
                if on_event:
                    on_event(kind, data)
                if kind == "end":
                    break
                kind = None
    return out


def send(client, text, conversation_id=None, model=None, temporary=False, on_event=None):
    """Send a chat message and follow the answer. Returns (response JSON, events)."""
    body = {"text": text, "conversation_id": conversation_id, "temporary": temporary}
    if model:
        body["model"] = model
    r = post_json(client, "/api/chat/send", body)
    assert r.status_code == 200, r.text
    res = r.json()
    evs = events(client, res["turn_id"], on_event) if res.get("turn_id") else []
    return res, evs


def kinds(evs):
    return [k for k, _ in evs]


def last(evs, kind):
    found = [d for k, d in evs if k == kind]
    return found[-1] if found else None
