"""SDK contract of lot 1 (core API 1.1.0): new hooks are optional and additive, 1.0 apps keep working, a 1.1 app is
refused by a 1.0 core, and the core is defensive about what apps return."""
from __future__ import annotations

import pytest

import oustal_sdk
from conftest import HELLO, HELLO_OLD, admin_user, token, write_app
from oustal.appsys import manifest
from oustal.appsys.store import StoreError


def test_api_version_and_exports():
    assert tuple(int(x) for x in oustal_sdk.API_VERSION.split(".")) >= (1, 1, 0)
    for name in ("TodaySection", "Day", "AgendaItem", "GlanceTile", "Attention", "Command", "CommandResult", "RecentItem"):
        assert name in oustal_sdk.__all__ and hasattr(oustal_sdk, name)
    spec = oustal_sdk.AppSpec()
    assert spec.day is None and spec.attention is None and spec.commands == [] and spec.recent is None
    assert spec.today_sections == []


def test_core_api_ranges():
    new, old = manifest.load(HELLO), manifest.load(HELLO_OLD)
    assert new.core_api == ">=1.1,<2" and new.compatible() and not new.compatible("1.0.0")
    assert old.compatible() and old.compatible("1.0.0")         # a 1.0 app keeps working on the 1.1 core


def test_an_app_needing_a_newer_core_is_refused(core, tmp_path):
    folder = write_app(tmp_path / "future", "future", core_api=">=9.0,<10")      # a core API far ahead of any release
    with pytest.raises(StoreError):
        core.store.install_from_folder(folder, actor=admin_user(core))


def test_old_hello_still_shows_its_card_and_search(client, core):
    core.store.install("hello", "1.0.0", actor=admin_user(core))
    client.post("/apps/hello/add", data={"_csrf": token(client), "text": "ancienne version"})
    data = client.get("/api/today").json()
    assert data["cards"][0]["key"] == "hello" and data["cards"][0]["count"] == 1
    assert [r["key"] for r in data["customise"] if r["grid"]] == ["hello", "discover"]
    found = client.get("/api/palette", params={"q": "ancienne"}).json()
    assert found["sections"][0]["rows"][0]["title"] == "ancienne version"
    assert client.get("/api/palette").json()["sections"] == []    # 1.0 has no commands


def test_core_ignores_what_it_cannot_use(client, core, tmp_path):
    folder = write_app(tmp_path / "odd", "odd", init_py=(
        "from oustal_sdk import AppSpec, Command, TodayCard, TodaySection\n"
        "APP = AppSpec(today=lambda ctx: ['not a card', TodayCard(title='ok')],\n"
        "              today_sections=[TodaySection('odd', 'Odd'), TodaySection('Bad Key!', 'x')],\n"
        "              day=lambda ctx: {'summary': ['dict, not Day']},\n"
        "              attention=lambda ctx: ['nope'],\n"
        "              commands=[Command(name='X bad', label='x'), 'nope'])\n"))
    core.store.install_from_folder(folder, actor=admin_user(core))
    data = client.get("/api/today").json()
    assert [c["title"] for c in data["cards"]] == ["ok"]
    assert [r["key"] for r in data["customise"] if r["grid"]] == ["odd", "discover"]
    assert data["summary"] == "" and data["attention"] == []
    assert client.get("/api/palette").json()["sections"] == []


def test_record_open_needs_a_user(core):
    core.store.install("hello", "1.2.0", actor=admin_user(core))
    with core.host.context("hello", None) as ctx:
        with pytest.raises(ValueError):
            ctx.record_open("greeting", "1", "x")


def test_app_links_stay_inside_the_app(client, core, tmp_path):
    folder = write_app(tmp_path / "links", "links", init_py=(
        "from oustal_sdk import AppSpec, Attention, TodayCard, CardLine\n"
        "APP = AppSpec(today=lambda ctx: TodayCard(title='L', lines=[CardLine('a', link='javascript:alert(1)', check='/t')]),\n"
        "              attention=lambda ctx: [Attention(title='x', link='//evil.example/')])\n"))
    core.store.install_from_folder(folder, actor=admin_user(core))
    data = client.get("/api/today").json()
    line = data["cards"][0]["lines"][0]
    assert line["link"].startswith("/apps/links/") and line["check"] == "/apps/links/t"
    assert data["attention"][0]["link"].startswith("/apps/links/")
