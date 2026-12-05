"""The account page (reduced, see the spec "Compte et Réglages" § 4.1): profile, language and theme, default model,
connected accounts, notifications, password, sign out everywhere, recent activity."""
from __future__ import annotations

import time
from zoneinfo import available_timezones

from fastapi import APIRouter, Depends, HTTPException, Request

from ..ai import providers
from .. import accounts, i18n, morning, notify, security, web
from ..auth import Redirect, core_of, signed_in
from ..db import all_, log_event

router = APIRouter()
TIMEZONES = sorted(z for z in available_timezones() if "/" in z and not z.startswith(("Etc/", "SystemV/", "posix/", "right/")))


def _back(data, default="/account"):
    back = str(data.get("back") or default)
    return back if back.startswith("/") and not back.startswith("//") else default


@router.get("/account")
def account_page(request: Request, user=Depends(signed_in)):
    core = core_of(request)
    with core.db.tx() as conn:
        events = all_(conn, "SELECT * FROM security_events WHERE user_id = ? ORDER BY id DESC LIMIT 20", user["id"])
        choices = providers.choices(core, conn, user)
        default_model = providers.default_for(core, conn, user, [c["value"] for c in choices])
        telegram = accounts.get_integration(conn, core.sealer, user["id"], "telegram")
        hermes = accounts.get_integration(conn, core.sealer, user["id"], "hermes")
        from ..ai import mcp
        tokens = mcp.list_tokens(conn, user["id"])
    new_token = request.session.pop("mcp_new_token", "")
    bot = bool(core.settings.get("telegram")["bot_token"] or telegram.get("bot_token"))
    return web.render(core, request, "account/account.html", user, active="account", events=events, choices=choices,
                      default_model=default_model, telegram=telegram, hermes=hermes, bot_ready=bot,
                      colors=accounts.AVATAR_COLORS, timezones=TIMEZONES, tz=user["settings"].get("timezone") or web.DEFAULT_TZ,
                      morning=morning.prefs(user), mcp_tokens=tokens, new_token=new_token,
                      mcp_url=core.public_url(request) + "/mcp", connected=core.host.account_entries(user))


@router.post("/account/morning")
async def account_morning(request: Request, user=Depends(signed_in)):
    """Morning summary (decision 3): on/off and time; "Send one now" composes today's and delivers it at once."""
    core = core_of(request)
    data = await web.form(request)
    at = str(data.get("time", ""))
    if not morning.valid_clock(at):
        web.flash(request, "morning.err.time", "err")
        raise Redirect("/account#morning")
    morning.set_prefs(core, user["id"], data.get("on") in ("1", "on"), at)
    if data.get("test"):
        with core.db.tx() as conn:
            fresh = accounts.get(conn, user["id"])
        web.flash(request, "morning.test.sent" if morning.send(core, fresh) else "morning.test.empty")
    else:
        web.flash(request, "flash.saved")
    raise Redirect("/account#morning")


@router.post("/account/profile")
async def account_profile(request: Request, user=Depends(signed_in)):
    core = core_of(request)
    data = await web.form(request)
    name = str(data.get("display_name", "")).strip()[:80]
    color = str(data.get("avatar_color", ""))
    if color and color not in accounts.AVATAR_COLORS:
        color = ""
    email = str(data.get("email", user["email"])).strip()
    with core.db.tx() as conn:
        if email != user["email"]:
            if email and not accounts.EMAIL.match(email):
                web.flash(request, "account.err.email", "err")
                raise Redirect("/account#profile")
            other = accounts.by_email(conn, email)
            if other and other["id"] != user["id"]:
                web.flash(request, "account.err.email_taken", "err")
                raise Redirect("/account#profile")
        accounts.update(conn, user["id"], display_name=name, avatar_color=color, email=email)
        log_event(conn, "account.profile", user, request)
    web.flash(request, "flash.saved")
    raise Redirect("/account#profile")


@router.post("/account/preferences")
async def account_preferences(request: Request, user=Depends(signed_in)):
    core = core_of(request)
    data = await web.form(request)
    lang = str(data.get("lang", ""))
    theme = str(data.get("theme", user["theme"]))
    tz = str(data.get("timezone", "")) or None
    with core.db.tx() as conn:
        values = {}
        if lang in i18n.LANGS or lang == "":
            values["lang"] = lang
        if theme in accounts.THEMES:
            values["theme"] = theme
        accounts.update(conn, user["id"], **values)
        if tz is None or tz in TIMEZONES:
            accounts.set_pref(conn, user["id"], "timezone", tz)
        if "default_model" in data:
            wanted = str(data.get("default_model", ""))
            allowed = {c["value"] for c in providers.choices(core, conn, user)}
            accounts.set_pref(conn, user["id"], "default_model", wanted if wanted in allowed else None)
    web.flash(request, "flash.saved")
    raise Redirect("/account#preferences")


@router.post("/account/theme")
async def account_theme(request: Request, user=Depends(signed_in)):
    core = core_of(request)
    data = await web.form(request)
    theme = str(data.get("theme", ""))
    if theme not in accounts.THEMES:
        raise HTTPException(400)
    with core.db.tx() as conn:
        accounts.update(conn, user["id"], theme=theme)
    if request.headers.get("x-requested-with") == "fetch":
        return {"theme": theme}
    raise Redirect(_back(data, "/today"))


@router.post("/account/sidebar")
async def account_sidebar(request: Request, user=Depends(signed_in)):
    core = core_of(request)
    data = await web.form(request)
    collapsed = data.get("collapsed") == "1" if "collapsed" in data else not user["sidebar_collapsed"]
    with core.db.tx() as conn:
        accounts.update(conn, user["id"], sidebar_collapsed=int(collapsed))
    if request.headers.get("x-requested-with") == "fetch":
        return {"collapsed": collapsed}
    raise Redirect(_back(data, "/today"))


@router.post("/account/telegram")
async def account_telegram(request: Request, user=Depends(signed_in)):
    core = core_of(request)
    data = await web.form(request)
    chat_id = str(data.get("chat_id", "")).strip()[:40]
    with core.db.tx() as conn:
        if not chat_id and not data.get("bot_token"):
            accounts.remove_integration(conn, user["id"], "telegram")
        else:
            accounts.set_integration(conn, core.sealer, user["id"], "telegram",
                                     {"chat_id": chat_id, "bot_token": str(data.get("bot_token", "")).strip()},
                                     clear=("bot_token",) if data.get("clear_token") else ())
    if data.get("test"):
        notify.notify(core, user["id"], web.translator_for(core, request, user)("notif.test.title"),
                      web.translator_for(core, request, user)("notif.test.body"), "/account#notifications")
        web.flash(request, "notif.test.sent")
    else:
        web.flash(request, "flash.saved")
    raise Redirect("/account#notifications")


@router.get("/account/password")
def password_page(request: Request, user=Depends(signed_in)):
    core = core_of(request)
    return web.render(core, request, "account/password.html", user, active="account")


@router.post("/account/password")
async def password_change(request: Request, user=Depends(signed_in)):
    core = core_of(request)
    data = await web.form(request)
    current, new, confirm = (str(data.get(k, "")) for k in ("current", "new", "confirm"))
    error = None
    if user["password_hash"] and not security.check_password(current, user["password_hash"]):
        error = "pw.err.current"
    elif new != confirm:
        error = "pw.err.confirm"
    elif security.password_problems(new):
        error = "account.err.password"
    if error:
        return web.render(core, request, "account/password.html", user, status=400, error=error, active="account")
    now = time.time()
    with core.db.tx() as conn:
        accounts.set_password(conn, user["id"], new)
        accounts.update(conn, user["id"], sessions_after=now)          # signs out every other device
        log_event(conn, "password.changed", user, request)
    request.session["at"] = now + 0.001
    web.flash(request, "pw.flash.changed")
    raise Redirect("/account#security")


@router.post("/account/signout-everywhere")
async def signout_everywhere(request: Request, user=Depends(signed_in)):
    core = core_of(request)
    await web.form(request)
    with core.db.tx() as conn:
        accounts.update(conn, user["id"], sessions_after=time.time() + 0.001)
        log_event(conn, "logout.everywhere", user, request)
    request.session.clear()
    raise Redirect("/auth/login?out=1")
