"""The app life cycle: catalogue, install, hot update, rollback, remove keeping data, reinstall, and every refusal."""
import hashlib
import io
import json
import sqlite3
import tarfile

import pytest
from fastapi.testclient import TestClient

from conftest import ADMIN, HELLO, admin_user, login, token, write_app
from oustal.appsys.store import StoreError, publish_local
from oustal_sdk import migrations


def greetings(core):
    conn = sqlite3.connect(core.host.db_path("hello"))
    try:
        return [r[0] for r in conn.execute("SELECT text FROM greetings ORDER BY id")]
    finally:
        conn.close()


def add_greeting(client, text):
    r = client.post("/apps/hello/add", data={"_csrf": token(client), "text": text}, follow_redirects=False)
    assert r.status_code == 303, r.text


def test_catalogue_lists_versions_newest_first(core):
    cat = core.store.catalogue(refresh=True)
    assert cat["hello"]["versions"] == ["1.2.0", "1.0.0"]
    assert cat["hello"]["latest"]["version"] == "1.2.0"
    assert cat["hello"]["latest"]["data_schema"] == 3


def test_full_life_cycle_hot_without_restart(client, core):
    actor = admin_user(core)
    # Install 1.0.0: code in /data/apps/hello/1.0.0, own database at schema 1.
    result = core.store.install("hello", "1.0.0", actor=actor)
    assert result["kind"] == "installed" and result["schema"]["to"] == 1
    assert (core.config.apps_dir / "hello" / "1.0.0" / "oustal-app.toml").is_file()
    assert migrations.version(core.host.db_path("hello")) == 1
    page = client.get("/apps/hello/")
    assert page.status_code == 200 and 'data-version="1.0.0"' in page.text
    add_greeting(client, "avant la mise à jour")
    assert client.get("/apps/hello/api/count").json() == {"count": 1, "version": "1.0.0"}

    # Update to 1.2.0 in the same process: the next request is served by the new code.
    result = core.store.install("hello", "1.2.0", actor=actor)
    assert result["kind"] == "updated" and result["from"] == "1.0.0" and result["schema"] == {
        "from": 1, "to": 3, "backup": result["schema"]["backup"]}
    assert result["schema"]["backup"] and migrations.version(result["schema"]["backup"]) == 1
    assert migrations.version(core.host.db_path("hello")) == 3
    assert 'data-version="1.2.0"' in client.get("/apps/hello/").text
    assert client.get("/apps/hello/api/count").json() == {"count": 1, "version": "1.2.0"}
    add_greeting(client, "après la mise à jour")
    assert sorted(p.name for p in (core.config.apps_dir / "hello").iterdir()) == ["1.0.0", "1.2.0"]

    # Roll back: code 1.0.0 and the database as it was before the update.
    result = core.store.rollback("hello", actor=actor)
    assert result == {"id": "hello", "version": "1.0.0", "from": "1.2.0"}
    assert 'data-version="1.0.0"' in client.get("/apps/hello/").text
    assert migrations.version(core.host.db_path("hello")) == 1
    assert greetings(core) == ["avant la mise à jour"]
    assert list(core.config.backups_dir.glob("hello-1.2.0-before-rollback-*.sqlite"))
    with pytest.raises(StoreError) as exc:
        core.store.rollback("hello")
    assert exc.value.key == "store.err.no_previous"

    # Remove: the app is gone from routing, its data stays.
    result = core.store.remove("hello", actor=actor)
    assert result["data_kept"] is True
    assert client.get("/apps/hello/").status_code == 404
    assert not (core.config.apps_dir / "hello").exists()
    assert core.host.db_path("hello").exists()

    # Reinstall the latest: the kept data is picked up and migrated.
    result = core.store.install("hello", actor=actor)
    assert result["kind"] == "reinstalled" and result["version"] == "1.2.0" and result["schema"]["from"] == 1
    assert client.get("/apps/hello/api/count").json() == {"count": 1, "version": "1.2.0"}
    events = [e["kind"] for e in core.store.history("hello", 10)]
    assert events == ["reinstalled", "removed", "rolled_back", "updated", "installed"]


def test_same_version_twice_is_refused(core):
    core.store.install("hello", "1.0.0")
    with pytest.raises(StoreError) as exc:
        core.store.install("hello", "1.0.0")
    assert exc.value.key == "store.err.same_version"


def test_older_version_over_newer_data_is_refused(core):
    core.store.install("hello", "1.2.0")
    with pytest.raises(StoreError) as exc:
        core.store.install("hello", "1.0.0")
    assert exc.value.key == "store.err.migration"
    assert core.host.loaded["hello"].manifest.version == "1.2.0"


def test_checksum_mismatch_installs_nothing(core, registry):
    (registry / "oustal-hello" / "1.0.0" / "hello-1.0.0.tar.gz.sha256").write_text("0" * 64 + "  x\n")
    with pytest.raises(StoreError) as exc:
        core.store.install("hello", "1.0.0")
    assert exc.value.key == "store.err.checksum"
    assert "hello" not in core.host.loaded and not (core.config.apps_dir / "hello").exists()


def test_failing_migration_restores_the_database_and_keeps_the_running_version(core, client, tmp_path, registry):
    core.store.install("hello", "1.0.0")
    add_greeting(client, "précieux")
    broken = tmp_path / "hello-broken"
    import shutil
    shutil.copytree(HELLO, broken, ignore=shutil.ignore_patterns("__pycache__"))
    (broken / "oustal-app.toml").write_text((broken / "oustal-app.toml").read_text().replace('"1.2.0"', '"1.9.0"'))
    (broken / "migrations" / "0004_boom.sql").write_text("ALTER TABLE greetings ADD COLUMN x TEXT;\nTHIS IS NOT SQL;\n")
    publish_local(broken, registry)
    with pytest.raises(StoreError) as exc:
        core.store.install("hello", "1.9.0")
    assert exc.value.key == "store.err.migration"
    assert core.host.loaded["hello"].manifest.version == "1.0.0"
    assert migrations.version(core.host.db_path("hello")) == 1
    assert greetings(core) == ["précieux"]
    assert client.get("/apps/hello/api/count").json()["version"] == "1.0.0"
    assert not (core.config.apps_dir / "hello" / "1.9.0").exists()
    assert core.store.history("hello", 1)[0]["kind"] == "failed"


def _publish_raw(registry, app_id, version, files: dict, manifest_json=None):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            if data is None:
                info.type = tarfile.SYMTYPE
                info.linkname = "/etc/passwd"
                tar.addfile(info)
                continue
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    raw = buf.getvalue()
    folder = registry / f"oustal-{app_id}" / version
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{app_id}-{version}.tar.gz").write_bytes(raw)
    (folder / f"{app_id}-{version}.tar.gz.sha256").write_text(hashlib.sha256(raw).hexdigest())
    (folder / "oustal-app.json").write_text(json.dumps(manifest_json or {
        "id": app_id, "version": version, "core_api": ">=1.0,<2", "name": {"fr": "X", "en": "X"}, "entrypoint": f"{app_id}:APP"}))


MANIFEST = b'id = "evil"\nversion = "1.0.0"\ncore_api = ">=1.0,<2"\nname = "Evil"\nentrypoint = "evil:APP"\n'


@pytest.mark.parametrize("files", [
    {"oustal-app.toml": MANIFEST, "../escape.txt": b"x", "evil/__init__.py": b""},
    {"oustal-app.toml": MANIFEST, "/abs.txt": b"x", "evil/__init__.py": b""},
    {"oustal-app.toml": MANIFEST, "link": None, "evil/__init__.py": b""},
])
def test_unsafe_archives_are_refused(core, registry, files):
    _publish_raw(registry, "evil", "1.0.0", files)
    with pytest.raises(StoreError) as exc:
        core.store.install("evil", "1.0.0")
    assert exc.value.key == "store.err.archive"
    assert not (core.config.data.parent / "escape.txt").exists()


def test_app_failing_at_import_is_refused(core, registry, tmp_path):
    folder = write_app(tmp_path / "src", "crashy", init_py="raise RuntimeError('boom at import')\n")
    publish_local(folder, registry)
    with pytest.raises(StoreError) as exc:
        core.store.install("crashy", "1.0.0")
    assert exc.value.key == "store.err.invalid" and "boom at import" in exc.value.detail
    assert "crashy" not in core.host.loaded


def test_incompatible_core_api_is_refused(core, registry, tmp_path):
    folder = write_app(tmp_path / "src", "future", core_api=">=2.0,<3")
    publish_local(folder, registry)
    assert core.store.catalogue(refresh=True)["future"]["latest"] is None
    with pytest.raises(StoreError) as exc:
        core.store.install("future", "1.0.0")
    assert exc.value.key == "store.err.invalid" and "core API" in exc.value.detail


def test_apps_come_back_after_a_restart(make_app, tmp_path):
    first = make_app()
    first.state.core.store.install("hello", "1.0.0")
    first.state.core.store.install("hello", "1.2.0")
    # A new process on the same data: the active version and its rollback are still there.
    second = make_app(data=tmp_path / "data")
    core = second.state.core
    assert core.host.loaded["hello"].manifest.version == "1.2.0"
    c = TestClient(second)
    login(c, *ADMIN)
    assert c.get("/apps/hello/api/count").json()["version"] == "1.2.0"
    core.store.rollback("hello")
    assert core.host.loaded["hello"].manifest.version == "1.0.0"


def test_broken_app_at_start_does_not_stop_the_core(make_app, tmp_path):
    first = make_app()
    first.state.core.store.install("hello", "1.0.0")
    init = tmp_path / "data" / "apps" / "hello" / "1.0.0" / "hello" / "__init__.py"
    init.write_text("raise ImportError('damaged on disk')\n")
    second = make_app(data=tmp_path / "data")
    core = second.state.core
    assert "hello" not in core.host.loaded
    assert core.store.installed()["hello"]["state"] == "error"
    c = TestClient(second)
    login(c, *ADMIN)
    assert c.get("/today").status_code == 200
    store_page = c.get("/apps/store").text
    assert "damaged on disk" in store_page


def test_store_pages_and_buttons(client, core):
    page = client.get("/apps/store").text
    assert 'data-action="install"' in page and 'data-action="update"' not in page
    client.post("/store/hello/install", data={"_csrf": token(client), "version": "1.0.0"})
    page = client.get("/apps/store").text
    assert 'data-installed="1.0.0"' in page and 'data-action="update"' in page and 'data-action="remove"' in page
    client.post("/store/hello/install", data={"_csrf": token(client), "version": "1.2.0"})
    page = client.get("/apps/store").text
    assert 'data-action="rollback"' in page and 'data-installed="1.2.0"' in page
    client.post("/store/hello/rollback", data={"_csrf": token(client)})
    assert 'data-installed="1.0.0"' in client.get("/apps/store").text
    client.post("/store/hello/remove", data={"_csrf": token(client)})
    page = client.get("/apps/store").text
    assert "data-installed" not in page and 'data-action="install"' in page


def test_store_json_api(client):
    headers = {"X-CSRF-Token": token(client)}
    assert client.post("/api/store/hello/install", json={"version": "1.0.0"}, headers=headers).json()["version"] == "1.0.0"
    apps = client.get("/api/store").json()["apps"]
    assert apps[0]["installed"] == "1.0.0" and apps[0]["can_update"] is True
    assert client.post("/api/store/hello/install", json={}, headers=headers).json()["version"] == "1.2.0"
    assert client.post("/api/store/hello/rollback", headers=headers).json()["version"] == "1.0.0"
    assert client.post("/api/store/hello/remove", headers=headers).json()["data_kept"] is True
    bad = client.post("/api/store/hello/rollback", headers=headers)
    assert bad.status_code == 400 and bad.json()["error"] == "store.err.no_previous"


def test_store_with_only_the_official_registry(make_app, tmp_path):
    """The official registry is always there: no added registry is no error; an unreachable official registry is an
    error of that registry only."""
    app = make_app(store_dir="")
    core = app.state.core
    assert core.store.catalogue(refresh=True) == {} and core.store.entries("fr", refresh=True)[1] == {}
    app2 = make_app(data=tmp_path / "d2", store_dir="", official_registry=f"local:{tmp_path / 'missing'}")
    entries, errors = app2.state.core.store.entries("fr", refresh=True)
    assert entries == [] and list(errors) == ["official"] and errors["official"].key == "store.err.unreachable"


def test_forgejo_registry_through_its_http_api(make_app, registry):
    """The Forgejo client against a mock of the generic package API (same files as the local registry)."""
    import httpx
    app = make_app(store_dir="")
    core = app.state.core
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.method, request.url.path, request.headers.get("authorization")))
        path = request.url.path
        if path == "/api/v1/packages/lepikouze":
            if request.url.params.get("page") != "1":
                return httpx.Response(200, json=[])
            return httpx.Response(200, json=[{"name": "oustal-hello", "version": "1.0.0", "type": "generic"},
                                             {"name": "oustal-hello", "version": "1.2.0", "type": "generic"},
                                             {"name": "unrelated", "version": "9.9.9", "type": "generic"}])
        prefix = "/api/packages/lepikouze/generic/"
        if path.startswith(prefix):
            name, version, filename = path[len(prefix):].split("/")
            f = registry / name / version / filename
            return httpx.Response(200, content=f.read_bytes()) if f.exists() else httpx.Response(404)
        return httpx.Response(404)

    core.http_transport = httpx.MockTransport(handler)
    source = core.store.registries.add("forgejo", "https://git.example.org/lepikouze", "s3cret")
    cat = core.store.catalogue(refresh=True)
    assert cat["hello"]["source"] == source
    assert cat["hello"]["versions"] == ["1.2.0", "1.0.0"] and "unrelated" not in cat
    result = core.store.install("hello", actor=admin_user(core))
    assert result["version"] == "1.2.0"
    assert all(auth == "token s3cret" for _, _, auth in seen)
    assert ("GET", "/api/packages/lepikouze/generic/oustal-hello/1.2.0/hello-1.2.0.tar.gz", "token s3cret") in seen
    assert core.store.installed()["hello"]["source"] == source
