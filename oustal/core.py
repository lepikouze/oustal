"""The running core: configuration, database, secrets, templates and the app host, shared by every route.

One ``Core`` per application instance (``request.app.state.core``); tests build as many as they need, each with its
own data folder.
"""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor

from . import accounts, db as dbmod, i18n, settings as settings_mod, startup
from .config import Config
from .security import Sealer, Throttle

log = logging.getLogger("oustal")


class Core:
    _default_lang = None

    def __init__(self, config: Config):
        self.config = config
        startup.check_key(config)                      # refuses to start (StartupError) before anything is written
        self.sealer = Sealer(config.secret_key)
        startup.check_fingerprint(config, self.sealer, config.core_db)
        config.ensure_dirs()
        self.db = dbmod.Database(config.core_db)
        self.db.upgrade()
        startup.accept_key(self)
        self.started_at = time.time()
        self.login_throttle = Throttle(limit=8, window=900)
        # Outgoing HTTP (LLM server, Telegram, store, OIDC) goes through this transport when set: tests plug a mock.
        self.http_transport = None
        # Telegram messages are sent from a worker thread so that a slow network never delays a page.
        self.sync_notifications = False
        self.executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="oustal-bg")
        self.settings = settings_mod.Settings(self)
        from .appsys.host import AppHost       # late import: the host needs the templates set up by web
        from . import web
        self.templates = web.make_templates(self)
        self.host = AppHost(self)
        from .appsys.store import Store
        self.store = Store(self)
        from .ai.service import AIService
        self.ai = AIService(self)
        from .ai.aitasks import AITasks
        self.aitasks = AITasks(self)
        from . import whatsnew
        with self.db.tx() as conn:
            startup.migrate_language(self, conn)
            self.store.registries.migrate(conn)
            whatsnew.record_core_version(conn)    # before the first account: a fresh install is not an update
            accounts.bootstrap(conn, config.bootstrap_admin)
            self._default_lang = dbmod.get_setting(conn, startup.DEFAULT_LANG)
        from .ai import providers
        providers.migrate_legacy(self)

    @property
    def default_lang(self) -> str:
        """The instance's default language (Settings → General): for accounts without a choice, outside a request."""
        return self._default_lang if self._default_lang in i18n.LANGS else i18n.FALLBACK

    def set_default_lang(self, lang: str):
        if lang not in i18n.LANGS:
            raise ValueError(lang)
        with self.db.tx() as conn:
            dbmod.set_setting(conn, startup.DEFAULT_LANG, lang)
        self._default_lang = lang

    def http_kwargs(self, timeout=8):
        kw = {"timeout": timeout, "follow_redirects": False}
        if self.http_transport is not None:
            kw["transport"] = self.http_transport
        return kw

    def background(self, fn, *args):
        if self.sync_notifications:
            return fn(*args)
        return self.executor.submit(fn, *args)

    def public_url(self, request=None) -> str:
        url = self.config.public_url
        if not url:
            with self.db.tx() as conn:
                url = dbmod.get_setting(conn, "public_url", "") or ""
        if not url and request is not None:
            url = str(request.base_url)
        return url.rstrip("/")

    def close(self):
        self.executor.shutdown(wait=False, cancel_futures=True)
