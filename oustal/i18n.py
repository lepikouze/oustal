"""Interface texts. One flat JSON catalogue per language in ``oustal/locales``; French is the reference and the fallback.

An app ships its own ``locales/<lang>.json``; its translator looks in the app catalogue first, then in the core one.
Values may hold ``{name}`` placeholders, and plural forms as ``{"one": "...", "other": "..."}`` (chosen with ``n``).
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

LANGS = {"fr": "Français", "en": "English"}
FALLBACK = "fr"          # when nothing else gives a language (no account choice, no browser hint, no instance setting)
DIR = Path(__file__).parent / "locales"
_core: dict[str, dict] = {}


def core_catalogue(lang: str) -> dict:
    if lang not in _core:
        _core[lang] = json.loads((DIR / f"{lang}.json").read_text(encoding="utf-8"))
    return _core[lang]


def load_catalogues(folder: Path) -> dict[str, dict]:
    """Catalogues of an app (missing files give empty catalogues)."""
    out = {}
    for lang in LANGS:
        path = Path(folder) / f"{lang}.json"
        out[lang] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return out


def from_browser(accept_language: str) -> str:
    """The first supported language of an ``Accept-Language`` header, or ``""``."""
    for part in (accept_language or "").split(","):
        code = part.split(";")[0].strip().lower()[:2]
        if code in LANGS:
            return code
    return ""


def pick(user, accept_language: str = "", default: str = FALLBACK) -> str:
    """Language of a request: the account's choice, else the browser's, else the instance's default. Background work
    (no request) passes no ``accept_language``: the account's language (stored at the first sign-in), else the default."""
    if user and user.get("lang") in LANGS:
        return user["lang"]
    return from_browser(accept_language) or (default if default in LANGS else FALLBACK)


class Translator:
    def __init__(self, lang: str, extra: dict[str, dict] | None = None):
        self.lang = lang if lang in LANGS else "fr"
        self.extra = extra or {}

    def lookup(self, key):
        for cat in (self.extra.get(self.lang, {}), core_catalogue(self.lang), self.extra.get("fr", {}), core_catalogue("fr")):
            if key in cat:
                return cat[key]
        return None

    def __call__(self, key: str, **kw) -> str:
        text = self.lookup(key)
        if text is None:
            text = key
        if isinstance(text, dict):
            text = text.get("one") if kw.get("n") == 1 else text.get("other", "")
        if isinstance(text, list):
            return text
        try:
            return text.format(**kw) if kw else text
        except (KeyError, IndexError, ValueError):
            return text

    def has(self, key) -> bool:
        return self.lookup(key) is not None


def localized(value, lang: str) -> str:
    """A manifest field that is either a string or ``{fr: ..., en: ...}``."""
    if isinstance(value, dict):
        return value.get(lang) or value.get("fr") or next(iter(value.values()), "")
    return value or ""


def long_date(t: Translator, when: datetime) -> str:
    days, months = t("date.days"), t("date.months")
    return t("date.long", day=days[when.weekday()], d=when.day, month=months[when.month - 1], y=when.year)
