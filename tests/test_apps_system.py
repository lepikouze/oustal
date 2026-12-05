"""What the core does for installed apps: routing with sign-in and CSRF, Today cards, AI actions, search, badges,
reminders, notifications, the Apps page (pins, order, add/remove) and isolation of failing apps."""

from fastapi.testclient import TestClient

from conftest import admin_user, make_member, login, token, write_app
from oustal import notify
from oustal.appsys.store import publish_local
from oustal_sdk.testing import password_for


def install_hello(core, version="1.2.0"):
    return core.store.install("hello", version, actor=admin_user(core))


def test_app_routes_need_sign_in(app, core):
    install_hello(core)
    anon = TestClient(app)
    r = anon.get("/apps/hello/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/auth/login?next=/apps/hello/"
    assert anon.get("/apps/hello/api/count", follow_redirects=False).status_code == 303


def test_app_posts_need_the_csrf_token(client, core):
    install_hello(core)
    assert client.post("/apps/hello/add", data={"text": "x"}).status_code == 403
    assert client.post("/apps/hello/add", data={"text": "x", "_csrf": "forged"}).status_code == 403
    assert client.post("/apps/hello/add", data={"text": "ok", "_csrf": token(client)}, follow_redirects=False).status_code == 303
    assert client.post("/apps/hello/api/notify", headers={"X-CSRF-Token": token(client)}).json() == {"ok": True}
    # multipart forms are checked too
    r = client.post("/apps/hello/add", files={"text": (None, "multi"), "_csrf": (None, token(client))}, follow_redirects=False)
    assert r.status_code == 303
    assert client.get("/apps/hello/api/count").json()["count"] == 2


def test_app_page_uses_the_app_frame(client, core):
    install_hello(core)
    html = client.get("/apps/hello/").text
    assert 'class="o-appbar app-c-hello"' in html
    assert "Demander à l&#39;IA" in html and "Nouveau mot" in html and "Accueil" in html and "À propos" in html
    assert 'class="o-tab is-current" href="/apps/hello/"' in html
    about = client.get("/apps/hello/about").text
    assert 'class="o-tab is-current" href="/apps/hello/about"' in about
    css = client.get("/app-colors.css").text
    assert ".app-c-hello{--app-color:#4F8A8B}" in css
    assert client.get("/apps/hello", follow_redirects=False).headers["location"] == "/apps/hello/"


def test_app_texts_follow_the_language(client, core):
    install_hello(core)
    client.post("/account/preferences", data={"_csrf": token(client), "lang": "en", "theme": "system"})
    html = client.get("/apps/hello/").text
    assert "New greeting" in html and "Ask AI" in html


def test_today_cards_from_apps(client, core):
    install_hello(core)
    client.post("/apps/hello/add", data={"_csrf": token(client), "text": "Coucou"})
    cards = client.get("/api/today/cards").json()["cards"]
    assert len(cards) == 1
    card = cards[0]
    assert card["app"]["id"] == "hello" and card["key"] == "hello" and card["link"] == "/apps/hello/"
    assert card["lines"][0]["text"] == "Coucou" and card["lines"][0]["link"] == "/apps/hello/g/1"
    page = client.get("/today").text
    assert 'data-card="hello"' in page and "Coucou" in page


def test_ai_actions_listed_run_and_validated(client, core):
    install_hello(core)
    tools = {t["name"]: t for t in client.get("/api/ai/tools").json()["tools"]}
    assert set(tools) == {"hello__add_greeting", "hello__list_greetings"}
    assert tools["hello__add_greeting"]["writes"] is True
    h = {"X-CSRF-Token": token(client)}
    r = client.post("/api/ai/tools/hello__add_greeting", json={"text": "Par l'IA", "mood": "sun"}, headers=h)
    assert r.status_code == 200 and r.json()["result"]["count"] == 1
    listed = client.post("/api/ai/tools/hello__list_greetings", json={"limit": 5}, headers=h).json()["result"]
    assert listed == {"greetings": [{"text": "Par l'IA", "mood": "sun"}]}
    assert client.post("/api/ai/tools/hello__add_greeting", json={}, headers=h).status_code == 422
    assert client.post("/api/ai/tools/hello__add_greeting", json={"text": 3}, headers=h).status_code == 422
    assert client.post("/api/ai/tools/hello__add_greeting", json={"text": "x", "mood": "angry"}, headers=h).status_code == 422
    assert client.post("/api/ai/tools/hello__add_greeting", json={"text": "x", "other": 1}, headers=h).status_code == 422
    assert client.post("/api/ai/tools/hello__nope", json={}, headers=h).status_code == 404


def test_search_includes_app_results(client, core):
    install_hello(core)
    client.post("/apps/hello/add", data={"_csrf": token(client), "text": "Pain au chocolat"})
    data = client.get("/api/search?q=chocolat").json()
    assert data["results"] == [{"group": "Bonjour", "title": "Pain au chocolat", "detail": "Un mot de Bonjour",
                                "link": "/apps/hello/g/1", "icon": "hand"}]
    pages = client.get("/api/search?q=apps").json()["results"]
    assert pages[0]["link"] == "/apps"


def test_each_person_sees_only_their_data_and_their_apps(app, client, core):
    install_hello(core)
    client.post("/apps/hello/add", data={"_csrf": token(client), "text": "à Louis"})
    make_member(core)
    claire = TestClient(app)
    login(claire, "claire", password_for("member"))
    # Not on her page yet: no card, no search results, but the store lets her add it.
    assert claire.get("/api/today/cards").json()["cards"] == []
    assert "/my-apps/hello/add" in claire.get("/apps/store").text
    claire.post("/my-apps/hello/add", data={"_csrf": token(claire)})
    assert claire.get("/api/today/cards").json()["cards"][0]["lines"] == []
    assert claire.get("/apps/hello/api/count").json()["count"] == 0
    assert claire.get("/api/search?q=Louis").json()["results"] == []


def test_pin_badge_and_order_in_the_sidebar(client, core, tmp_path, registry):
    install_hello(core)
    folder = write_app(tmp_path / "src", "probe", init_py=(
        "from fastapi import APIRouter\nfrom oustal_sdk import AppSpec\nrouter = APIRouter()\n"
        "@router.get('/')\ndef home():\n    return {'probe': True}\nAPP = AppSpec(router=router)\n"))
    publish_local(folder, registry)
    core.store.install("probe", "1.0.0", actor=admin_user(core))
    client.post("/apps/hello/add", data={"_csrf": token(client), "text": "un"})
    client.post("/apps/hello/add", data={"_csrf": token(client), "text": "deux"})
    page = client.get("/today").text
    assert 'data-pin="hello"' not in page
    r = client.post("/my-apps/hello/pin", data={"_csrf": token(client)}, follow_redirects=False)
    assert r.status_code == 303
    client.post("/my-apps/probe/pin", data={"_csrf": token(client)})
    page = client.get("/today").text
    assert 'data-pin="hello"' in page and '<span class="o-count">2</span>' in page
    assert page.index('data-pin="hello"') < page.index('data-pin="probe"')
    client.post("/my-apps/pins/order", json={"order": ["probe", "hello"]}, headers={"X-CSRF-Token": token(client)})
    page = client.get("/today").text
    assert page.index('data-pin="probe"') < page.index('data-pin="hello"')
    # grid order
    client.post("/my-apps/order", json={"order": ["probe", "hello"]}, headers={"X-CSRF-Token": token(client)})
    grid = client.get("/apps").text
    assert grid.index('data-id="probe"') < grid.index('data-id="hello"')
    client.post("/my-apps/probe/move", data={"_csrf": token(client), "dir": "down"})
    grid = client.get("/apps").text
    assert grid.index('data-id="hello"') < grid.index('data-id="probe"')
    # unpin, then remove from my page (data and install untouched)
    client.post("/my-apps/hello/pin", data={"_csrf": token(client), "pinned": "0"})
    assert 'data-pin="hello"' not in client.get("/today").text
    client.post("/my-apps/hello/remove", data={"_csrf": token(client)})
    assert 'data-id="hello"' not in client.get("/apps").text
    assert "hello" in core.host.loaded
    assert client.get("/apps/hello/api/count").json()["count"] == 2


def test_app_notifications_reach_the_inbox(client, core):
    install_hello(core)
    client.post("/apps/hello/api/notify", headers={"X-CSRF-Token": token(client)})
    items, unread = notify.inbox(core, admin_user(core)["id"])
    assert unread == 1 and items[0]["app_id"] == "hello" and items[0]["link"] == "/apps/hello/"
    assert 'data-unread>1<' in client.get("/today").text


REMINDER_APP = """
from datetime import datetime, timedelta, timezone
from oustal_sdk import AppSpec, Reminder

def reminders(ctx, start, end):
    now = datetime.now(timezone.utc)
    items = [Reminder(key="due-1", title="Arroser les plantes", at=now - timedelta(minutes=5), link="/plants"),
             Reminder(key="later-1", title="Sortir les poubelles", at=now + timedelta(hours=3))]
    return [r for r in items if start <= r.at <= end]

APP = AppSpec(reminders=reminders)
"""


def test_reminders_are_delivered_once_and_shown_in_the_sidebar(client, core, tmp_path, registry):
    folder = write_app(tmp_path / "src", "remind", init_py=REMINDER_APP)
    publish_local(folder, registry)
    core.store.install("remind", "1.0.0", actor=admin_user(core))
    assert core.host.deliver_due_reminders() == 1
    assert core.host.deliver_due_reminders() == 0
    items, _ = notify.inbox(core, admin_user(core)["id"])
    assert [i["title"] for i in items] == ["Arroser les plantes"] and items[0]["link"] == "/apps/remind/plants"
    page = client.get("/today").text
    assert "o-dock-card" in page and "Arroser les plantes" in page


FAILING_APP = """
from oustal_sdk import AppSpec, TodayCard

def today(ctx):
    raise RuntimeError("card broken")

def search(ctx, q):
    raise RuntimeError("search broken")

def badge(ctx):
    raise RuntimeError("badge broken")

APP = AppSpec(today=today, search=search, badge=badge)
"""


def test_a_failing_app_loses_its_card_not_the_page(client, core, tmp_path, registry):
    install_hello(core)
    folder = write_app(tmp_path / "src", "flaky", init_py=FAILING_APP)
    publish_local(folder, registry)
    core.store.install("flaky", "1.0.0", actor=admin_user(core))
    client.post("/my-apps/flaky/pin", data={"_csrf": token(client)})
    r = client.get("/today")
    assert r.status_code == 200 and 'data-card="hello"' in r.text and 'data-card="flaky"' not in r.text
    assert client.get("/api/search?q=x").status_code == 200


def test_a_crashing_route_returns_500_without_hurting_others(client, core, tmp_path, registry):
    install_hello(core)
    folder = write_app(tmp_path / "src", "boom", init_py=(
        "from fastapi import APIRouter\nfrom oustal_sdk import AppSpec\nrouter = APIRouter()\n"
        "@router.get('/')\ndef home():\n    raise ValueError('kaboom')\nAPP = AppSpec(router=router)\n"))
    publish_local(folder, registry)
    core.store.install("boom", "1.0.0")
    c = TestClient(client.app, raise_server_exceptions=False)
    c.cookies = client.cookies
    assert c.get("/apps/boom/").status_code == 500
    assert c.get("/apps/hello/").status_code == 200
    assert c.get("/today").status_code == 200


def test_templates_follow_the_active_version(client, core, tmp_path, registry):
    page = "{% extends 'app_shell.html' %}{% block app_content %}<p id=v>VERSION-{}</p>{% endblock %}"
    init = ("from fastapi import APIRouter, Depends\nfrom oustal_sdk import AppSpec, AppContext, context\n"
            "router = APIRouter()\n@router.get('/')\ndef home(ctx: AppContext = Depends(context)):\n"
            "    return ctx.render('index.html')\nAPP = AppSpec(router=router)\n")
    for v in ("1.0.0", "2.0.0"):
        folder = write_app(tmp_path / f"src-{v}", "tpl", version=v, init_py=init,
                           templates={"index.html": page.replace("{}", v)})
        publish_local(folder, registry)
    core.store.install("tpl", "1.0.0")
    assert "VERSION-1.0.0" in client.get("/apps/tpl/").text
    core.store.install("tpl", "2.0.0")
    assert "VERSION-2.0.0" in client.get("/apps/tpl/").text
    core.store.rollback("tpl")
    assert "VERSION-1.0.0" in client.get("/apps/tpl/").text


def test_app_static_files_carry_the_version(client, core, tmp_path, registry):
    folder = write_app(tmp_path / "src", "styled")
    (folder / "static").mkdir()
    (folder / "static" / "app.css").write_text("p{color:red}")
    publish_local(folder, registry)
    core.store.install("styled", "1.0.0")
    assert client.get("/apps/styled/static/1.0.0/app.css").text == "p{color:red}"
    assert client.get("/apps/styled/static/0.9.0/app.css").status_code == 404


def test_app_state_is_per_user_or_shared(core):
    install_hello(core)
    admin = admin_user(core)
    member = make_member(core)
    with core.host.context("hello", admin) as ctx:
        ctx.set_state("colour", "blue")
        ctx.set_state("motd", {"text": "hi"}, shared=True)
    with core.host.context("hello", member) as ctx:
        assert ctx.get_state("colour") is None
        assert ctx.get_state("motd", shared=True) == {"text": "hi"}
    with core.host.context("hello", admin) as ctx:
        assert ctx.get_state("colour") == "blue"
        assert ctx.url("/edit") == "/apps/hello/edit"
        assert ctx.t("hello.new") == "Nouveau mot" and ctx.t("nav.today") == "Aujourd'hui"


def test_apps_page_edit_mode_and_empty_state(client, core):
    page = client.get("/apps").text
    assert "Vos apps vivent ici" in page
    install_hello(core)
    page = client.get("/apps").text
    assert 'href="/apps/hello/"' in page and "o-app-tile--get" in page
    edit = client.get("/apps?edit=1").text
    assert "is-editing" in edit and 'action="/my-apps/hello/pin"' in edit and 'action="/my-apps/hello/remove"' in edit
    assert "Simple" not in edit                  # no simple/colour icon switch (not wanted)


def test_my_app_add_of_unknown_app_is_404(client):
    assert client.post("/my-apps/nope/add", data={"_csrf": token(client)}).status_code == 404
