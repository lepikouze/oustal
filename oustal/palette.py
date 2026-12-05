"""The "Add anything" palette (Ctrl K): keyword search across Oustal, "Create" entries and plain-language commands.

For what is typed, :func:`build` returns sections in this order (same as the reference app):

- **Do**: a command said outright ("tâche acheter du pain demain", "task buy bread tomorrow", "va à apps") — it is
  preselected, Enter does it;
- **Suggestion**: a command guessed from free text (``Command.guess``, a bare place name) — offered, never preselected;
- **Create**: the "Create" entries of the person's apps (all of them when nothing is typed; those whose words match
  when 3+ characters and at most 3 words are typed);
- **Go to**: places of Oustal and the person's apps whose name matches;
- one section per app with search results (``search`` hook), keyword search (decision 10).

Commands come from apps (SDK ``commands``): a "New task" entry exists only when a tasks app is installed. Triggers are
matched in both languages whatever the interface language (decision 1), without case or accents.
"""
from __future__ import annotations

import re

from . import i18n
from .appsys.host import _app_link
from oustal_sdk.when import fold

MAX_CREATE = 4
ASK_TRIGGERS = {"fr": ["demande a l'ia", "demander a l'ia", "demande a oustal", "demande", "demander", "question"],
                "en": ["ask ai", "ask oustal", "ask"]}
NEW_CHAT_TRIGGERS = {"fr": ["nouvelle discussion", "nouveau chat", "discussion"], "en": ["new chat", "chat"]}
GOTO_TRIGGERS = {"fr": ["aller a", "va a", "va sur", "ouvre", "ouvrir", "affiche", "afficher", "montre-moi", "montre moi"],
                 "en": ["go to", "goto", "open", "show me", "show", "take me to", "switch to"]}


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", fold(text or "")).strip()


def places(core, user, t):
    """Where "Go to" can take this person: core pages and their apps (names in both languages)."""
    out = [
        {"key": "today", "title": t("nav.today"), "link": "/today", "icon": "sun", "aliases": ["today", "aujourd'hui", "accueil", "home"]},
        {"key": "chat", "title": t("nav.new_chat"), "link": "/chat", "icon": "message-square-plus", "aliases": ["chat", "discussion", "nouvelle discussion", "new chat"]},
        {"key": "ai-task", "title": t("nav.ai_task"), "link": "/ai-task", "icon": "workflow", "aliases": ["ai task", "ai tasks", "taches ia"]},
        {"key": "apps", "title": t("nav.apps"), "link": "/apps", "icon": "blocks", "aliases": ["apps", "applications", "mes apps"]},
        {"key": "store", "title": t("apps.get"), "link": "/apps/store", "icon": "store", "aliases": ["store", "magasin", "get apps", "obtenir des apps"]},
        {"key": "account", "title": t("nav.account"), "link": "/account", "icon": "shield-check", "aliases": ["account", "compte", "mon compte", "profil", "profile"]},
        {"key": "notifications", "title": t("nav.notifications"), "link": "/notifications", "icon": "inbox", "aliases": ["notifications", "inbox", "boite de reception"]},
    ]
    if user.get("role") == "admin":
        out.append({"key": "settings", "title": t("nav.settings"), "link": "/admin", "icon": "settings", "aliases": ["settings", "reglages", "admin", "parametres"]})
    with core.db.tx() as conn:
        mine = core.host.user_apps(conn, user)
    for a in mine:
        if not a["loaded"]:
            continue
        m = core.host.loaded[a["id"]].manifest
        names = [i18n.localized(m.name, lang) for lang in i18n.LANGS] + [a["id"]]
        out.append({"key": "app:" + a["id"], "title": a["name"], "link": f"/apps/{a['id']}/", "icon": a["icon"], "aliases": names,
                    "app": a["id"]})
    for p in out:
        p["match"] = sorted({norm(x) for x in [p["title"], *p["aliases"]] if x}, key=len, reverse=True)
    return out


def find_place(found_places, text, exact=False):
    q = norm(text)
    if not q:
        return None
    for p in found_places:
        if q in p["match"]:
            return p
    if exact:
        return None
    for p in found_places:
        if any(m.startswith(q) for m in p["match"]):
            return p
    return None


def _lang_order(lang):
    return [lang] + [x for x in i18n.LANGS if x != lang]


def _trigger_rx(words: str) -> str:
    return re.escape(words).replace(chr(92) + " ", r"\s+")


def match_trigger(text, triggers_by_lang, lang):
    """The text after the longest trigger that starts ``text`` (``""`` for the trigger alone), else None.

    Core API 1.9: a trigger may hold "…" for the text in the middle ("ajoute … aux courses"): it matches when the text
    starts with the words before "…" and ends with the words after it, and gives the text in between (never empty).
    Its length for "the longest trigger wins" is that of both parts."""
    folded = fold(text)
    if len(folded) != len(text):                 # fold keeps positions; anything else falls back to the folded text
        text = folded
    best = None                                  # (matched length, text after or between)
    for code in _lang_order(lang):
        for trig in (triggers_by_lang or {}).get(code) or []:
            if "…" in trig or "..." in trig:
                pre, _, post = trig.replace("...", "…").partition("…")
                fp, fs = norm(pre), norm(post)
                if not fp or not fs:
                    continue
                m = re.match(rf"\s*{_trigger_rx(fp)}\s+(.+?)\s+{_trigger_rx(fs)}\s*[.!]?\s*$", folded)
                if m and m.group(1).strip():
                    length = len(folded) - len(m.group(1))
                    if best is None or length > best[0]:
                        best = (length, text[m.start(1):m.end(1)].strip())
                continue
            ft = norm(trig)
            if not ft:
                continue
            m = re.match(rf"\s*{_trigger_rx(ft)}(?:\s*:\s*|\s+|$)", folded)
            if m and (best is None or m.end() > best[0]):
                best = (m.end(), text[m.end():].strip())
    if best is None:
        return None
    return best[1]


def _command_row(core, user, app_id, command, text, sure):
    loaded = core.host.loaded[app_id]
    t = core.host.translator(app_id, user)
    title, detail = None, ""
    if command.preview is not None and text:
        got = core.host.call(app_id, user, "preview", lambda ctx: command.preview(ctx, text))
        title, detail = (got[0], got[1]) if isinstance(got, (tuple, list)) and len(got) == 2 else (got, "")
    if not title:
        title = t(command.label) + (f" : « {text} »" if t.lang == "fr" and text else f': "{text}"' if text else "")
    app_name = loaded.info(t.lang)["name"]
    return {"kind": "command", "command": f"{app_id}:{command.name}", "text": text, "title": str(title)[:200],
            "detail": str(detail or "")[:200], "badge": core_t(core, user)("palette.in_app", app=app_name),
            "icon": command.icon or loaded.manifest.icon, "sure": sure}


def core_t(core, user):
    return i18n.Translator(i18n.pick(user, "", core.config.default_lang))


def interpret(core, user, query, t, found_places=None):
    """(do row or None, suggestion rows). ``do`` is a command said outright; suggestions are guesses."""
    query = (query or "").strip()
    if not query:
        return None, []
    lang = t.lang
    best = None
    for app_id, command in core.host.commands(user):
        rest = match_trigger(query, command.triggers, lang)
        if rest is None:
            continue
        length = len(query) - len(rest)
        if best is None or length > best[0]:
            best = (length, app_id, command, rest)
    found_places = found_places if found_places is not None else places(core, user, t)
    ask = match_trigger(query, ASK_TRIGGERS, lang)
    if ask:
        length = len(query) - len(ask)
        if best is None or length >= best[0]:
            return _ask_row(ask, t, True), []
    rest = match_trigger(query, GOTO_TRIGGERS, lang)
    if rest:
        place = find_place(found_places, rest)
        length = len(query) - len(rest)
        if place and (best is None or length > best[0]):
            return _goto_row(place, t, sure=True), []
    if best is not None and (best[3] or not best[2].needs_text):
        _, app_id, command, rest = best
        return _command_row(core, user, app_id, command, rest, True), []
    suggestions = []
    for app_id, command in core.host.commands(user):
        if command.guess is None:
            continue
        if core.host.call(app_id, user, "guess", lambda ctx: bool(command.guess(ctx, query)), default=False):
            suggestions.append(_command_row(core, user, app_id, command, query, False))
            break
    place = find_place(found_places, query, exact=True)
    if place:
        suggestions.append(_goto_row(place, t, sure=False))
    return None, suggestions


def _ask_row(text, t, sure):
    """"Ask …": a new chat that sends the question at once."""
    from urllib.parse import quote
    return {"kind": "link", "link": "/chat?q=" + quote(text[:500]), "title": t("palette.ask", text=text[:120]), "detail": "",
            "icon": "sparkles", "sure": sure, "badge": t("palette.ask.badge")}


def _goto_row(place, t, sure):
    return {"kind": "link", "link": place["link"], "title": t("palette.goto", place=place["title"]), "detail": "",
            "icon": place["icon"], "sure": sure}


def create_rows(core, user, query, t):
    """The "Create" entries: all of them for an empty box, else those whose words every typed word starts."""
    words = norm(query).split()
    if words and (len(norm(query)) < 3 or len(words) > 3):
        return []
    rows = []
    core_entries = [
        {"kind": "link", "link": "/chat", "title": t("nav.new_chat"), "detail": "Oustal", "icon": "message-square-plus", "sure": False,
         "vocab": norm(" ".join([t("nav.new_chat"), "chat discussion conversation ia ai"]))},
        {"kind": "create", "command": "", "prefill": t("palette.ask.prefill") + " ", "title": t("palette.ask.entry"), "detail": "Oustal",
         "icon": "sparkles", "sure": False, "vocab": norm(" ".join([t("palette.ask.entry"), "ask demander question ia ai"]))},
    ]
    core_rows = []
    for entry in core_entries:                # the core's own entries only answer words ("discussion", "demander", "ask"…)
        vocab = entry.pop("vocab").split()
        if words and all(any(v.startswith(w) for v in vocab) for w in words):
            core_rows.append(entry)
    for app_id, command in core.host.commands(user):
        at = core.host.translator(app_id, user)
        label = at(command.label)
        if words:
            vocab = norm(" ".join([label, at(command.hint) if command.hint else ""] +
                              [" ".join(v) if isinstance(v, list) else str(v) for v in (command.words or {}).values()] +
                              [" ".join(v) for v in (command.triggers or {}).values()])).split()
            if not all(any(v.startswith(w) for v in vocab) for w in words):
                continue
        loaded = core.host.loaded[app_id]
        triggers = (command.triggers or {}).get(t.lang) or next(iter((command.triggers or {}).values()), [])
        row = {"kind": "create", "command": f"{app_id}:{command.name}", "title": label,
               "detail": at(command.hint) if command.hint else loaded.info(t.lang)["name"],
               "icon": command.icon or loaded.manifest.icon, "sure": False}
        if command.needs_text and triggers:
            row["prefill"] = triggers[0] + " "
        elif command.run is None:
            row["kind"], row["link"] = "link", _app_link(f"/apps/{app_id}", command.link or "/")
        rows.append(row)
    rows += core_rows
    return rows if not words else rows[:MAX_CREATE]


def search_sections(core, user, query, t, found_places):
    out = []
    q = norm(query)
    if len(q) >= 2:
        goto = [p for p in found_places if any(q in m for m in p["match"])][:5]
        if goto:
            out.append({"id": "goto", "label": t("palette.group.goto"), "icon": "compass",
                        "rows": [{"kind": "link", "link": p["link"], "title": p["title"], "detail": "", "icon": p["icon"]}
                                 for p in goto]})
    if len(q) >= 2:
        groups = {}
        for r in core.host.search(user, query, limit=40):
            g = groups.setdefault(r["app"], {"id": "app:" + r["app"], "label": r["app_name"], "icon": "", "rows": []})
            if len(g["rows"]) < 8:
                g["rows"].append({"kind": "link", "link": r["link"], "title": r["title"], "detail": r["detail"], "icon": r["icon"]})
        out += list(groups.values())
    if len(q) >= 2:
        chats = chat_rows(core, user, query, t)
        if chats:
            out.insert(0, {"id": "chats", "label": t("palette.group.chats"), "icon": "message-square", "rows": chats})
    return out


def chat_rows(core, user, query="", t=None, since=None, until=None, limit=8):
    """The person's chats matching the words (keyword search, decision 10), within a period when one is given."""
    from .ai import store as chat_store
    with core.db.tx() as conn:
        found = chat_store.search(conn, user["id"], query, since=since, until=until, limit=limit)
    return [{"kind": "link", "link": f"/chat/{r['id']}", "title": r["title"] or t("nav.new_chat"), "detail": r["snippet"],
             "icon": "message-square"} for r in found]


def period(value, frm, to, tz, now=None):
    """(since, until, label key) of the palette's Date filter: today, yesterday, 7d, 30d, month, or a custom range."""
    from datetime import datetime, timedelta
    now = now or datetime.now(tz)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if value == "today":
        return start.timestamp(), None
    if value == "yesterday":
        return (start - timedelta(days=1)).timestamp(), start.timestamp()
    if value == "7d":
        return (start - timedelta(days=7)).timestamp(), None
    if value == "30d":
        return (start - timedelta(days=30)).timestamp(), None
    if value == "month":
        return start.replace(day=1).timestamp(), None
    if value == "custom":
        def day(s):
            try:
                d = datetime.strptime(s, "%Y-%m-%d")
                return d.replace(tzinfo=tz)
            except (ValueError, TypeError):
                return None
        a, b = day(frm), day(to)
        if a is None and b is None:
            return None, None
        return (a.timestamp() if a else None), ((b + timedelta(days=1)).timestamp() if b else None)
    return None, None


def build(core, user, query, t, when="", frm="", to=""):
    query = (query or "").strip()[:200]
    if when:
        from .web import user_tz
        since, until = period(when, frm, to, user_tz(user))
        if since is not None or until is not None:
            rows = chat_rows(core, user, query, t, since=since, until=until, limit=30)
            label = t("palette.date.count", n=len(rows))
            return {"query": query, "sections": [{"id": "chats", "label": label, "icon": "message-square", "rows": rows}] if rows else [],
                    "preselect": 0 if rows else -1, "count": len(rows), "dated": True,
                    "none": t("palette.date.none") if not query else ""}
    found_places = places(core, user, t)
    do, suggestions = interpret(core, user, query, t, found_places)
    sections = []
    if do:
        sections.append({"id": "do", "label": t("palette.group.do"), "icon": "zap", "rows": [do]})
    if suggestions:
        sections.append({"id": "suggestion", "label": t("palette.group.suggestion"), "icon": "", "rows": suggestions})
    create = create_rows(core, user, query, t) if not do else []
    if create:
        sections.append({"id": "create", "label": t("palette.group.create"), "icon": "", "rows": create})
    results = search_sections(core, user, query, t, found_places) if query else []
    suggested = {r.get("link") for r in suggestions if r["kind"] == "link"} | ({do["link"]} if do and do["kind"] == "link" else set())
    for sec in results:
        if sec["id"] == "goto":
            sec["rows"] = [r for r in sec["rows"] if r["link"] not in suggested]
    results = [sec for sec in results if sec["rows"]]
    sections += results
    # Preselected row: a command said outright, else the first search result (never a guess).
    flat = [(s["id"], r) for s in sections for r in s["rows"]]
    preselect = -1
    if do:
        preselect = 0
    else:
        for i, (sid, _) in enumerate(flat):
            if sid not in ("suggestion", "create"):
                preselect = i
                break
    return {"query": query, "sections": sections, "preselect": preselect, "count": len(flat)}


def run(core, user, ref, text):
    """Do the command ``app:name`` with ``text``. Returns ``{"message", "link"}``; raises KeyError / ValueError."""
    app_id, _, name = str(ref).partition(":")
    command = next((c for a, c in core.host.commands(user) if a == app_id and c.name == name), None)
    if command is None:
        raise KeyError(ref)
    text = (text or "").strip()[:500]
    base = f"/apps/{app_id}"
    if command.run is None:
        return {"message": "", "link": _app_link(base, command.link or "/"), "navigate": True}
    if command.needs_text and not text:
        raise ValueError("empty")
    with core.host.context(app_id, user) as ctx:
        result = command.run(ctx, text)
    message = getattr(result, "message", "") or ""
    link = getattr(result, "link", "") or ""
    return {"message": message[:300], "link": _app_link(base, link) if link else "", "navigate": False}
