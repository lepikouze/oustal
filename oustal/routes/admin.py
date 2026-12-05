"""Admin settings (reduced, see the spec "Compte et Réglages" § 4.2): users, LLM connection, Hermes per account,
single sign-on and public address, e-mail, notifications, app store, usage (placeholder)."""
from __future__ import annotations

import re
import time

from fastapi import APIRouter, Depends, HTTPException, Request

from .. import accounts, llm, mailer, notify, oidc, web
from ..auth import Redirect, admin, core_of
from ..db import get_setting, log_event, set_setting

router = APIRouter()
TABS = [("users", "users"), ("models", "sliders-horizontal"), ("hermes", "bot"), ("signin", "key-round"),
        ("email", "mail"), ("notifications", "bell"), ("apps", "blocks"), ("usage", "chart-column")]


def _page(request, user, tab, **extra):
    core = core_of(request)
    return web.render(core, request, f"admin/{tab}.html", user, active="admin", tab=tab, tabs=TABS,
                      forced=core.config.forced(), **extra)


@router.get("/admin")
def admin_root(request: Request, tab: str = "users", sub: str = "connections", user=Depends(admin)):
    if tab not in dict(TABS):
        raise HTTPException(404)
    core = core_of(request)
    extra = {}
    with core.db.tx() as conn:
        if tab == "users":
            extra["people"] = accounts.everyone(conn)
        elif tab == "models":
            from .models_admin import page_data
            extra.update(page_data(core, conn, request, sub))
        elif tab == "hermes":
            extra["people"] = [{**u, "hermes": accounts.get_integration(conn, core.sealer, u["id"], "hermes")}
                               for u in accounts.everyone(conn)]
        elif tab == "signin":
            extra["oidc"] = core.settings.public("oidc", conn)
            extra["public_url"] = core.config.public_url or get_setting(conn, "public_url", "") or ""
            extra["env_url"] = core.config.public_url
            base = core.config.public_url or extra["public_url"] or str(request.base_url).rstrip("/")
            extra["uris"] = oidc.redirect_uris(base)
            extra["detected"] = oidc.detect(extra["oidc"]["issuer"]) if extra["oidc"]["issuer"] else None
        elif tab == "email":
            extra["smtp"] = core.settings.public("smtp", conn)
            extra["configured"] = mailer.configured(extra["smtp"])
        elif tab == "notifications":
            extra["telegram"] = core.settings.public("telegram", conn)
            extra["people"] = [{**u, "tg": accounts.get_integration(conn, core.sealer, u["id"], "telegram")}
                               for u in accounts.everyone(conn)]
        elif tab == "apps":
            extra["store"] = core.settings.public("store", conn)
            extra["env_dir"] = core.config.store_dir
            if core.config.store_url and core.config.store_owner:
                extra["store"].update(kind="forgejo", url=core.config.store_url, owner=core.config.store_owner,
                                      has_token=bool(core.config.store_token))
            extra["bundled"] = core.store.bundled_versions()
        elif tab == "usage":
            from ..db import all_
            extra["people"] = {u["id"]: u for u in accounts.everyone(conn)}
            since = time.strftime("%Y-%m-%d", time.localtime(time.time() - 30 * 86400))
            extra["usage"] = all_(conn, "SELECT user_id, model, SUM(requests) AS requests, SUM(prompt_tokens) AS prompt_tokens, "
                                        "SUM(completion_tokens) AS completion_tokens FROM ai_usage WHERE day >= ? "
                                        "GROUP BY user_id, model ORDER BY user_id, model", since)
    return _page(request, user, tab, **extra)


# --- Users -------------------------------------------------------------------------------------------------------------

@router.post("/admin/users/create")
async def users_create(request: Request, user=Depends(admin)):
    core = core_of(request)
    data = await web.form(request)
    try:
        with core.db.tx() as conn:
            uid = accounts.create(conn, str(data.get("username", "")), str(data.get("password", "")),
                                  role=str(data.get("role", "member")), display_name=str(data.get("display_name", "")),
                                  email=str(data.get("email", "")), must_change=data.get("must_change") == "1")
            log_event(conn, "account.created", accounts.get(conn, uid), request, by_admin=True, detail=f"by {user['username']}")
    except accounts.AccountError as exc:
        web.flash(request, exc.args[0], "err")
        raise Redirect("/admin?tab=users")
    web.flash(request, "admin.users.flash.created")
    raise Redirect("/admin?tab=users")


@router.post("/admin/users/{uid}")
async def users_edit(request: Request, uid: int, user=Depends(admin)):
    core = core_of(request)
    data = await web.form(request)
    action = str(data.get("action", "save"))
    with core.db.tx() as conn:
        target = accounts.get(conn, uid)
        if not target:
            raise HTTPException(404)
        last_admin = target["role"] == "admin" and accounts.admins(conn, exclude=uid) == 0
        try:
            if action == "save":
                role = str(data.get("role", target["role"]))
                active = data.get("active") == "1"
                if last_admin and (role != "admin" or not active):
                    raise accounts.AccountError("admin.users.err.last_admin")
                email = str(data.get("email", "")).strip()
                if email and not accounts.EMAIL.match(email):
                    raise accounts.AccountError("account.err.email")
                other = accounts.by_email(conn, email)
                if email and other and other["id"] != uid:
                    raise accounts.AccountError("account.err.email_taken")
                if role not in ("admin", "member"):
                    raise accounts.AccountError("account.err.role")
                accounts.update(conn, uid, role=role, active=int(active), email=email,
                                display_name=str(data.get("display_name", "")).strip()[:80])
                if str(data.get("password", "")):
                    accounts.set_password(conn, uid, str(data["password"]), must_change=data.get("must_change") == "1")
                    accounts.update(conn, uid, sessions_after=time.time())
                    log_event(conn, "password.reset", target, request, by_admin=True)
                if role != target["role"]:
                    log_event(conn, "role.changed", target, request, by_admin=True, detail=role)
                if not active:
                    accounts.update(conn, uid, sessions_after=time.time())
                key = "flash.saved"
            elif action == "signout":
                accounts.update(conn, uid, sessions_after=time.time())
                log_event(conn, "logout.everywhere", target, request, by_admin=True)
                key = "admin.users.flash.signed_out"
            elif action == "unlink":
                accounts.update(conn, uid, oidc_sub=None)
                key = "flash.saved"
            elif action == "delete":
                if uid == user["id"] or last_admin:
                    raise accounts.AccountError("admin.users.err.delete_self")
                accounts.delete(conn, uid)
                log_event(conn, "account.deleted", None, request, by_admin=True, username=target["username"])
                key = "admin.users.flash.deleted"
            else:
                raise HTTPException(400)
        except accounts.AccountError as exc:
            web.flash(request, exc.args[0], "err")
            raise Redirect("/admin?tab=users")
    web.flash(request, key)
    raise Redirect("/admin?tab=users")


# --- Hermes per account (decision 6) ----------------------------------------------------------------------------------

@router.post("/admin/hermes/{uid}")
async def hermes_save(request: Request, uid: int, user=Depends(admin)):
    core = core_of(request)
    data = await web.form(request)
    url = str(data.get("url", "")).strip()
    with core.db.tx() as conn:
        if not accounts.get(conn, uid):
            raise HTTPException(404)
        if data.get("action") == "remove":
            accounts.remove_integration(conn, uid, "hermes")
            web.flash(request, "flash.saved")
            raise Redirect("/admin?tab=hermes")
        try:
            url = llm.normalise_url(url)
        except llm.LLMError as exc:
            web.flash(request, exc.args[0], "err")
            raise Redirect("/admin?tab=hermes")
        accounts.set_integration(conn, core.sealer, uid, "hermes", {"url": url, "token": str(data.get("token", "")).strip()})
        hermes = accounts.get_integration(conn, core.sealer, uid, "hermes")
    if data.get("action") == "test":
        try:
            n = llm.check_hermes(core, hermes["url"], hermes["token"])
            web.flash(request, "hermes.flash.ok", n=n)
        except llm.LLMError as exc:
            web.flash(request, exc.args[0], "err")
    else:
        web.flash(request, "flash.saved")
    raise Redirect("/admin?tab=hermes")


# --- Single sign-on and public address ------------------------------------------------------------------------------

@router.post("/admin/signin")
async def signin_save(request: Request, user=Depends(admin)):
    core = core_of(request)
    data = await web.form(request)
    if data.get("action") == "public_url":
        if core.config.public_url:                  # forced by PUBLIC_URL: read-only
            raise HTTPException(409)
        url = oidc.normalise_public_url(str(data.get("public_url", "")))
        if url and not re.match(r"^https?://[^/\s]+$", url):
            web.flash(request, "admin.signin.err.public_url", "err")
            raise Redirect("/admin?tab=signin")
        with core.db.tx() as conn:
            set_setting(conn, "public_url", url)
        web.flash(request, "flash.saved")
        raise Redirect("/admin?tab=signin")
    issuer = oidc.normalise_issuer(str(data.get("issuer", "")))
    enabled = data.get("enabled") == "1"
    values = {"enabled": enabled, "issuer": issuer, "client_id": str(data.get("client_id", "")).strip(),
              "client_secret": str(data.get("client_secret", "")).strip(), "button": str(data.get("button", "")).strip()[:60],
              "scopes": " ".join(str(data.get("scopes", "")).split()) or oidc.DEFAULT_SCOPES,
              "accept_unverified": data.get("accept_unverified") == "1"}
    current = core.settings.get("oidc")
    if enabled and (not issuer or not values["client_id"] or not (values["client_secret"] or current["has_client_secret"])):
        web.flash(request, "oidc.err.incomplete_form", "err")
        raise Redirect("/admin?tab=signin")
    core.settings.save("oidc", values)
    if data.get("action") == "test":
        try:
            oidc.discover(issuer, transport=core.http_transport)
            web.flash(request, "oidc.test.ok")
        except oidc.OIDCError as exc:
            web.flash(request, exc.args[0], "err")
    else:
        web.flash(request, "flash.saved")
    raise Redirect("/admin?tab=signin")


# --- E-mail (decision 23) ------------------------------------------------------------------------------------------

@router.post("/admin/email")
async def email_save(request: Request, user=Depends(admin)):
    core = core_of(request)
    data = await web.form(request)
    try:
        port = int(str(data.get("port") or 587))
    except ValueError:
        port = 587
    core.settings.save("smtp", {"host": str(data.get("host", "")).strip(), "port": port,
                                "username": str(data.get("username", "")).strip(), "password": str(data.get("password", "")),
                                "from_addr": str(data.get("from_addr", "")).strip(),
                                "from_name": str(data.get("from_name", "")).strip() or "Oustal",
                                "starttls": data.get("starttls") == "1"},
                       clear=("password",) if data.get("clear_password") else ())
    if data.get("action") == "test":
        to = str(data.get("test_to") or user["email"]).strip()
        try:
            if not accounts.EMAIL.match(to):
                raise mailer.MailError("account.err.email")
            await __import__("asyncio").to_thread(mailer.send, core.settings.get("smtp"), to, "Oustal", "Test e-mail from Oustal.")
            web.flash(request, "mail.flash.sent", to=to)
        except mailer.MailError as exc:
            web.flash(request, exc.args[0], "err")
    else:
        web.flash(request, "flash.saved")
    raise Redirect("/admin?tab=email")


# --- Notifications (Telegram) ---------------------------------------------------------------------------------------

@router.post("/admin/notifications")
async def notifications_save(request: Request, user=Depends(admin)):
    core = core_of(request)
    data = await web.form(request)
    action = str(data.get("action", "save"))
    if action == "bot":
        core.settings.save("telegram", {"bot_token": str(data.get("bot_token", "")).strip()},
                           clear=("bot_token",) if data.get("clear_token") else ())
        web.flash(request, "flash.saved")
    elif action.startswith("chat:") or action.startswith("test:"):
        uid = int(action.split(":", 1)[1])
        with core.db.tx() as conn:
            if not accounts.get(conn, uid):
                raise HTTPException(404)
            chat_id = str(data.get(f"chat_id_{uid}", "")).strip()[:40]
            if action.startswith("chat:"):
                if chat_id:
                    accounts.set_integration(conn, core.sealer, uid, "telegram", {"chat_id": chat_id})
                else:
                    accounts.set_integration(conn, core.sealer, uid, "telegram", {"chat_id": ""})
        if action.startswith("test:"):
            t = web.translator_for(core, request, user)
            notify.notify(core, uid, t("notif.test.title"), t("notif.test.body"), "/notifications")
            web.flash(request, "notif.test.sent")
        else:
            web.flash(request, "flash.saved")
    raise Redirect("/admin?tab=notifications")


# --- App store ------------------------------------------------------------------------------------------------------

@router.post("/admin/apps")
async def apps_save(request: Request, user=Depends(admin)):
    core = core_of(request)
    data = await web.form(request)
    if core.config.store_url and core.config.store_owner and data.get("action") != "test":
        raise HTTPException(409)                    # forced by OUSTAL_STORE_URL / _OWNER: read-only
    if core.config.store_url and core.config.store_owner:
        core.store.invalidate()
        try:
            n = len(core.store.catalogue(refresh=True))
            web.flash(request, "store.flash.reachable", n=n)
        except Exception as exc:
            web.flash(request, getattr(exc, "key", "store.err.unreachable"), "err", detail=getattr(exc, "detail", ""))
        raise Redirect("/admin?tab=apps")
    kind = str(data.get("kind", "forgejo"))
    if kind not in ("forgejo", "local"):
        raise HTTPException(400)
    url = str(data.get("url", "")).strip().rstrip("/")
    if url and not re.match(r"^https?://", url):
        web.flash(request, "llm.err.url", "err")
        raise Redirect("/admin?tab=apps")
    core.settings.save("store", {"kind": kind, "url": url, "owner": str(data.get("owner", "")).strip(),
                                 "token": str(data.get("token", "")).strip(), "dir": str(data.get("dir", "")).strip()},
                       clear=("token",) if data.get("clear_token") else ())
    core.store.invalidate()
    if data.get("action") == "test":
        try:
            n = len(core.store.catalogue(refresh=True))
            web.flash(request, "store.flash.reachable", n=n)
        except Exception as exc:
            web.flash(request, getattr(exc, "key", "store.err.unreachable"), "err", detail=getattr(exc, "detail", ""))
    else:
        web.flash(request, "flash.saved")
    raise Redirect("/admin?tab=apps")
