"""Configuration read from the environment once, at start. Nothing is required: a first start works with no variable.

Everything an administrator changes at run time (LLM server, OIDC, SMTP, store…) lives in the database instead and is
edited in Settings.
"""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

VERSION = "0.5.9"


def _env(name, default=""):
    return os.environ.get(name, default)


@dataclass
class Config:
    data: Path
    public_url: str = ""                 # overrides the setting of the same name when set
    default_lang: str = "fr"
    session_hours: float = 720
    bootstrap_admin: str = ""            # "username:password": creates the first admin without the setup page
    store_dir: str = ""                  # a local app registry (folder), used when no store is set in Settings
    store_url: str = ""                  # OUSTAL_STORE_URL / _OWNER / _TOKEN: the Forgejo registry, forced (read-only in Settings)
    store_owner: str = ""
    store_token: str = ""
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
            public_url=_env("PUBLIC_URL").rstrip("/"),
            default_lang=_env("OUSTAL_LANG", "fr"),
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
        if self.store_url and self.store_owner:
            out["store.url"] = ("OUSTAL_STORE_URL", self.store_url)
            out["store.owner"] = ("OUSTAL_STORE_OWNER", self.store_owner)
            out["store.kind"] = ("OUSTAL_STORE_URL", "forgejo")
            if self.store_token:
                out["store.token"] = ("OUSTAL_STORE_TOKEN", "")
        return out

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
        for d in (self.data, self.apps_dir, self.app_data_dir, self.backups_dir, self.data / "secrets"):
            d.mkdir(parents=True, exist_ok=True)

    def stored_secret(self, name, env):
        """A secret from the environment, or generated once and kept with the data (mode 0600)."""
        value = os.environ.get(env, "")
        if value:
            return value
        path = self.data / "secrets" / name
        if path.exists():
            return path.read_text().strip()
        path.parent.mkdir(parents=True, exist_ok=True)
        value = secrets.token_hex(32)
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(value)
        os.replace(tmp, path)
        return value

    def session_secret(self):
        return self.stored_secret("session", "SESSION_SECRET")

    def secret_key(self):
        """Key that encrypts stored secrets (tokens, passwords of services). Losing it means entering them again."""
        return self.stored_secret("key", "OUSTAL_SECRET_KEY")
