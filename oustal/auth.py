"""Sessions and access rules.

The session is a signed cookie (``uid`` + ``at``). "Sign out everywhere" moves the account's ``sessions_after`` mark:
every session opened before it is refused.
"""
from __future__ import annotations

import time
from urllib.parse import quote

from fastapi import HTTPException, Request

from . import accounts, i18n


class Redirect(Exception):
    def __init__(self, url):
        self.url = url


def core_of(request):
    return request.app.state.core


def current_user(core, request):
    uid = request.session.get("uid")
    if not uid:
        return None
    with core.db.tx() as conn:
        user = accounts.get(conn, uid)
        if not user or not user["active"] or request.session.get("at", 0) < user["sessions_after"]:
            request.session.pop("uid", None)
            return None
        if not user["last_seen_at"] or time.time() - user["last_seen_at"] > 300:
            accounts.update(conn, uid, last_seen_at=time.time())
    return user


def signed_in(request: Request):
    """Dependency: the signed-in account, or a redirect to sign-in (or to the first-run setup)."""
    core = core_of(request)
    user = current_user(core, request)
    if not user:
        with core.db.tx() as conn:
            empty = accounts.count(conn) == 0
        raise Redirect("/setup" if empty else "/auth/login?next=" + quote(request.url.path, safe="/"))
    if user["must_change_password"] and not request.url.path.startswith(("/account/password", "/auth/")):
        raise Redirect("/account/password")
    request.state.user = user
    return user


def admin(request: Request):
    user = signed_in(request)
    if user["role"] != "admin":
        raise HTTPException(403)
    return user


def sign_in(core, request, user, via="local"):
    csrf = request.session.get("csrf")
    request.session.clear()
    if csrf:
        request.session["csrf"] = csrf
    request.session.update(uid=user["id"], at=time.time(), via=via)
    changes = {"last_login_at": time.time(), "last_seen_at": time.time()}
    if not user.get("lang"):
        # The first sign-in keeps the browser's language with the account: work done without a request (morning
        # summary, notifications, AI tasks) then speaks the person's language.
        browser = i18n.from_browser(request.headers.get("accept-language", ""))
        if browser:
            changes["lang"] = browser
    with core.db.tx() as conn:
        accounts.update(conn, user["id"], **changes)
