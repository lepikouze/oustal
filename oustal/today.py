"""The Today page, computed in one go on the server for one person, in their time zone.

What is on it, top to bottom (same as the reference app, decisions 14 and 15):

- the head: greeting by time of day with the first name, long date, summary line, "Next at …", progress ring;
- "Needs you" (``attention``): core rules plus what apps contribute, by level then priority, 8 at most;
- "At a glance" (``glance``): figures contributed by apps;
- "Pick up where you left off" (``recent``): recently opened items, access re-checked;
- the grid: the cards of the person's apps (SDK ``today`` hook) and core cards, in the person's order;
- the Morning summary card.

Customise stores ``today_hidden`` (sections not shown) and ``today_order`` (grid order) in the account settings,
validated against the sections that exist for that person.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

from . import accounts, i18n, morning, recents
from .web import user_tz

TOP = ("attention", "glance", "recent")
BOTTOM = "morning"
CORE_GRID = [{"key": "discover", "app": "", "label_key": "today.sec.discover", "order": 1000}]
LEVELS = {"danger": 0, "warn": 1, "info": 2}
MAX_ATTENTION = 8
ATTENTION_ON_PHONE = 3


# --- Greeting ------------------------------------------------------------------------------------------------------

def first_name(user) -> str:
    """First word of the display name (or of the user name), with a capital initial."""
    raw = (user.get("display_name") or user.get("username") or "").strip()
    word = raw.replace("_", " ").replace(".", " ").split()
    if not word:
        return ""
    w = word[0]
    return w[:1].upper() + w[1:]


def greeting(t, now: datetime, user) -> str:
    """4–12 h good morning, 12–18 h good afternoon, 18–2 h good evening, 2–4 h up late (reference rules)."""
    h = now.hour
    part = "morning" if 4 <= h < 12 else "afternoon" if 12 <= h < 18 else "late" if 2 <= h < 4 else "evening"
    name = first_name(user)
    return t(f"today.greet.{part}" + ("" if name else ".anon"), name=name)


def ago(t, ts, now=None) -> str:
    """"just now", "N min ago", "N h ago", "yesterday", "N days ago", then a short date."""
    now = now or time.time()
    s = max(0, now - ts)
    if s < 60:
        return t("today.ago.now")
    if s < 3600:
        return t("today.ago.min", n=int(s // 60))
    if s < 86400:
        return t("today.ago.hour", n=int(s // 3600))
    d = int(s // 86400)
    if d < 7:
        return t("today.ago.yesterday") if d == 1 else t("today.ago.days", n=d)
    when = datetime.fromtimestamp(ts)
    return f"{when.day} {t('date.months_short')[when.month - 1]}"


# --- Layout (Customise) --------------------------------------------------------------------------------------------

def grid_sections(core, user, t):
    """Every grid card this person can have, in default order: apps' sections then core cards."""
    out = [dict(s) for s in core.host.today_sections(user)]
    for c in CORE_GRID:
        out.append({"key": c["key"], "app": "", "label": t(c["label_key"]), "order": c["order"]})
    out.sort(key=lambda s: s["order"])
    return out


def all_keys(grid):
    return list(TOP) + [s["key"] for s in grid] + [BOTTOM]


def layout(user, grid):
    """(hidden set, grid order) from the account settings: unknown keys dropped, new cards appended in default order."""
    prefs = user.get("settings") or {}
    known = all_keys(grid)
    grid_keys = [s["key"] for s in grid]
    hidden = {k for k in prefs.get("today_hidden") or [] if k in known}
    saved = [k for k in prefs.get("today_order") or [] if k in grid_keys]
    order = list(dict.fromkeys(saved)) + [k for k in grid_keys if k not in saved]
    return hidden, order


class LayoutError(ValueError):
    pass


def clean_layout(payload, grid):
    """Validate a Customise payload ``{"hidden": [...], "order": [...]}`` (either may be missing)."""
    if not isinstance(payload, dict):
        raise LayoutError("layout must be an object")
    known = set(all_keys(grid))
    grid_keys = [s["key"] for s in grid]
    out = {}
    for name, allowed in (("hidden", known), ("order", set(grid_keys))):
        if name not in payload:
            continue
        value = payload[name]
        if not isinstance(value, list) or len(value) > 200 or not all(isinstance(k, str) for k in value):
            raise LayoutError(f"{name} must be a list of section keys")
        out[name] = list(dict.fromkeys(k for k in value if k in allowed))
    return out


def save_layout(core, user, payload, grid):
    clean = clean_layout(payload, grid)
    with core.db.tx() as conn:
        if "hidden" in clean:
            accounts.set_pref(conn, user["id"], "today_hidden", clean["hidden"] or None)
        if "order" in clean:
            accounts.set_pref(conn, user["id"], "today_order", clean["order"] or None)
        fresh = accounts.get(conn, user["id"])
    hidden, order = layout(fresh, grid)
    return {"hidden": sorted(hidden), "order": order}


def customise_rows(grid, hidden, order, t):
    labels = {s["key"]: s["label"] for s in grid}
    rows = [{"key": k, "label": t(f"today.sec.{k}"), "grid": False, "shown": k not in hidden} for k in TOP]
    for i, k in enumerate(order):
        rows.append({"key": k, "label": labels[k], "grid": True, "shown": k not in hidden, "first": i == 0,
                     "last": i == len(order) - 1})
    rows.append({"key": BOTTOM, "label": t("today.sec.morning"), "grid": False, "shown": BOTTOM not in hidden})
    return rows


# --- Needs you -----------------------------------------------------------------------------------------------------

def attention(core, user, t, now_utc=None):
    """Core rules (reminders due in the last hour) and app contributions, by level, then priority; 8 at most."""
    now_utc = now_utc or datetime.now(timezone.utc)
    items = []
    tz = user_tz(user)
    for app_id, r in core.host.reminders(user, now_utc - timedelta(hours=1), now_utc):
        from .appsys.host import _app_link
        items.append({"level": "warn", "priority": 10, "icon": "bell-ring", "title": r.title,
                      "detail": t("today.attn.reminder", when=r.at.astimezone(tz).strftime("%H:%M")),
                      "link": _app_link(f"/apps/{app_id}", r.link), "card": "", "key": f"reminder:{app_id}:{r.key}"})
    from .appsys.host import _app_link, section_key
    for app_id, a in core.host.attention(user):
        level = a.level if a.level in LEVELS else "info"
        card = section_key(app_id, a.card) if a.card else ""
        items.append({"level": level, "priority": int(a.priority), "icon": a.icon or "", "title": a.title[:120],
                      "detail": (a.detail or "")[:120], "link": _app_link(f"/apps/{app_id}", a.link), "card": card or "",
                      "key": f"{app_id}:{a.key or a.title}"})
    seen, out = set(), []
    for i, item in sorted(enumerate(items), key=lambda p: (LEVELS[p[1]["level"]], p[1]["priority"], p[0])):
        if item["key"] in seen:
            continue
        seen.add(item["key"])
        item["icon"] = item["icon"] or {"danger": "circle-alert", "warn": "triangle-alert", "info": "info"}[item["level"]]
        out.append(item)
    return out[:MAX_ATTENTION]


# --- The head and the glance row -------------------------------------------------------------------------------------

def day_parts(core, user, now):
    """Merge what apps add to the day: summary bits, progress, agenda (sorted), highlights, tiles."""
    from .appsys.host import _app_link
    summary, agenda, highlights, tiles, headlines = [], [], [], [], []
    done = total = 0
    for app_id, day in core.host.days(user):
        base = f"/apps/{app_id}"
        summary += [s for s in day.summary if s][:4]
        done += max(0, int(day.done or 0))
        total += max(0, int(day.total or 0))
        for a in day.agenda:
            at = a.at.astimezone(now.tzinfo) if a.at is not None and a.at.tzinfo else a.at
            agenda.append({"title": a.title, "at": at, "end": a.end, "link": _app_link(base, a.link), "done": a.done,
                           "due": a.due, "app": app_id})
        highlights += [h for h in day.highlights if h]
        headlines += [str(h) for h in (getattr(day, "headlines", None) or []) if h][:3]
        for tile in day.tiles:
            pct = None if tile.pct is None else max(0.0, min(100.0, float(tile.pct)))
            tiles.append({"label": tile.label, "value": tile.value, "sub": tile.sub, "link": _app_link(base, tile.link),
                          "pct": pct, "over": bool(tile.over)})
    agenda.sort(key=lambda a: (a["at"] is not None, a["at"] or now))
    return {"summary": summary, "done": min(done, total), "total": total, "agenda": agenda, "highlights": highlights,
            "tiles": tiles, "headlines": headlines}


def next_up(agenda, now):
    """First item due now, else the first timed item not done whose time is still ahead."""
    for a in agenda:
        if a["due"] and not a["done"]:
            return {"due": True, "time": a["at"].strftime("%H:%M") if a["at"] else "", "title": a["title"], "link": a["link"]}
    for a in agenda:
        if a["at"] is not None and not a["done"] and a["at"] >= now:
            return {"due": False, "time": a["at"].strftime("%H:%M"), "title": a["title"], "link": a["link"]}
    return None


def ring_dash(pct, size=64, stroke=6):
    import math
    r = (size - stroke) / 2
    c = 2 * math.pi * r
    return {"size": size, "stroke": stroke, "r": round(r, 3), "c": round(c, 3), "half": size / 2,
            "offset": round(c - (max(0, min(100, pct)) / 100) * c, 3)}


# --- Core cards --------------------------------------------------------------------------------------------------------

def discover(core, user, lang):
    """"Bring more into Today": apps with Today cards that this person does not have yet (installed ones first, then
    the store catalogue already loaded in memory; the network is never called from Today). Up to four."""
    host = core.host
    mine = set(host.user_app_ids(user))
    out = []
    for app_id, loaded in sorted(host.loaded.items()):
        if app_id in mine or loaded.spec.today is None:
            continue
        info = loaded.info(lang)
        out.append({"id": app_id, "name": info["name"], "why": info["tagline"], "link": "/apps", "icon": info["icon"]})
    if user.get("role") == "admin":
        for app_id, entry in sorted((core.store._catalogue or {}).items()):
            latest = entry.get("latest") or {}
            if app_id in host.loaded or "today" not in (latest.get("provides") or []):
                continue
            out.append({"id": app_id, "name": i18n.localized(latest.get("name"), lang) or app_id,
                        "why": i18n.localized(latest.get("tagline"), lang), "link": "/apps/store",
                        "icon": latest.get("icon", "layout-grid")})
    return out[:4]


# --- Everything ----------------------------------------------------------------------------------------------------

def build(core, user, t, now=None):
    tz = user_tz(user)
    now = (now or datetime.now(timezone.utc)).astimezone(tz)
    lang = t.lang
    grid = grid_sections(core, user, t)
    hidden, order = layout(user, grid)
    parts = day_parts(core, user, now)
    cards = {c["key"]: c for c in core.host.today_cards(user)}
    found = discover(core, user, lang)
    if found:
        cards["discover"] = {"key": "discover", "core": True, "title": t("today.discover.title"), "icon": "sparkles",
                             "link": "/apps/store" if user.get("role") == "admin" else "/apps",
                             "link_label": t("today.discover.link"), "apps": found}
    shown = [cards[k] for k in order if k not in hidden and k in cards]
    pct = round(100 * parts["done"] / parts["total"]) if parts["total"] else 0
    rec = recents.listing(core, user) if "recent" not in hidden else []
    for r in rec:
        r["ago"] = ago(t, r["opened_at"])
    return {
        "now": now, "greeting": greeting(t, now, user), "date": i18n.long_date(t, now),
        "summary": " · ".join(parts["summary"]), "next": next_up(parts["agenda"], now),
        "progress": {"done": parts["done"], "total": parts["total"], "pct": pct, **ring_dash(pct)} if parts["total"] else None,
        "attention": attention(core, user, t) if "attention" not in hidden else [],
        "tiles": parts["tiles"] if "glance" not in hidden else [],
        "recents": rec, "cards": shown, "any_data": bool(cards), "hidden": hidden, "order": order,
        "customise": customise_rows(grid, hidden, order, t), "morning": morning.prefs(user),
        "show_morning": BOTTOM not in hidden, "attention_on_phone": ATTENTION_ON_PHONE,
    }
