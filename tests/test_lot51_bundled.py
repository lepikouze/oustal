"""Lot 5.1 — the first-party apps shipped in the image (installed on a fresh start, offered as updates, never applied on
their own), the store's source forced by environment variables, and every setting an environment variable forces shown
read-only."""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from conftest import ADMIN, HELLO, HELLO_OLD, ROOT, admin_user, csrf_from, login, token
from oustal.appsys.store import publish_local


def version_of(app):
    """The version in an app's manifest (bumped by each release)."""
    return re.search(r'^version = "([^"]+)"', (ROOT / "apps" / app / "oustal-app.toml").read_text(), re.M).group(1)

FIRST_PARTY = ("tasks", "notes", "calendar", "daily", "meals")


@pytest.fixture(scope="module")
def bundled(tmp_path_factory):
    folder = tmp_path_factory.mktemp("bundled")
    for app in FIRST_PARTY:
        publish_local(ROOT / "apps" / app, folder)
    return folder


def installed(core):
    return {k: v["version"] for k, v in core.store.installed().items() if v["state"] == "active"}


def mine(core, user_id):
    with core.db.tx() as conn:
        return [r[0] for r in conn.execute("SELECT app_id FROM user_apps WHERE user_id = ? ORDER BY position", (user_id,))]


def test_fresh_install_gets_the_bundled_apps(make_app, bundled, tmp_path):
    app = make_app(bundled_dir=str(bundled))
    core = app.state.core
    assert installed(core) == {a: version_of(a) for a in FIRST_PARTY}
    admin = admin_user(core)
    assert sorted(mine(core, admin["id"])) == sorted(FIRST_PARTY)           # on the administrator's page
    c = TestClient(app)
    login(c, *ADMIN)
    page = c.get("/apps").text
    for app_id in FIRST_PARTY:
        assert f"/apps/{app_id}/" in page
    store = c.get("/apps/store").text
    assert "data-bundled-chip" in store and "Incluse dans l&#39;image" in store and f'data-installed="{version_of("tasks")}"' in store
    assert "data-bundled" in c.get("/admin?tab=apps").text
    core.host.run_ai_action(admin, "notes__create_note", {"text": "gardée"})
    # Each person still chooses: removing Notes from one's page keeps it installed
    c.post("/my-apps/notes/remove", data={"_csrf": token(c)})
    assert "notes" not in mine(core, admin["id"]) and "notes" in installed(core)
    # Uninstalling keeps the data and is never undone by a restart
    core.store.remove("notes", actor=admin)
    core.close()
    app2 = make_app(bundled_dir=str(bundled))
    core2 = app2.state.core
    assert "notes" not in installed(core2) and core2.host.db_path("notes").exists()
    core2.store.install("notes", actor=admin)                               # from the archive in the image
    assert installed(core2)["notes"] == version_of("notes")
    assert core2.host.run_ai_action(admin, "notes__find_notes", {"query": "gardée"})["notes"]


def test_first_admin_from_the_setup_page_gets_the_apps(make_app, bundled):
    app = make_app(bundled_dir=str(bundled), bootstrap_admin="")
    core = app.state.core
    assert set(installed(core)) == set(FIRST_PARTY)
    c = TestClient(app)
    page = c.get("/setup")
    r = c.post("/setup", data={"_csrf": csrf_from(page.text), "username": "louis", "display_name": "Louis", "email": "",
                               "password": "Sup3r-secret!", "confirm": "Sup3r-secret!"}, follow_redirects=False)
    assert r.status_code == 303
    assert sorted(mine(core, admin_user(core)["id"])) == sorted(FIRST_PARTY)


def test_an_existing_install_is_left_as_it_is(make_app, bundled, tmp_path):
    data = tmp_path / "existing"
    app = make_app(data=data)                                    # no bundled archives: nothing installed
    core = app.state.core
    core.store.install("hello", version="1.0.0", actor=admin_user(core))
    core.close()
    app2 = make_app(data=data, bundled_dir=str(bundled))
    core2 = app2.state.core
    assert installed(core2) == {"hello": "1.0.0"}                # not a fresh install: offered in the store only
    entries = {e["id"]: e for e in core2.store.entries("fr")[0]}
    assert entries["tasks"]["latest"] == version_of("tasks") and not entries["tasks"]["installed"] and entries["tasks"]["bundled"]


def test_newer_bundled_version_is_offered_never_applied(make_app, tmp_path):
    registry = tmp_path / "reg-old"
    publish_local(HELLO_OLD, registry)                           # the registry only has hello 1.0.0
    images = tmp_path / "img"
    publish_local(HELLO, images)                                 # the image ships hello 1.2.0
    app = make_app(store_dir=str(registry))
    core = app.state.core
    admin = admin_user(core)
    core.store.install("hello", version="1.0.0", actor=admin)
    core.close()
    app2 = make_app(store_dir=str(registry), bundled_dir=str(images))
    core2 = app2.state.core
    assert installed(core2) == {"hello": "1.0.0"}                # never applied silently
    e = {e["id"]: e for e in core2.store.entries("fr")[0]}["hello"]
    assert e["can_update"] and e["latest"] == "1.2.0" and e["bundled"]
    c = TestClient(app2)
    login(c, *ADMIN)
    assert 'data-action="update"' in c.get("/apps/store").text
    c.post("/store/hello/install", data={"_csrf": token(c), "version": "1.2.0"})
    assert installed(core2) == {"hello": "1.2.0"}


def test_newer_registry_version_beats_the_bundled_one(make_app, tmp_path):
    images = tmp_path / "img-old"
    publish_local(HELLO_OLD, images)                             # the image ships hello 1.0.0
    app = make_app(bundled_dir=str(images))                      # the registry (fixture) has 1.0.0 and 1.2.0
    core = app.state.core
    assert installed(core) == {"hello": "1.0.0"}                 # fresh: installed from the image
    e = {e["id"]: e for e in core.store.entries("fr")[0]}["hello"]
    assert e["can_update"] and e["latest"] == "1.2.0" and not e["bundled"]
    core.store.install("hello", actor=admin_user(core))          # from the registry
    assert installed(core) == {"hello": "1.2.0"}


def test_unreachable_registry_still_lists_the_bundled_apps(make_app, bundled, tmp_path):
    app = make_app(store_dir=str(tmp_path / "missing"), bundled_dir=str(bundled))
    core = app.state.core
    entries, error = core.store.entries("fr", refresh=True)
    assert error is not None and {e["id"] for e in entries} >= set(FIRST_PARTY)


# --- Settings forced by environment variables ------------------------------------------------------------------------

def test_public_url_forced_by_the_environment_is_shown_read_only(make_app):
    app = make_app(public_url="https://oustal.example.org", secure_cookies=False)
    c = TestClient(app)
    login(c, *ADMIN)
    page = c.get("/admin?tab=signin").text
    assert 'name="public_url" value="https://oustal.example.org"' in page and 'readonly aria-readonly="true" data-forced="PUBLIC_URL"' in page
    assert "Fixée par la variable PUBLIC_URL" in page
    assert "https://oustal.example.org/auth/oidc/callback" in page
    r = c.post("/admin/signin", data={"_csrf": token(c), "action": "public_url", "public_url": "https://other.example.org"},
               follow_redirects=False)
    assert r.status_code == 409


def test_public_url_without_the_environment_stays_editable(client):
    page = client.get("/admin?tab=signin").text
    assert 'name="public_url" value=""' in page and "data-forced" not in page
    client.post("/admin/signin", data={"_csrf": token(client), "action": "public_url", "public_url": "https://home.example.org"})
    page = client.get("/admin?tab=signin").text
    assert 'name="public_url" value="https://home.example.org"' in page and "readonly" not in page.split('name="public_url"')[1][:120]


def test_store_source_forced_by_the_environment(make_app):
    app = make_app(store_url="https://git.example.org/", store_owner="louis", store_token="tok-123", store_dir="")
    core = app.state.core
    reg = core.store.registry()
    assert (reg.kind, reg.url, reg.owner, reg.token) == ("forgejo", "https://git.example.org/", "louis", "tok-123") or \
        (reg.kind, reg.url.rstrip("/"), reg.owner, reg.token) == ("forgejo", "https://git.example.org", "louis", "tok-123")
    c = TestClient(app)
    login(c, *ADMIN)
    page = c.get("/admin?tab=apps").text
    assert 'data-forced="OUSTAL_STORE_URL"' in page and 'data-forced="OUSTAL_STORE_OWNER"' in page
    assert "Fixée par la variable OUSTAL_STORE_TOKEN" in page and "tok-123" not in page
    assert 'value="save"' not in page                         # read-only: no Save button
    r = c.post("/admin/apps", data={"_csrf": token(c), "action": "save", "kind": "local", "dir": "/tmp"}, follow_redirects=False)
    assert r.status_code == 409
    assert core.settings.get("store")["kind"] == "forgejo" and core.settings.get("store")["dir"] == ""


def test_config_reads_the_store_variables(monkeypatch, tmp_path):
    from oustal.config import Config
    monkeypatch.setenv("OUSTAL_STORE_URL", "https://git.example.org/")
    monkeypatch.setenv("OUSTAL_STORE_OWNER", "louis")
    monkeypatch.setenv("OUSTAL_STORE_TOKEN", "t")
    monkeypatch.setenv("OUSTAL_BUNDLED_DIR", "/opt/oustal/bundled")
    monkeypatch.setenv("PUBLIC_URL", "https://h.example.org/")
    cfg = Config.from_env(data=tmp_path)
    assert (cfg.store_url, cfg.store_owner, cfg.store_token, cfg.bundled_dir) == ("https://git.example.org", "louis", "t", "/opt/oustal/bundled")
    forced = cfg.forced()
    assert forced["public_url"] == ("PUBLIC_URL", "https://h.example.org") and forced["store.url"][0] == "OUSTAL_STORE_URL"
    assert "store.token" in forced


def test_every_switch_toggles_from_its_label():
    """A switch is inside its <label> (or named by a <label for>), so clicking its text toggles it, everywhere."""
    import re
    bad = []
    for path in list((ROOT / "oustal" / "templates").rglob("*.html")) + list((ROOT / "apps").rglob("templates/*.html")):
        text = path.read_text(encoding="utf-8")
        for m in re.finditer(r"<input[^>]*\bo-switch\b[^>]*>", text):
            before = text[:m.start()]
            open_label = before.rfind("<label")
            close_label = before.rfind("</label>")
            ident = re.search(r'\bid="([^"]+)"', m.group(0))
            labelled = open_label > close_label or (ident and f'for="{ident.group(1)}"' in text)
            if not labelled:
                bad.append(f"{path.relative_to(ROOT)}: {m.group(0)[:80]}")
    assert bad == []
