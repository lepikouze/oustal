"""0.5.6, core API 1.10 (additive): the Ask AI panel's prompts come from the app, for the page and the item shown, from
the app's own locales (``AppSpec.ai_prompts``, ``Prompt``, ``oustal_sdk.prompts``); the core pages have their own and
the core's generic ones are the fallback; the panel follows the page (its place, its prompts, its context); the
store's folded news show a chevron."""
from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient
from packaging.version import Version

import oustal_sdk
from ai_kit import events, llm_server, post_json, setup_ai  # noqa: F401
from conftest import ADMIN, ROOT, login
from oustal_sdk.testing import password_for

APPS = ("tasks", "notes", "calendar", "meals", "daily")


@pytest.fixture
def five(make_app, llm_server):
    app = make_app()
    core = app.state.core
    admin, claire = setup_ai(core, llm_server, apps=APPS)
    c = TestClient(app)
    assert login(c, *ADMIN).status_code == 303
    m = TestClient(app)
    assert login(m, "claire", password_for("member")).status_code == 303
    return type("Five", (), {"app": app, "core": core, "client": c, "member": m, "fake": llm_server, "admin": admin, "claire": claire})


def remove_for_user(conn, user_id, app_id):
    conn.execute("DELETE FROM user_apps WHERE user_id = ? AND app_id = ?", (user_id, app_id))


def prompts(client, scope, path):
    r = client.get("/api/ask/prompts", params={"scope": scope, "path": path})
    assert r.status_code == 200, r.text
    return r.json()["prompts"]


def labels(client, scope, path):
    return [p["label"] for p in prompts(client, scope, path)]


# --- The SDK ------------------------------------------------------------------------------------------------------------

def test_sdk_1_10_prompts():
    assert Version(oustal_sdk.API_VERSION) >= Version("1.10.0") > Version("1.9.0")   # 1.11.0 since 0.5.7
    assert {"Prompt", "prompts"} <= set(oustal_sdk.__all__)
    assert oustal_sdk.AppSpec().ai_prompts is None
    p = oustal_sdk.Prompt("Plan my day")
    assert (p.label, p.text, p.fill, p.message) == ("Plan my day", "", False, "Plan my day")
    assert oustal_sdk.Prompt("A", "Long request").message == "Long request"

    class Ctx:
        def t(self, key, **kw):
            return {"x.ask": ["Simple {who}", {"label": "Short", "send": "Long for {who}"}, {"label": "Fill", "fill": "Find "},
                              {"label": ""}, 3, {"send": "no label"}]}.get(key, key)
    got = oustal_sdk.prompts(Ctx(), "x.ask", who="Louis")
    assert got == [oustal_sdk.Prompt("Simple Louis"), oustal_sdk.Prompt("Short", "Long for Louis"), oustal_sdk.Prompt("Fill", "Find ", fill=True)]
    assert oustal_sdk.prompts(Ctx(), "missing.key") == []


def test_host_keeps_six_clean_prompts_and_survives_a_failing_hook(five):
    host, admin = five.core.host, five.admin
    spec = host.loaded["tasks"].spec
    old = spec.ai_prompts
    try:
        spec.ai_prompts = lambda ctx, path: [oustal_sdk.Prompt(f"P{i}", " t ") for i in range(9)] + [oustal_sdk.Prompt("")]
        got = host.ai_prompts(admin, "tasks", "/")
        assert [p["label"] for p in got] == [f"P{i}" for i in range(6)] and got[0]["text"] == "t"
        spec.ai_prompts = lambda ctx, path: [oustal_sdk.Prompt("Complète", "Trouve ", fill=True)]
        assert host.ai_prompts(admin, "tasks", "/") == [{"label": "Complète", "text": "Trouve ", "fill": True}]
        spec.ai_prompts = lambda ctx, path: 1 / 0                              # a failing app gives the core's prompts
        assert host.ai_prompts(admin, "tasks", "/") == []
        assert labels(five.client, "app:tasks", "/apps/tasks/")[0] == "Qu'ai-je à faire aujourd'hui ?"
        spec.ai_prompts = None
        assert labels(five.client, "app:tasks", "/apps/tasks/")[-1] == "Que peux-tu faire pour moi ici ?"
    finally:
        spec.ai_prompts = old


# --- Every app, every page ----------------------------------------------------------------------------------------------

def _items(core, admin):
    run = core.host.run_ai_action
    note = run(admin, "notes__create_note", {"title": "Vacances", "text": "Réserver le gîte"})["id"]
    lst = run(admin, "notes__create_note", {"title": "Courses", "items": ["lait", "pain"]})["id"]
    task = run(admin, "tasks__add_tasks", {"tasks": [{"title": "Appeler le plombier"}]})
    task_id = (task.get("created") or task.get("tasks") or [{}])[0].get("id") or \
        run(admin, "tasks__find_tasks", {"query": "plombier"})["tasks"][0]["id"]
    ev = run(admin, "calendar__create_event", {"title": "Dentiste", "start": "2030-01-10T10:00", "end": "2030-01-10T11:00"})
    ev_id = ev["created"]["id"]
    return note, lst, task_id, ev_id


def test_every_app_has_prompts_for_each_page(five):
    note, lst, task, ev = _items(five.core, five.admin)
    with five.core.host.context("tasks", five.admin) as ctx:
        inbox = ctx.db.execute("SELECT id FROM lists ORDER BY id LIMIT 1").fetchone()[0]
    expect = {
        ("tasks", "/"): "Planifier ma journée",
        ("tasks", "/upcoming"): "Qu'est-ce qui m'attend cette semaine ?",
        ("tasks", "/lists"): "Résume mes listes",
        ("tasks", f"/lists/{inbox}"): "Résume cette liste",
        ("tasks", "/lists/high"): "Par quoi commencer ?",
        ("tasks", "/lists/done"): "Qu'ai-je fait cette semaine ?",
        ("tasks", f"/?task={task}"): "Découpe-la en étapes",
        ("tasks", f"/upcoming?task={task}"): "Découpe-la en étapes",
        ("notes", "/"): "Trouve ma liste de courses",
        ("notes", f"/n/{note}"): "Résume cette note",
        ("notes", f"/n/{lst}"): "Qu'est-ce qu'il reste ?",
        ("notes", "/archive"): "Trouve une note sur…",
        ("notes", "/trash"): "Trouve une note sur…",
        ("calendar", "/?view=week"): "Qu'ai-je de prévu demain ?",
        ("calendar", "/?view=month"): "Résume mon mois",
        ("calendar", f"/e/{ev}"): "Décale-le d'une heure",
        ("calendar", "/settings"): "Quels calendriers ai-je ?",
        ("daily", "/"): "Résume-moi la une",
        ("daily", "/all"): "Résume-moi la une",
        ("daily", "/saved"): "Résume ce que j'ai mis de côté",
        ("daily", "/s/1"): "Résume cet article en 3 points",
        ("meals", "/"): "Que faire avec ce que j'ai ?",
        ("meals", "/plan"): "Propose le menu de la semaine",
        ("meals", "/shopping"): "Qu'est-ce que j'oublie pour le menu de la semaine ?",
    }
    for (app, path), first in expect.items():
        got = prompts(five.client, f"app:{app}", f"/apps/{app}{path}")
        assert 1 <= len(got) <= 6 and got[0]["label"] == first, (app, path, got)
        assert all(p["label"] and p["text"] for p in got)
    # Cross-app prompts only when the other app is there.
    assert "Fais-en des tâches" in labels(five.client, "app:notes", f"/apps/notes/n/{note}")
    assert "Prépare une tâche pour la veille" in labels(five.client, "app:calendar", f"/apps/calendar/e/{ev}")
    with five.core.db.tx() as conn:
        remove_for_user(conn, five.admin["id"], "tasks")
    assert "Fais-en des tâches" not in labels(five.client, "app:notes", f"/apps/notes/n/{note}")
    assert "Prépare une tâche pour la veille" not in labels(five.client, "app:calendar", f"/apps/calendar/e/{ev}")
    # An app not on the person's page: no prompts, like its thread.
    assert five.client.get("/api/ask/prompts", params={"scope": "app:tasks", "path": "/apps/tasks/"}).status_code == 404
    assert five.client.get("/api/ask/prompts", params={"scope": "app:../x", "path": "/"}).status_code == 422


def test_prompts_are_drawn_with_the_page_and_in_english(five):
    page = five.client.get("/apps/meals/shopping").text
    panel = page[page.index('<aside id="o-askai"'):page.index("</aside>", page.index('<aside id="o-askai"'))]
    assert 'data-scope="app:meals"' in panel and "Range ma liste" in panel
    assert 'data-text="Ajoute à la liste de courses : " data-fill' in panel                       # completed by the person
    assert panel.count("data-suggest") == 2 * len(prompts(five.client, "app:meals", "/apps/meals/shopping"))   # cards + chips
    with five.core.db.tx() as conn:
        conn.execute("UPDATE users SET lang = 'en' WHERE id = ?", (five.admin["id"],))
    assert labels(five.client, "app:meals", "/apps/meals/shopping")[0] == "What am I missing for this week's menu?"
    assert labels(five.client, "app:tasks", "/apps/tasks/")[0] == "Plan my day"
    assert labels(five.client, "page:today", "/today")[0] == "What do I have to do today?"


# --- The core pages -----------------------------------------------------------------------------------------------------

def test_core_pages_have_their_own_prompts_and_needs_are_respected(five):
    expect = {("page:today", "/today"): "Qu'ai-je à faire aujourd'hui ?",
              ("page:aitask", "/ai-task"): "Que font mes tâches IA ?",
              ("page:aitask", "/ai-task/3"): "Que font mes tâches IA ?",
              ("page:apps", "/apps"): "Que peut faire chacune de mes apps ?",
              ("page:apps", "/apps/store"): "Quoi de neuf dans mes apps ?",
              ("page:admin", "/admin?tab=models"): "À quoi sert cet onglet ?",
              ("page:page", "/notifications"): "Résume mes notifications",
              ("page:account", "/account"): "Qu'ai-je à faire aujourd'hui ?"}           # the generic ones
    for (scope, path), first in expect.items():
        assert labels(five.client, scope, path)[0] == first, (scope, path)
    today = labels(five.client, "page:today", "/today")
    assert "Qu'est-ce qu'on mange ce soir ?" in today and "Résume-moi la une" in today and len(today) == 6
    # Someone without the apps does not get prompts that need them.
    with five.core.db.tx() as conn:
        for app in APPS:
            remove_for_user(conn, five.claire["id"], app)
    assert labels(five.member, "page:today", "/today") == ["Que peux-tu faire pour moi ici ?"]
    assert labels(five.member, "page:aitask", "/ai-task")[0] == "Que font mes tâches IA ?"
    # Drawn with the page: the today page and the store.
    page = five.client.get("/today").text
    assert 'data-scope="page:today"' in page and "Qu&#39;est-ce qu&#39;on mange ce soir ?" in page
    store = five.client.get("/apps/store").text
    assert "Quoi de neuf dans mes apps ?" in store


def test_core_pages_tell_the_assistant_what_they_show(five):
    a = five.core.aitasks
    with five.core.db.tx() as conn:
        conn.execute("INSERT INTO ai_tasks(user_id, title, prompt, created_at, updated_at) VALUES (?, ?, ?, 0, 0)",
                     (five.admin["id"], "Point du matin", "Résume ma journée"))
    assert a.list(five.admin["id"])
    from oustal import notify
    notify.notify(five.core, five.admin["id"], "Facture EDF à payer", "avant vendredi")
    for scope, path, text, want in (("page:aitask", "/ai-task", "Que font mes tâches IA ?", "\"Point du matin\""),
                                    ("page:page", "/notifications", "Résume mes notifications", "Facture EDF à payer"),
                                    ("page:apps", "/apps", "Que peut faire chacune de mes apps ?", "Meals (meals 1.3.1)"),
                                    ("page:admin", "/admin?tab=models", "À quoi sert cet onglet ?", "Settings tab")):
        r = post_json(five.client, "/api/ask", {"scope": scope, "text": text, "path": path})
        assert r.status_code == 200, r.text
        events(five.client, r.json()["turn_id"])
        system = [q for q in five.fake.requests if "looking at" in q["messages"][0]["content"]][-1]["messages"][0]["content"]
        assert want in system, (path, system[-800:])


# --- Locales: every prompt in French and English ------------------------------------------------------------------------

def _ask_keys(cat):
    return {k: v for k, v in cat.items() if re.match(r"^(meals|tasks|notes|cal|daily)\.ask\.|^ask\.(prompts|suggest)\.", k)}


@pytest.mark.parametrize("folder", ["oustal"] + [f"apps/{a}" for a in APPS], ids=lambda f: f.split("/")[-1])
def test_every_prompt_exists_in_french_and_english(folder):
    fr = json.loads((ROOT / folder / "locales" / "fr.json").read_text())
    en = json.loads((ROOT / folder / "locales" / "en.json").read_text())
    keys = _ask_keys(fr)
    assert keys and set(keys) == set(_ask_keys(en))
    for k, v in keys.items():
        w = en[k]
        assert isinstance(v, list) and isinstance(w, list) and 1 <= len(v) <= 6 and len(v) == len(w), k
        for a, b in zip(v, w):
            kinds = lambda e: ("s",) if isinstance(e, str) else tuple(sorted(e))
            assert kinds(a) == kinds(b), (k, a, b)
            for e in (a, b):
                label = e if isinstance(e, str) else e["label"]
                assert 0 < len(label) <= 120 and not label.endswith(" "), (k, e)
                if isinstance(e, dict) and "fill" in e:
                    assert e["fill"].endswith(" "), (k, e)                     # the person types right after it
                if isinstance(e, dict) and e.get("needs"):
                    assert e["needs"] in APPS, (k, e)


def test_the_pages_each_app_names_have_prompts():
    """Every page name an app's prompts module can return has its list in the app's locales."""
    pages = {"tasks": ["today", "upcoming", "lists", "list", "high", "done", "task"],
             "notes": ["home", "note", "list", "label", "archive", "to_tasks"],
             "calendar": ["week", "month", "event", "event_task", "settings"],
             "daily": ["front", "saved", "story"],
             "meals": ["recipes", "recipe", "cook", "plan", "shopping"]}
    prefix = {"calendar": "cal"}
    for app, names in pages.items():
        fr = json.loads((ROOT / "apps" / app / "locales" / "fr.json").read_text())
        code = (ROOT / "apps" / app / app / "prompts.py").read_text()
        for n in names:
            assert f"{prefix.get(app, app)}.ask.{n}" in fr, (app, n)
        for n in re.findall(r'return "([a-z_]+)"', code):
            assert n in names, (app, n)


# --- The panel follows the page, CSP, the store's chevron ---------------------------------------------------------------

def test_panel_follows_the_page_in_its_script():
    js = (ROOT / "oustal" / "static" / "assistant.js").read_text()
    assert 'keep("oustal.askai", on ? "open" : "")' in js and "sessionStorage.setItem(key, value)" in js   # helper since 0.5.7
    assert '!!sessionStorage.getItem("oustal.askai") && !!doc.querySelector("[data-askai]")' in js
    assert '["pushState", "replaceState"]' in js and 'addEventListener("popstate", pageChanged)' in js
    assert '"/api/ask/prompts?scope="' in js and 'hasAttribute("data-fill")' in js
    early = (ROOT / "oustal" / "static" / "early.js").read_text()
    assert "=== scope" not in early


def test_pages_with_prompts_follow_the_strict_csp(five):
    note, lst, task, ev = _items(five.core, five.admin)
    for url in ("/today", "/ai-task", "/apps", "/apps/store", "/notifications", "/apps/meals/", "/apps/meals/plan",
                "/apps/meals/shopping", f"/apps/notes/n/{note}", f"/apps/tasks/?task={task}", "/apps/calendar/?view=month",
                "/apps/daily/saved"):
        r = five.client.get(url)
        assert r.status_code == 200, url
        assert "script-src 'self'" in r.headers["content-security-policy"]
        assert not re.search(r"<script(?![^>]*\bsrc=)", r.text), url
        assert not re.search(r"\sstyle=", r.text), url
        assert not re.search(r"\son[a-z]+=", r.text), url


def test_store_news_have_a_turning_chevron():
    html = (ROOT / "oustal" / "templates" / "apps" / "store.html").read_text()
    assert "icon('chevron-down', 14, 'o-store-news-chev')" in html
    css = (ROOT / "oustal" / "static" / "oustal.css").read_text()
    assert ".o-store-news[open] > summary .o-store-news-chev { transform: rotate(180deg); }" in css
