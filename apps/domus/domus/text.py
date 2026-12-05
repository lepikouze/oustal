"""Small text helpers: folding for searches (lower case, no accents), clean one-line values."""
from __future__ import annotations

import unicodedata


def fold(s) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).lower()
    return "".join(c for c in s if not unicodedata.combining(c))


def line(value, n=200) -> str:
    return " ".join(str(value or "").replace("\r", " ").replace("\n", " ").split())[:n].strip()


def block(value, n=4000) -> str:
    return str(value or "").replace("\r\n", "\n").replace("\r", "\n").strip()[:n]
