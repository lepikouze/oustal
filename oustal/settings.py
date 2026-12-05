"""Server settings edited by the administrator, grouped (llm, oidc, smtp, telegram, official registry…).

Secret fields are encrypted before they are stored and never sent back to a page: a form leaves a secret unchanged
when its field is empty.
"""
from __future__ import annotations

from . import db

DEFAULTS = {
    "llm": {"base_url": "", "api_key": "", "catalogue": [], "enabled": None, "default_model": "", "checked_at": 0,
            "last_error": ""},
    "oidc": {"enabled": False, "issuer": "", "client_id": "", "client_secret": "", "button": "",
             "scopes": "openid profile email", "accept_unverified": False},
    "smtp": {"host": "", "port": 587, "username": "", "password": "", "from_addr": "", "from_name": "Oustal",
             "starttls": True},
    "telegram": {"bot_token": ""},
    "official_registry": {"token": ""},          # optional read token of the official registry (private repository)
    # Optional services of the assistant (Settings → Assistant, oustal.integrations): each is off until switched on.
    "searxng": {"enabled": False, "url": ""},
    "docling": {"enabled": False, "url": "", "api_key": ""},
    "whisper": {"enabled": False, "url": "", "model": "", "api_key": ""},
}
SECRETS = {"llm": {"api_key"}, "oidc": {"client_secret"}, "smtp": {"password"}, "telegram": {"bot_token"},
           "official_registry": {"token"}, "docling": {"api_key"}, "whisper": {"api_key"}}


class Settings:
    def __init__(self, core):
        self.core = core

    def get(self, group: str, conn=None) -> dict:
        if conn is None:
            with self.core.db.tx() as c:
                return self.get(group, c)
        stored = db.get_setting(conn, group, {}) or {}
        value = {**DEFAULTS[group], **stored}
        for name in SECRETS.get(group, ()):
            value["has_" + name] = bool(stored.get(name))
            value[name] = self.core.sealer.unseal(stored.get(name, ""))
        return value

    def save(self, group: str, values: dict, conn=None, clear=()):
        """Merge ``values`` into the group. An empty secret keeps the stored one, unless its name is in ``clear``."""
        if conn is None:
            with self.core.db.tx() as c:
                return self.save(group, values, c, clear)
        stored = db.get_setting(conn, group, {}) or {}
        out = {**DEFAULTS[group], **stored}
        for key, val in values.items():
            if key not in DEFAULTS[group]:
                continue
            if key in SECRETS.get(group, ()):
                if val:
                    out[key] = self.core.sealer.seal(val)
                elif key in clear:
                    out[key] = ""
                continue
            out[key] = val
        db.set_setting(conn, group, out)

    def public(self, group: str, conn=None) -> dict:
        """The group without secret values (for templates)."""
        value = self.get(group, conn)
        for name in SECRETS.get(group, ()):
            value[name] = ""
        return value
