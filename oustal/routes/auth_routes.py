"""First-run setup, sign-in (local and OIDC), sign-out."""
from __future__ import annotations

import secrets
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from .. import accounts, i18n, oidc, security, web
from ..auth import Redirect, core_of, current_user, sign_in
from ..db import log_event

router = APIRouter()
_discovery_cache: dict[str, tuple[float, dict]] = {}


def discovery(core, conf):
    hit = _discovery_cache.get(conf["issuer"])
    if hit and hit[0] > time.time():
        return hit[1]
    doc = oidc.discover(conf["issuer"], transport=core.http_transport)
    _discovery_cache[conf["issuer"]] = (time.time() + 600, doc)
    return doc


@router.get("/health")
def health(request: Request):
    core = core_of(request)
    with core.db.tx() as conn:
        conn.execute("SELECT 1")
    return {"status": "ok", "apps": sorted(core.host.loaded)}


@router.get("/setup")
def setup_page(request: Request):
    core = core_of(request)
    with core.db.tx() as conn:
        if accounts.count(conn):
            raise Redirect("/auth/login")
    return web.render(core, request, "auth/setup.html")


@router.post("/setup")
async def setup_submit(request: Request):
    core = core_of(request)
    data = await web.form(request)
    t = web.translator_for(core, request, None)
    values = {k: str(data.get(k, "")).strip() for k in ("username", "display_name", "email", "default_lang")}
    if values["default_lang"] not in i18n.LANGS:
        values["default_lang"] = t.lang
    password, confirm = str(data.get("password", "")), str(data.get("confirm", ""))
    error = None
    with core.db.tx() as conn:
        if accounts.count(conn):
            raise Redirect("/auth/login")
        if password != confirm:
            error = "pw.err.confirm"
        elif security.password_problems(password):
            error = "account.err.password"
        else:
            try:
                browser = i18n.from_browser(request.headers.get("accept-language", ""))
                uid = accounts.create(conn, values["username"], password, role="admin", display_name=values["display_name"],
                                      email=values["email"], lang=browser or values["default_lang"])
                user = accounts.get(conn, uid)
                log_event(conn, "account.created", user, request, detail="first-run setup")
                core.store.add_bundled_for(conn, uid)
            except accounts.AccountError as exc:
                error = exc.args[0]
    if error:
        return web.render(core, request, "auth/setup.html", status=400, error=error, values=values)
    core.set_default_lang(values["default_lang"])
    sign_in(core, request, user)
    raise Redirect("/today")


@router.get("/auth/login")
def login_page(request: Request, next: str = "/today", out: int = 0, error: str = ""):
    core = core_of(request)
    with core.db.tx() as conn:
        if not accounts.count(conn):
            raise Redirect("/setup")
    if current_user(core, request):
        raise Redirect(security.safe_next(next))
    conf = core.settings.get("oidc")
    return web.render(core, request, "auth/login.html", next=security.safe_next(next), out=bool(out),
                      error=error if error.startswith(("oidc.err.", "login.err.")) else "",
                      sso={"enabled": conf["enabled"] and bool(conf["issuer"]), "label": conf["button"]})


@router.post("/auth/login")
async def login_submit(request: Request):
    core = core_of(request)
    data = await web.form(request)
    username, password = str(data.get("username", "")).strip(), str(data.get("password", ""))
    nxt = security.safe_next(str(data.get("next", "/today")))
    key = (request.client.host if request.client else "?") + "|" + username.lower()
    conf = core.settings.get("oidc")
    sso = {"enabled": conf["enabled"] and bool(conf["issuer"]), "label": conf["button"]}
    if core.login_throttle.blocked(key):
        return web.render(core, request, "auth/login.html", status=429, error="login.err.throttled", next=nxt, sso=sso,
                          username=username)
    with core.db.tx() as conn:
        user = accounts.authenticate(conn, username, password)
        if not user:
            log_event(conn, "login.failed", accounts.by_username(conn, username), request, username=username[:40])
        else:
            log_event(conn, "login", user, request, detail="local")
    if not user:
        core.login_throttle.fail(key)
        return web.render(core, request, "auth/login.html", status=401, error="login.err.invalid", next=nxt, sso=sso,
                          username=username)
    core.login_throttle.clear(key)
    sign_in(core, request, user, via="local")
    raise Redirect("/account/password" if user["must_change_password"] else nxt)


@router.get("/auth/oidc/start")
def oidc_start(request: Request, next: str = "/today"):
    core = core_of(request)
    conf = core.settings.get("oidc")
    if not conf["enabled"] or not conf["issuer"]:
        raise HTTPException(404)
    try:
        doc = discovery(core, conf)
    except oidc.OIDCError as exc:
        raise Redirect("/auth/login?error=" + exc.args[0])
    state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    verifier, challenge = oidc.pkce()
    request.session["oidc"] = {"state": state, "nonce": nonce, "verifier": verifier, "next": security.safe_next(next),
                               "at": time.time()}
    base = core.public_url(request)
    return RedirectResponse(oidc.authorization_url(conf, doc, base, state, nonce, challenge), status_code=303)


@router.get("/auth/oidc/callback")
def oidc_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    core = core_of(request)
    pending = request.session.pop("oidc", None)
    conf = core.settings.get("oidc")
    if not conf["enabled"]:
        raise HTTPException(404)
    if error or not pending or not code or not secrets.compare_digest(state, pending["state"]) or time.time() - pending["at"] > 600:
        raise Redirect("/auth/login?error=oidc.err.state")
    try:
        claims = oidc.exchange(conf, discovery(core, conf), core.public_url(request), code, pending["verifier"],
                               pending["nonce"], transport=core.http_transport)
    except oidc.OIDCError as exc:
        raise Redirect("/auth/login?error=" + exc.args[0])
    with core.db.tx() as conn:
        user, reason = accounts.from_oidc(conn, claims, conf["accept_unverified"])
        if user:
            log_event(conn, "login", user, request, detail="sso")
    if not user:
        raise Redirect("/auth/login?error=" + reason)
    sign_in(core, request, user, via="sso")
    raise Redirect(pending["next"])


@router.post("/auth/logout")
async def logout(request: Request):
    core = core_of(request)
    await web.form(request)
    user = current_user(core, request)
    via = request.session.get("via")
    request.session.clear()
    if user:
        with core.db.tx() as conn:
            log_event(conn, "logout", user, request)
    if via == "sso":
        conf = core.settings.get("oidc")
        try:
            url = oidc.end_session_url(conf, discovery(core, conf), core.public_url(request)) if conf["enabled"] else None
        except oidc.OIDCError:
            url = None
        if url:
            return RedirectResponse(url, status_code=303)
    raise Redirect(oidc.SIGNED_OUT)
