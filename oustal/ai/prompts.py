"""The suggestions of the "Ask AI" panel (core API 1.10) and what the core's own pages tell the assistant.

On a page of an app, the app gives its prompts for the page (and the item) shown: ``AppSpec.ai_prompts(ctx, path)``,
written in its own locales. On a page of the core (Aujourd'hui, Tâches IA, Apps, Réglages…), the prompts are core
texts ``ask.prompts.<page>``; an entry may name the app it needs (``"needs": "tasks"``) and is left out for someone who
does not have that app. ``ask.suggest.default`` is the last resort (an app without prompts, a page without its own).
The panel shows 6 prompts at most. Each prompt is ``{"label", "text", "fill"}``: the label is shown, the text sent
(or put in the message box when ``fill``)."""
from __future__ import annotations

import json
from urllib.parse import parse_qs, urlsplit

MAX = 6

# Core pages, by path (the first prefix that matches): the key of their prompts and of their scope.
PAGES = [("/today", "today"), ("/ai-task", "aitask"), ("/apps/store", "store"), ("/apps", "apps"), ("/admin", "admin"),
         ("/account", "account"), ("/notifications", "notifications"), ("/about", "about")]


def page_key(path: str) -> str:
    p = urlsplit(path or "/").path or "/"
    for prefix, key in PAGES:
        if p == prefix or p.startswith(prefix + "/"):
            return key
    return ""


def entries(t, key, have=()) -> list[dict]:
    """The prompts kept under a core key: strings, or ``{label, send | fill, needs}``."""
    value = t(key) if t.has(key) else []
    out = []
    for e in value if isinstance(value, list) else []:
        if isinstance(e, str) and e.strip():
            out.append({"label": e, "text": e, "fill": False})
        elif isinstance(e, dict) and str(e.get("label") or "").strip():
            if e.get("needs") and e["needs"] not in have:
                continue
            fill = str(e.get("fill") or "")
            out.append({"label": e["label"], "text": fill or str(e.get("send") or "") or e["label"], "fill": bool(fill)})
    return out[:MAX]


def app_rel(app_id: str, path: str) -> str:
    """The app path of ``path`` (``/apps/meals/plan?w=…`` → ``/plan?w=…``), "/" for a page outside the app."""
    base = f"/apps/{app_id}"
    if path == base or path.startswith(base + "/") or path.startswith(base + "?"):
        rel = path[len(base):]
        return rel if rel.startswith("/") else "/" + rel
    return "/"


def for_place(core, user, t, scope: str, path: str) -> list[dict]:
    """The prompts of the panel for ``scope`` (``app:<id>`` or ``page:<name>``) at ``path`` (with its query)."""
    kind, _, name = scope.partition(":")
    have = core.host.user_app_ids(user)
    if kind == "app":
        got = core.host.ai_prompts(user, name, app_rel(name, path))
        return got[:MAX] if got else entries(t, "ask.suggest.default", have)
    key = page_key(path)
    return (entries(t, f"ask.prompts.{key}", have) if key else []) or entries(t, "ask.suggest.default", have)


def page_context(core, user, t, path: str) -> str:
    """A few lines about what a core page shows, so that its prompts can be answered (the apps add theirs through
    their tools)."""
    key = page_key(path)
    lines = []
    try:
        if key == "aitask":
            from .aitasks import describe
            tasks = core.aitasks.list(user["id"])
            for task in tasks[:30]:
                state = "on" if task["enabled"] else "paused"
                apps = ", ".join(json.loads(task["apps"] or "[]"))
                lines.append(f"- \"{task['title']}\" ({describe(task, t)}, {state}, last run: {task['last_status'] or 'never'}"
                             + (f", apps: {apps}" if apps else "") + f"): {task['prompt'][:200]}")
            lines.insert(0, "The person's AI tasks (scheduled prompts run by Oustal):" if tasks else "The person has no AI task yet.")
        elif key in ("apps", "store"):
            with core.db.tx() as conn:
                mine = core.host.user_apps(conn, user)
            lines.append("Apps on the person's Apps page (name, what it does, version):")
            for a in mine:
                lines.append(f"- {a['name']} ({a['id']} {a['version']}): {a['tagline']}")
                news = core.store.installed_news(a["id"])
                if news:
                    items = news[0].get(t.lang) or news[0].get("fr") or []
                    if items:
                        lines.append(f"  What's new in {news[0]['version']}: " + " ".join(items)[:400])
        elif key == "admin":
            tab = (parse_qs(urlsplit(path).query).get("tab") or ["users"])[0]
            if t.has(f"admin.{tab}"):
                lines.append(f"Settings tab \"{t(f'admin.{tab}')}\": {t(f'admin.{tab}.sub')}.")
        elif key == "notifications":
            from .. import notify
            items, unread = notify.inbox(core, user["id"], limit=20)
            lines.append(f"The person's notifications ({unread} unread), newest first:")
            lines += [f"- {'(unread) ' if not n['read_at'] else ''}{n['title']}" + (f": {n['body'][:160]}" if n["body"] else "")
                      for n in items]
    except Exception:                      # a page's extra lines never stop the question
        return ""
    return "\n".join(lines)[:4000]
