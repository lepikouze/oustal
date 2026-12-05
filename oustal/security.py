"""Passwords, stored secrets, CSRF tokens, response headers and sign-in throttling."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import time

from cryptography.fernet import Fernet, InvalidToken

# No inline script anywhere: every script is a file served by Oustal. No inline style either: per-app colours come
# from a generated stylesheet (/app-colors.css).
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
       "connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")
HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(self), geolocation=()",      # the microphone: dictation
    "Cross-Origin-Opener-Policy": "same-origin",
}

COMMON = {"password", "password1", "password123", "motdepasse", "azertyuiop", "qwertyuiop", "1234567890",
          "0123456789", "iloveyou12", "soleil1234", "doudou1234", "loulou1234", "admin12345", "oustal1234"}


def password_problems(password: str) -> list[str]:
    """Rules of the reference: at least 10 characters, a digit, a symbol, not a common password. Returns i18n keys."""
    problems = []
    if len(password) < 10:
        problems.append("pw.rule.length")
    if not re.search(r"\d", password):
        problems.append("pw.rule.digit")
    if not re.search(r"[^\w\s]|_", password):
        problems.append("pw.rule.symbol")
    if password.lower() in COMMON or len(set(password)) <= 2:
        problems.append("pw.rule.common")
    if len(password) > 128:
        problems.append("pw.rule.max")
    return problems


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=2 ** 15, r=8, p=1, maxmem=128 * 1024 * 1024, dklen=32)
    return f"scrypt$15$8$1${base64.b64encode(salt).decode()}${base64.b64encode(h).decode()}"


def check_password(password: str, stored: str) -> bool:
    try:
        kind, n, r, p, salt, want = (stored or "").split("$")
        if kind != "scrypt":
            return False
        got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=2 ** int(n), r=int(r), p=int(p),
                             maxmem=128 * 1024 * 1024, dklen=32)
        return hmac.compare_digest(got, base64.b64decode(want))
    except (ValueError, TypeError):
        return False


class Sealer:
    """Encrypts secrets before they are stored (tokens, service passwords)."""

    def __init__(self, key: str):
        self._f = Fernet(base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest()))

    def seal(self, value: str) -> str:
        return self._f.encrypt(value.encode()).decode() if value else ""

    def unseal(self, value: str) -> str:
        if not value:
            return ""
        try:
            return self._f.decrypt(value.encode()).decode()
        except (InvalidToken, ValueError):
            return ""      # key changed: the secret has to be entered again

    def opens(self, value: str) -> bool:
        """Whether ``value`` was sealed with this key."""
        try:
            self._f.decrypt(value.encode())
            return True
        except (InvalidToken, ValueError):
            return False


def csrf_token(session) -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]


def csrf_ok(session, token) -> bool:
    return bool(token) and bool(session.get("csrf")) and hmac.compare_digest(str(token), str(session.get("csrf", "")))


class Throttle:
    """A few attempts per key in a time window (sign-in). In memory: one process."""

    def __init__(self, limit=5, window=900):
        self.limit, self.window, self.hits = limit, window, {}

    def blocked(self, key) -> bool:
        now = time.time()
        self.hits[key] = [t for t in self.hits.get(key, []) if now - t < self.window]
        return len(self.hits[key]) >= self.limit

    def fail(self, key):
        self.hits.setdefault(key, []).append(time.time())

    def clear(self, key):
        self.hits.pop(key, None)


def safe_next(target: str) -> str:
    """Only local paths after sign-in (no open redirect)."""
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return "/"


def safe_link(link: str) -> str:
    """Links stored in notifications or given by apps: local paths, http(s), mailto and tel only."""
    link = (link or "").strip()
    if link.startswith("/") and not link.startswith("//"):
        return link
    if re.match(r"^(https?://|mailto:|tel:)", link, re.I):
        return link
    return ""
