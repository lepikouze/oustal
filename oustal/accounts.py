"""Accounts: local (with a password) or tied to the identity provider (OIDC), roles admin / member.

Single sign-on never creates an account (same as the reference): the administrator creates the account with the
person's e-mail, and the first sign-in through the provider ties it to the provider identity.
"""
from __future__ import annotations

import json
import re
import time

from . import security
from .db import all_, log_event, one

USERNAME = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{1,39}$")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
AVATAR_COLORS = ["#D97757", "#4F46E5", "#0EA5E9", "#10B981", "#F59E0B", "#EF4444", "#A855F7", "#14B8A6"]
THEMES = ("system", "light", "dark")
INTEGRATIONS = ("hermes", "telegram", "google", "icloud", "caldav", "immich")
INTEGRATION_SECRETS = {"hermes": {"token"}, "telegram": {"bot_token"}, "icloud": {"password"}, "caldav": {"password"},
                       "immich": {"api_key"}, "google": {"refresh_token"}}


class AccountError(ValueError):
    """Carries an i18n key."""


def _row(user):
    if not user:
        return None
    user["settings"] = json.loads(user.get("settings") or "{}")
    user["name"] = user["display_name"] or user["username"]
    user["is_admin"] = user["role"] == "admin"
    user["color"] = user["avatar_color"] or AVATAR_COLORS[user["id"] % len(AVATAR_COLORS)]
    parts = [p for p in re.split(r"[\s._-]+", user["name"]) if p]
    user["initials"] = ((parts[0][0] + (parts[1][0] if len(parts) > 1 else "")) if parts else "?").upper()
    user["local"] = bool(user["password_hash"])
    return user


def count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]


def get(conn, user_id):
    return _row(one(conn, "SELECT * FROM users WHERE id = ?", user_id))


def by_username(conn, username):
    return _row(one(conn, "SELECT * FROM users WHERE username = ?", username))


def by_email(conn, email):
    if not email:
        return None
    return _row(one(conn, "SELECT * FROM users WHERE lower(email) = lower(?)", email))


def everyone(conn):
    return [_row(u) for u in all_(conn, "SELECT * FROM users ORDER BY role = 'member', username COLLATE NOCASE")]


def admins(conn, exclude=None) -> int:
    return conn.execute("SELECT COUNT(*) FROM users WHERE role = 'admin' AND active = 1 AND id != ?",
                        (exclude or 0,)).fetchone()[0]


def create(conn, username, password="", role="member", display_name="", email="", must_change=False, lang=""):
    username = (username or "").strip()
    email = (email or "").strip()
    if not USERNAME.match(username):
        raise AccountError("account.err.username")
    if by_username(conn, username):
        raise AccountError("account.err.username_taken")
    if email and not EMAIL.match(email):
        raise AccountError("account.err.email")
    if email and by_email(conn, email):
        raise AccountError("account.err.email_taken")
    if role not in ("admin", "member"):
        raise AccountError("account.err.role")
    pw_hash = ""
    if password:
        if security.password_problems(password):
            raise AccountError("account.err.password")
        pw_hash = security.hash_password(password)
    cur = conn.execute(
        "INSERT INTO users(username, email, display_name, role, password_hash, must_change_password, lang, created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (username, email, (display_name or "").strip()[:80], role, pw_hash, int(must_change), lang, time.time()))
    return cur.lastrowid


def update(conn, user_id, **values):
    allowed = {"email", "display_name", "role", "lang", "theme", "avatar_color", "sidebar_collapsed", "active",
               "must_change_password", "sessions_after", "oidc_sub", "last_login_at", "last_seen_at"}
    values = {k: v for k, v in values.items() if k in allowed}
    if not values:
        return
    sets = ", ".join(f"{k} = ?" for k in values)
    conn.execute(f"UPDATE users SET {sets} WHERE id = ?", (*values.values(), user_id))


def set_password(conn, user_id, password, must_change=False):
    if security.password_problems(password):
        raise AccountError("account.err.password")
    conn.execute("UPDATE users SET password_hash = ?, must_change_password = ? WHERE id = ?",
                 (security.hash_password(password), int(must_change), user_id))


def set_pref(conn, user_id, key, value):
    user = get(conn, user_id)
    prefs = dict(user["settings"])
    if value is None:
        prefs.pop(key, None)
    else:
        prefs[key] = value
    conn.execute("UPDATE users SET settings = ? WHERE id = ?", (json.dumps(prefs), user_id))


def delete(conn, user_id):
    conn.execute("DELETE FROM users WHERE id = ?", (user_id,))


def bootstrap(conn, spec: str):
    """OUSTAL_BOOTSTRAP_ADMIN=username:password creates the first administrator without the setup page."""
    if spec and count(conn) == 0:
        username, _, password = spec.partition(":")
        uid = create(conn, username, password=password, role="admin")
        log_event(conn, "account.created", get(conn, uid), detail="bootstrap")


def authenticate(conn, username, password):
    user = by_username(conn, (username or "").strip())
    if not user or not user["active"] or not user["password_hash"]:
        security.check_password(password or "", "scrypt$15$8$1$AAAA$AAAA")       # same cost either way
        return None
    return user if security.check_password(password or "", user["password_hash"]) else None


def from_oidc(conn, claims: dict, accept_unverified=False):
    """The account behind verified identity claims: (user, None) or (None, i18n key of the reason)."""
    sub = str(claims.get("sub") or "")
    if not sub:
        return None, "oidc.err.id_token"
    user = _row(one(conn, "SELECT * FROM users WHERE oidc_sub = ?", sub))
    if not user:
        email = str(claims.get("email") or "")
        verified = claims.get("email_verified")
        if not email or (verified is not True and not accept_unverified):
            return None, "oidc.err.unverified"
        user = by_email(conn, email)
        if not user:
            return None, "oidc.err.no_account"
        if user["oidc_sub"]:
            return None, "oidc.err.no_account"          # already tied to another identity
        update(conn, user["id"], oidc_sub=sub)
        log_event(conn, "sso.linked", user)
        user = get(conn, user["id"])
    if not user["active"]:
        return None, "oidc.err.disabled"
    return user, None


# --- Connected accounts and per-user integrations (Hermes, Telegram, calendars, Immich) ---------------------------

def get_integration(conn, sealer, user_id, kind) -> dict:
    row = one(conn, "SELECT data FROM user_integrations WHERE user_id = ? AND kind = ?", user_id, kind)
    data = json.loads(row["data"]) if row else {}
    for name in INTEGRATION_SECRETS.get(kind, ()):
        data["has_" + name] = bool(data.get(name))
        data[name] = sealer.unseal(data.get(name, ""))
    data["configured"] = bool(row)
    return data


def set_integration(conn, sealer, user_id, kind, values: dict, clear=()):
    if kind not in INTEGRATIONS:
        raise AccountError("account.err.integration")
    row = one(conn, "SELECT data FROM user_integrations WHERE user_id = ? AND kind = ?", user_id, kind)
    data = json.loads(row["data"]) if row else {}
    for key, val in values.items():
        if key in INTEGRATION_SECRETS.get(kind, ()):
            if val:
                data[key] = sealer.seal(val)
            elif key in clear:
                data.pop(key, None)
        else:
            data[key] = val
    conn.execute("INSERT INTO user_integrations(user_id, kind, data, updated_at) VALUES (?,?,?,?) "
                 "ON CONFLICT(user_id, kind) DO UPDATE SET data = excluded.data, updated_at = excluded.updated_at",
                 (user_id, kind, json.dumps(data), time.time()))


def remove_integration(conn, user_id, kind):
    conn.execute("DELETE FROM user_integrations WHERE user_id = ? AND kind = ?", (user_id, kind))
