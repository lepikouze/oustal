"""Configuration read from the environment once, at start. One variable is required: ``OUSTAL_SECRET_KEY``, the
master key (``openssl rand -hex 32``). It is never written to disk: the key that encrypts stored secrets is the key
itself, the key that signs sessions is derived from it (HKDF), and only a fingerprint is kept in the database, to
refuse a wrong key at start.

Everything an administrator changes at run time (default language, LLM server, OIDC, SMTP, app registries…) lives in
the database instead and is edited in Settings. A few older variables (``OUSTAL_LANG``, ``OUSTAL_STORE_*``) are still
read for existing and automated installs, see ``oustal.startup``.
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path

VERSION = "0.6.1"
MIN_KEY_LENGTH = 32
KEY_HELP = "Generate one with:  openssl rand -hex 32"


class StartupError(RuntimeError):
    """Oustal cannot start (missing or wrong key…): the message says what to do. Nothing has been changed."""


def _env(name, default=""):
    return os.environ.get(name, default)


@dataclass
class Config:
    data: Path
    secret_key: str = ""                 # OUSTAL_SECRET_KEY: the master key (required)
    public_url: str = ""                 # overrides the setting of the same name when set
    legacy_lang: str = ""                # OUSTAL_LANG (before 0.6.0): seeds the instance's default language once
    session_hours: float = 720
    bootstrap_admin: str = ""            # "username:password": creates the first admin without the setup page
    store_dir: str = ""                  # OUSTAL_STORE_DIR: a local app registry, added to the registries (read-only)
    store_url: str = ""                  # OUSTAL_STORE_URL (+ _TOKEN): a Forgejo registry, added to the registries (read-only)
    store_owner: str = ""                # OUSTAL_STORE_OWNER: before 0.6.0, the owner was separate from the address
    store_token: str = ""
    official_registry: str = "github:lepikouze/oustal"   # the official app registry (tests point it elsewhere)
    bundled_dir: str = ""                # archives of the first-party apps shipped in the image (installed on a fresh start)
    build: str = "dev"
    reminders_loop: bool = True          # background delivery of app reminders
    loop_seconds: float = 60             # the background loop's period (OUSTAL_LOOP_SECONDS; shorter in the browser tests)
    secure_cookies: bool = False
    extra: dict = field(default_factory=dict)

    @classmethod
    def from_env(cls, **overrides):
        values = dict(
            data=Path(_env("OUSTAL_DATA", "./data")).resolve(),
            secret_key=_env("OUSTAL_SECRET_KEY").strip(),
            public_url=_env("PUBLIC_URL").rstrip("/"),
            legacy_lang=_env("OUSTAL_LANG").strip().lower(),
            session_hours=float(_env("OUSTAL_SESSION_HOURS", "720")),
            bootstrap_admin=_env("OUSTAL_BOOTSTRAP_ADMIN"),
            store_dir=_env("OUSTAL_STORE_DIR"),
            store_url=_env("OUSTAL_STORE_URL").strip().rstrip("/"),
            store_owner=_env("OUSTAL_STORE_OWNER").strip(),
            store_token=_env("OUSTAL_STORE_TOKEN").strip(),
            bundled_dir=_env("OUSTAL_BUNDLED_DIR"),
            build=_env("OUSTAL_BUILD", "dev"),
            reminders_loop=_env("OUSTAL_REMINDERS_LOOP", "1") != "0",
            loop_seconds=max(1.0, float(_env("OUSTAL_LOOP_SECONDS", "60") or 60)),
        )
        if _env("OUSTAL_OFFICIAL_REGISTRY"):           # development and tests only: replaces the official registry
            values["official_registry"] = _env("OUSTAL_OFFICIAL_REGISTRY").strip()
        values.update(overrides)
        values["data"] = Path(values["data"]).resolve()
        if "secure_cookies" not in overrides:
            values["secure_cookies"] = values["public_url"].startswith("https://")
        return cls(**values)

    def forced(self) -> dict:
        """Settings an environment variable forces: ``{setting: (variable, value)}``. Settings shows them read-only."""
        out = {}
        if self.public_url:
            out["public_url"] = ("PUBLIC_URL", self.public_url)
        return out

    def env_store_address(self) -> str:
        """The Forgejo registry address given by OUSTAL_STORE_URL (with the owner in the path), or ``""``."""
        if not self.store_url:
            return ""
        return f"{self.store_url}/{self.store_owner.strip('/')}" if self.store_owner else self.store_url

    # --- Layout of the data volume ------------------------------------------------------------------------------
    @property
    def core_db(self) -> Path:
        return self.data / "core.sqlite"

    @property
    def apps_dir(self) -> Path:
        return self.data / "apps"

    @property
    def app_data_dir(self) -> Path:
        return self.data / "app-data"

    @property
    def backups_dir(self) -> Path:
        return self.data / "backups" / "apps"

    def ensure_dirs(self):
        for d in (self.data, self.apps_dir, self.app_data_dir, self.backups_dir):
            d.mkdir(parents=True, exist_ok=True)

    @property
    def legacy_secrets_dir(self) -> Path:
        """Where Oustal 0.5.x generated its keys (``key`` and ``session``). Removed at the first 0.6.0 start."""
        return self.data / "secrets"

    def check_key(self):
        if not self.secret_key:
            raise StartupError("OUSTAL_SECRET_KEY is not set. Oustal needs a master key, given in the environment "
                               "(a .env file or the compose file). " + KEY_HELP)
        if len(self.secret_key) < MIN_KEY_LENGTH:
            raise StartupError(f"OUSTAL_SECRET_KEY is too short (at least {MIN_KEY_LENGTH} characters). " + KEY_HELP)

    def _derive(self, label: str) -> bytes:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF
        return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=label.encode()).derive(self.secret_key.encode())

    def session_secret(self) -> str:
        """Signs the session cookies: derived from the master key."""
        return self._derive("oustal/session-signing/v1").hex()

    def key_fingerprint(self) -> str:
        """Stored in the database to recognise the key at the next start (the key cannot be found from it)."""
        return hashlib.sha256(self._derive("oustal/key-fingerprint/v1")).hexdigest()
