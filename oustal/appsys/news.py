"""User-facing news ("Nouveautés"): what changed in each version, in plain French and English, for the people who use
Oustal (the technical ``CHANGELOG.md`` stays for developers).

An app keeps them in ``news.toml`` at the root of its folder (the core in ``oustal/news.toml``)::

    [[release]]
    version = "1.1.0"
    date = "2026-12-01"
    fr = ["Les gousses d'ail et les œufs sont arrondis à l'unité quand vous changez les portions."]
    en = ["Garlic cloves and eggs are rounded to whole ones when you change the servings."]

``tools/oustal_apps.py check`` refuses an app whose manifest version has no entry; the archive carries the file, and
the ``oustal-app.json`` published next to it carries the parsed entries (``"news"``), so the store shows what an
update brings without downloading anything more.
"""
from __future__ import annotations

import re
import tomllib
from datetime import date
from pathlib import Path

from packaging.version import InvalidVersion, Version

FILENAME = "news.toml"
SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
MAX_RELEASES = 40          # kept in oustal-app.json and shown (the newest)
MAX_ITEMS = 12             # per release and language
MAX_TEXT = 400             # characters per item


class NewsError(ValueError):
    """A readable reason (English, for the developer running ``check``)."""


def _vkey(v: str):
    try:
        return Version(v)
    except InvalidVersion:
        return Version("0")


def _items(value, where) -> list[str]:
    if not isinstance(value, list) or not value or not all(isinstance(x, str) and x.strip() for x in value):
        raise NewsError(f"{where} must be a non-empty list of texts")
    if len(value) > MAX_ITEMS:
        raise NewsError(f"{where} has more than {MAX_ITEMS} items")
    for x in value:
        if len(x) > MAX_TEXT:
            raise NewsError(f"{where}: an item is longer than {MAX_TEXT} characters")
    return [" ".join(x.split()) for x in value]


def parse(data) -> list[dict]:
    """Validated releases, newest first: ``[{"version", "date", "fr": [...], "en": [...]}]``. Raises NewsError."""
    releases = data.get("release") if isinstance(data, dict) else None
    if not isinstance(releases, list) or not releases:
        raise NewsError("news.toml needs at least one [[release]]")
    out, seen = [], set()
    for i, r in enumerate(releases, 1):
        if not isinstance(r, dict):
            raise NewsError(f"release {i} is not a table")
        v = r.get("version")
        if not isinstance(v, str) or not SEMVER.match(v):
            raise NewsError(f"release {i}: version must look like x.y.z")
        if v in seen:
            raise NewsError(f"release {v} is listed twice")
        seen.add(v)
        d = r.get("date", "")
        if isinstance(d, date):
            d = d.isoformat()
        if not isinstance(d, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", d):
            raise NewsError(f"release {v}: date must be YYYY-MM-DD")
        out.append({"version": v, "date": d, "fr": _items(r.get("fr"), f"release {v}: fr"),
                    "en": _items(r.get("en"), f"release {v}: en")})
    return sorted(out, key=lambda r: _vkey(r["version"]), reverse=True)


def load_file(path) -> list[dict]:
    path = Path(path)
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise NewsError(f"{FILENAME} is not valid TOML: {exc}")
    return parse(data)


def load(folder) -> list[dict]:
    """The releases of an app folder, or [] when it has no news.toml (an older or third-party app)."""
    path = Path(folder) / FILENAME
    if not path.is_file():
        return []
    return load_file(path)


def safe_load(folder) -> list[dict]:
    """Like :func:`load`, never raising (an installed app with a broken file simply has no news)."""
    try:
        return load(folder)
    except (NewsError, OSError):
        return []


def clean(value) -> list[dict]:
    """News read from a registry's oustal-app.json: kept only when valid (else [])."""
    if not isinstance(value, list):
        return []
    try:
        return parse({"release": value})[:MAX_RELEASES]
    except NewsError:
        return []


def has(releases, version) -> bool:
    return any(r["version"] == version for r in releases)


def between(releases, after, upto) -> list[dict]:
    """The releases newer than ``after`` (excluded; None for all) up to ``upto`` (included), newest first."""
    lo = _vkey(after) if after else None
    hi = _vkey(upto) if upto else None
    return [r for r in releases if (lo is None or _vkey(r["version"]) > lo) and (hi is None or _vkey(r["version"]) <= hi)]


_MONTHS = {"fr": ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
                   "novembre", "décembre"],
           "en": ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
                  "November", "December"]}


def day_text(iso: str, lang: str) -> str:
    """"1 décembre 2026" / "1 December 2026"."""
    try:
        d = date.fromisoformat(iso)
    except (TypeError, ValueError):
        return iso or ""
    months = _MONTHS.get(lang, _MONTHS["fr"])
    return f"{'1er' if d.day == 1 and lang == 'fr' else d.day} {months[d.month - 1]} {d.year}"


def localised(releases, lang) -> list[dict]:
    """For a page: ``[{"version", "date", "when", "items"}]`` in the person's language (French when it is missing)."""
    out = []
    for r in releases:
        items = r.get(lang) or r.get("fr") or r.get("en") or []
        out.append({"version": r["version"], "date": r["date"], "when": day_text(r["date"], lang), "items": items})
    return out
