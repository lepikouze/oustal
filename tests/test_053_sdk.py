"""0.5.3, core API 1.8 (additive): ``ctx.for_user`` in a job's context, ``ctx.ai(background=True)`` served after
everything else in the inference queue, ``Day.headlines`` on a line of their own in the morning summary."""
from __future__ import annotations

import threading

import pytest

import oustal_sdk
from conftest import ADMIN, ROOT, admin_user, make_member
from oustal.config import VERSION


def test_versions():
    from packaging.version import Version
    assert Version(oustal_sdk.API_VERSION) >= Version("1.8.0") and Version(VERSION) >= Version("0.5.3")   # 1.9 / 0.5.4 since Meals
    assert "headlines" in oustal_sdk.Day.__dataclass_fields__
    from oustal.appsys import manifest
    for app in ("hello", "tasks", "notes", "calendar", "daily"):
        assert manifest.load(ROOT / "apps" / app).compatible(), app
    assert not manifest.load(ROOT / "apps" / "daily").compatible("1.7.0")


def test_for_user_only_in_a_context_without_user(core):
    admin = admin_user(core)
    claire = make_member(core)
    core.store.install_from_folder(ROOT / "apps" / "hello", actor=admin)
    with core.host.context("hello", None) as job:
        assert job.user is None
        c = job.for_user(claire["id"])
        assert c.user.id == claire["id"] and c.user.name == "Claire" and c.now().tzinfo is not None
        assert c.t("action.close")
        c.set_state("k", 1)
        assert c.get_state("k") == 1 and job.for_user(admin["id"]).get_state("k") is None     # per-user state
        assert job.for_user(424242) is None and job.for_user("x") is None
        with pytest.raises(ValueError):
            c.for_user(admin["id"])                       # a context with a user never acts as someone else
        c.notify("Bonjour", "corps", "/")
    from oustal import notify, accounts
    assert notify.inbox(core, claire["id"], limit=5)[0][0]["title"] == "Bonjour"
    with core.db.tx() as conn:
        conn.execute("UPDATE users SET active = 0 WHERE id = ?", (claire["id"],))
    with core.host.context("hello", None) as job:
        assert job.for_user(claire["id"]) is None
    with core.db.tx() as conn:
        row = accounts.get(conn, admin["id"])
    with core.host.context("hello", row) as ctx:
        with pytest.raises(ValueError):
            ctx.for_user(claire["id"])
    with core.host.context("hello", None) as job:          # used in a with block, closed with its parent
        with job.for_user(admin["id"]) as c:
            assert c.db is not None


def test_background_requests_wait_behind_every_other(core):
    from oustal.ai import queue
    q = core.ai.queue
    running = q.ticket("running", queue.INTERACTIVE)
    running.wait(1)
    low = q.ticket("summary", queue.LOW)
    task = q.ticket("ai task", queue.BACKGROUND)
    chat = q.ticket("chat", queue.INTERACTIVE)
    assert chat.position() < task.position() < low.position()
    order = []

    def go(t):
        t.wait(5)
        order.append(t.label)
        t.release()
    threads = [threading.Thread(target=go, args=(t,)) for t in (low, task, chat)]
    for th in threads:
        th.start()
    running.release()
    for th in threads:
        th.join(5)
    assert order == ["chat", "ai task", "summary"]


def test_ctx_ai_background_maps_to_low_priority(core, monkeypatch):
    from oustal.ai import queue
    seen = {}

    def fake(user, prompt, **kw):
        seen.update(kw)
        return "ok"
    monkeypatch.setattr(core.ai, "complete", fake)
    core.store.install_from_folder(ROOT / "apps" / "hello", actor=admin_user(core))
    with core.host.context("hello", None) as job:
        assert job.ai("x", background=True) == "ok" and seen["priority"] == queue.LOW
        job.ai("x")
        assert seen["priority"] == queue.INTERACTIVE


def test_morning_summary_lists_headlines_on_their_own_line(core, monkeypatch):
    from oustal import morning
    admin = admin_user(core)
    days = [("tasks", oustal_sdk.Day(summary=["2 tâches"], highlights=["Pain"])),
            ("daily", oustal_sdk.Day(summary=["20 articles à la une"], headlines=["Un", "Deux", "Trois", "Quatre"]))]
    monkeypatch.setattr(core.host, "days", lambda user: days)
    title, body = morning.compose(core, admin)
    assert title == "2 tâches · 20 articles à la une"
    assert body.split("\n") == ["Pain", "À la une : Un · Deux · Trois"]
    monkeypatch.setattr(core.host, "days", lambda user: days[:1])
    assert "\n" not in morning.compose(core, admin)[1]
