"""Loading apps into the running core, routing to them, and calling what they provide.

- An installed app lives in ``/data/apps/<id>/<version>/``. It is imported under a versioned module name
  (``oustal_apps.<id>__<x_y_z>``) so that two versions never share module state, and each app gets its own FastAPI
  sub-application built from its router.
- ``/apps/<id>/…`` is routed by :meth:`AppHost.dispatch` (an ASGI step in front of the core) to the sub-application of
  the active version. Switching version replaces one entry of ``self.loaded``: no restart, other apps untouched.
- Before a request reaches an app the host checks the session and, for anything but GET/HEAD/OPTIONS, the CSRF token.
- The core calls an app's ``today`` / ``search`` / ``badge`` / ``reminders`` / AI actions through :meth:`context`, each
  call isolated: an app that fails loses its card, not the page.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import logging
import sqlite3
import sys
import threading
import time
import types
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, quote

from fastapi import FastAPI
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.staticfiles import StaticFiles

import oustal_sdk
from oustal_sdk import AppContext, AppSpec, User
from oustal_sdk import migrations

from .. import accounts, i18n, notify, security
from ..db import all_, one
from . import manifest as manifest_mod

log = logging.getLogger("oustal.apps")
PACKAGE_ROOT = "oustal_apps"


@dataclass
class LoadedApp:
    manifest: manifest_mod.Manifest
    path: Path
    module_name: str
    spec: AppSpec
    asgi: FastAPI | None
    catalogues: dict = field(default_factory=dict)
    static: StaticFiles | None = None
    public: FastAPI | None = None
    loaded_at: float = field(default_factory=time.time)

    @property
    def id(self):
        return self.manifest.id

    def info(self, lang):
        m = self.manifest
        return {"id": m.id, "version": m.version, "name": i18n.localized(m.name, lang),
                "tagline": i18n.localized(m.tagline, lang), "icon": m.icon, "color": m.color}


class AppLoadError(Exception):
    pass


def module_name_for(app_id, version, suffix=""):
    return f"{PACKAGE_ROOT}.{app_id}__{version.replace('.', '_')}{suffix}"


def _ensure_root_package():
    if PACKAGE_ROOT not in sys.modules:
        root = types.ModuleType(PACKAGE_ROOT)
        root.__path__ = []
        sys.modules[PACKAGE_ROOT] = root


def unload_module(name):
    for key in [k for k in sys.modules if k == name or k.startswith(name + ".")]:
        del sys.modules[key]


def import_app(path: Path, manifest: manifest_mod.Manifest, suffix="") -> tuple[str, AppSpec]:
    """Import the app package found in ``path`` under a versioned name and return its AppSpec."""
    _ensure_root_package()
    name = module_name_for(manifest.id, manifest.version, suffix)
    unload_module(name)
    pkg_dir = Path(path) / manifest.package
    spec = importlib.util.spec_from_file_location(name, pkg_dir / "__init__.py", submodule_search_locations=[str(pkg_dir)])
    if spec is None or spec.loader is None:
        raise AppLoadError("cannot import the app package")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
        app_spec = getattr(module, manifest.attribute, None)
        if not isinstance(app_spec, AppSpec):
            raise AppLoadError(f"{manifest.entrypoint} is not an oustal_sdk.AppSpec")
    except AppLoadError:
        unload_module(name)
        raise
    except Exception as exc:
        unload_module(name)
        raise AppLoadError(f"import failed: {type(exc).__name__}: {exc}") from exc
    return name, app_spec


def build_asgi(app_spec: AppSpec) -> FastAPI | None:
    if app_spec.router is None:
        return None
    sub = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    sub.include_router(app_spec.router)
    return sub


def build_public(app_spec: AppSpec) -> FastAPI | None:
    """The routes an app serves without sign-in (core API 1.4), mounted under /apps/<id>/public."""
    router = getattr(app_spec, "public_router", None)
    if router is None:
        return None
    sub = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    sub.include_router(router)
    return sub


def check_libraries(names):
    """Every library the manifest names (import names) must be importable from the core image (core API 1.4)."""
    missing = [n for n in names if importlib.util.find_spec(n) is None]
    if missing:
        raise AppLoadError("needs " + ", ".join(missing) + ", which this core image does not provide")


class CoreAppContext(AppContext):
    """The core's implementation of :class:`oustal_sdk.AppContext`."""

    def __init__(self, host: "AppHost", loaded: LoadedApp, user: dict | None, request=None):
        self._host, self._loaded, self._user_row = host, loaded, user
        self.app_id = loaded.manifest.id
        self.app_version = loaded.manifest.version
        self.request = request
        lang = i18n.pick(user, request.headers.get("accept-language", "") if request is not None else "",
                         host.core.config.default_lang)
        self.lang = lang
        self.user = (User(id=user["id"], username=user["username"], name=user["name"], lang=lang, role=user["role"])
                     if user else None)
        self._translator = i18n.Translator(lang, loaded.catalogues)
        self._db = None
        self._children = []

    @property
    def db(self) -> sqlite3.Connection:
        if self._db is None:
            self._db = sqlite3.connect(str(self._host.db_path(self.app_id)), timeout=10, check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.execute("PRAGMA foreign_keys=ON")
        return self._db

    def close(self):
        for child in self._children:
            child.close()
        self._children = []
        if self._db is not None:
            self._db.close()
            self._db = None

    def now(self):
        from ..web import user_tz
        return datetime.now(user_tz(self._user_row))

    def t(self, key, **kw):
        return self._translator(key, **kw)

    def url(self, path="/"):
        return f"/apps/{self.app_id}" + (path if path.startswith("/") else "/" + path)

    def render(self, template, status_code=200, **variables):
        if self.request is None:
            raise RuntimeError("render() needs a request")
        from .. import web
        core = self._host.core
        info = self._loaded.info(self.lang)
        spec = self._loaded.spec
        return web.render(core, self.request, f"@{self.app_id}/{template}", self._user_row, status=status_code,
                          t=self._translator, app=info, app_spec=spec, app_base=f"/apps/{self.app_id}",
                          active="app:" + self.app_id, **variables)

    def notify(self, title, body="", link="", user_id=None):
        target = user_id if user_id is not None else (self.user.id if self.user else None)
        if target is None:
            raise ValueError("no user to notify")
        if link and link.startswith("/") and not link.startswith("/apps/"):
            link = self.url(link)
        notify.notify(self._host.core, target, title, body, link, app_id=self.app_id)

    def _state_user(self, shared):
        if shared:
            return 0
        if not self.user:
            raise ValueError("per-user state needs a user")
        return self.user.id

    def get_state(self, key, default=None, shared=False):
        with self._host.core.db.tx() as conn:
            row = one(conn, "SELECT value FROM app_state WHERE app_id = ? AND user_id = ? AND key = ?",
                      self.app_id, self._state_user(shared), key)
        return json.loads(row["value"]) if row else default

    def set_state(self, key, value, shared=False):
        with self._host.core.db.tx() as conn:
            conn.execute("INSERT INTO app_state(app_id, user_id, key, value) VALUES (?,?,?,?) "
                         "ON CONFLICT(app_id, user_id, key) DO UPDATE SET value = excluded.value",
                         (self.app_id, self._state_user(shared), key, json.dumps(value)))

    def record_open(self, kind, entity_id, title, link="/", detail=""):
        if not self.user:
            raise ValueError("record_open needs a user")
        from .. import recents
        recents.record(self._host.core, self.user.id, self.app_id, kind, entity_id, title, _app_link(self.url("/").rstrip("/"), link), detail)

    def people(self, include_self=False):
        with self._host.core.db.tx() as conn:
            rows = all_(conn, "SELECT id, username, display_name FROM users WHERE active = 1 ORDER BY lower(COALESCE(NULLIF(display_name, ''), username)), id")
        me = self.user.id if self.user else None
        out = []
        for r in rows:
            if r["id"] == me and not include_self:
                continue
            name = (r["display_name"] or r["username"]).strip()
            words = [w for w in name.replace(".", " ").replace("_", " ").split() if w]
            initials = "".join(w[0] for w in words[:2]).upper() or name[:1].upper()
            out.append(oustal_sdk.Person(id=r["id"], username=r["username"], name=name, initials=initials))
        return out

    # --- Tags (core API 1.3) ------------------------------------------------------------------------------------------
    def _me(self):
        if not self.user:
            raise ValueError("tags need a user")
        return self.user.id

    def tags(self):
        from .. import tags
        with self._host.core.db.tx() as conn:
            return tags.list_for(conn, self._me())

    def tag_create(self, name, color=""):
        from .. import tags
        with self._host.core.db.tx() as conn:
            return tags.create(conn, self._me(), name, color)

    def tag_update(self, tag_id, name=None, color=None):
        from .. import tags
        with self._host.core.db.tx() as conn:
            return tags.update(conn, self._me(), int(tag_id), name, color)

    def tag_delete(self, tag_id):
        from .. import tags
        with self._host.core.db.tx() as conn:
            tags.delete(conn, self._me(), int(tag_id))

    # --- Other apps' actions (core API 1.3) -----------------------------------------------------------------------------
    def actions(self):
        if not self._user_row:
            return []
        return [tool["name"] for tool in self._host.ai_tools(self._user_row)]

    def call_action(self, name, **args):
        if not self._user_row:
            raise KeyError(name)
        return self._host.run_ai_action(self._user_row, name, args)

    # --- Core API 1.4 -----------------------------------------------------------------------------------------------------
    def _sealer(self):
        return security.Sealer(self._host.core.config.secret_key() + ":app:" + self.app_id)

    def seal(self, value):
        return self._sealer().seal(value or "")

    def unseal(self, value):
        return self._sealer().unseal(value or "")

    def public_url(self, path="/"):
        base = self._host.core.public_url(None)
        if not base and self.request is not None:
            u = self.request.url                     # the app's request: base_url would carry /apps/<id>
            base = f"{u.scheme}://{u.netloc}"
        return base + self.url(path)

    # --- Core API 1.5 -----------------------------------------------------------------------------------------------------
    def ai_available(self):
        return self._host.core.ai.ai_available()

    def ai(self, prompt, system="", max_tokens=400, timeout=90, background=False, images=None):
        from ..ai import queue as queue_mod
        from ..ai.service import AIUnavailable, check_images
        pictures = check_images(images)                    # ValueError: not JPEG / PNG, too many, too big
        try:
            return self._host.core.ai.complete(self._user_row, str(prompt), system=str(system or ""),
                                               max_tokens=int(max_tokens), timeout=float(timeout), label=f"app:{self.app_id}",
                                               priority=queue_mod.LOW if background else queue_mod.INTERACTIVE,
                                               images=pictures)
        except AIUnavailable as exc:
            raise oustal_sdk.AIError(str(exc)) from exc

    # --- Core API 1.12 ----------------------------------------------------------------------------------------------------
    def files_dir(self):
        return self._host.files_dir(self.app_id)

    # --- Core API 1.7 -----------------------------------------------------------------------------------------------------
    def run_job(self, name):
        return self._host.kick_job(self.app_id, str(name))

    # --- Core API 1.8 -----------------------------------------------------------------------------------------------------
    def for_user(self, user_id):
        if self.user is not None:
            raise ValueError("for_user() is only for contexts without a user (jobs)")
        from .. import accounts
        try:
            uid = int(user_id)
        except (TypeError, ValueError):
            return None
        with self._host.core.db.tx() as conn:
            row = accounts.get(conn, uid)
        if not row or not row.get("active", 1):
            return None
        child = CoreAppContext(self._host, self._loaded, row)
        self._children.append(child)
        return child

    def check_csrf(self, token):
        return self.request is not None and security.csrf_ok(self.request.session, token)

    def csrf_token(self):
        return security.csrf_token(self.request.session) if self.request is not None else ""


class AppHost:
    def __init__(self, core):
        self.core = core
        self.loaded: dict[str, LoadedApp] = {}
        self.errors: dict[str, str] = {}
        self.lock = threading.RLock()
        self.css_version = "0"
        self.job_state: dict = {}          # (app, job) -> {"next": monotonic time, "running": bool, "last_error": str}

    # --- Paths -----------------------------------------------------------------------------------------------------
    def code_dir(self, app_id, version) -> Path:
        return self.core.config.apps_dir / app_id / version

    def db_path(self, app_id) -> Path:
        return self.core.config.app_data_dir / f"{app_id}.sqlite"

    def files_dir(self, app_id) -> Path:
        """The app's folder for files kept on disk (core API 1.12), next to its database."""
        if not manifest_mod.ID.match(app_id or ""):
            raise ValueError("bad app id")
        folder = self.core.config.app_data_dir / app_id / "files"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    # --- Loading ---------------------------------------------------------------------------------------------------
    def prepare(self, path: Path, expected_id=None, expected_version=None, suffix="") -> LoadedApp:
        """Validate and import an app folder without activating it (used for the smoke test and the real load)."""
        m = manifest_mod.load(path)
        if expected_id and m.id != expected_id:
            raise manifest_mod.ManifestError(f"the archive holds app {m.id}, not {expected_id}")
        if expected_version and m.version != expected_version:
            raise manifest_mod.ManifestError(f"the archive holds version {m.version}, not {expected_version}")
        if not m.compatible():
            raise manifest_mod.ManifestError(
                f"needs core API {m.core_api}, this core provides {oustal_sdk.API_VERSION}")
        migrations.discover(path / "migrations")          # names checked before anything runs
        check_libraries(m.libraries)
        name, spec = import_app(path, m, suffix)
        try:
            catalogues = i18n.load_catalogues(path / "locales")
            asgi = build_asgi(spec)
            public = build_public(spec)
        except Exception as exc:
            unload_module(name)
            raise AppLoadError(f"setup failed: {exc}") from exc
        static = StaticFiles(directory=str(path / "static")) if (path / "static").is_dir() else None
        return LoadedApp(manifest=m, path=path, module_name=name, spec=spec, asgi=asgi, catalogues=catalogues, static=static,
                         public=public)

    def activate(self, loaded: LoadedApp):
        """Make ``loaded`` the version served from now on (atomic swap of one dictionary entry)."""
        with self.lock:
            old = self.loaded.get(loaded.id)
            self.loaded[loaded.id] = loaded
            self.errors.pop(loaded.id, None)
            if old is not None and old.module_name != loaded.module_name:
                unload_module(old.module_name)
            self._refresh_css()

    def deactivate(self, app_id):
        with self.lock:
            old = self.loaded.pop(app_id, None)
            if old is not None:
                unload_module(old.module_name)
            self._refresh_css()

    def load_all(self):
        """At start: load every active app, bringing its database up to date (with a backup first)."""
        with self.core.db.tx() as conn:
            rows = all_(conn, "SELECT * FROM apps WHERE state != 'removed'")
        for row in rows:
            try:
                path = self.code_dir(row["id"], row["version"])
                loaded = self.prepare(path, row["id"], row["version"])
                migrations.apply(self.db_path(row["id"]), path / "migrations", self.core.config.backups_dir,
                                 label=f"{row['id']}-{row['version']}")
                self.activate(loaded)
                if row["state"] == "error":
                    self._set_state(row["id"], "active", "")
            except Exception as exc:
                log.error("app %s %s failed to load: %s", row["id"], row["version"], exc)
                self.errors[row["id"]] = str(exc)
                self._set_state(row["id"], "error", str(exc))
        self._refresh_css()

    def _set_state(self, app_id, state, error):
        with self.core.db.tx() as conn:
            conn.execute("UPDATE apps SET state = ?, error = ? WHERE id = ?", (state, error[:500], app_id))

    def _refresh_css(self):
        self.css_version = hashlib.sha256(self.colour_css().encode()).hexdigest()[:10]

    def colour_css(self) -> str:
        """Per-app colours as a stylesheet (the CSP forbids inline styles): loaded apps, installed or removed apps
        known to the core, and apps seen in the store catalogue."""
        colours = {}
        store = getattr(self.core, "store", None)
        if store is not None:
            colours.update(store.known_colours())
        with self.core.db.tx() as conn:
            for row in all_(conn, "SELECT id, manifest FROM apps"):
                colours[row["id"]] = json.loads(row["manifest"] or "{}").get("color", "#D97757")
        for app_id, loaded in self.loaded.items():
            colours[app_id] = loaded.manifest.color
        rules = [f".app-c-{app_id}{{--app-color:{colour}}}" for app_id, colour in sorted(colours.items())
                 if manifest_mod.ID.match(app_id) and manifest_mod.COLOR.match(colour)]
        return "\n".join(rules) + "\n"

    # --- Context for the core's calls ------------------------------------------------------------------------------
    @contextmanager
    def context(self, app_id, user, request=None):
        loaded = self.loaded[app_id]
        ctx = CoreAppContext(self, loaded, user, request)
        try:
            yield ctx
        finally:
            ctx.close()

    def _call(self, app_id, user, what, fn, *args, default=None):
        started = time.monotonic()
        try:
            with self.context(app_id, user) as ctx:
                return fn(ctx, *args)
        except Exception as exc:
            log.warning("app %s: %s failed: %s", app_id, what, exc)
            return default
        finally:
            spent = time.monotonic() - started
            if spent > 1.0:
                log.warning("app %s: %s took %.1fs", app_id, what, spent)

    # --- Apps of a person (grid order, pins) -------------------------------------------------------------------------
    def user_apps(self, conn, user):
        """Apps on the person's Apps page, in their order, with manifest info (loaded or not)."""
        rows = all_(conn, "SELECT ua.*, a.manifest, a.state, a.version FROM user_apps ua JOIN apps a ON a.id = ua.app_id "
                          "WHERE ua.user_id = ? AND a.state != 'removed' ORDER BY ua.position, ua.app_id", user["id"])
        lang = i18n.pick(user, "", self.core.config.default_lang)
        out = []
        for r in rows:
            m = json.loads(r["manifest"] or "{}")
            out.append({"id": r["app_id"], "name": i18n.localized(m.get("name"), lang), "tagline": i18n.localized(m.get("tagline"), lang),
                        "icon": m.get("icon", "layout-grid"), "color": m.get("color", "#D97757"), "pinned": bool(r["pinned"]),
                        "pin_position": r["pin_position"], "position": r["position"], "loaded": r["app_id"] in self.loaded,
                        "state": r["state"], "version": r["version"]})
        return out

    def pinned_for(self, conn, user):
        return sorted([a for a in self.user_apps(conn, user) if a["pinned"]], key=lambda a: (a["pin_position"], a["id"]))

    def user_app_ids(self, user):
        with self.core.db.tx() as conn:
            return [r["app_id"] for r in all_(conn, "SELECT app_id FROM user_apps WHERE user_id = ? ORDER BY position", user["id"])
                    if r["app_id"] in self.loaded]

    # --- What apps provide to the core ---------------------------------------------------------------------------
    def translator(self, app_id, user):
        loaded = self.loaded[app_id]
        return i18n.Translator(i18n.pick(user, "", self.core.config.default_lang), loaded.catalogues)

    def today_sections(self, user):
        """The Today cards the person's apps can show (for Customise and the grid order), in default order."""
        out = []
        for position, app_id in enumerate(self.user_app_ids(user)):
            loaded = self.loaded.get(app_id)
            if loaded is None or loaded.spec.today is None:
                continue
            t = self.translator(app_id, user)
            declared = loaded.spec.today_sections or [oustal_sdk.TodaySection(app_id, "", 500)]
            for i, section in enumerate(declared):
                key = section_key(app_id, section.key)
                if key is None:
                    continue
                label = t(section.label) if section.label else loaded.info(t.lang)["name"]
                out.append({"key": key, "app": app_id, "label": label, "order": section.order, "pos": (position, i)})
        out.sort(key=lambda s: (s["order"], s["pos"]))
        return out

    def today_cards(self, user):
        """Cards of the person's apps, each tagged with its section key (``app`` or ``app.section``)."""
        cards = []
        lang = i18n.pick(user, "", self.core.config.default_lang)
        for app_id in self.user_app_ids(user):
            loaded = self.loaded.get(app_id)
            if loaded is None or loaded.spec.today is None:
                continue
            got = self._call(app_id, user, "today", lambda ctx: loaded.spec.today(ctx))
            if got is None:
                continue
            declared = loaded.spec.today_sections or [oustal_sdk.TodaySection(app_id, "", 500)]
            keys = [section_key(app_id, d.key) for d in declared]
            base = f"/apps/{app_id}"
            for card in (got if isinstance(got, (list, tuple)) else [got]):
                if not isinstance(card, oustal_sdk.TodayCard):
                    continue
                key = section_key(app_id, card.key) if card.key else keys[0]
                if key not in keys:
                    log.warning("app %s: today card for an undeclared section %r", app_id, card.key)
                    continue
                cards.append({
                    "key": key, "app": loaded.info(lang), "title": card.title, "icon": card.icon or loaded.manifest.icon,
                    "link": _app_link(base, card.link), "link_label": card.link_label, "count": card.count,
                    "level": card.level, "empty": card.empty, "more": max(0, int(card.more or 0)),
                    "lines": [{"text": line.text, "detail": line.detail, "done": bool(line.done),
                               "level": line.level if line.level in ("danger", "warn") else "",
                               "link": _app_link(base, line.link) if line.link else "",
                               "check": _app_link(base, line.check) if line.check and not line.check.startswith("http") else ""}
                              for line in card.lines],
                })
        return cards

    def days(self, user):
        """``[(app_id, Day)]``: what each app adds to the head of Today and to the morning summary."""
        out = []
        for app_id in self.user_app_ids(user):
            loaded = self.loaded.get(app_id)
            if loaded is None or loaded.spec.day is None:
                continue
            day = self._call(app_id, user, "day", lambda ctx: loaded.spec.day(ctx))
            if isinstance(day, oustal_sdk.Day):
                out.append((app_id, day))
        return out

    def attention(self, user):
        """``[(app_id, Attention)]`` from every app of the person (the core adds its own rules in ``oustal.today``)."""
        out = []
        for app_id in self.user_app_ids(user):
            loaded = self.loaded.get(app_id)
            if loaded is None or loaded.spec.attention is None:
                continue
            for item in self._call(app_id, user, "attention", lambda ctx: loaded.spec.attention(ctx), default=[]) or []:
                if isinstance(item, oustal_sdk.Attention):
                    out.append((app_id, item))
        return out

    def account_entries(self, user):
        """``[(app_id, app name, AccountEntry)]``: the connected services of the person's apps (core API 1.6), for the
        account page. An app that raises loses its entries, never the page."""
        out = []
        lang = i18n.pick(user, "", self.core.config.default_lang)
        for app_id in self.user_app_ids(user):
            loaded = self.loaded.get(app_id)
            if loaded is None or getattr(loaded.spec, "account", None) is None:
                continue
            for item in self._call(app_id, user, "account", lambda ctx: loaded.spec.account(ctx), default=[]) or []:
                if isinstance(item, oustal_sdk.AccountEntry):
                    item.link = _app_link(f"/apps/{app_id}", item.link or "/")
                    out.append((app_id, loaded.info(lang)["name"], item))
        return out

    def commands(self, user):
        """``[(app_id, Command)]`` of the person's apps, in their order."""
        out = []
        for app_id in self.user_app_ids(user):
            loaded = self.loaded.get(app_id)
            if loaded is None:
                continue
            for command in loaded.spec.commands:
                if isinstance(command, oustal_sdk.Command) and manifest_mod.ID.match(command.name):
                    out.append((app_id, command))
        return out

    def call(self, app_id, user, what, fn, default=None):
        """Run ``fn(ctx)`` for an app of the person, isolated (an error gives ``default``)."""
        return self._call(app_id, user, what, fn, default=default)

    def resolve_recent(self, user, app_id, kind, entity_id):
        """``("ok", RecentItem)``, ``("gone", None)`` or ``("keep", None)`` (no resolver, or it failed this time)."""
        loaded = self.loaded.get(app_id)
        if loaded is None or app_id not in self.user_app_ids(user):
            return "hidden", None
        if loaded.spec.recent is None:
            return "keep", None
        failed = object()
        got = self._call(app_id, user, "recent", lambda ctx: loaded.spec.recent(ctx, kind, entity_id), default=failed)
        if got is failed:
            return "keep", None
        if isinstance(got, oustal_sdk.RecentItem):
            return "ok", got
        return "gone", None

    def search(self, user, query, limit=20):
        query = (query or "").strip()
        if not query:
            return []
        results = []
        lang = i18n.pick(user, "", self.core.config.default_lang)
        for app_id in self.user_app_ids(user):
            loaded = self.loaded.get(app_id)
            if loaded is None or loaded.spec.search is None:
                continue
            found = self._call(app_id, user, "search", lambda ctx: loaded.spec.search(ctx, query), default=[]) or []
            info = loaded.info(lang)
            for r in found[:limit]:
                results.append({"app": info["id"], "app_name": info["name"], "title": r.title, "detail": r.detail,
                                "link": _app_link(f"/apps/{app_id}", r.link), "icon": r.icon or info["icon"]})
        return results[:limit]

    def badges(self, user, app_ids):
        out = {}
        for app_id in app_ids:
            loaded = self.loaded.get(app_id)
            if loaded is None or loaded.spec.badge is None:
                continue
            value = self._call(app_id, user, "badge", lambda ctx: loaded.spec.badge(ctx))
            if isinstance(value, int) and value > 0:
                out[app_id] = value
        return out

    def reminders(self, user, start, end):
        out = []
        for app_id in self.user_app_ids(user):
            loaded = self.loaded.get(app_id)
            if loaded is None or loaded.spec.reminders is None:
                continue
            for r in self._call(app_id, user, "reminders", lambda ctx: loaded.spec.reminders(ctx, start, end), default=[]) or []:
                out.append((app_id, r))
        out.sort(key=lambda item: item[1].at)
        return out

    def next_reminder(self, user):
        """The reminder card of the sidebar: the next reminder of the coming 24 hours, or one due in the last hour."""
        now = datetime.now(timezone.utc)
        upcoming = self.reminders(user, now - timedelta(hours=1), now + timedelta(hours=24))
        if not upcoming:
            return None
        app_id, r = upcoming[0]
        return {"app": app_id, "title": r.title, "at": r.at, "late": r.at <= now,
                "when": r.at.astimezone(_tz(user)).strftime("%H:%M"), "link": _app_link(f"/apps/{app_id}", r.link)}

    def deliver_due_reminders(self, now=None):
        """Send each due reminder once (inbox + Telegram). Called every minute by the background loop."""
        now = now or datetime.now(timezone.utc)
        sent = 0
        with self.core.db.tx() as conn:
            users = [accounts.get(conn, r["id"]) for r in all_(conn, "SELECT id FROM users WHERE active = 1")]
        for user in users:
            for app_id, r in self.reminders(user, now - timedelta(hours=6), now):
                with self.core.db.tx() as conn:
                    done = conn.execute("SELECT 1 FROM reminders_sent WHERE app_id = ? AND user_id = ? AND key = ?",
                                        (app_id, user["id"], r.key)).fetchone()
                    if done:
                        continue
                    conn.execute("INSERT INTO reminders_sent(app_id, user_id, key, sent_at) VALUES (?,?,?,?)",
                                 (app_id, user["id"], r.key, time.time()))
                notify.notify(self.core, user["id"], r.title, r.body, _app_link(f"/apps/{app_id}", r.link), app_id=app_id)
                sent += 1
        return sent

    def run_jobs(self, now=None, wait=False):
        """Start the app jobs that are due (core API 1.4). Called every minute by the background loop. Each job runs in
        the core's worker pool with a context without user, never twice at once; ``wait=True`` (tests) runs them in
        this thread. Returns the names started."""
        now = time.monotonic() if now is None else now
        started = []
        for app_id, loaded in list(self.loaded.items()):
            for job in getattr(loaded.spec, "jobs", None) or []:
                if not isinstance(job, oustal_sdk.Job):
                    continue
                key = (app_id, job.name)
                with self.lock:
                    state = self.job_state.setdefault(key, {"next": 0.0, "running": False, "last_error": "", "runs": 0})
                    if state["running"] or now < state["next"]:
                        continue
                    state["running"] = True
                    state["next"] = now + max(1, int(job.every or 1)) * 60 - 5
                started.append(f"{app_id}.{job.name}")
                if wait or self.core.sync_notifications:
                    self._run_job(app_id, job, state)
                else:
                    self.core.executor.submit(self._run_job, app_id, job, state)
        return started

    def kick_job(self, app_id, name):
        """Start one job of an app now (core API 1.7 ``ctx.run_job``), in the worker pool (inline when notifications
        are synchronous, as in tests). Already running: it runs once more when the current run ends. The schedule of
        ``run_jobs`` is left as it is. Returns False for an unknown app or job."""
        loaded = self.loaded.get(app_id)
        job = next((j for j in (getattr(loaded.spec, "jobs", None) or []) if isinstance(j, oustal_sdk.Job) and j.name == name),
                   None) if loaded else None
        if job is None:
            return False
        with self.lock:
            state = self.job_state.setdefault((app_id, job.name), {"next": 0.0, "running": False, "last_error": "", "runs": 0})
            if state["running"]:
                state["again"] = True
                return True
            state["running"] = True
        if self.core.sync_notifications:
            self._run_job(app_id, job, state)
        else:
            self.core.executor.submit(self._run_job, app_id, job, state)
        return True

    def _run_job(self, app_id, job, state):
        while True:
            try:
                if app_id in self.loaded:
                    with self.context(app_id, None) as ctx:
                        job.run(ctx)
                    state["last_error"] = ""
            except Exception as exc:
                log.exception("app %s: job %s failed", app_id, job.name)
                state["last_error"] = f"{type(exc).__name__}: {exc}"[:300]
            finally:
                state["runs"] = state.get("runs", 0) + 1
            with self.lock:
                if state.pop("again", False) and app_id in self.loaded:
                    continue                       # asked again while it ran: once more, still never two at once
                state["running"] = False
                return

    def ai_tools(self, user):
        tools = []
        for app_id in self.user_app_ids(user):
            loaded = self.loaded.get(app_id)
            if loaded is None:
                continue
            for action in loaded.spec.ai_actions:
                tools.append({"name": f"{app_id}__{action.name}", "app": app_id, "description": action.description,
                              "parameters": action.parameters, "writes": action.writes,
                              "destructive": bool(getattr(action, "destructive", False)),
                              "undoable": getattr(action, "undo", None) is not None})
        return tools

    def _action(self, user, name):
        app_id, _, action_name = name.partition("__")
        if app_id not in self.user_app_ids(user):
            raise KeyError(name)
        loaded = self.loaded[app_id]
        action = next((a for a in loaded.spec.ai_actions if a.name == action_name), None)
        if action is None:
            raise KeyError(name)
        return app_id, action

    def undo_ai_action(self, user, name, args, result):
        """Take back one call of ``<app>__<action>`` (core API 1.5). Raises KeyError when it has no undo."""
        app_id, action = self._action(user, name)
        if getattr(action, "undo", None) is None:
            raise KeyError(name)
        with self.context(app_id, user) as ctx:
            return action.undo(ctx, dict(args or {}), result)

    def ai_context(self, user, app_id, path):
        """What the item shown at ``path`` is, for Ask AI (core API 1.5 ``ai_context``), or ""."""
        loaded = self.loaded.get(app_id)
        if loaded is None or app_id not in self.user_app_ids(user) or getattr(loaded.spec, "ai_context", None) is None:
            return ""
        got = self._call(app_id, user, "ai_context", lambda ctx: loaded.spec.ai_context(ctx, path), default="")
        return str(got or "")[:4000]

    def ai_prompts(self, user, app_id, path):
        """The app's suggestions for the Ask AI panel at ``path`` (core API 1.10 ``ai_prompts``): ``[{label, text,
        fill}]``, 6 at most, [] when the app has none (or fails)."""
        loaded = self.loaded.get(app_id)
        if loaded is None or app_id not in self.user_app_ids(user) or getattr(loaded.spec, "ai_prompts", None) is None:
            return []
        got = self._call(app_id, user, "ai_prompts", lambda ctx: loaded.spec.ai_prompts(ctx, path), default=[]) or []
        out = []
        for p in got if isinstance(got, (list, tuple)) else []:
            label = str(getattr(p, "label", "") or "").strip()[:120]
            if not label:
                continue
            fill = bool(getattr(p, "fill", False))
            raw = str(getattr(p, "text", "") or "")[:1000]
            text = (raw.lstrip() if fill else raw.strip()) or label          # a text to complete keeps its last space
            out.append({"label": label, "text": text, "fill": fill})
            if len(out) == 6:
                break
        return out

    def to_text(self, user, app_id):
        loaded = self.loaded.get(app_id)
        if loaded is None or app_id not in self.user_app_ids(user) or loaded.spec.to_text is None:
            return ""
        return str(self._call(app_id, user, "to_text", lambda ctx: loaded.spec.to_text(ctx), default="") or "")

    def run_ai_action(self, user, name, args):
        """Run ``<app>__<action>`` with arguments checked against its schema. Raises KeyError / ValueError."""
        app_id, action = self._action(user, name)
        args = validate_args(action.parameters, args)
        with self.context(app_id, user) as ctx:
            return action.run(ctx, **args)

    # --- HTTP routing ------------------------------------------------------------------------------------------------
    async def dispatch(self, scope, receive, send) -> bool:
        """Serve ``/apps/<id>/…`` for a loaded app. Returns False when the path is not an app's."""
        path = scope.get("path", "")
        if not path.startswith("/apps/"):
            return False
        app_id, _, rest = path[len("/apps/"):].partition("/")
        loaded = self.loaded.get(app_id)
        if loaded is None:
            return False
        rest = "/" + rest
        if rest.startswith("/static/"):
            return await self._static(loaded, rest, scope, receive, send)
        if rest.startswith("/public/") and loaded.public is not None:
            return await self._public(loaded, app_id, scope, receive, send)
        request = Request(scope, receive)
        from ..auth import current_user
        user = current_user(self.core, request)
        if user is None:
            with self.core.db.tx() as conn:
                empty = accounts.count(conn) == 0
            target = "/setup" if empty else "/auth/login?next=" + quote(path, safe="/")
            await RedirectResponse(target, status_code=303)(scope, receive, send)
            return True
        if user["must_change_password"]:
            await RedirectResponse("/account/password", status_code=303)(scope, receive, send)
            return True
        if path == f"/apps/{app_id}":
            await RedirectResponse(f"/apps/{app_id}/", status_code=307)(scope, receive, send)
            return True
        if loaded.asgi is None:
            await HTMLResponse("Not found", status_code=404)(scope, receive, send)
            return True
        body = b""
        if scope["method"] not in ("GET", "HEAD", "OPTIONS"):
            try:
                body = await _read_body(receive)
            except ValueError:
                await JSONResponse({"error": "too large"}, status_code=413)(scope, receive, send)
                return True
            token = request.headers.get("x-csrf-token") or await _form_token(scope, body)
            if not security.csrf_ok(request.session, token):
                await JSONResponse({"error": "csrf"}, status_code=403)(scope, receive, send)
                return True
        replay = _replay(body)
        sub_scope = dict(scope)
        sub_scope["root_path"] = scope.get("root_path", "") + f"/apps/{app_id}"
        sub_scope["oustal.context"] = lambda req: CoreAppContext(self, loaded, user, req)
        started = {"value": False}

        async def tracking_send(message):
            if message["type"] == "http.response.start":
                started["value"] = True
            await send(message)
        try:
            await loaded.asgi(sub_scope, replay, tracking_send)
        except Exception as exc:
            log.exception("app %s failed on %s", app_id, path)
            if not started["value"]:
                await HTMLResponse(f"The app {app_id} failed: {type(exc).__name__}", status_code=500)(scope, receive, send)
        return True

    async def _public(self, loaded, app_id, scope, receive, send):
        """Routes without sign-in (core API 1.4): no session, no CSRF; the context has no user."""
        sub_scope = dict(scope)
        sub_scope["root_path"] = scope.get("root_path", "") + f"/apps/{app_id}/public"
        sub_scope["path"] = scope["path"][len(f"/apps/{app_id}/public"):] or "/"
        sub_scope["oustal.context"] = lambda req: CoreAppContext(self, loaded, None, req)
        try:
            await loaded.public(sub_scope, receive, send)
        except Exception:
            log.exception("app %s failed on a public route", app_id)
            await HTMLResponse("Error", status_code=500)(scope, receive, send)
        return True

    async def _static(self, loaded, rest, scope, receive, send):
        # /static/<version>/<file>: the version in the path busts browser caches after an update.
        parts = rest.split("/", 3)
        if loaded.static is None or len(parts) < 4 or parts[2] != loaded.manifest.version:
            await HTMLResponse("Not found", status_code=404)(scope, receive, send)
            return True
        sub_scope = dict(scope)
        sub_scope["path"] = "/" + parts[3]
        sub_scope["root_path"] = ""
        await loaded.static(sub_scope, receive, send)
        return True


def section_key(app_id, key):
    """Key of a Today section: ``app`` for the app's own card, ``app.key`` for the others (None when invalid)."""
    if not key or key == app_id:
        return app_id
    return f"{app_id}.{key}" if manifest_mod.ID.match(key) else None


def _tz(user):
    from ..web import user_tz
    return user_tz(user)


def _app_link(base, link):
    link = security.safe_link(link or "/") if (link or "").startswith(("http", "mailto:", "tel:")) else (link or "/")
    if link.startswith(("http://", "https://", "mailto:", "tel:")):
        return link
    if link.startswith("/apps/"):
        return link
    if not link.startswith("/") or link.startswith("//"):
        link = "/" + link.lstrip("/")
    return base + link


async def _read_body(receive, limit=32 * 1024 * 1024):     # 32 MB since core API 1.12 (a 25 MB file)
    chunks, size = [], 0
    while True:
        message = await receive()
        if message["type"] == "http.disconnect":
            break
        chunk = message.get("body", b"")
        size += len(chunk)
        if size > limit:
            raise ValueError("request body too large")
        chunks.append(chunk)
        if not message.get("more_body"):
            break
    return b"".join(chunks)


def _replay(body):
    sent = {"done": False}

    async def receive():
        if not sent["done"]:
            sent["done"] = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}
    return receive


async def _form_token(scope, body):
    content_type = dict(scope.get("headers") or {}).get(b"content-type", b"").decode("latin-1")
    if content_type.startswith("application/x-www-form-urlencoded"):
        values = parse_qs(body.decode("utf-8", "replace")).get("_csrf")
        return values[0] if values else None
    if content_type.startswith("multipart/form-data"):
        request = Request(dict(scope), _replay(body))
        form = await request.form()
        try:
            value = form.get("_csrf")
            return value if isinstance(value, str) else None
        finally:
            await form.close()
    return None


TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}


def validate_args(schema, args):
    """Small JSON-schema check for AI action arguments: object, required keys, basic types, enums."""
    if not isinstance(args, dict):
        raise ValueError("arguments must be an object")
    props = (schema or {}).get("properties", {})
    for key in (schema or {}).get("required", []):
        if key not in args:
            raise ValueError(f"missing argument: {key}")
    clean = {}
    for key, value in args.items():
        if key not in props:
            raise ValueError(f"unknown argument: {key}")
        kind = props[key].get("type")
        expected = TYPES.get(kind)
        if expected and (not isinstance(value, expected) or (kind in ("integer", "number") and isinstance(value, bool))):
            raise ValueError(f"argument {key} must be {kind}")
        if "enum" in props[key] and value not in props[key]["enum"]:
            raise ValueError(f"argument {key} is not an allowed value")
        clean[key] = value
    return clean
