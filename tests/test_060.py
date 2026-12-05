"""0.6.0: one master key from the environment (never on disk), the instance's default language, several app registries
(official GitHub registry always there, added registries with a trust confirmation, provenance of each app), and the
migrations from 0.5.x."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys

import httpx
import pytest
from fastapi.testclient import TestClient
from html import unescape

from conftest import ADMIN, HELLO, HELLO_OLD, ROOT, admin_user, csrf_from, login, token
from oustal import accounts
from oustal.appsys.store import BUNDLED, GitHubRegistry, LocalRegistry, StoreError, publish_local
from oustal.config import Config, StartupError
from oustal.db import get_setting, set_setting
from oustal.main import create_app
from oustal_sdk.testing import password_for


def other_key():
    return secrets.token_hex(32)


# --- Keys ------------------------------------------------------------------------------------------------------------

def test_no_key_refuses_to_start_with_the_command_to_make_one(tmp_path):
    with pytest.raises(StartupError) as exc:
        create_app(Config.from_env(data=tmp_path / "d", secret_key="", reminders_loop=False))
    assert "OUSTAL_SECRET_KEY" in str(exc.value) and "openssl rand -hex 32" in str(exc.value)
    assert not (tmp_path / "d").exists()                                # nothing written
    with pytest.raises(StartupError) as exc:
        create_app(Config.from_env(data=tmp_path / "d", secret_key="short", reminders_loop=False))
    assert "too short" in str(exc.value)


def test_the_server_entry_point_exits_with_the_message(tmp_path):
    env = {**os.environ, "OUSTAL_DATA": str(tmp_path / "d"), "PYTHONPATH": str(ROOT)}
    env.pop("OUSTAL_SECRET_KEY")
    r = subprocess.run([sys.executable, "-c", "from oustal.main import factory; factory()"], env=env, cwd=ROOT,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 1 and "Oustal cannot start" in r.stderr and "openssl rand -hex 32" in r.stderr


def test_keys_are_never_written_to_disk_and_a_wrong_key_is_refused(make_app, tmp_path):
    data = tmp_path / "data"
    app = make_app(data=data)
    core = app.state.core
    assert not (data / "secrets").exists()
    key = core.config.secret_key
    assert key not in (data / "core.sqlite").read_bytes().decode("latin-1")
    with core.db.tx() as conn:
        fingerprint = get_setting(conn, "key_fingerprint")
    assert fingerprint == core.config.key_fingerprint() and key not in fingerprint
    assert core.config.session_secret() not in (key, fingerprint) and len(core.config.session_secret()) == 64
    core.settings.save("telegram", {"bot_token": "123:ABC"})
    core.close()
    before = (data / "core.sqlite").read_bytes()
    with pytest.raises(StartupError) as exc:
        make_app(data=data, secret_key=other_key())
    assert "not the key this installation was set up with" in str(exc.value) and "OUSTAL_KEY_RESET=1" in str(exc.value)
    assert (data / "core.sqlite").read_bytes() == before                 # nothing changed
    assert make_app(data=data).state.core.settings.get("telegram")["bot_token"] == "123:ABC"


def test_a_lost_key_can_be_replaced_on_purpose(make_app, tmp_path, monkeypatch):
    data = tmp_path / "data"
    core = make_app(data=data).state.core
    core.settings.save("telegram", {"bot_token": "123:ABC"})
    core.close()
    monkeypatch.setenv("OUSTAL_KEY_RESET", "1")
    new = other_key()
    core = make_app(data=data, secret_key=new).state.core
    assert core.settings.get("telegram")["bot_token"] == "" and not core.settings.get("telegram")["has_bot_token"]
    core.close()
    monkeypatch.delenv("OUSTAL_KEY_RESET")
    assert make_app(data=data, secret_key=new).state.core.config.secret_key == new


def test_a_database_without_fingerprint_must_open_its_sealed_values(make_app, tmp_path):
    """A 0.5.x install whose key came from the environment (no key file): the key must open what is sealed."""
    data = tmp_path / "data"
    core = make_app(data=data).state.core
    core.settings.save("telegram", {"bot_token": "123:ABC"})
    with core.db.tx() as conn:
        conn.execute("DELETE FROM settings WHERE key = 'key_fingerprint'")
    core.close()
    with pytest.raises(StartupError) as exc:
        make_app(data=data, secret_key=other_key())
    assert "does not open the secrets" in str(exc.value)
    core = make_app(data=data).state.core
    with core.db.tx() as conn:
        assert get_setting(conn, "key_fingerprint") == core.config.key_fingerprint()


def _old_secrets(data, key):
    folder = data / "secrets"
    folder.mkdir(parents=True)
    (folder / "key").write_text(key)
    (folder / "session").write_text(secrets.token_hex(32))
    return folder


def test_the_secrets_folder_of_0_5_is_removed_when_the_key_matches(make_app, tmp_path):
    data = tmp_path / "data"
    key = os.environ["OUSTAL_SECRET_KEY"]
    folder = _old_secrets(data, key + "\n")
    make_app(data=data)
    assert not folder.exists()


def test_a_key_different_from_the_secrets_folder_refuses_and_keeps_everything(make_app, tmp_path):
    data = tmp_path / "data"
    folder = _old_secrets(data, other_key())
    with pytest.raises(StartupError) as exc:
        make_app(data=data)
    assert str(folder / "key") in str(exc.value) and "Nothing was changed" in str(exc.value)
    assert sorted(p.name for p in folder.iterdir()) == ["key", "session"] and not (data / "core.sqlite").exists()


def test_sessions_are_signed_with_the_derived_key(make_app, tmp_path):
    app = make_app()
    c = TestClient(app)
    assert login(c, *ADMIN).status_code == 303
    assert c.get("/today").status_code == 200
    app.state.core.close()
    other = make_app(data=tmp_path / "other", secret_key=other_key())   # another key: the cookie is not accepted
    c2 = TestClient(other)
    c2.cookies.update(c.cookies)
    assert c2.get("/today", follow_redirects=False).status_code == 303


# --- Language --------------------------------------------------------------------------------------------------------

def test_oustal_lang_seeds_the_default_language_once(make_app, tmp_path, caplog):
    data = tmp_path / "data"
    core = make_app(data=data, legacy_lang="en").state.core
    assert core.default_lang == "en"
    assert "OUSTAL_LANG is deprecated" in caplog.text
    core.set_default_lang("fr")
    core.close()
    assert make_app(data=data, legacy_lang="en").state.core.default_lang == "fr"   # ignored from now on


def test_an_existing_install_keeps_french(make_app, tmp_path):
    data = tmp_path / "data"
    core = make_app(data=data).state.core
    with core.db.tx() as conn:
        conn.execute("DELETE FROM settings WHERE key = 'default_lang'")
    core.close()
    core = make_app(data=data).state.core
    with core.db.tx() as conn:
        assert get_setting(conn, "default_lang") == "fr"


def test_setup_page_sets_the_default_language_and_the_account_language(make_app):
    app = make_app(bootstrap_admin="")
    core = app.state.core
    c = TestClient(app, headers={"Accept-Language": "en-GB,en;q=0.9"})
    page = c.get("/setup").text
    assert '<option value="en" selected>English</option>' in page and "store" not in page.split("<form")[1].lower()
    r = c.post("/setup", data={"_csrf": csrf_from(page), "username": "lepikouze", "display_name": "", "email": "",
                               "password": password_for("x"), "confirm": password_for("x"), "default_lang": "fr"},
               follow_redirects=False)
    assert r.status_code == 303
    assert core.default_lang == "fr"
    with core.db.tx() as conn:
        assert accounts.by_username(conn, "lepikouze")["lang"] == "en"       # the browser's, for background work


def test_first_sign_in_keeps_the_browser_language(make_app):
    app = make_app()
    core = app.state.core
    c = TestClient(app, headers={"Accept-Language": "en-US,en;q=0.8"})
    assert login(c, *ADMIN).status_code == 303
    assert admin_user(core)["lang"] == "en"
    uid = admin_user(core)["id"]
    with core.db.tx() as conn:
        accounts.update(conn, uid, lang="fr")
    c2 = TestClient(app, headers={"Accept-Language": "en"})
    login(c2, *ADMIN)
    assert admin_user(core)["lang"] == "fr"                               # a choice is never overwritten


def test_general_settings_tab(client, core):
    page = client.get("/admin").text
    assert 'data-tab="general"' in page and "data-default-lang" in page
    client.post("/admin/general", data={"_csrf": token(client), "default_lang": "en"})
    assert core.default_lang == "en"
    assert client.post("/admin/general", data={"_csrf": token(client), "default_lang": "de"}).status_code == 400


# --- Registries ------------------------------------------------------------------------------------------------------

def test_the_official_registry_is_always_there_and_read_only(client, core):
    regs = core.store.registries.all()
    assert regs[0]["id"] == "official" and regs[0]["official"] and not regs[0]["removable"]
    page = client.get("/admin?tab=apps").text
    assert 'data-registry="official"' in page and 'value="remove:official"' not in page
    r = client.post("/admin/registries", data={"_csrf": token(client), "action": "remove:official"}, follow_redirects=False)
    assert r.status_code == 409
    assert Config.from_env(data=core.config.data, official_registry="github:lepikouze/oustal").official_registry == "github:lepikouze/oustal"


def test_adding_a_registry_needs_the_trust_confirmation(client, core, tmp_path):
    folder = tmp_path / "third"
    publish_local(HELLO, folder)
    page = unescape(client.get("/admin?tab=apps").text)
    assert "s'exécutent dans Oustal avec accès à leurs données" in page and 'name="trust" value="1" required' in page
    client.post("/admin/registries", data={"_csrf": token(client), "action": "add", "kind": "local", "address": str(folder)})
    assert len(core.store.registries.rows()) == 1                       # only the fixture's (environment)
    client.post("/admin/registries", data={"_csrf": token(client), "action": "add", "kind": "local", "address": str(folder),
                                           "trust": "1"})
    added = [r for r in core.store.registries.rows() if not r["env"]]
    assert len(added) == 1 and added[0]["address"] == str(folder)
    r = client.post("/admin/registries", data={"_csrf": token(client), "action": "add", "kind": "local", "address": str(folder),
                                               "trust": "1"})
    assert "déjà dans la liste" in unescape(r.text)
    client.post("/admin/registries", data={"_csrf": token(client), "action": f"test:{added[0]['id']}"})
    client.post("/admin/registries", data={"_csrf": token(client), "action": f"remove:{added[0]['id']}"})
    assert not [r for r in core.store.registries.rows() if not r["env"]]


@pytest.mark.parametrize("kind,address,stored", [
    ("forgejo", "https://git.example.org/lepikouze/", "https://git.example.org/lepikouze"),
    ("forgejo", "https://example.org/git/lepikouze", "https://example.org/git/lepikouze"),
    ("github", "https://github.com/lepikouze/oustal.git", "lepikouze/oustal"),
    ("github", "someone/apps", "someone/apps"),
])
def test_registry_addresses(core, kind, address, stored):
    source = core.store.registries.add(kind, address)
    assert core.store.registries.get(source)["address"] == stored


@pytest.mark.parametrize("kind,address", [("forgejo", "https://git.example.org"), ("forgejo", "git.example.org/x"),
                                          ("github", "https://gitlab.com/a/b"), ("github", "nope"), ("local", "  ")])
def test_wrong_registry_addresses(core, kind, address):
    with pytest.raises(StoreError) as exc:
        core.store.registries.add(kind, address)
    assert exc.value.key == "store.err.address"


def _load_tool():
    import importlib.util
    spec = importlib.util.spec_from_file_location("oustal_apps_tool", ROOT / "tools" / "oustal_apps.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def bumped(tmp_path, version="1.3.0"):
    """hello at another version (manifest and news)."""
    folder = tmp_path / f"hello-{version}"
    shutil.copytree(HELLO, folder, ignore=shutil.ignore_patterns("tests", "__pycache__"))
    for name in ("oustal-app.toml", "news.toml"):
        (folder / name).write_text((folder / name).read_text().replace('version = "1.2.0"', f'version = "{version}"'))
    return folder


def test_tool_builds_a_github_registry_release(tmp_path):
    tool = _load_tool()
    out = tmp_path / "v0.6.0"
    index = tool.github_registry([HELLO], "lepikouze/oustal", "v0.6.0", out)
    names = sorted(p.name for p in out.iterdir())
    assert names == ["apps.json", "hello-1.2.0.tar.gz", "hello-1.2.0.tar.gz.sha256"]
    entry = index["apps"]["hello"]["versions"]["1.2.0"]
    assert entry["url"] == "https://github.com/lepikouze/oustal/releases/download/v0.6.0/hello-1.2.0.tar.gz"
    assert entry["sha256"] == hashlib.sha256((out / "hello-1.2.0.tar.gz").read_bytes()).hexdigest()
    assert entry["manifest"]["news"] and entry["manifest"]["id"] == "hello"
    # A next release: cumulative, older versions kept with their URLs; a changed archive for a published version refused.
    nxt = tmp_path / "v0.6.1"
    index2 = tool.github_registry([HELLO, bumped(tmp_path)], "lepikouze/oustal", "v0.6.1", nxt, previous=out / "apps.json")
    assert index2["apps"]["hello"]["versions"]["1.2.0"]["url"].endswith("/v0.6.0/hello-1.2.0.tar.gz")
    assert index2["apps"]["hello"]["versions"]["1.3.0"]["url"].endswith("/v0.6.1/hello-1.3.0.tar.gz")
    assert not (nxt / "hello-1.2.0.tar.gz").exists() and (nxt / "hello-1.3.0.tar.gz").exists()   # 1.2.0 kept as it was
    old = json.loads((out / "apps.json").read_text())
    old["apps"]["hello"]["versions"]["1.2.0"]["sha256"] = "0" * 64
    (tmp_path / "tampered.json").write_text(json.dumps(old))
    with pytest.raises(SystemExit):
        tool.github_registry([HELLO], "lepikouze/oustal", "v0.6.2", tmp_path / "x", previous=tmp_path / "tampered.json")
    # The release folder, downloaded, is a registry the store reads (a local folder holding apps.json).
    reg = LocalRegistry(out)
    assert sorted(reg.packages()["hello"]) == ["1.2.0"]
    assert reg.sha256("hello", "1.2.0") == entry["sha256"] and reg.archive("hello", "1.2.0")[:2] == b"\x1f\x8b"


def _github_mock(release, repo="lepikouze/oustal", tag="v0.6.0", private=False, seen=None):
    seen = [] if seen is None else seen
    assets = {p.name: p.read_bytes() for p in release.iterdir()}

    def handler(request: httpx.Request):
        seen.append((request.url.host, request.url.path, request.headers.get("authorization")))
        host, path = request.url.host, request.url.path
        if private and host in ("github.com", "objects.example.org"):
            return httpx.Response(404)
        if host == "github.com" and path == f"/{repo}/releases/latest/download/apps.json":
            return httpx.Response(302, headers={"location": "https://objects.example.org/apps.json"})
        if host == "objects.example.org":
            return httpx.Response(200, content=assets[path.rsplit("/", 1)[1]])
        prefix = f"/{repo}/releases/download/{tag}/"
        if host == "github.com" and path.startswith(prefix):
            return httpx.Response(302, headers={"location": "https://objects.example.org/" + path[len(prefix):]})
        if host == "api.github.com":
            if request.headers.get("authorization") != "Bearer gh-token":
                return httpx.Response(404)
            if path in (f"/repos/{repo}/releases/latest", f"/repos/{repo}/releases/tags/{tag}"):
                return httpx.Response(200, json={"tag_name": tag, "assets": [
                    {"name": n, "url": f"https://api.github.com/repos/{repo}/releases/assets/{i}"} for i, n in enumerate(sorted(assets))]})
            if path.startswith(f"/repos/{repo}/releases/assets/"):
                if request.headers.get("accept") != "application/octet-stream":
                    return httpx.Response(415)
                return httpx.Response(200, content=assets[sorted(assets)[int(path.rsplit("/", 1)[1])]])
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def test_official_github_registry_public(make_app, tmp_path):
    release = tmp_path / "release"
    _load_tool().github_registry([HELLO, bumped(tmp_path)], "lepikouze/oustal", "v0.6.0", release)
    app = make_app(store_dir="", official_registry="github:lepikouze/oustal")
    core = app.state.core
    seen = []
    core.http_transport = _github_mock(release, seen=seen)
    cat = core.store.catalogue(refresh=True)
    assert cat["hello"]["versions"] == ["1.3.0", "1.2.0"] and cat["hello"]["source"] == "official"
    result = core.store.install("hello", actor=admin_user(core))
    assert result["version"] == "1.3.0" and core.store.installed()["hello"]["source"] == "official"
    assert not any(h == "api.github.com" for h, _, _ in seen)              # public: no API call, no token
    assert ("github.com", "/lepikouze/oustal/releases/download/v0.6.0/hello-1.3.0.tar.gz", None) in seen


def test_github_registry_with_a_token_reads_through_the_api(make_app, tmp_path):
    release = tmp_path / "release"
    _load_tool().github_registry([HELLO], "lepikouze/oustal", "v0.6.0", release)
    app = make_app(store_dir="", official_registry="github:lepikouze/oustal")
    core = app.state.core
    core.http_transport = _github_mock(release, private=True)
    entries, errors = core.store.entries("fr", refresh=True)
    assert entries == [] and errors["official"].key == "store.err.missing"     # private, no token: unavailable
    c = TestClient(app)
    login(c, *ADMIN)
    assert 'data-registry-error="official"' in c.get("/apps/store").text
    core.store.registries.set_official_token("gh-token")
    core.store.invalidate()
    assert core.store.install("hello", actor=admin_user(core))["version"] == "1.2.0"


def test_github_archive_must_be_in_the_repository_releases(core, tmp_path):
    reg = GitHubRegistry(core, "lepikouze/oustal")
    reg._index = {"apps": {"hello": {"versions": {"1.2.0": {"url": "https://evil.example.org/hello.tar.gz", "sha256": "0" * 64}}}}}
    with pytest.raises(StoreError) as exc:
        reg.archive("hello", "1.2.0")
    assert exc.value.key == "store.err.archive"


def test_unreachable_official_registry_breaks_nothing(make_app, tmp_path, registry):
    app = make_app(official_registry=f"local:{tmp_path / 'missing'}")
    core = app.state.core
    entries, errors = core.store.entries("fr", refresh=True)
    assert list(errors) == ["official"] and any(e["id"] == "hello" for e in entries)
    core.store.install("hello", actor=admin_user(core))
    c = TestClient(app)
    login(c, *ADMIN)
    page = c.get("/apps/store").text
    assert "Registre indisponible : Registre officiel" in page and 'data-installed="1.2.0"' in page


def test_same_id_in_two_registries(make_app, tmp_path):
    """An app installed from one registry is updated from that registry only; the same id elsewhere is shown as
    "same id, other source", and installing it means uninstalling first."""
    first, second = tmp_path / "first", tmp_path / "second"
    publish_local(HELLO_OLD, first)
    publish_local(HELLO, second)
    app = make_app(store_dir=str(first))
    core = app.state.core
    src2 = core.store.registries.add("local", str(second))
    src1 = next(r["id"] for r in core.store.registries.rows() if r["env"])
    entries, _ = core.store.entries("fr", refresh=True)
    hello = [e for e in entries if e["id"] == "hello"]
    assert {e["source"]["id"] for e in hello} == {src1, src2} and not any(e["conflict"] for e in hello)
    core.store.install("hello", actor=admin_user(core), source=src1)
    entries, _ = core.store.entries("fr", refresh=True)
    mine = next(e for e in entries if e["id"] == "hello" and not e["conflict"])
    other = next(e for e in entries if e["id"] == "hello" and e["conflict"])
    assert mine["source"]["id"] == src1 and not mine["can_update"]        # 1.2.0 elsewhere is not an update
    assert other["source"]["id"] == src2 and other["latest"] == "1.2.0"
    with pytest.raises(StoreError) as exc:
        core.store.install("hello", "1.2.0", actor=admin_user(core), source=src2)
    assert exc.value.key == "store.err.other_source"
    with pytest.raises(StoreError):
        core.store.install("hello", "1.2.0", actor=admin_user(core))       # its own source has no 1.2.0
    c = TestClient(app)
    login(c, *ADMIN)
    page = c.get("/apps/store").text
    assert "Même identifiant, autre source" in page and "data-other-source" in page
    r = c.post("/store/hello/install", data={"_csrf": token(c), "version": "1.2.0", "source": src2})
    assert core.store.installed()["hello"]["version"] == "1.0.0"
    assert "désinstallez-la d'abord" in unescape(r.text)
    core.store.remove("hello", actor=admin_user(core))
    core.store.install("hello", actor=admin_user(core), source=src2)
    assert core.store.installed()["hello"]["source"] == src2 and core.store.installed()["hello"]["version"] == "1.2.0"


def test_environment_registry_follows_its_variable(make_app, tmp_path, registry):
    data = tmp_path / "data"
    core = make_app(data=data).state.core
    row = next(r for r in core.store.registries.rows() if r["env"])
    assert row["env"] == "OUSTAL_STORE_DIR" and not row["removable"]
    core.close()
    core = make_app(data=data, store_dir="").state.core                # the variable is gone: an ordinary row
    row2 = core.store.registries.get(row["id"])
    assert row2 and row2["env"] == "" and row2["removable"]


# --- Migration from 0.5.x ----------------------------------------------------------------------------------------------

def _as_0_5(core, store_setting=None):
    """Make the database look like 0.5.10's: no source, no fingerprint, no language, no sources marker."""
    with core.db.tx() as conn:
        conn.execute("UPDATE apps SET source = ''")
        conn.execute("DELETE FROM registries")
        for key in ("key_fingerprint", "default_lang", "sources_migrated"):
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))
        if store_setting is not None:
            set_setting(conn, "store", store_setting)
    core.close()


def test_migration_gives_each_app_its_source(make_app, tmp_path, registry):
    images = tmp_path / "img"
    publish_local(ROOT / "apps" / "notes", images)
    data = tmp_path / "data"
    core = make_app(data=data, bundled_dir=str(images)).state.core    # fresh: notes from the image
    core.store.install("hello", actor=admin_user(core))                # hello from the registry of the variable
    _as_0_5(core)
    core = make_app(data=data, bundled_dir=str(images), store_dir="",
                    store_url="https://git.example.org/lepikouze").state.core
    rows = core.store.installed()
    forgejo = next(r for r in core.store.registries.rows() if r["env"] == "OUSTAL_STORE_URL")
    assert rows["notes"]["source"] == BUNDLED and rows["hello"]["source"] == forgejo["id"]
    with core.db.tx() as conn:
        assert get_setting(conn, "default_lang") == "fr"                # an existing install keeps French


def test_migration_of_the_registry_set_in_settings(make_app, tmp_path):
    data = tmp_path / "data"
    core = make_app(data=data, store_dir="").state.core
    sealed = core.sealer.seal("pkg-token")
    _as_0_5(core, {"kind": "forgejo", "url": "https://git.example.org", "owner": "lepikouze", "token": sealed, "dir": ""})
    core = make_app(data=data, store_dir="").state.core
    rows = core.store.registries.rows()
    assert [(r["kind"], r["address"], r["env"]) for r in rows] == [("forgejo", "https://git.example.org/lepikouze", "")]
    assert core.store.registries.reader(rows[0]["id"]).token == "pkg-token"
    with core.db.tx() as conn:
        assert get_setting(conn, "store") is None


def test_compose_and_docs_have_no_generated_secrets_or_old_variables():
    compose = (ROOT / "compose.yaml").read_text()
    assert "OUSTAL_SECRET_KEY" in compose and "SESSION_SECRET" not in compose
    for name in ("OUSTAL_LANG", "OUSTAL_STORE_URL", "OUSTAL_STORE_OWNER", "OUSTAL_STORE_DIR"):
        assert name not in compose
    readme = (ROOT / "README.md").read_text()
    assert "ghcr.io/lepikouze/oustal" in readme and "openssl rand -hex 32" in readme

