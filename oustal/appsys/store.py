"""The built-in store: catalogue from a package registry, and the life cycle of an app.

Registry layout (Forgejo generic packages, or the same tree in a local folder)::

    oustal-<id>/<version>/<id>-<version>.tar.gz          the archive (files at its root, oustal-app.toml included)
    oustal-<id>/<version>/<id>-<version>.tar.gz.sha256   its SHA-256 (hex)
    oustal-<id>/<version>/oustal-app.json                the manifest as JSON (for the catalogue, without downloading),
                                                         with the app's user-facing news ("news", from news.toml)

Install / update, in this order: download → SHA-256 check → safe extraction to a temporary folder → manifest and
core API check → smoke test (isolated import) → backup of the app database → migrations → switch (hot) → keep the
previous version for a one-click rollback. Rollback restores the previous code and the database copy taken before
the update. Removing an app keeps its database; installing it again picks the data up.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import logging
import re
import shutil
import tarfile
import tempfile
import threading
import time
from pathlib import Path

import httpx
from packaging.version import InvalidVersion, Version

from oustal_sdk import migrations

from .. import i18n
from ..db import all_, get_setting, one, set_setting
from . import manifest as manifest_mod
from . import news as news_mod
from .host import AppLoadError, unload_module

log = logging.getLogger("oustal.store")
MAX_ARCHIVE = 50 * 1024 * 1024
MAX_UNPACKED = 200 * 1024 * 1024
SHA = re.compile(r"^[0-9a-f]{64}$")


class StoreError(Exception):
    """``key`` is an i18n key, ``detail`` a technical reason shown to the administrator."""

    def __init__(self, key, detail=""):
        super().__init__(f"{key}: {detail}" if detail else key)
        self.key, self.detail = key, detail


def archive_name(app_id, version):
    return f"{app_id}-{version}.tar.gz"


# --- Registries ------------------------------------------------------------------------------------------------------

class LocalRegistry:
    """A folder laid out like the Forgejo registry (tests, offline installs)."""

    kind = "local"

    def __init__(self, root):
        self.root = Path(root)

    def packages(self) -> dict[str, list[str]]:
        out = {}
        if not self.root.is_dir():
            raise StoreError("store.err.unreachable", f"{self.root} is not a folder")
        for pkg in sorted(self.root.glob("oustal-*")):
            app_id = pkg.name[len("oustal-"):]
            versions = [v.name for v in pkg.iterdir() if (v / archive_name(app_id, v.name)).is_file()]
            if versions:
                out[app_id] = versions
        return out

    def _file(self, app_id, version, name) -> bytes:
        path = self.root / f"oustal-{app_id}" / version / name
        if not path.is_file():
            raise StoreError("store.err.missing", name)
        return path.read_bytes()

    def manifest(self, app_id, version) -> dict:
        return json.loads(self._file(app_id, version, "oustal-app.json"))

    def archive(self, app_id, version) -> bytes:
        return self._file(app_id, version, archive_name(app_id, version))

    def sha256(self, app_id, version) -> str:
        return self._file(app_id, version, archive_name(app_id, version) + ".sha256").decode().split()[0].strip().lower()


class ForgejoRegistry:
    """Forgejo generic package registry: ``<url>/api/packages/<owner>/generic/oustal-<id>/<version>/<file>``."""

    kind = "forgejo"

    def __init__(self, core, url, owner, token=""):
        self.core, self.url, self.owner, self.token = core, url.rstrip("/"), owner, token

    def _client(self):
        headers = {"Authorization": f"token {self.token}"} if self.token else {}
        return httpx.Client(headers=headers, **self.core.http_kwargs(timeout=20))

    def _get(self, client, url):
        try:
            r = client.get(url)
        except httpx.HTTPError as exc:
            raise StoreError("store.err.unreachable", str(exc))
        if r.status_code == 404:
            raise StoreError("store.err.missing", url)
        if r.status_code in (401, 403):
            raise StoreError("store.err.auth", str(r.status_code))
        if r.status_code != 200:
            raise StoreError("store.err.unreachable", f"HTTP {r.status_code}")
        return r

    def packages(self):
        out = {}
        with self._client() as client:
            page = 1
            while page < 50:
                r = self._get(client, f"{self.url}/api/v1/packages/{self.owner}?type=generic&q=oustal-&limit=50&page={page}")
                items = r.json()
                if not items:
                    break
                for item in items:
                    name = str(item.get("name", ""))
                    if name.startswith("oustal-") and item.get("version"):
                        out.setdefault(name[len("oustal-"):], []).append(str(item["version"]))
                if len(items) < 50:
                    break
                page += 1
        return out

    def _file_url(self, app_id, version, name):
        return f"{self.url}/api/packages/{self.owner}/generic/oustal-{app_id}/{version}/{name}"

    def manifest(self, app_id, version):
        with self._client() as client:
            return self._get(client, self._file_url(app_id, version, "oustal-app.json")).json()

    def archive(self, app_id, version):
        with self._client() as client:
            r = self._get(client, self._file_url(app_id, version, archive_name(app_id, version)))
        if len(r.content) > MAX_ARCHIVE:
            raise StoreError("store.err.archive", "archive too large")
        return r.content

    def sha256(self, app_id, version):
        with self._client() as client:
            r = self._get(client, self._file_url(app_id, version, archive_name(app_id, version) + ".sha256"))
        return r.text.split()[0].strip().lower() if r.text.strip() else ""


# --- Archive handling ------------------------------------------------------------------------------------------------

def safe_extract(data: bytes, dest: Path):
    """Extract a .tar.gz refusing links, devices, absolute paths, ``..`` and oversized content."""
    dest.mkdir(parents=True, exist_ok=True)
    total = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            members = tar.getmembers()
            for m in members:
                name = m.name
                if m.issym() or m.islnk() or not (m.isfile() or m.isdir()):
                    raise StoreError("store.err.archive", f"forbidden entry: {name}")
                parts = Path(name).parts
                if name.startswith(("/", "\\")) or ".." in parts or (parts and ":" in parts[0]):
                    raise StoreError("store.err.archive", f"unsafe path: {name}")
                total += m.size
                if total > MAX_UNPACKED:
                    raise StoreError("store.err.archive", "archive content too large")
            try:
                tar.extractall(dest, members=members, filter="data")
            except TypeError:                         # Python without extraction filters: members are checked above
                tar.extractall(dest, members=members)
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise StoreError("store.err.archive", str(exc))


def build_archive(folder: Path, out_dir: Path) -> tuple[Path, str, dict]:
    """Package an app folder into ``<id>-<version>.tar.gz`` (+ .sha256 and oustal-app.json). Used by tools/oustal_apps.py
    and by the tests. Reproducible: sorted entries, fixed times and owners."""
    folder = Path(folder)
    m = manifest_mod.load(folder)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    skip = {"__pycache__", ".pytest_cache", "tests", ".git"}
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0, filename="") as gz, \
            tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for path in sorted(folder.rglob("*")):
            rel = path.relative_to(folder)
            if any(part in skip for part in rel.parts) or path.suffix == ".pyc" or path.is_symlink():
                continue
            info = tar.gettarinfo(str(path), arcname=str(rel))
            info.mtime, info.uid, info.gid, info.uname, info.gname = 0, 0, 0, "", ""
            info.mode = 0o755 if path.is_dir() else 0o644
            if path.is_dir():
                tar.addfile(info)
            else:
                with open(path, "rb") as f:
                    tar.addfile(info, f)
    data = buf.getvalue()
    digest = hashlib.sha256(data).hexdigest()
    archive = out_dir / archive_name(m.id, m.version)
    archive.write_bytes(data)
    (out_dir / (archive.name + ".sha256")).write_text(f"{digest}  {archive.name}\n")
    meta = {**m.to_dict(), "sha256": digest, "data_schema": migrations.latest(folder / "migrations")}
    releases = news_mod.load(folder)
    if releases:
        meta["news"] = releases[:news_mod.MAX_RELEASES]      # read by the store with the manifest: no extra download
    (out_dir / "oustal-app.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return archive, digest, meta


def publish_local(folder: Path, registry_dir: Path) -> Path:
    """Package an app straight into a local registry folder."""
    m = manifest_mod.load(folder)
    target = Path(registry_dir) / f"oustal-{m.id}" / m.version
    build_archive(folder, target)
    return target


# --- The store ---------------------------------------------------------------------------------------------------------

def _version_key(v):
    try:
        return Version(v)
    except InvalidVersion:
        return Version("0")


class Store:
    CACHE_SECONDS = 3600

    def __init__(self, core):
        self.core = core
        self.lock = threading.Lock()
        self._catalogue = None
        self._catalogue_at = 0.0
        self._manifests: dict[tuple, dict] = {}
        self._news: dict[tuple, list] = {}           # installed app's news, by (id, version, code folder)
        self.error = None                    # the registry's error when only the bundled apps could be listed

    # --- Configuration -------------------------------------------------------------------------------------------
    def registry(self):
        cfg = self.core.config
        if cfg.store_url and cfg.store_owner:            # forced by OUSTAL_STORE_URL / _OWNER / _TOKEN
            return ForgejoRegistry(self.core, cfg.store_url, cfg.store_owner, cfg.store_token)
        conf = self.core.settings.get("store")
        if conf.get("kind") == "local" and conf.get("dir"):
            return LocalRegistry(conf["dir"])
        if conf.get("kind") == "forgejo" and conf.get("url") and conf.get("owner"):
            return ForgejoRegistry(self.core, conf["url"], conf["owner"], conf.get("token", ""))
        if self.core.config.store_dir:
            return LocalRegistry(self.core.config.store_dir)
        return None

    def bundled_registry(self):
        """The archives of the first-party apps shipped in the image (``OUSTAL_BUNDLED_DIR``), or None."""
        folder = self.core.config.bundled_dir
        if folder and Path(folder).is_dir():
            return LocalRegistry(folder)
        return None

    def bundled_versions(self) -> list[dict]:
        """``[{"id", "version"}]``: the newest bundled archive of each app."""
        reg = self.bundled_registry()
        if reg is None:
            return []
        try:
            packages = reg.packages()
        except StoreError:
            return []
        return [{"id": app_id, "version": max(vs, key=_version_key)} for app_id, vs in sorted(packages.items())]

    def seed_bundled(self) -> list[str]:
        """On a fresh install (no app ever installed), install the bundled apps and add them for the administrators.

        Runs once: a marker is kept, so an app uninstalled later is never brought back. An existing install only gets
        the marker (its apps stay as they are; newer bundled versions are offered as updates in the store)."""
        reg = self.bundled_registry()
        if reg is None:
            return []
        with self.core.db.tx() as conn:
            if get_setting(conn, "bundled_seeded") is not None:
                return []
            fresh = one(conn, "SELECT 1 AS x FROM apps") is None
            if not fresh:
                set_setting(conn, "bundled_seeded", {"at": time.time(), "apps": []})
                return []
        done = []
        for entry in self.bundled_versions():
            try:
                self._install_from(reg, entry["id"], entry["version"], actor=None)
                done.append(entry["id"])
            except StoreError as exc:
                log.warning("bundled app %s %s not installed: %s", entry["id"], entry["version"], exc)
        with self.core.db.tx() as conn:
            set_setting(conn, "bundled_seeded", {"at": time.time(), "apps": done})
            for row in all_(conn, "SELECT id FROM users WHERE role = 'admin'"):
                for app_id in done:
                    add_for_user(conn, row["id"], app_id)
        self.invalidate()
        return done

    def add_bundled_for(self, conn, user_id):
        """The first administrator, created after a fresh start: the bundled apps go on their page."""
        seeded = get_setting(conn, "bundled_seeded") or {}
        for app_id in seeded.get("apps") or []:
            if one(conn, "SELECT 1 AS x FROM apps WHERE id = ? AND state = 'active'", app_id):
                add_for_user(conn, user_id, app_id)

    def invalidate(self):
        self._catalogue = None

    # --- Catalogue ---------------------------------------------------------------------------------------------
    def _manifest(self, registry, app_id, version):
        key = (getattr(registry, "root", None) or getattr(registry, "url", ""), app_id, version)
        if key not in self._manifests:
            self._manifests[key] = registry.manifest(app_id, version)
        return self._manifests[key]

    def catalogue(self, refresh=False) -> dict:
        """``{app_id: {"versions": [...newest first], "latest": manifest dict of the newest compatible version}}``."""
        if not refresh and self._catalogue is not None and time.time() - self._catalogue_at < self.CACHE_SECONDS:
            return self._catalogue
        registry = self.registry()
        bundled = self.bundled_registry()
        self.error = None
        if registry is None and bundled is None:
            raise StoreError("store.err.not_configured")
        sources: dict[str, dict[str, object]] = {}          # app id -> {version: registry it comes from}
        if registry is not None:
            try:
                for app_id, versions in registry.packages().items():
                    for v in versions:
                        sources.setdefault(app_id, {})[v] = registry
            except StoreError as exc:
                if bundled is None:
                    raise
                self.error = exc                              # the bundled apps stay offered
        if bundled is not None:
            for app_id, versions in bundled.packages().items():
                for v in versions:
                    sources.setdefault(app_id, {})[v] = bundled     # same version: the archive in the image wins
        out = {}
        for app_id, by_version in sources.items():
            if not manifest_mod.ID.match(app_id):
                continue
            versions = sorted(by_version, key=_version_key, reverse=True)
            latest = None
            for v in versions:
                try:
                    meta = self._manifest(by_version[v], app_id, v)
                    m = manifest_mod.parse({k: meta[k] for k in meta if k not in ("sha256", "data_schema", "news")})
                except (StoreError, manifest_mod.ManifestError, KeyError, ValueError) as exc:
                    log.warning("store: %s %s ignored: %s", app_id, v, exc)
                    continue
                if m.compatible():
                    latest = {**m.to_dict(), "data_schema": meta.get("data_schema", 0),
                              "bundled": by_version[v] is bundled, "news": news_mod.clean(meta.get("news"))}
                    break
            out[app_id] = {"versions": versions, "latest": latest,
                           "sources": {v: ("bundled" if r is bundled else "registry") for v, r in by_version.items()}}
        self._catalogue, self._catalogue_at = out, time.time()
        return out

    def known_colours(self) -> dict:
        colours = {}
        for app_id, entry in (self._catalogue or {}).items():
            if entry.get("latest"):
                colours[app_id] = entry["latest"].get("color", "#D97757")
        return colours

    def installed(self) -> dict:
        with self.core.db.tx() as conn:
            rows = all_(conn, "SELECT * FROM apps ORDER BY id")
        for r in rows:
            r["manifest"] = json.loads(r["manifest"] or "{}")
        return {r["id"]: r for r in rows}

    def installed_news(self, app_id, version=None) -> list[dict]:
        """The user-facing news of the installed version of ``app_id`` (all its history, newest first): its news.toml,
        else the news published with that same version (an archive packaged before the app had a news.toml)."""
        loaded = self.core.host.loaded.get(app_id)
        if loaded is None:
            return []
        version = version or loaded.manifest.version
        key = (app_id, version, str(loaded.path))
        if key in self._news:
            return self._news[key]
        releases = news_mod.safe_load(loaded.path)
        if not releases:
            for reg in (self.bundled_registry(), self.registry()):
                if reg is None:
                    continue
                try:
                    releases = news_mod.clean(self._manifest(reg, app_id, version).get("news"))
                except (StoreError, ValueError, OSError):
                    releases = []
                if releases:
                    break
        self._news[key] = news_mod.between(releases, None, version)
        return self._news[key]

    def history(self, app_id, limit=10):
        with self.core.db.tx() as conn:
            return all_(conn, "SELECT * FROM app_events WHERE app_id = ? ORDER BY id DESC LIMIT ?", app_id, limit)

    def entries(self, lang, refresh=False):
        """What the store page shows: catalogue apps and installed apps, merged."""
        error = None
        try:
            cat = self.catalogue(refresh)
            error = self.error
        except StoreError as exc:
            cat, error = {}, exc
        installed = self.installed()
        ids = sorted(set(cat) | set(installed))
        out = []
        for app_id in ids:
            entry = cat.get(app_id, {})
            row = installed.get(app_id)
            m = (row["manifest"] if row and row["state"] != "removed" else None) or entry.get("latest") or (row or {}).get("manifest") or {}
            latest = (entry.get("latest") or {}).get("version")
            current = row["version"] if row and row["state"] != "removed" else None
            can_update = bool(current and latest and _version_key(latest) > _version_key(current))
            releases = (entry.get("latest") or {}).get("news") or []
            if can_update:
                news = news_mod.between(releases, current, latest)           # what the update brings
            elif not current:
                news = news_mod.between(releases, None, latest)[:3]          # not installed: the recent history
            else:
                news = []
            out.append({
                "id": app_id, "name": i18n.localized(m.get("name"), lang) or app_id,
                "tagline": i18n.localized(m.get("tagline"), lang), "description": i18n.localized(m.get("description"), lang),
                "icon": m.get("icon", "layout-grid"), "color": m.get("color", "#D97757"),
                "installed": current, "state": row["state"] if row else None, "error": row["error"] if row else "",
                "previous": row["previous_version"] if row and row["state"] != "removed" else None,
                "latest": latest, "versions": entry.get("versions", []),
                "bundled": bool((entry.get("latest") or {}).get("bundled")),
                "can_update": can_update,
                "has_data": self.core.host.db_path(app_id).exists(),
                "news": news_mod.localised(news, lang),
            })
        return out, error

    # --- Life cycle --------------------------------------------------------------------------------------------
    def _log(self, conn, app_id, kind, from_v="", to_v="", detail="", actor=None):
        conn.execute("INSERT INTO app_events(app_id, kind, from_version, to_version, detail, username, created_at) "
                     "VALUES (?,?,?,?,?,?,?)", (app_id, kind, from_v or "", to_v or "", detail[:500],
                                                (actor or {}).get("username", ""), time.time()))

    def _fetch(self, app_id, version, registry=None):
        if registry is None:
            entry = self.catalogue(refresh=True).get(app_id) or {}
            if version is None:
                if not entry.get("latest"):
                    raise StoreError("store.err.no_version", app_id)
                version = entry["latest"]["version"]
            source = (entry.get("sources") or {}).get(version)
            registry = self.bundled_registry() if source == "bundled" else self.registry()
            if registry is None:
                raise StoreError("store.err.not_configured")
        data = registry.archive(app_id, version)
        want = registry.sha256(app_id, version)
        if not SHA.match(want or ""):
            raise StoreError("store.err.checksum", "no valid SHA-256 published")
        got = hashlib.sha256(data).hexdigest()
        if got != want:
            raise StoreError("store.err.checksum", f"expected {want[:12]}…, got {got[:12]}…")
        return version, data

    def install(self, app_id, version=None, actor=None) -> dict:
        """Install or update ``app_id`` (latest compatible version when ``version`` is None), from the registry or
        from the archives bundled in the image, whichever holds that version."""
        return self._install_from(None, app_id, version, actor)

    def _install_from(self, registry, app_id, version, actor) -> dict:
        with self.lock:
            version, data = self._fetch(app_id, version, registry)
            tmp = Path(tempfile.mkdtemp(prefix=f".{app_id}-{version}-", dir=self.core.config.apps_dir))
            try:
                safe_extract(data, tmp)
                return self._install_folder(app_id, version, tmp, actor)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)

    def install_from_folder(self, folder, actor=None) -> dict:
        """Install an app straight from a source folder (development, test harness). Same checks as an archive."""
        with self.lock:
            m = manifest_mod.load(folder)
            tmp = Path(tempfile.mkdtemp(prefix=f".{m.id}-{m.version}-", dir=self.core.config.apps_dir))
            try:
                shutil.copytree(folder, tmp, dirs_exist_ok=True,
                                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "tests", ".pytest_cache"))
                return self._install_folder(m.id, m.version, tmp, actor)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)

    def _install_folder(self, app_id, version, tmp: Path, actor):
        host, config = self.core.host, self.core.config
        try:
            m = manifest_mod.load(tmp)
            if m.id != app_id or m.version != version:
                raise manifest_mod.ManifestError(f"the archive holds {m.id} {m.version}, not {app_id} {version}")
            # Smoke test: import from the temporary folder under a throw-away name, then forget it.
            probe = host.prepare(tmp, app_id, version, suffix="__probe")
            unload_module(probe.module_name)
        except (manifest_mod.ManifestError, AppLoadError, migrations.MigrationError) as exc:
            raise StoreError("store.err.invalid", str(exc))
        with self.core.db.tx() as conn:
            row = one(conn, "SELECT * FROM apps WHERE id = ?", app_id)
        current = row["version"] if row and row["state"] != "removed" else None
        if current == version and row["state"] == "active":
            raise StoreError("store.err.same_version", version)
        target = host.code_dir(app_id, version)
        if target.exists():
            shutil.rmtree(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(tmp, target)
        db_path = host.db_path(app_id)
        try:
            result = migrations.apply(db_path, target / "migrations", config.backups_dir, label=f"{app_id}-{current or 'none'}")
        except migrations.MigrationError as exc:
            shutil.rmtree(target, ignore_errors=True)
            with self.core.db.tx() as conn:
                self._log(conn, app_id, "failed", current, version, f"migration: {exc}", actor)
            raise StoreError("store.err.migration", str(exc))
        try:
            loaded = host.prepare(target, app_id, version)
        except Exception as exc:                     # should not happen after the smoke test; restore everything
            if result["backup"]:
                migrations.restore(result["backup"], db_path)
            shutil.rmtree(target, ignore_errors=True)
            raise StoreError("store.err.invalid", str(exc))
        host.activate(loaded)
        now = time.time()
        with self.core.db.tx() as conn:
            if row is None:
                conn.execute("INSERT INTO apps(id, version, previous_version, rollback_backup, state, error, manifest, installed_at, updated_at) "
                             "VALUES (?,?,?,?,?,?,?,?,?)", (app_id, version, None, None, "active", "", json.dumps(m.to_dict()), now, now))
                kind = "installed"
            elif current == version:             # same version again after a failed load: repair, keep the rollback
                conn.execute("UPDATE apps SET state = 'active', error = '', manifest = ?, updated_at = ? WHERE id = ?",
                             (json.dumps(m.to_dict()), now, app_id))
                kind = "repaired"
            elif current is None:
                conn.execute("UPDATE apps SET version = ?, previous_version = NULL, rollback_backup = NULL, state = 'active', "
                             "error = '', manifest = ?, installed_at = ?, updated_at = ? WHERE id = ?",
                             (version, json.dumps(m.to_dict()), now, now, app_id))
                kind = "reinstalled"
            else:
                conn.execute("UPDATE apps SET version = ?, previous_version = ?, rollback_backup = ?, state = 'active', error = '', "
                             "manifest = ?, updated_at = ? WHERE id = ?",
                             (version, current, result["backup"], json.dumps(m.to_dict()), now, app_id))
                kind = "updated" if _version_key(version) > _version_key(current) else "downgraded"
            self._log(conn, app_id, kind, current, version, f"schema {result['from']} → {result['to']}", actor)
            if actor and not one(conn, "SELECT 1 FROM user_apps WHERE user_id = ? AND app_id = ?", actor["id"], app_id):
                add_for_user(conn, actor["id"], app_id)
        keep = {version, current}
        if kind == "repaired" and row["previous_version"]:
            keep.add(row["previous_version"])
        self._prune(app_id, keep=keep)
        return {"id": app_id, "version": version, "from": current, "kind": kind, "schema": result}

    def _prune(self, app_id, keep):
        folder = self.core.config.apps_dir / app_id
        if not folder.is_dir():
            return
        for child in folder.iterdir():
            if child.is_dir() and child.name not in keep:
                shutil.rmtree(child, ignore_errors=True)

    def rollback(self, app_id, actor=None) -> dict:
        """Back to the previous version: its code, and the database as it was before the update."""
        host = self.core.host
        with self.lock:
            with self.core.db.tx() as conn:
                row = one(conn, "SELECT * FROM apps WHERE id = ?", app_id)
            if not row or row["state"] == "removed" or not row["previous_version"]:
                raise StoreError("store.err.no_previous")
            previous, current = row["previous_version"], row["version"]
            path = host.code_dir(app_id, previous)
            if not path.is_dir():
                raise StoreError("store.err.no_previous", f"{path} is missing")
            db_path = host.db_path(app_id)
            try:
                loaded = host.prepare(path, app_id, previous)
            except Exception as exc:
                raise StoreError("store.err.invalid", str(exc))
            target_schema = migrations.latest(path / "migrations")
            # Keep a copy of the data as it is now, in case the rollback itself has to be undone by hand.
            if db_path.exists():
                migrations.backup(db_path, self.core.config.backups_dir / f"{app_id}-{current}-before-rollback-{int(time.time())}.sqlite")
            if row["rollback_backup"] and Path(row["rollback_backup"]).exists():
                migrations.restore(row["rollback_backup"], db_path)
            elif migrations.version(db_path) > target_schema:
                unload_module(loaded.module_name)
                raise StoreError("store.err.no_backup")
            host.activate(loaded)
            m = loaded.manifest
            with self.core.db.tx() as conn:
                conn.execute("UPDATE apps SET version = ?, previous_version = NULL, rollback_backup = NULL, state = 'active', "
                             "error = '', manifest = ?, updated_at = ? WHERE id = ?",
                             (previous, json.dumps(m.to_dict()), time.time(), app_id))
                self._log(conn, app_id, "rolled_back", current, previous, "", actor)
            self._prune(app_id, keep={previous})
            return {"id": app_id, "version": previous, "from": current}

    def remove(self, app_id, actor=None) -> dict:
        """Uninstall: the app leaves menus, Today and the assistant; its code goes, its database stays."""
        host = self.core.host
        with self.lock:
            with self.core.db.tx() as conn:
                row = one(conn, "SELECT * FROM apps WHERE id = ?", app_id)
                if not row or row["state"] == "removed":
                    raise StoreError("store.err.not_installed")
                conn.execute("UPDATE apps SET state = 'removed', previous_version = NULL, rollback_backup = NULL, error = '', "
                             "updated_at = ? WHERE id = ?", (time.time(), app_id))
                self._log(conn, app_id, "removed", row["version"], "", "data kept", actor)
            host.deactivate(app_id)
            shutil.rmtree(self.core.config.apps_dir / app_id, ignore_errors=True)
            return {"id": app_id, "data_kept": host.db_path(app_id).exists()}


def add_for_user(conn, user_id, app_id):
    position = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM user_apps WHERE user_id = ?", (user_id,)).fetchone()[0]
    conn.execute("INSERT OR IGNORE INTO user_apps(user_id, app_id, position) VALUES (?,?,?)", (user_id, app_id, position))
