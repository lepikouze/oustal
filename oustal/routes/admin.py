"""Admin settings (reduced, see the spec "Compte et Réglages" § 4.2): users, LLM connection, Hermes per account,
single sign-on and public address, e-mail, notifications, app registries, usage (placeholder); General holds
the instance's default language."""
from __future__ import annotations

import asyncio
import re
import time

from fastapi import APIRouter, Depends, HTTPException, Request

from .. import accounts, i18n, integrations, llm, mailer, notify, oidc, web
from ..appsys.store import StoreError
from ..auth import Redirect, admin, core_of
from ..db import get_setting, log_event, set_setting

router = APIRouter()
TABS = [("general", "settings"), ("users", "users"), ("models", "sliders-horizontal"), ("assistant", "sparkles"), ("hermes", "bot"),
        ("signin", "key-round"),
        ("email", "mail"), ("notifications", "bell"), ("apps", "blocks"), ("usage", "chart-column")]


def _page(request, user, tab, **extra):
    core = core_of(request)
    return web.render(core, request, f"admin/{tab}.html", user, active="admin", tab=tab, tabs=TABS,
                      forced=core.config.forced(), **extra)


@router.get("/admin")
def admin_root(request: Request, tab: str = "general", sub: str = "connections", user=Depends(admin)):
    if tab not in dict(TABS):
        raise HTTPException(404)
    core = core_of(request)
    extra = {}
    if tab == "apps":
        extra["registries"] = core.store.registries.all()
        extra["bundled"] = core.store.bundled_versions()
    elif tab == "general":
        extra["default_lang"] = core.default_lang
    with core.db.tx() as conn:
        if tab == "users":
            extra["people"] = accounts.everyone(conn)
        elif tab == "models":
            from .models_admin import page_data
            extra.update(page_data(core, conn, request, sub))
        elif tab == "assistant":
            for name in ("searxng", "docling", "whisper"):
                extra[name] = core.settings.public(name, conn)
            extra["docs_url"] = DOCS_URL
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


# --- Assistant: web search, document reading, dictation (oustal.integrations) ---------------------------------------

DOCS_URL = "https://github.com/lepikouze/oustal/blob/main/docs/integrations.md"
FIELDS = {"searxng": ("url",), "docling": ("url", "api_key"), "whisper": ("url", "model", "api_key")}


@router.post("/admin/assistant/whisper/models")
async def whisper_models(request: Request, user=Depends(admin)):
    """The models of the Whisper server at the address typed (not saved yet), for the model chooser: JSON
    ``{"url", "api_key"?, "model"?}`` → ``{"models", "selected", "filtered"}``, or ``{"error"}`` when the list cannot be
    read (then the model is typed). Without a key typed, the saved one is used (as the Test button does)."""
    core = core_of(request)
    web.check_csrf_header(request)
    try:
        data = await request.json()
    except ValueError:
        raise HTTPException(400, "invalid JSON")
    if not isinstance(data, dict):
        raise HTTPException(400, "invalid JSON")
    t = web.translator_for(core, request, user)
    key = str(data.get("api_key") or "").strip()[:500] or core.settings.get("whisper")["api_key"]
    try:
        url = integrations.normalise_url(str(data.get("url") or "")[:500])
        if not url:
            raise integrations.IntegrationError("integrations.err.url")
        return await asyncio.to_thread(integrations.whisper_models, core, url, key, str(data.get("model") or "")[:200])
    except integrations.IntegrationError as exc:
        return {"error": t(exc.args[0])}            # 200: the page shows it and keeps the free field


@router.post("/admin/assistant/{name}")
async def assistant_save(request: Request, name: str, user=Depends(admin)):
    """``action``: toggle (the switch), save, test (saves, then reaches the service)."""
    if name not in FIELDS:
        raise HTTPException(404)
    core = core_of(request)
    data = await web.form(request)
    action = str(data.get("action", "save"))
    back = "/admin?tab=assistant"
    if action == "toggle":
        core.settings.save(name, {"enabled": data.get("enabled") == "1"})
        if request.headers.get("x-requested-with") == "fetch":
            # The page switches the card itself, without a reload: what is typed in the other cards stays.
            return {"ok": True, "enabled": core.settings.get(name)["enabled"]}
        web.flash(request, "flash.saved")
        raise Redirect(back)
    values = {}
    for field in FIELDS[name]:
        values[field] = str(data.get(field, "")).strip()[:500]
    try:
        values["url"] = integrations.normalise_url(values["url"])
    except integrations.IntegrationError as exc:
        web.flash(request, exc.args[0], "err")
        raise Redirect(back)
    core.settings.save(name, values, clear=("api_key",) if data.get("clear_key") else ())
    if action != "test":
        web.flash(request, "flash.saved")
        raise Redirect(back)
    current = core.settings.get(name)
    try:
        if name == "searxng":
            n = await asyncio.to_thread(integrations.test_search, core, current["url"])
            web.flash(request, "integrations.test.search_ok", n=n)
        elif name == "docling":
            await asyncio.to_thread(integrations.test_docling, core, current["url"], current["api_key"])
            web.flash(request, "integrations.test.ok")
        else:
            listed = await asyncio.to_thread(integrations.test_whisper, core, current["url"], current["api_key"],
                                                          current["model"])
            web.flash(request, "integrations.test.ok" if listed else "integrations.test.no_model",
                      "ok" if listed else "err", model=current["model"])
    except integrations.IntegrationError as exc:
        web.flash(request, exc.args[0], "err")
    raise Redirect(back)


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


# --- General -------------------------------------------------------------------------------------------------------

@router.post("/admin/general")
async def general_save(request: Request, user=Depends(admin)):
    core = core_of(request)
    data = await web.form(request)
    lang = str(data.get("default_lang", ""))
    if lang not in i18n.LANGS:
        raise HTTPException(400)
    core.set_default_lang(lang)
    web.flash(request, "flash.saved")
    raise Redirect("/admin?tab=general")


# --- App registries --------------------------------------------------------------------------------------------------

def _test_registry(request, core, source):
    try:
        reader = core.store.registries.reader(source)
        if reader is None:
            raise StoreError("store.err.unknown_registry", source)
        n = len(reader.packages())
        web.flash(request, "store.flash.reachable", n=n)
    except StoreError as exc:
        web.flash(request, exc.key, "err", detail=exc.detail)
    except Exception as exc:                            # a registry never breaks the page
        web.flash(request, "store.err.unreachable", "err", detail=str(exc)[:200])


@router.post("/admin/registries")
async def registries_save(request: Request, user=Depends(admin)):
    """Add a registry (with the trust confirmation), test or remove one, set the official registry's token."""
    core = core_of(request)
    data = await web.form(request)
    action = str(data.get("action", ""))
    regs = core.store.registries
    if action == "add":
        kind = str(data.get("kind", ""))
        if kind not in ("forgejo", "github", "local"):
            raise HTTPException(400)
        if data.get("trust") != "1":
            web.flash(request, "admin.registries.err.trust", "err")
            raise Redirect("/admin?tab=apps")
        try:
            source = regs.add(kind, str(data.get("address", "")), str(data.get("token", "")))
        except StoreError as exc:
            web.flash(request, exc.key, "err", detail=exc.detail)
            raise Redirect("/admin?tab=apps")
        address = regs.get(source)["address"]
        with core.db.tx() as conn:
            log_event(conn, "registry.added", user, request, by_admin=True, detail=f"{kind} {address}")
        core.store.invalidate()
        web.flash(request, "admin.registries.flash.added")
    elif action.startswith("test:"):
        _test_registry(request, core, action[5:])
    elif action.startswith("remove:"):
        source = action[7:]
        desc = regs.get(source)
        if desc is None or not desc["removable"]:
            raise HTTPException(409)                    # the official registry, or one set by a variable
        regs.remove(source)
        with core.db.tx() as conn:
            log_event(conn, "registry.removed", user, request, by_admin=True, detail=f"{desc['kind']} {desc['address']}")
        core.store.invalidate()
        web.flash(request, "admin.registries.flash.removed")
    elif action == "official_token":
        regs.set_official_token(str(data.get("token", "")), clear=bool(data.get("clear_token")))
        core.store.invalidate()
        web.flash(request, "flash.saved")
    else:
        raise HTTPException(400)
    raise Redirect("/admin?tab=apps")
