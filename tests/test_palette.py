"""The "Add anything" palette (Ctrl K): keyword search, Create entries from apps, Go to, plain-language commands in
French and English (explicit = preselected, guessed = only suggested), running a command; and oustal_sdk.when."""
from __future__ import annotations

from datetime import date

import pytest

from conftest import admin_user, token, write_app
from oustal_sdk.when import describe, fold, parse
from oustal_sdk.testing import password_for

SAT = date(2026, 11, 28)          # a Saturday


def install_hello(core):
    core.store.install("hello", "1.2.0", actor=admin_user(core))


def pal(client, q):
    return client.get("/api/palette", params={"q": q}).json()


def links(data):
    return [r["link"] for s in data["sections"] for r in s["rows"] if r["kind"] == "link"]


def section(data, sid):
    return next((s for s in data["sections"] if s["id"] == sid), None)


# --- oustal_sdk.when ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text,rest,day,clock", [
    ("acheter du pain demain", "acheter du pain", date(2026, 11, 29), None),
    ("buy bread tomorrow at 3pm", "buy bread", date(2026, 11, 29), "15:00"),
    ("appeler mamie lundi à 15h30", "appeler mamie", date(2026, 11, 30), "15:30"),
    ("dentist on 12/03 at 9:30", "dentist", date(2027, 3, 12), "09:30"),
    ("le 2 décembre fête", "fête", date(2026, 12, 2), None),
    ("party march 3rd", "party", date(2027, 3, 3), None),
    ("voir Paul dans 3 jours", "voir Paul", date(2026, 12, 1), None),
    ("review in 2 weeks", "review", date(2026, 12, 12), None),
    ("réunion APRÈS-DEMAIN midi", "réunion", date(2026, 11, 30), "12:00"),
    ("samedi prochain", "", date(2026, 12, 5), None),          # the day named on that day: next week
    ("appeler mon frère", "appeler mon frère", None, None),    # "mon" is not Monday
    ("ranger 2 heures", "ranger 2 heures", None, None),
    ("oublié hier", "oublié", date(2026, 11, 27), None),
    ("12pm lunch", "lunch", None, "12:00"),
    ("25h", "25h", None, None),
])
def test_when_parses_french_and_english(text, rest, day, clock):
    w = parse(text, SAT)
    assert (w.rest, w.day, w.time) == (rest, day, clock)


def test_when_describe_and_fold():
    assert describe(parse("x demain 9h", SAT), SAT, "fr") == "demain 09:00"
    assert describe(parse("x tomorrow", SAT), SAT, "en") == "tomorrow"
    assert describe(parse("x mercredi", SAT), SAT, "fr") == "mercredi"
    assert describe(parse("x 12/03", SAT), SAT, "fr") == "12/03/2027"
    assert fold("Tâche À Faire") == "tache a faire" and len(fold("œuf ÉTÉ")) == len("œuf ÉTÉ")


# --- Commands ---------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("q,text,detail", [
    ("mot appeler mamie demain 15h", "appeler mamie demain 15h", "Pour demain 15:00"),
    ("Nouveau MOT : appeler mamie", "appeler mamie", ""),
    ("greeting call grandma tomorrow 3pm", "call grandma tomorrow 3pm", "Pour demain 15:00"),
    ("add a greeting thank the neighbour", "thank the neighbour", ""),
    ("ajouter un mot à Paul", "à Paul", ""),
])
def test_explicit_commands_in_both_languages_are_preselected(client, core, q, text, detail):
    install_hello(core)
    data = pal(client, q)
    do = section(data, "do")
    assert do and data["preselect"] == 0
    row = do["rows"][0]
    assert row["command"] == "hello:new_greeting" and row["text"] == text and row["sure"] is True
    assert row["detail"] == detail and row["badge"] == "dans Bonjour" and row["title"].startswith("Ajouter le mot « ")
    assert section(data, "create") is None


def test_english_interface_previews_in_english(client, core):
    install_hello(core)
    client.post("/account/preferences", data={"_csrf": token(client), "lang": "en", "theme": "system"})
    row = section(pal(client, "mot appeler mamie demain"), "do")["rows"][0]
    assert row["title"] == 'Add the greeting "appeler mamie"' and row["detail"] == "For tomorrow" and row["badge"] == "in Hello"


def test_guessed_command_is_only_suggested(client, core):
    install_hello(core)
    data = pal(client, "appeler papa lundi")
    assert section(data, "do") is None
    sug = section(data, "suggestion")["rows"][0]
    assert sug["command"] == "hello:new_greeting" and sug["sure"] is False and sug["text"] == "appeler papa lundi"
    assert data["preselect"] == -1                         # nothing selected: Enter does nothing by itself
    assert section(pal(client, "appeler papa"), "suggestion") is None      # no date: no guess


def test_trigger_alone_offers_the_create_entry(client, core):
    install_hello(core)
    data = pal(client, "mot")
    assert section(data, "do") is None
    assert section(data, "create")["rows"][0]["prefill"] == "mot "


def test_create_entries_come_from_installed_apps(client, core):
    assert section(pal(client, ""), "create") is None             # no app, no "New …"
    install_hello(core)
    rows = section(pal(client, ""), "create")["rows"]
    assert rows == [{"kind": "create", "command": "hello:new_greeting", "title": "Nouveau mot", "detail": "Tapez « mot … »",
                     "icon": "hand", "sure": False, "prefill": "mot "}]
    assert section(pal(client, "nouv"), "create")["rows"][0]["title"] == "Nouveau mot"
    assert section(pal(client, "new gree"), "create")["rows"][0]["title"] == "Nouveau mot"      # English words too
    assert section(pal(client, "zz"), "create") is None
    assert section(pal(client, "no"), "create") is None             # fewer than 3 characters
    client.post("/my-apps/hello/remove", data={"_csrf": token(client)})
    assert section(pal(client, ""), "create") is None             # not on my page: not mine


def test_command_without_text_opens_a_page(client, core, tmp_path):
    folder = write_app(tmp_path / "jot", "jot", init_py=(
        "from oustal_sdk import AppSpec, Command\n"
        "APP = AppSpec(commands=[Command(name='open_jot', label='Open jot', needs_text=False, link='/new',\n"
        "                               triggers={'fr': ['carnet'], 'en': ['jot']})])\n"))
    core.store.install_from_folder(folder, actor=admin_user(core))
    rows = section(pal(client, ""), "create")["rows"]
    assert rows[0]["kind"] == "link" and rows[0]["link"] == "/apps/jot/new"
    do = section(pal(client, "jot"), "do")["rows"][0]
    assert do["command"] == "jot:open_jot"
    r = client.post("/api/palette/run", json={"command": "jot:open_jot", "text": ""}, headers={"X-CSRF-Token": token(client)})
    assert r.json() == {"message": "", "link": "/apps/jot/new", "navigate": True}


def test_longest_trigger_wins_across_apps(client, core, tmp_path):
    folder = write_app(tmp_path / "rival", "rival", init_py=(
        "from oustal_sdk import AppSpec, Command, CommandResult\n"
        "APP = AppSpec(commands=[Command(name='nouveau', label='Nouveau', triggers={'fr': ['nouveau']},\n"
        "                               run=lambda ctx, text: CommandResult('ok'))])\n"))
    core.store.install_from_folder(folder, actor=admin_user(core))
    install_hello(core)
    assert section(pal(client, "nouveau mot salut"), "do")["rows"][0]["command"] == "hello:new_greeting"
    assert section(pal(client, "nouveau truc"), "do")["rows"][0]["command"] == "rival:nouveau"


def test_running_a_command_creates_the_item(client, core):
    install_hello(core)
    hdr = {"X-CSRF-Token": token(client)}
    r = client.post("/api/palette/run", json={"command": "hello:new_greeting", "text": "acheter du pain demain 8h"}, headers=hdr)
    assert r.json() == {"message": "Mot ajouté : « acheter du pain »", "link": "/apps/hello/g/1", "navigate": False}
    with core.host.context("hello", admin_user(core)) as ctx:
        row = dict(ctx.db.execute("SELECT text, due_on, due_time FROM greetings").fetchone())
    assert row["text"] == "acheter du pain" and row["due_time"] == "08:00" and row["due_on"]
    assert client.post("/api/palette/run", json={"command": "hello:nope", "text": "x"}, headers=hdr).status_code == 404
    assert client.post("/api/palette/run", json={"command": "hello:new_greeting", "text": "  "}, headers=hdr).status_code == 422
    assert client.post("/api/palette/run", json=["x"], headers=hdr).status_code == 400
    assert client.post("/api/palette/run", json={"command": "hello:new_greeting", "text": "x"}).status_code == 403


def test_a_member_cannot_run_commands_of_apps_they_do_not_have(app, core):
    from fastapi.testclient import TestClient
    from conftest import login, make_member
    install_hello(core)
    make_member(core)
    claire = TestClient(app)
    login(claire, "claire", password_for("member"))
    r = claire.post("/api/palette/run", json={"command": "hello:new_greeting", "text": "x"}, headers={"X-CSRF-Token": token(claire)})
    assert r.status_code == 404


# --- Go to and search -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("q", ["va à apps", "aller à Apps", "ouvre mon compte", "go to account", "open apps", "take me to Bonjour"])
def test_go_to_commands(client, core, q):
    install_hello(core)
    data = pal(client, q)
    row = section(data, "do")["rows"][0]
    assert row["kind"] == "link" and row["link"] in ("/apps", "/account", "/apps/hello/") and data["preselect"] == 0


def test_a_bare_place_name_is_a_suggestion_and_search_groups_results(client, core):
    install_hello(core)
    hdr = {"X-CSRF-Token": token(client)}
    client.post("/api/palette/run", json={"command": "hello:new_greeting", "text": "Bonjour la maison"}, headers=hdr)
    data = pal(client, "bonjour")
    assert section(data, "suggestion")["rows"][0]["link"] == "/apps/hello/"
    assert section(data, "goto") is None                          # not twice
    found = section(data, "app:hello")["rows"]
    assert found[0]["title"] == "Bonjour la maison" and found[0]["link"] == "/apps/hello/g/1"
    assert data["preselect"] == 1                                 # the first result, never the guess
    data = pal(client, "maison")
    assert [s["id"] for s in data["sections"]] == ["app:hello"] and data["preselect"] == 0
    assert links(pal(client, "réglages")) == ["/admin"]             # admins only
    assert links(pal(client, "régla")) == ["/admin"]
    assert pal(client, "zzzz")["sections"] == []


def test_settings_are_not_offered_to_members(app, core):
    from fastapi.testclient import TestClient
    from conftest import login, make_member
    make_member(core)
    claire = TestClient(app)
    login(claire, "claire", password_for("member"))
    assert pal(claire, "réglages")["sections"] == []
    assert links(pal(claire, "compte")) == ["/account"]


def test_palette_markup_and_entry_points(client):
    html = client.get("/today").text
    assert 'id="o-search"' in html and 'class="o-palette-list' in html
    assert html.count("data-search") >= 2                            # the sidebar box and "Add anything"
    assert "Ctrl K" in html
