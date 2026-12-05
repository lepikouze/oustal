"""End-to-end fixtures: a real Oustal server on a free port (temporary data folder, local app registry with hello
1.0.0 and 1.2.0, tasks, notes and calendar, a fake OpenAI-compatible model server and a fake Hermes (tests/fake_llm.py),
a real CalDAV server — Radicale — for the calendar sync) and a Chromium browser driven by Playwright.

Run:  ~/.venv/e2e/bin/python -m pytest e2e -q   (screenshots in $E2E_SHOTS, default e2e/output/shots)
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from oustal_sdk.testing import password_for  # noqa: E402


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def shots():
    folder = Path(os.environ.get("E2E_SHOTS", ROOT / "e2e" / "output" / "shots"))
    folder.mkdir(parents=True, exist_ok=True)
    return folder


@pytest.fixture(scope="session")
def fake_llm():
    """The fake OpenAI-compatible model server of the tests (tests/fake_llm.py): models, streaming, tool calls."""
    sys.path.insert(0, str(ROOT / "tests"))
    from fake_llm import FakeLLM
    fake = FakeLLM().start()
    yield fake
    fake.stop()


@pytest.fixture(scope="session")
def models_server(fake_llm):
    return fake_llm.url


@pytest.fixture(scope="session")
def hermes_fake():
    """A fake Hermes agent (OpenAI-compatible API with a bearer key, tool progress events)."""
    sys.path.insert(0, str(ROOT / "tests"))
    from fake_llm import FakeLLM
    fake = FakeLLM(hermes=True, token="hermes-e2e-key").start()
    yield fake
    fake.stop()


APPS = ("hello", "tasks", "notes", "calendar", "daily", "meals")


@contextmanager
def oustal_server(base, apps=APPS):
    """A real Oustal server on a free port: data in ``base/data``, a local registry with hello 1.0.0 and the current
    version of ``apps``."""
    from oustal.appsys.store import publish_local
    registry, data = base / "registry", base / "data"
    publish_local(ROOT / "tests" / "fixtures" / "hello-1.0.0", registry)
    for app in apps:
        publish_local(ROOT / "apps" / app, registry)
    port = free_port()
    env = {**os.environ, "OUSTAL_DATA": str(data), "OUSTAL_STORE_DIR": str(registry),
           "OUSTAL_REMINDERS_LOOP": "0", "PYTHONPATH": str(ROOT)}
    env.pop("OUSTAL_BOOTSTRAP_ADMIN", None)
    log = open(base / "server.log", "w")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "--factory", "oustal.main:factory", "--host", "127.0.0.1",
                             "--port", str(port)], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(url + "/health", timeout=1)
            break
        except OSError:
            time.sleep(0.1)
    else:
        proc.kill()
        raise RuntimeError("the server did not start: " + (base / "server.log").read_text())
    try:
        yield {"url": url, "data": data, "registry": registry, "log": base / "server.log"}
    finally:
        proc.terminate()
        proc.wait(10)
        log.close()


@pytest.fixture(scope="session")
def server(tmp_path_factory):
    with oustal_server(tmp_path_factory.mktemp("oustal-e2e")) as srv:
        yield srv


@pytest.fixture(scope="session")
def caldav_server(tmp_path_factory):
    """Radicale in a temporary folder: user alice (a password drawn for the run)."""
    folder = tmp_path_factory.mktemp("radicale")
    port = free_port()
    (folder / "users").write_text(f"alice:{password_for('alice')}\n")
    (folder / "config").write_text(
        f"[server]\nhosts = 127.0.0.1:{port}\n[auth]\ntype = htpasswd\nhtpasswd_filename = {folder / 'users'}\n"
        f"htpasswd_encryption = plain\n[storage]\nfilesystem_folder = {folder / 'collections'}\n[rights]\ntype = owner_only\n"
        "[logging]\nlevel = warning\n")
    log = open(folder / "log", "w")
    proc = subprocess.Popen([sys.executable, "-m", "radicale", "--config", str(folder / "config")], stdout=log, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}/"
    for _ in range(100):
        try:
            urllib.request.urlopen(url + ".web/", timeout=1)
            break
        except OSError:
            time.sleep(0.1)
    else:
        proc.kill()
        raise RuntimeError("Radicale did not start")
    yield {"url": url, "user": "alice", "password": password_for("alice")}
    proc.terminate()
    proc.wait(10)
    log.close()


@pytest.fixture(scope="session")
def browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()
