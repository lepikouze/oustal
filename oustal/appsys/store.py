"""The built-in store: catalogue from several app registries, and the life cycle of an app.

Registries (see ``oustal.appsys.registries`` for the list kept in the database):

* the **official registry**, always present: the GitHub releases of ``lepikouze/oustal`` (an ``apps.json`` index
  attached to the latest release, see below);
* registries added in Settings → Apps: a Forgejo/Gitea generic package registry, another GitHub repository, a folder;
* the archives of the first-party apps **bundled** in the image (``OUSTAL_BUNDLED_DIR``).

Forgejo layout (generic packages, or the same tree in a local folder)::

    oustal-<id>/<version>/<id>-<version>.tar.gz          the archive (files at its root, oustal-app.toml included)
    oustal-<id>/<version>/<id>-<version>.tar.gz.sha256   its SHA-256 (hex)
    oustal-<id>/<version>/oustal-app.json                the manifest as JSON (for the catalogue, without downloading),
                                                         with the app's user-facing news ("news", from news.toml)

GitHub layout: release assets ``<id>-<version>.tar.gz`` (+ ``.sha256``) and one index, ``apps.json``, attached to the
latest release and cumulative (it lists every published version, wherever its archive is attached)::

    {"format": 1, "repo": "lepikouze/oustal", "tag": "v0.6.0",
     "apps": {"<id>": {"versions": {"<version>": {"url": "<archive URL or asset name>", "sha256": "<hex>",
                                                    "manifest": {...oustal-app.json...}}}}}}

A folder holding an ``apps.json`` (the assets of a release, downloaded) is read the same way.

Each installed app stays tied to the registry it came from (``apps.source``): updates are only looked for there (and
in the bundled archives); an app with the same id in another registry is shown as "same id, other source" and never
replaces the installed one (installing it means uninstalling first).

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
from urllib.parse import urlsplit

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
MAX_INDEX = 5 * 1024 * 1024
MAX_UNPACKED = 200 * 1024 * 1024
SHA = re.compile(r"^[0-9a-f]{64}$")
REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}/[A-Za-z0-9_.-]{1,100}$")
INDEX = "apps.json"
OFFICIAL, BUNDLED, FOLDER = "official", "bundled", "folder"
FIRST_PARTY = (OFFICIAL, BUNDLED)


class StoreError(Exception):
    """``key`` is an i18n key, ``detail`` a technical reason shown to the administrator."""

    def __init__(self, key, detail=""):
        super().__init__(f"{key}: {detail}" if detail else key)
        self.key, self.detail = key, detail


def archive_name(app_id, version):
    return f"{app_id}-{version}.tar.gz"


# --- Registries ------------------------------------------------------------------------------------------------------

def _check_status(r, url):
    if r.status_code == 404:
        raise StoreError("store.err.missing", url)
    if r.status_code in (401, 403):
        raise StoreError("store.err.auth", str(r.status_code))
    if r.status_code != 200:
        raise StoreError("store.err.unreachable", f"HTTP {r.status_code}")


class _Index:
    """Reading an ``apps.json`` index (GitHub releases, or a folder holding one)."""

    def _load_index(self) -> dict:
        raise NotImplementedError

    def index(self) -> dict:
        if getattr(self, "_index", None) is None:
            data = self._load_index()
            if not isinstance(data, dict) or not isinstance(data.get("apps"), dict):
                raise StoreError("store.err.index", "apps.json has no \"apps\" table")
            self._index = data
        return self._index

    def _entry(self, app_id, version) -> dict:
        entry = (((self.index()["apps"].get(app_id) or {}).get("versions") or {}).get(version))
        if not isinstance(entry, dict):
            raise StoreError("store.err.missing", f"{app_id} {version}")
        return entry

    def packages(self) -> dict[str, list[str]]:
        out = {}
        for app_id, app in self.index()["apps"].items():
            versions = [v for v, e in ((app or {}).get("versions") or {}).items() if isinstance(e, dict) and e.get("url")]
            if versions:
                out[str(app_id)] = versions
        return out

    def manifest(self, app_id, version) -> dict:
        entry = self._entry(app_id, version)
        return {**(entry.get("manifest") or {}), "sha256": entry.get("sha256", "")}

    def sha256(self, app_id, version) -> str:
        return str(self._entry(app_id, version).get("sha256", "")).strip().lower()


class LocalRegistry(_Index):
    """A folder laid out like the Forgejo registry (tests, offline installs), or holding the assets of a GitHub
    release (``apps.json`` and the archives next to it)."""

    kind = "local"

    def __init__(self, root):
        self.root = Path(root)
        self.address = str(self.root)

    @property
    def indexed(self) -> bool:
        return (self.root / INDEX).is_file()

    def _load_index(self):
        try:
            return json.loads((self.root / INDEX).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise StoreError("store.err.index", str(exc))

    def packages(self) -> dict[str, list[str]]:
        if not self.root.is_dir():
            raise StoreError("store.err.unreachable", f"{self.root} is not a folder")
        if self.indexed:
            return super().packages()
        out = {}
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
        if self.indexed:
            return super().manifest(app_id, version)
        return json.loads(self._file(app_id, version, "oustal-app.json"))

    def archive(self, app_id, version) -> bytes:
        if self.indexed:
            name = Path(urlsplit(str(self._entry(app_id, version).get("url", ""))).path).name
            path = self.root / name
            if not name or not path.is_file():
                raise StoreError("store.err.missing", name or archive_name(app_id, version))
            return path.read_bytes()
        return self._file(app_id, version, archive_name(app_id, version))

    def sha256(self, app_id, version) -> str:
        if self.indexed:
            return super().sha256(app_id, version)
        return self._file(app_id, version, archive_name(app_id, version) + ".sha256").decode().split()[0].strip().lower()


def split_forgejo(address: str) -> tuple[str, str]:
    """``https://git.example.org/lepikouze`` → (``https://git.example.org``, ``lepikouze``): the owner is the last
    segment of the path (Forgejo may live under a sub-path)."""
    address = (address or "").strip().rstrip("/")
    parts = urlsplit(address)
    segments = [x for x in parts.path.split("/") if x]
    if parts.scheme not in ("http", "https") or not parts.netloc or not segments:
        raise StoreError("store.err.address", address)
    base = f"{parts.scheme}://{parts.netloc}" + "".join("/" + x for x in segments[:-1])
    return base, segments[-1]


class ForgejoRegistry:
    """Forgejo/Gitea generic package registry: ``<url>/api/packages/<owner>/generic/oustal-<id>/<version>/<file>``."""

    kind = "forgejo"

    def __init__(self, core, url, owner, token=""):
        self.core, self.url, self.owner, self.token = core, url.rstrip("/"), owner, token
        self.address = f"{self.url}/{self.owner}"

    def _client(self):
        headers = {"Authorization": f"token {self.token}"} if self.token else {}
        return httpx.Client(headers=headers, **self.core.http_kwargs(timeout=20))

    def _get(self, client, url):
        try:
            r = client.get(url)
        except httpx.HTTPError as exc:
            raise StoreError("store.err.unreachable", str(exc))
        _check_status(r, url)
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


def normalise_repo(address: str) -> str:
    """``owner/repo`` from ``owner/repo`` or ``https://github.com/owner/repo(.git)``."""
    address = (address or "").strip().rstrip("/")
    if address.startswith(("https://", "http://")):
        parts = urlsplit(address)
        if parts.netloc.lower() not in ("github.com", "www.github.com"):
            raise StoreError("store.err.address", address)
        address = parts.path.strip("/")
    address = address.removesuffix(".git")
    if not REPO.match(address):
        raise StoreError("store.err.address", address)
    return address


class GitHubRegistry(_Index):
    """The releases of a GitHub repository: the ``apps.json`` index of the latest release, archives attached to the
    releases. Public repository: plain HTTPS downloads, no token and no API call (no rate limit). With a token (a
    private repository), the same files are read through the REST API."""

    kind = "github"
    WEB, API = "https://github.com", "https://api.github.com"

    def __init__(self, core, repo, token=""):
        self.core, self.repo, self.token = core, normalise_repo(repo), token
        self.address = self.repo
        self._releases: dict[str, dict] = {}

    def _client(self, api=False):
        headers = {"User-Agent": "oustal"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if api:
            headers["Accept"] = "application/vnd.github+json"
        return httpx.Client(headers=headers, **{**self.core.http_kwargs(timeout=20), "follow_redirects": True})

    def _get(self, url, api=False, binary=False, limit=MAX_ARCHIVE):
        try:
            with self._client(api=api) as client:
                r = client.get(url, headers={"Accept": "application/octet-stream"} if binary else None)
        except httpx.HTTPError as exc:
            raise StoreError("store.err.unreachable", str(exc))
        _check_status(r, url)
        if len(r.content) > limit:
            raise StoreError("store.err.archive", "file too large")
        return r

    def _release(self, tag=None) -> dict:
        key = tag or ""
        if key not in self._releases:
            path = f"releases/tags/{tag}" if tag else "releases/latest"
            self._releases[key] = self._get(f"{self.API}/repos/{self.repo}/{path}", api=True).json()
        return self._releases[key]

    def _asset(self, name, tag=None) -> bytes:
        """A release asset: through the API (token), else its public download address."""
        if self.token:
            assets = {a.get("name"): a for a in self._release(tag).get("assets") or []}
            if name not in assets:
                raise StoreError("store.err.missing", name)
            return self._get(assets[name]["url"], binary=True).content
        path = f"download/{tag}" if tag else "latest/download"
        return self._get(f"{self.WEB}/{self.repo}/releases/{path}/{name}").content

    def _load_index(self):
        try:
            return json.loads(self._asset(INDEX).decode("utf-8"))
        except ValueError as exc:
            raise StoreError("store.err.index", str(exc))

    def archive(self, app_id, version):
        """The archive's URL must be an asset of this repository's releases (or a bare asset name, attached to the
        release of the index)."""
        url = str(self._entry(app_id, version).get("url", ""))
        prefix = f"{self.WEB}/{self.repo}/releases/download/"
        if url.startswith(prefix):
            tag, _, name = url[len(prefix):].partition("/")
        elif "/" not in url and url:
            tag, name = str(self.index().get("tag") or ""), url
        else:
            raise StoreError("store.err.archive", f"archive outside the repository's releases: {url}")
        if not tag or not name or "/" in name:
            raise StoreError("store.err.archive", url)
        return self._asset(name, tag)


def reader_for(core, kind: str, address: str, token: str = ""):
    """A registry reader from its kind and address (``StoreError("store.err.address")`` when the address is wrong)."""
    if kind == "local":
        if not (address or "").strip():
            raise StoreError("store.err.address", "")
        return LocalRegistry(address.strip())
    if kind == "forgejo":
        url, owner = split_forgejo(address)
        return ForgejoRegistry(core, url, owner, token)
    if kind == "github":
        return GitHubRegistry(core, address, token)
    raise StoreError("store.err.address", kind)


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
        from .registries import Registries
        self.core = core
        self.registries = Registries(core)
        self.lock = threading.Lock()
        self._listing = None                 # (time, {source: {app_id: [versions]}}, {source: reader}, {source: error})
        self._manifests: dict[tuple, dict] = {}
        self._news: dict[tuple, list] = {}           # installed app's news, by (id, version, code folder)
        self._cards: list[dict] = []

    # --- Registries --------------------------------------------------------------------------------------------------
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
                self._install_from(reg, entry["id"], entry["version"], None, BUNDLED)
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
        self._listing = None

    # --- Catalogue ---------------------------------------------------------------------------------------------
    def listing(self, refresh=False):
        """``({source: {app_id: [versions]}}, {source: reader}, {source: StoreError})`` for every registry and the
        bundled archives. A registry that fails is left out (its error is kept); the others are listed."""
        if not refresh and self._listing is not None and time.time() - self._listing[0] < self.CACHE_SECONDS:
            return self._listing[1:]
        listing, readers, errors = {}, {}, {}
        for desc in self.registries.all():
            try:
                reader = self.registries.reader(desc["id"])
                listing[desc["id"]] = {k: v for k, v in reader.packages().items() if manifest_mod.ID.match(k)}
                readers[desc["id"]] = reader
            except StoreError as exc:
                errors[desc["id"]] = exc
            except Exception as exc:                       # a broken registry never takes the store down
                log.warning("registry %s: %s", desc["id"], exc)
                errors[desc["id"]] = StoreError("store.err.unreachable", str(exc))
        bundled = self.bundled_registry()
        if bundled is not None:
            try:
                listing[BUNDLED] = {k: v for k, v in bundled.packages().items() if manifest_mod.ID.match(k)}
                readers[BUNDLED] = bundled
            except StoreError as exc:
                errors[BUNDLED] = exc
        self._listing = (time.time(), listing, readers, errors)
        return listing, readers, errors

    def _manifest(self, registry, app_id, version):
        key = (registry.kind, registry.address, app_id, version)
        if key not in self._manifests:
            self._manifests[key] = registry.manifest(app_id, version)
        return self._manifests[key]

    @staticmethod
    def family(source) -> tuple:
        """Sources that make one card: the official registry and the image (first-party), else a registry and the
        image (an app installed from a registry also gets the bundled copy, as before 0.6.0)."""
        if source in FIRST_PARTY:
            return (OFFICIAL, BUNDLED)
        if source and source.startswith("registry:"):
            return (source, BUNDLED)
        return (BUNDLED,)

    def _plan(self, listing, installed) -> list[dict]:
        """The store's cards, before reading manifests: ``{"id", "source", "members", "conflict"}``. An installed app
        has one card for its own source; the same id in another registry is a "same id, other source" card."""
        order = [d["id"] for d in self.registries.all()] + [BUNDLED]
        ids = sorted({a for src in listing.values() for a in src} | set(installed))
        plan = []
        for app_id in ids:
            having = [s for s in order if app_id in listing.get(s, {})]
            row = installed.get(app_id)
            if row and row["state"] != "removed":
                members = self.family(row["source"])
                plan.append({"id": app_id, "source": row["source"], "members": members, "conflict": False})
                plan += [{"id": app_id, "source": s, "members": (s,), "conflict": True}
                         for s in having if s not in members and s != BUNDLED]
                continue
            cards = []
            if OFFICIAL in having or BUNDLED in having:
                cards.append({"id": app_id, "source": OFFICIAL if OFFICIAL in having else BUNDLED,
                              "members": (OFFICIAL, BUNDLED), "conflict": False})
            cards += [{"id": app_id, "source": s, "members": (s,), "conflict": False} for s in having if s not in FIRST_PARTY]
            if not cards:                                   # removed, and in no registry any more
                cards.append({"id": app_id, "source": row["source"] if row else "", "members": (), "conflict": False})
            plan += cards
        return plan

    def _resolve(self, card, listing, readers) -> dict:
        """Versions of a card (newest first, ``{version: source}``: the bundled archive wins on a tie) and the
        manifest of its newest compatible version."""
        by_version = {}
        for s in card["members"]:
            if s != BUNDLED:
                for v in listing.get(s, {}).get(card["id"], []):
                    by_version[v] = s
        if BUNDLED in card["members"]:
            for v in listing.get(BUNDLED, {}).get(card["id"], []):
                by_version[v] = BUNDLED
        versions = sorted(by_version, key=_version_key, reverse=True)
        latest = None
        for v in versions:
            try:
                meta = self._manifest(readers[by_version[v]], card["id"], v)
                m = manifest_mod.parse({k: meta[k] for k in meta if k not in ("sha256", "data_schema", "news")})
            except (StoreError, manifest_mod.ManifestError, KeyError, ValueError, TypeError, httpx.HTTPError) as exc:
                log.warning("store: %s %s ignored: %s", card["id"], v, exc)
                continue
            if m.id != card["id"]:
                continue
            if m.compatible():
                latest = {**m.to_dict(), "data_schema": meta.get("data_schema", 0),
                          "bundled": by_version[v] == BUNDLED, "news": news_mod.clean(meta.get("news"))}
                break
        return {**card, "versions": versions, "latest": latest, "sources": by_version}

    def cards(self, refresh=False) -> tuple[list[dict], dict]:
        listing, readers, errors = self.listing(refresh)
        installed = self.installed()
        cards = [self._resolve(c, listing, readers) for c in self._plan(listing, installed)]
        self._cards = cards
        return cards, errors

    def catalogue(self, refresh=False) -> dict:
        """``{app_id: card}`` for the main card of each app (its own source when installed): ``versions`` newest
        first, ``latest`` the manifest of the newest compatible version, ``sources`` ``{version: source}``."""
        out = {}
        for card in self.cards(refresh)[0]:
            if not card["conflict"]:
                out.setdefault(card["id"], card)
        return out

    def cached(self) -> dict:
        """The main cards already in memory, ``{app_id: card}`` (never calls a registry)."""
        out = {}
        for card in self._cards:
            if not card["conflict"]:
                out.setdefault(card["id"], card)
        return out

    def known_colours(self) -> dict:
        colours = {}
        for card in self._cards:
            if card.get("latest"):
                colours.setdefault(card["id"], card["latest"].get("color", "#D97757"))
        return colours

    def installed(self) -> dict:
        with self.core.db.tx() as conn:
            rows = all_(conn, "SELECT * FROM apps ORDER BY id")
        for r in rows:
            r["manifest"] = json.loads(r["manifest"] or "{}")
        return {r["id"]: r for r in rows}

    def installed_news(self, app_id, version=None) -> list[dict]:
        """The user-facing news of the installed version of ``app_id`` (all its history, newest first): its news.toml,
        else the news published with that same version (an archive packaged before the app had a news.toml): its own
        source first, then the image, then the other registries."""
        loaded = self.core.host.loaded.get(app_id)
        if loaded is None:
            return []
        version = version or loaded.manifest.version
        key = (app_id, version, str(loaded.path))
        if key in self._news:
            return self._news[key]
        releases = news_mod.safe_load(loaded.path)
        if not releases:
            source = (self.installed().get(app_id) or {}).get("source", "")
            try:
                _, readers, _ = self.listing()
            except Exception:
                readers = {}
            order = [s for s in (source, BUNDLED) if s in readers] + [s for s in readers if s not in (source, BUNDLED)]
            for s in order:
                try:
                    releases = news_mod.clean(self._manifest(readers[s], app_id, version).get("news"))
                except (StoreError, ValueError, OSError, httpx.HTTPError):
                    releases = []
                if releases:
                    break
        self._news[key] = news_mod.between(releases, None, version)
        return self._news[key]

    def history(self, app_id, limit=10):
        with self.core.db.tx() as conn:
            return all_(conn, "SELECT * FROM app_events WHERE app_id = ? ORDER BY id DESC LIMIT ?", app_id, limit)

    def source_info(self, source) -> dict:
        """What the store shows about a source: ``{"id", "kind", "address", "official"}``."""
        if source == BUNDLED:
            return {"id": BUNDLED, "kind": "bundled", "address": "", "official": False}
        if source == FOLDER:
            return {"id": FOLDER, "kind": "folder", "address": "", "official": False}
        desc = self.registries.get(source) if source else None
        if desc is None:
            return {"id": source, "kind": "unknown", "address": "", "official": False}
        return {"id": source, "kind": desc["kind"], "address": desc["address"], "official": desc["official"]}

    def entries(self, lang, refresh=False):
        """What the store page shows: one card per app and source (installed apps merged in), and the errors of
        the registries that could not be read (``{source: StoreError}``)."""
        try:
            cards, errors = self.cards(refresh)
        except StoreError as exc:
            cards, errors = [], {"": exc}
        installed = self.installed()
        out = []
        for card in cards:
            app_id = card["id"]
            row = installed.get(app_id)
            mine = not card["conflict"]
            m = (row["manifest"] if mine and row and row["state"] != "removed" else None) or card.get("latest") \
                or (row or {}).get("manifest") or {}
            latest = (card.get("latest") or {}).get("version")
            current = row["version"] if mine and row and row["state"] != "removed" else None
            can_update = bool(current and latest and _version_key(latest) > _version_key(current))
            releases = (card.get("latest") or {}).get("news") or []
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
                "installed": current, "state": (row["state"] if row else None) if mine else None,
                "error": row["error"] if row and mine else "",
                "previous": row["previous_version"] if mine and row and row["state"] != "removed" else None,
                "latest": latest, "versions": card["versions"],
                "bundled": bool((card.get("latest") or {}).get("bundled")),
                "can_update": can_update,
                "has_data": mine and self.core.host.db_path(app_id).exists(),
                "news": news_mod.localised(news, lang),
                "source": self.source_info(card["source"]),
                "conflict": card["conflict"],          # same id as an installed app from another source
            })
        return out, errors

    # --- Life cycle --------------------------------------------------------------------------------------------
    def _log(self, conn, app_id, kind, from_v="", to_v="", detail="", actor=None):
        conn.execute("INSERT INTO app_events(app_id, kind, from_version, to_version, detail, username, created_at) "
                     "VALUES (?,?,?,?,?,?,?)", (app_id, kind, from_v or "", to_v or "", detail[:500],
                                                (actor or {}).get("username", ""), time.time()))

    def _choose(self, app_id, version, source):
        """(reader, version, source of that version, source to record) for an install from the store."""
        cards = [c for c in self.cards(refresh=True)[0] if c["id"] == app_id]
        if source:
            card = next((c for c in cards if source in c["members"] or c["source"] == source), None)
        else:
            card = next((c for c in cards if not c["conflict"]), None)
        if card is None:
            raise StoreError("store.err.no_version", app_id)
        if card["conflict"]:
            raise StoreError("store.err.other_source", app_id)
        if version is None:
            if not card.get("latest"):
                raise StoreError("store.err.no_version", app_id)
            version = card["latest"]["version"]
        origin = card["sources"].get(version)
        if origin is None:
            raise StoreError("store.err.no_version", f"{app_id} {version}")
        _, readers, _ = self.listing()
        reader = readers.get(origin)
        if reader is None:
            raise StoreError("store.err.unreachable", origin)
        row = self.installed().get(app_id)
        record = origin
        if row and row["state"] != "removed" and origin == BUNDLED and row["source"].startswith("registry:"):
            record = row["source"]                   # an update from the bundled copy keeps the app's registry
        return reader, version, record

    def _fetch(self, registry, app_id, version):
        data = registry.archive(app_id, version)
        want = registry.sha256(app_id, version)
        if not SHA.match(want or ""):
            raise StoreError("store.err.checksum", "no valid SHA-256 published")
        got = hashlib.sha256(data).hexdigest()
        if got != want:
            raise StoreError("store.err.checksum", f"expected {want[:12]}…, got {got[:12]}…")
        return data

    def install(self, app_id, version=None, actor=None, source=None) -> dict:
        """Install or update ``app_id`` (latest compatible version when ``version`` is None) from ``source`` (a
        registry id; by default the installed app's own source, else the first registry that has it). An app with
        the same id from another source is refused: it has to be uninstalled first."""
        reader, version, record = self._choose(app_id, version, source)
        return self._install_from(reader, app_id, version, actor, record)

    def _install_from(self, registry, app_id, version, actor, source) -> dict:
        with self.lock:
            data = self._fetch(registry, app_id, version)
            tmp = Path(tempfile.mkdtemp(prefix=f".{app_id}-{version}-", dir=self.core.config.apps_dir))
            try:
                safe_extract(data, tmp)
                return self._install_folder(app_id, version, tmp, actor, source)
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
                return self._install_folder(m.id, m.version, tmp, actor, FOLDER)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)

    def _install_folder(self, app_id, version, tmp: Path, actor, source):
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
                conn.execute("INSERT INTO apps(id, version, previous_version, rollback_backup, state, error, manifest, installed_at, "
                             "updated_at, source) VALUES (?,?,?,?,?,?,?,?,?,?)",
                             (app_id, version, None, None, "active", "", json.dumps(m.to_dict()), now, now, source))
                kind = "installed"
            elif current == version:             # same version again after a failed load: repair, keep the rollback
                conn.execute("UPDATE apps SET state = 'active', error = '', manifest = ?, updated_at = ?, source = ? WHERE id = ?",
                             (json.dumps(m.to_dict()), now, source, app_id))
                kind = "repaired"
            elif current is None:
                conn.execute("UPDATE apps SET version = ?, previous_version = NULL, rollback_backup = NULL, state = 'active', "
                             "error = '', manifest = ?, installed_at = ?, updated_at = ?, source = ? WHERE id = ?",
                             (version, json.dumps(m.to_dict()), now, now, source, app_id))
                kind = "reinstalled"
            else:
                conn.execute("UPDATE apps SET version = ?, previous_version = ?, rollback_backup = ?, state = 'active', error = '', "
                             "manifest = ?, updated_at = ?, source = ? WHERE id = ?",
                             (version, current, result["backup"], json.dumps(m.to_dict()), now, source, app_id))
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
