"""Today (lot 1): data assembly, greeting, Customise, "Needs you", "Pick up where you left off", core cards, CSP."""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from conftest import admin_user, login, make_member, token, write_app
from oustal import i18n, recents, today
from oustal_sdk.testing import password_for

PARIS = ZoneInfo("Europe/Paris")


def install_hello(core):
    return core.store.install("hello", "1.2.0", actor=admin_user(core))


def h(client):
    return {"X-CSRF-Token": token(client)}


def plan(client, text):
    """Add a greeting through the palette command (the same path as the user)."""
    r = client.post("/api/palette/run", json={"command": "hello:new_greeting", "text": text}, headers=h(client))
    assert r.status_code == 200, r.text
    return int(r.json()["link"].rsplit("/", 1)[1])


# --- Greeting --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("hour,expected", [(4, "Good morning, Louis"), (11, "Good morning, Louis"), (12, "Good afternoon, Louis"),
                                           (17, "Good afternoon, Louis"), (18, "Good evening, Louis"), (23, "Good evening, Louis"),
                                           (1, "Good evening, Louis"), (2, "Up late, Louis"), (3, "Up late, Louis")])
def test_greeting_by_time_of_day(hour, expected):
    t = i18n.Translator("en")
    assert today.greeting(t, datetime(2026, 11, 28, hour, 30), {"display_name": "louis martin", "username": "lm"}) == expected


def test_first_name_and_no_name():
    assert today.first_name({"display_name": "", "username": "claire.dupont"}) == "Claire"
    assert today.first_name({"display_name": "  ", "username": ""}) == ""
    t = i18n.Translator("fr")
    assert today.greeting(t, datetime(2026, 1, 1, 9), {"display_name": "", "username": ""}) == "Bonjour"
    assert today.greeting(t, datetime(2026, 1, 1, 20), {"display_name": "Léa", "username": "x"}) == "Bonsoir, Léa"


def test_relative_times():
    t = i18n.Translator("en")
    now = 1_800_000_000
    assert today.ago(t, now - 10, now) == "just now"
    assert today.ago(t, now - 600, now) == "10 min ago"
    assert today.ago(t, now - 3 * 3600, now) == "3 h ago"
    assert today.ago(t, now - 86400 - 5, now) == "yesterday"
    assert today.ago(t, now - 3 * 86400, now) == "3 days ago"
    assert re.match(r"^\d{1,2} [A-Z][a-z]{2}$", today.ago(t, now - 30 * 86400, now))


# --- The page and its data -------------------------------------------------------------------------------------------

def test_empty_today_without_apps(client):
    page = client.get("/today")
    assert page.status_code == 200
    assert "Une journée tranquille" in page.text and 'id="today-morning"' in page.text
    data = client.get("/api/today").json()
    assert data["cards"] == [] and data["progress"] is None and data["attention"] == [] and data["next"] is None
    assert [r["key"] for r in data["customise"]] == ["attention", "glance", "recent", "discover", "morning"]


def test_today_assembles_what_apps_contribute(client, core):
    install_hello(core)
    late = plan(client, "appeler mamie hier")
    plan(client, "remercier le voisin aujourd'hui 23:59")
    plan(client, "écrire à Paul demain")                 # not today: not counted
    said = plan(client, "dire bonjour aujourd'hui")
    assert client.post(f"/apps/hello/api/done/{said}", headers=h(client)).json() == {"message": "Dit : dire bonjour"}
    data = client.get("/api/today").json()
    assert data["summary"] == "2 mots à dire"
    assert data["progress"]["done"] == 1 and data["progress"]["total"] == 3 and data["progress"]["pct"] == 33
    assert data["tiles"] == [{"label": "Bonjour", "value": "2", "sub": "1 en retard", "link": "/apps/hello/", "pct": None, "over": True}]
    card = data["cards"][0]
    assert card["key"] == "hello" and card["count"] == 2
    assert [line["text"] for line in card["lines"]] == ["appeler mamie", "remercier le voisin"]
    assert card["lines"][0]["level"] == "danger" and card["lines"][0]["check"] == f"/apps/hello/api/done/{late}"
    assert data["attention"][0]["level"] == "danger" and data["attention"][0]["title"] == "1 mot en retard"
    assert data["attention"][0]["card"] == "hello"
    page = client.get("/today").text
    assert 'class="o-ring"' in page and "33%" in page and "2 mots à dire" in page
    assert 'data-card-target="today-card-hello"' in page and 'id="today-card-hello"' in page
    assert f'data-check="/apps/hello/api/done/{late}"' in page


def test_next_up_and_due_now():
    now = datetime(2026, 11, 28, 10, 0, tzinfo=PARIS)
    agenda = [{"title": "past", "at": now - timedelta(hours=1), "done": False, "due": False, "link": "/a"},
              {"title": "done", "at": now + timedelta(hours=1), "done": True, "due": False, "link": "/b"},
              {"title": "next", "at": now + timedelta(hours=2), "done": False, "due": False, "link": "/c"},
              {"title": "all day", "at": None, "done": False, "due": False, "link": "/d"}]
    assert today.next_up(agenda, now) == {"due": False, "time": "12:00", "title": "next", "link": "/c"}
    agenda[0]["due"] = True
    assert today.next_up(agenda, now)["due"] is True and today.next_up(agenda, now)["title"] == "past"
    assert today.next_up([], now) is None


def test_a_failing_app_loses_its_card_not_the_page(client, core, tmp_path):
    folder = write_app(tmp_path / "boom", "boom", init_py=(
        "from oustal_sdk import AppSpec\n"
        "def bad(ctx):\n    raise RuntimeError('boom')\n"
        "APP = AppSpec(today=bad, day=bad, attention=bad)\n"))
    core.store.install_from_folder(folder, actor=admin_user(core))
    install_hello(core)
    r = client.get("/today")
    assert r.status_code == 200 and 'data-card="hello"' in r.text and 'data-card="boom"' not in r.text


def test_card_sections_lists_and_undeclared_keys(client, core, tmp_path):
    folder = write_app(tmp_path / "multi", "multi", init_py=(
        "from oustal_sdk import AppSpec, TodayCard, TodaySection, CardLine\n"
        "def cards(ctx):\n"
        "    return [TodayCard(title='Agenda', key='events', lines=[CardLine('Dentiste', '09:30')]),\n"
        "            TodayCard(title='Bientôt', key='coming'), TodayCard(title='Ghost', key='nope')]\n"
        "APP = AppSpec(today=cards, today_sections=[TodaySection('events', 'Agenda', 10), TodaySection('coming', 'Bientôt', 140)])\n"))
    core.store.install_from_folder(folder, actor=admin_user(core))
    install_hello(core)
    data = client.get("/api/today").json()
    assert [c["key"] for c in data["cards"]] == ["multi.events", "hello", "multi.coming"]
    assert [r["key"] for r in data["customise"] if r["grid"]] == ["multi.events", "hello", "multi.coming", "discover"]


# --- Customise -------------------------------------------------------------------------------------------------------

def test_customise_saves_validated_layout(client, core):
    install_hello(core)
    r = client.put("/api/today/layout", json={"hidden": ["glance", "bogus", "glance"], "order": ["discover", "x", "hello"]},
                   headers=h(client))
    assert r.json() == {"hidden": ["glance"], "order": ["discover", "hello"]}
    settings = admin_user(core)["settings"]
    assert settings["today_hidden"] == ["glance"] and settings["today_order"] == ["discover", "hello"]
    rows = client.get("/api/today").json()["customise"]
    assert [x["key"] for x in rows] == ["attention", "glance", "recent", "discover", "hello", "morning"]
    assert [x["shown"] for x in rows] == [True, False, True, True, True, True]
    # Only one list may be sent; the other one stays.
    assert client.put("/api/today/layout", json={"hidden": []}, headers=h(client)).json()["order"] == ["discover", "hello"]


@pytest.mark.parametrize("payload", [["hello"], {"hidden": "glance"}, {"order": [1, 2]}, {"hidden": ["x"] * 300}])
def test_customise_rejects_bad_payloads(client, payload):
    assert client.put("/api/today/layout", json=payload, headers=h(client)).status_code == 422


def test_customise_needs_csrf(client):
    assert client.put("/api/today/layout", json={"hidden": []}).status_code == 403


def test_hidden_sections_disappear_and_reset(client, core):
    install_hello(core)
    plan(client, "appeler mamie hier")
    client.get("/apps/hello/g/1")
    hide = ["attention", "glance", "recent", "hello", "morning"]
    client.put("/api/today/layout", json={"hidden": hide}, headers=h(client))
    page = client.get("/today").text
    for marker in ('class="o-attn-strip"', 'class="o-glance"', 'class="o-recent"', 'data-card="hello"', 'id="today-morning"'):
        assert marker not in page
    assert "Toutes les cartes sont masquées" in page
    client.put("/api/today/layout", json={"hidden": [], "order": []}, headers=h(client))
    page = client.get("/today").text
    assert 'data-card="hello"' in page and 'class="o-recent"' in page and 'id="today-morning"' in page
    assert "today_hidden" not in admin_user(core)["settings"]


def test_customise_form_without_javascript(client, core, tmp_path):
    folder = write_app(tmp_path / "other", "other", init_py=(
        "from oustal_sdk import AppSpec, TodayCard\nAPP = AppSpec(today=lambda ctx: TodayCard(title='Other'))\n"))
    core.store.install_from_folder(folder, actor=admin_user(core))
    install_hello(core)
    grid = lambda: [r["key"] for r in client.get("/api/today").json()["customise"] if r["grid"]]  # noqa: E731
    assert grid() == ["hello", "other", "discover"]
    r = client.post("/today/layout", data={"_csrf": token(client), "move": "other:up"}, follow_redirects=False)
    assert r.status_code == 303 and grid() == ["other", "hello", "discover"]
    client.post("/today/layout", data={"_csrf": token(client), "move": "other:up"})          # already first: no change
    assert grid() == ["other", "hello", "discover"]
    client.post("/today/layout", data={"_csrf": token(client), "show": ["attention", "hello", "morning"]})
    assert set(admin_user(core)["settings"]["today_hidden"]) == {"glance", "recent", "other", "discover"}
    client.post("/today/layout", data={"_csrf": token(client), "reset": "1"})
    assert grid() == ["hello", "other", "discover"] and "today_hidden" not in admin_user(core)["settings"]


def test_new_cards_are_appended_to_a_saved_order(client, core, tmp_path):
    install_hello(core)
    client.put("/api/today/layout", json={"order": ["discover", "hello"]}, headers=h(client))
    folder = write_app(tmp_path / "late", "late", init_py=(
        "from oustal_sdk import AppSpec, TodayCard, TodaySection\n"
        "APP = AppSpec(today=lambda ctx: TodayCard(title='Late'), today_sections=[TodaySection('late', 'Late', 1)])\n"))
    core.store.install_from_folder(folder, actor=admin_user(core))
    assert [r["key"] for r in client.get("/api/today").json()["customise"] if r["grid"]] == ["discover", "hello", "late"]


def test_layout_is_per_person(app, client, core):
    install_hello(core)
    client.put("/api/today/layout", json={"hidden": ["hello"]}, headers=h(client))
    make_member(core)
    claire = TestClient(app)
    login(claire, "claire", password_for("member"))
    claire.post("/my-apps/hello/add", data={"_csrf": token(claire)})
    assert 'data-card="hello"' in claire.get("/today").text
    assert 'data-card="hello"' not in client.get("/today").text


# --- Needs you -------------------------------------------------------------------------------------------------------

def test_attention_rules_order_and_cap(client, core, tmp_path):
    folder = write_app(tmp_path / "busy", "busy", init_py=(
        "from datetime import timedelta\n"
        "from oustal_sdk import AppSpec, Attention, Reminder\n"
        "def attention(ctx):\n"
        "    out = [Attention(title=f'info {i}', level='info', key=f'i{i}') for i in range(6)]\n"
        "    out += [Attention(title='soon', level='warn', priority=30), Attention(title='late', level='danger', priority=20, card='busy'),\n"
        "            Attention(title='now', level='danger', priority=10), Attention(title='weird', level='bogus', key='w')]\n"
        "    return out\n"
        "def reminders(ctx, start, end):\n"
        "    at = ctx.now() - timedelta(minutes=10)\n"
        "    return [Reminder('r1', 'Call the plumber', at)] if start <= at <= end else []\n"
        "APP = AppSpec(attention=attention, reminders=reminders)\n"))
    core.store.install_from_folder(folder, actor=admin_user(core))
    items = client.get("/api/today").json()["attention"]
    assert len(items) == today.MAX_ATTENTION
    assert [i["title"] for i in items[:4]] == ["now", "late", "Call the plumber", "soon"]
    assert items[2]["level"] == "warn" and items[2]["detail"].startswith("Rappel de ")
    assert items[1]["card"] == "busy" and items[0]["icon"] == "circle-alert"
    assert all(i["level"] == "info" for i in items[4:])
    page = client.get("/today").text
    assert page.count("is-extra") == today.MAX_ATTENTION - today.ATTENTION_ON_PHONE and "data-attn-more" in page


# --- Pick up where you left off ----------------------------------------------------------------------------------------

def test_recent_opens_are_recorded_and_rechecked(client, core):
    install_hello(core)
    a, b = plan(client, "premier"), plan(client, "second")
    client.get(f"/apps/hello/g/{a}")
    client.get(f"/apps/hello/g/{b}")
    items = client.get("/api/today/recents").json()["items"]
    assert [(i["title"], i["link"], i["detail"]) for i in items] == [("second", f"/apps/hello/g/{b}", "Mot"),
                                                                     ("premier", f"/apps/hello/g/{a}", "Mot")]
    # Renamed in the app: the new title shows. Deleted: it goes (and leaves the table).
    with core.host.context("hello", admin_user(core)) as ctx:
        with ctx.db:
            ctx.db.execute("UPDATE greetings SET text = 'premier (modifié)' WHERE id = ?", (a,))
            ctx.db.execute("DELETE FROM greetings WHERE id = ?", (b,))
    items = client.get("/api/today/recents").json()["items"]
    assert [i["title"] for i in items] == ["premier (modifié)"]
    with core.db.tx() as conn:
        assert conn.execute("SELECT COUNT(*) FROM recent_opens").fetchone()[0] == 1
        assert conn.execute("SELECT title FROM recent_opens").fetchone()[0] == "premier (modifié)"
    page = client.get("/today").text
    assert "Reprendre là où vous en étiez" in page and "premier (modifié)" in page


def test_recents_are_per_person_and_follow_the_apps_they_have(app, client, core):
    install_hello(core)
    gid = plan(client, "à moi")
    client.get(f"/apps/hello/g/{gid}")
    make_member(core)
    claire = TestClient(app)
    login(claire, "claire", password_for("member"))
    claire.post("/my-apps/hello/add", data={"_csrf": token(claire)})
    assert claire.get(f"/apps/hello/g/{gid}").status_code == 404           # the app itself refuses
    assert claire.get("/api/today/recents").json()["items"] == []
    # Removing the app from one's page hides its items; adding it back shows them again.
    client.post("/my-apps/hello/remove", data={"_csrf": token(client)})
    assert client.get("/api/today/recents").json()["items"] == []
    client.post("/my-apps/hello/add", data={"_csrf": token(client)})
    assert len(client.get("/api/today/recents").json()["items"]) == 1


def test_recents_debounce_cap_clear_and_forget(client, core):
    install_hello(core)
    me = admin_user(core)
    now = time.time()
    recents.record(core, me["id"], "hello", "greeting", "1", "Un", "/apps/hello/g/1", now=now)
    recents.record(core, me["id"], "hello", "greeting", "1", "Un bis", "/apps/hello/g/1", now=now + 10)
    with core.db.tx() as conn:
        row = conn.execute("SELECT title, opened_at FROM recent_opens").fetchone()
    assert row[0] == "Un bis" and row[1] == now                     # within 30 s: same open, newer title
    for i in range(recents.CAP + 5):
        recents.record(core, me["id"], "hello", "greeting", f"n{i}", f"N{i}", "/", now=now + 100 + i)
    with core.db.tx() as conn:
        assert conn.execute("SELECT COUNT(*) FROM recent_opens").fetchone()[0] == recents.CAP
    r = client.delete("/api/today/recents/hello/greeting/n54", headers=h(client))
    assert r.json() == {"ok": True}
    client.post("/today/recents/clear", data={"_csrf": token(client)})
    with core.db.tx() as conn:
        assert conn.execute("SELECT COUNT(*) FROM recent_opens").fetchone()[0] == 0


def test_recent_without_resolver_keeps_the_snapshot_and_a_failing_one_too(client, core, tmp_path):
    folder = write_app(tmp_path / "plain", "plain", init_py=(
        "from fastapi import APIRouter, Depends\n"
        "from oustal_sdk import AppSpec, context\n"
        "router = APIRouter()\n"
        "@router.get('/x/{i}')\n"
        "def x(i: str, ctx=Depends(context)):\n"
        "    ctx.record_open('thing', i, 'Thing ' + i, '/x/' + i)\n"
        "    return {'ok': True}\n"
        "APP = AppSpec(router=router)\n"))
    core.store.install_from_folder(folder, actor=admin_user(core))
    client.get("/apps/plain/x/7")
    assert [(i["title"], i["link"]) for i in client.get("/api/today/recents").json()["items"]] == [("Thing 7", "/apps/plain/x/7")]


# --- Discover card -----------------------------------------------------------------------------------------------------

def test_discover_suggests_installed_apps_a_person_has_not_added(app, client, core):
    install_hello(core)
    make_member(core)
    claire = TestClient(app)
    login(claire, "claire", password_for("member"))
    data = claire.get("/api/today").json()
    assert data["cards"][0]["key"] == "discover" and data["cards"][0]["apps"][0]["name"] == "Bonjour"
    assert data["cards"][0]["link"] == "/apps"
    claire.post("/my-apps/hello/add", data={"_csrf": token(claire)})
    assert [c["key"] for c in claire.get("/api/today").json()["cards"]] == ["hello"]


# --- No inline script or style on the lot 1 pages --------------------------------------------------------------------------

def test_today_pages_keep_the_strict_csp(client, core):
    install_hello(core)
    plan(client, "appeler mamie hier")
    plan(client, "remercier aujourd'hui 00:00")
    client.get("/apps/hello/g/1")
    for path in ("/today", "/account", "/apps/hello/g/1", "/notifications"):
        html = client.get(path).text
        for tag in re.findall(r"<script\b[^>]*>", html):
            assert "src=" in tag, f"inline script on {path}: {tag}"
        assert not re.search(r"\sstyle=\"", html), f"inline style attribute on {path}"
        assert not re.search(r"\son[a-z]+=\"", html), f"inline event handler on {path}"
