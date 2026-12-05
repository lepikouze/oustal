"""Page rendering inside the shell, checked forms and flash messages.

``render()`` gathers what the shell needs on every page (sidebar, pinned apps, inbox, reminder card) so that a page —
core or app — only provides its own content.
"""
from __future__ import annotations

import hashlib
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from fastapi.templating import Jinja2Templates
from jinja2 import BaseLoader, ChoiceLoader, Environment, FileSystemLoader, TemplateNotFound, select_autoescape

from . import config, i18n, icons, notify, security

HERE = Path(__file__).parent
DEFAULT_TZ = "Europe/Paris"


class AppTemplateLoader(BaseLoader):
    """Templates of loaded apps, named ``@<app id>/<path>``. Follows the active version: a template cached for an
    older version is reloaded after an update or a rollback."""

    def __init__(self, core):
        self.core = core

    def get_source(self, environment, template):
        if not template.startswith("@") or "/" not in template:
            raise TemplateNotFound(template)
        app_id, rest = template[1:].split("/", 1)
        loaded = self.core.host.loaded.get(app_id)
        if loaded is None:
            raise TemplateNotFound(template)
        source, filename, uptodate = FileSystemLoader(str(loaded.path / "templates")).get_source(environment, rest)
        version = loaded.manifest.version
        host = self.core.host

        def still_valid():
            current = host.loaded.get(app_id)
            return current is not None and current.manifest.version == version and uptodate()
        return source, filename, still_valid


def make_templates(core) -> Jinja2Templates:
    env = Environment(loader=ChoiceLoader([FileSystemLoader(str(HERE / "templates")), AppTemplateLoader(core)]),
                      autoescape=select_autoescape(["html", "xml"]), auto_reload=True)
    env.globals["icon"] = icons.icon
    env.globals["safe_link"] = security.safe_link
    env.filters["ago"] = ago
    env.filters["fromjson"] = lambda v: __import__("json").loads(v) if isinstance(v, str) and v else (v or [])
    return Jinja2Templates(env=env)


def _static_version():
    h = hashlib.sha256()
    for name in ("oustal.css", "oustal.js", "assistant.css", "assistant.js", "models.js", "integrations.js"):
        h.update((HERE / "static" / name).read_bytes())
    return h.hexdigest()[:10]


STATIC_V = None


def static_version():
    global STATIC_V
    if STATIC_V is None:
        STATIC_V = _static_version()
    return STATIC_V


def ago(ts, t=None):
    """Short relative time ("à l'instant", "il y a 5 min"…)."""
    if not ts:
        return ""
    delta = max(0, time.time() - float(ts))
    if t is None:
        return datetime.fromtimestamp(ts).strftime("%d/%m %H:%M")
    if delta < 60:
        return t("time.now")
    if delta < 3600:
        return t("time.min", n=int(delta // 60))
    if delta < 86400:
        return t("time.hour", n=int(delta // 3600))
    if delta < 7 * 86400:
        return t("time.day", n=int(delta // 86400))
    return datetime.fromtimestamp(ts).strftime("%d/%m/%Y")


def user_tz(user) -> ZoneInfo:
    try:
        return ZoneInfo((user or {}).get("settings", {}).get("timezone") or DEFAULT_TZ)
    except Exception:
        return ZoneInfo(DEFAULT_TZ)


def translator_for(core, request, user, extra=None) -> i18n.Translator:
    lang = i18n.pick(user, request.headers.get("accept-language", ""), core.default_lang)
    return i18n.Translator(lang, extra)


async def form(request):
    """The posted form, once its CSRF token is checked."""
    data = await request.form()
    if not security.csrf_ok(request.session, data.get("_csrf") or request.headers.get("x-csrf-token")):
        raise HTTPException(403, "csrf")
    return data


def check_csrf_header(request):
    if not security.csrf_ok(request.session, request.headers.get("x-csrf-token")):
        raise HTTPException(403, "csrf")


def flash(request, key, kind="ok", **kw):
    request.session["flash"] = {"key": key, "kind": kind, "kw": kw}


def shell_context(core, request, user, t):
    """Sidebar data: pinned apps with their badges, the reminder card, the inbox."""
    if not user:
        return {}
    host = core.host
    from . import whatsnew
    with core.db.tx() as conn:
        pins = host.pinned_for(conn, user)
        mine = [r[0] for r in conn.execute("SELECT app_id FROM user_apps WHERE user_id = ?", (user["id"],))]
        core_new = whatsnew.core_unseen(conn, user)
    unseen_news = whatsnew.unseen(core, user, mine)
    inbox_items, unread = notify.inbox(core, user["id"], limit=12)
    badges = host.badges(user, [p["id"] for p in pins])
    for p in pins:
        p["badge"] = badges.get(p["id"])
    reminder = host.next_reminder(user)
    icons_for_search = {"sun", "workflow", "layout-grid", "shield-check", "message-square-plus", "blocks", "store", "inbox",
                        "settings", "zap", "compass", "arrow-right", "message-square", "sparkles"} | {a.manifest.icon for a in host.loaded.values()}
    for loaded in host.loaded.values():
        icons_for_search |= {c.icon for c in loaded.spec.commands if getattr(c, "icon", "")}
    from .ai import store as chat_store
    with core.db.tx() as conn:
        recents = chat_store.recents(conn, user["id"], user_tz(user))
    return {"pins": pins, "inbox": inbox_items, "unread": unread, "reminder": reminder, "recents": recents,
            "search_icons": sorted(icons_for_search), "unseen_news": unseen_news, "core_news_new": core_new}


def render(core, request, name, user=None, status=200, t=None, **extra):
    t = t or translator_for(core, request, user)
    message = request.session.pop("flash", None)
    theme = (user or {}).get("theme") or "system"
    context = {
        "request": request, "user": user, "t": t, "lang": t.lang, "langs": i18n.LANGS,
        "csrf": security.csrf_token(request.session), "theme": theme, "path": request.url.path,
        "v": static_version(), "apps_v": hashlib.sha256(core.host.colour_css().encode()).hexdigest()[:10], "version": config.VERSION, "build": core.config.build,
        "flash": message, "collapsed": bool((user or {}).get("sidebar_collapsed")), "ago": lambda ts: ago(ts, t),
        "active": extra.pop("active", ""),
    }
    context.update(shell_context(core, request, user, t))
    context.update(extra)
    if user:
        context.update(ask_place(core, request, user, t, context.get("app"), context["active"]))
        from . import integrations                  # what the composers offer (Settings → Assistant)
        context["extras"] = integrations.enabled(core)
    return core.templates.TemplateResponse(request, name, context, status_code=status)


def ask_place(core, request, user, t, app, active):
    """The place of the Ask AI panel on this page (its thread) and its suggestions for the page shown (core API 1.10)."""
    from .ai import prompts
    if app:
        scope, place = "app:" + app["id"], app["name"]
    else:
        scope, place = "page:" + ((active or "page").replace(":", "-").replace("ai-task", "aitask")), t("ask.place.oustal")
    path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    try:
        found = prompts.for_place(core, user, t, scope, path)
    except Exception:                      # suggestions never stop a page
        found = []
    return {"ask_scope": scope, "ask_place": place, "ask_prompts": found}
