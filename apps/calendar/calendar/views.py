"""What the pages show: the day / week / month / schedule grids, built on the server (no layout in JavaScript: times
become CSS grid rows of 15 minutes, overlapping events share the width in lanes), and the words for dates in French
and English. Extras drawn with the events: public holidays (``holidays`` library) and dated tasks (read from the Tasks
app through its public action ``tasks__tasks_between``, never by importing it)."""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, time, timedelta

from . import model, recur

log = logging.getLogger("oustal.apps.calendar")
WORDS = recur.WORDS
MONTH_SHORT = {"fr": ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."],
               "en": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]}
SLOT = 15                       # minutes per grid row


def lang(ctx):
    return "en" if ctx.lang == "en" else "fr"


def clock(dt: datetime, tz) -> str:
    return dt.astimezone(tz).strftime("%H:%M")


def short_day(ctx, d: date) -> str:
    L = lang(ctx)
    if L == "fr":
        return f"{WORDS['fr']['short'][d.weekday()]} {d.day} {MONTH_SHORT['fr'][d.month - 1]}"
    return f"{WORDS['en']['short'][d.weekday()]} {d.day} {MONTH_SHORT['en'][d.month - 1]}"


def long_day(ctx, d: date, year=True) -> str:
    L = lang(ctx)
    w = WORDS[L]
    if L == "fr":
        return f"{w['days'][d.weekday()]} {d.day} {w['months'][d.month - 1]}" + (f" {d.year}" if year else "")
    return f"{w['days'][d.weekday()]} {d.day} {w['months'][d.month - 1]}" + (f" {d.year}" if year else "")


def month_title(ctx, d: date) -> str:
    return f"{WORDS[lang(ctx)]['months'][d.month - 1]} {d.year}"


def when_text(ctx, o) -> str:
    """"sam. 5 déc., 20:00 – 23:00", "sam. 5 – lun. 7 déc." for an occurrence, in the person's time zone."""
    tz = model.user_tz(ctx)
    if o["all_day"]:
        last = o["end"] - timedelta(days=1)
        if last <= o["start"]:
            return short_day(ctx, o["start"])
        return f"{short_day(ctx, o['start'])} – {short_day(ctx, last)}"
    s, e = o["start"].astimezone(tz), o["end"].astimezone(tz)
    if s.date() == e.date() or (e - s) < timedelta(hours=24) and e.time() == time(0):
        return f"{short_day(ctx, s.date())}, {s:%H:%M} – {e:%H:%M}"
    return f"{short_day(ctx, s.date())}, {s:%H:%M} – {short_day(ctx, e.date())}, {e:%H:%M}"


def zone_note(ctx, o) -> str:
    """"14:00 à New York" when an event was written in another time zone than the person's."""
    if o["all_day"] or not o.get("tz"):
        return ""
    mine = model.tz_name(ctx)
    if o["tz"] in (mine, "UTC"):
        return ""
    other = o["start"].astimezone(recur.zone(o["tz"]))
    place = o["tz"].split("/")[-1].replace("_", " ")
    return ctx.t("cal.zone_note", time=other.strftime("%H:%M"), place=place)


# --- Ranges ----------------------------------------------------------------------------------------------------------

def week_start_of(d: date, week_start: int) -> date:
    first = 0 if week_start != 6 else 6
    return d - timedelta(days=(d.weekday() - first) % 7)


def view_range(view: str, d: date, week_start: int) -> tuple[date, date]:
    if view == "day":
        return d, d + timedelta(days=1)
    if view == "week":
        a = week_start_of(d, week_start)
        return a, a + timedelta(days=7)
    if view == "month":
        first = d.replace(day=1)
        a = week_start_of(first, week_start)
        nxt = (first + timedelta(days=32)).replace(day=1)
        b = week_start_of(nxt - timedelta(days=1), week_start) + timedelta(days=7)
        return a, b
    return d, d + timedelta(days=30)


def step(view: str, d: date, sign: int) -> date:
    if view == "day":
        return d + timedelta(days=sign)
    if view == "week":
        return d + timedelta(days=7 * sign)
    if view == "month":
        m = d.month - 1 + sign
        y = d.year + m // 12
        m = m % 12 + 1
        return date(y, m, min(d.day, 28))
    return d + timedelta(days=30 * sign)


def short_title_for(ctx, view, d, week_start):
    """The title on a phone: "nov. 2026", "sam. 28 nov."."""
    if view == "day":
        return short_day(ctx, d)
    if view == "week":
        d = view_range("week", d, week_start)[0] + timedelta(days=3)
    return f"{MONTH_SHORT[lang(ctx)][d.month - 1]} {d.year}"


def title_for(ctx, view, d, week_start):
    if view == "day":
        return long_day(ctx, d)
    if view == "week":
        a, b = view_range("week", d, week_start)
        last = b - timedelta(days=1)
        if a.month == last.month:
            return month_title(ctx, a)
        L = lang(ctx)
        return f"{MONTH_SHORT[L][a.month - 1]} – {MONTH_SHORT[L][last.month - 1]} {last.year}"
    return month_title(ctx, d)


# --- Extras: holidays and tasks --------------------------------------------------------------------------------------

_HOLIDAYS: dict = {}


def holiday_countries() -> list[tuple[str, str]]:
    try:
        from holidays import registry
    except ImportError:
        return []
    out = []
    for _mod, info in registry.COUNTRIES.items():
        name = re.sub(r"(?<!^)(?=[A-Z])", " ", info[0])
        out.append((info[1], name))
    return sorted(out, key=lambda x: x[1])


def holidays_in(country: str, a: date, b: date, lang_code="fr") -> list[dict]:
    if not country:
        return []
    try:
        import holidays
    except ImportError:
        return []
    out = []
    for year in range(a.year, b.year + 1):
        key = (country, year, lang_code)
        if key not in _HOLIDAYS:
            try:
                probe = holidays.country_holidays(country)
                langs = getattr(probe, "supported_languages", ()) or ()
                want = "fr" if lang_code == "fr" else "en_US"
                kw = {"language": want} if want in langs else {}
                _HOLIDAYS[key] = sorted(holidays.country_holidays(country, years=year, **kw).items())
            except (NotImplementedError, KeyError, ValueError):
                _HOLIDAYS[key] = []
            if len(_HOLIDAYS) > 100:
                _HOLIDAYS.clear()
        for d, name in _HOLIDAYS.get(key, []):
            if a <= d < b:
                out.append({"day": d, "title": name})
    return out


def tasks_available(ctx) -> bool:
    try:
        return "tasks__tasks_between" in ctx.actions()
    except Exception:
        return False


def tasks_in(ctx, a: date, b: date) -> list[dict]:
    """Dated tasks from the Tasks app (decision: through its public action, so both apps stay separate)."""
    if not tasks_available(ctx):
        return []
    try:
        got = ctx.call_action("tasks__tasks_between", start=a.isoformat(), end=b.isoformat())
    except Exception as exc:
        log.warning("calendar: tasks not available: %s", exc)
        return []
    out = []
    for t in got.get("tasks", [])[:500]:
        try:
            d = date.fromisoformat(t["due"])
        except (KeyError, ValueError, TypeError):
            continue
        out.append({**t, "day": d, "link": "/apps/tasks" + (t.get("link") or "/")})
    return out


def meals_available(ctx) -> bool:
    try:
        return "meals__meals_between" in ctx.actions()
    except Exception:
        return False


def meals_in(ctx, a: date, b: date) -> list[dict]:
    """The meals planned in the Meals app (its public action ``meals__meals_between``: read only, no event is made),
    shown as all-day entries "Soir · Gratin" with the "Repas" switch of "Also show"."""
    if not meals_available(ctx):
        return []
    try:
        got = ctx.call_action("meals__meals_between", start=a.isoformat(), end=b.isoformat())
    except Exception as exc:
        log.warning("calendar: meals not available: %s", exc)
        return []
    out = []
    for m in got.get("meals", [])[:500]:
        try:
            d = date.fromisoformat(m["date"])
        except (KeyError, ValueError, TypeError):
            continue
        out.append({"day": d, "title": str(m.get("title") or "")[:120], "slot": str(m.get("slot_label") or ""),
                    "time": str(m.get("time") or "")[:5], "link": "/apps/meals" + str(m.get("link") or "/plan")})
    return out


def extras(ctx, prefs, a: date, b: date) -> dict:
    hol = holidays_in(prefs["holidays"], a, b, lang(ctx))
    tasks = visible_tasks(prefs, tasks_in(ctx, a, b)) if prefs["show_tasks"] else []
    meals = meals_in(ctx, a, b) if prefs.get("show_meals", True) else []
    return {"holidays": hol, "tasks": tasks, "meals": meals}


def meal_entry(m, order=None) -> dict:
    out = {"kind": "meal", "title": m["title"], "slot": m["slot"], "link": m["link"], "time": m["time"], "sort": m["time"]}
    if order is not None:
        out["order"] = order
    return out


def visible_tasks(prefs, tasks) -> list[dict]:
    """A dated task carrying a label unticked in the side panel is hidden, like an event with that label (the tags are
    the person's own core tags, decision 13; Tasks gives their ids in ``tag_ids``)."""
    hidden = set(prefs["hidden_tags"])
    if not hidden:
        return tasks
    return [t for t in tasks if not (hidden & {x for x in (t.get("tag_ids") or []) if isinstance(x, int)})]


# --- Building the grids -------------------------------------------------------------------------------------------------

def _visible(ctx, prefs, occs):
    hidden = set(prefs["hidden_tags"])
    return [o for o in occs if not (o["label"] and o["label"].id in hidden)]


def item(ctx, o, tz) -> dict:
    """One occurrence as the templates draw it."""
    link = f"/e/{o['id']}" + (f"?occ={o['stamp']}" if o["recurring"] and not o["override"] else "")
    label_cls = f"o-tagc-{o['label'].tone}" if o["label"] else ""
    d = {"kind": "event", "key": o["key"], "title": o["title"], "link": link, "id": o["id"], "stamp": o["stamp"],
         "color": o["color_class"], "label_class": label_cls, "all_day": o["all_day"], "busy": o["busy"],
         "location": o["location"], "recurring": o["recurring"], "can_edit": o["can_edit"], "calendar": o["calendar"]}
    if not o["all_day"]:
        s, e = o["start"].astimezone(tz), o["end"].astimezone(tz)
        d.update({"start_local": s, "end_local": e, "time": s.strftime("%H:%M"), "until": e.strftime("%H:%M"),
                  "start_iso": o["start"].isoformat(), "end_iso": o["end"].isoformat()})
    else:
        d.update({"start_iso": o["start"].isoformat(), "end_iso": o["end"].isoformat()})
    return d


def _lanes(segs):
    """Overlapping events side by side: each gets ``lane`` and ``lanes`` (columns of a 12-column day grid)."""
    segs.sort(key=lambda s: (s["r0"], -s["r1"]))
    groups, current, end = [], [], 0
    for s in segs:
        if current and s["r0"] >= end:
            groups.append(current)
            current, end = [], 0
        current.append(s)
        end = max(end, s["r1"])
    if current:
        groups.append(current)
    for g in groups:
        lanes_end = []
        for s in g:
            for i, e in enumerate(lanes_end):
                if s["r0"] >= e:
                    s["lane"] = i
                    lanes_end[i] = s["r1"]
                    break
            else:
                s["lane"] = len(lanes_end)
                lanes_end.append(s["r1"])
        n = min(len(lanes_end), 6)
        n = {5: 6}.get(n, n)
        for s in g:
            s["lane"] = min(s["lane"], n - 1)
            width = 12 // n
            s["c0"] = s["lane"] * width + 1
            s["c1"] = s["c0"] + width
    return segs


def time_grid(ctx, prefs, a: date, b: date) -> dict:
    """Day or week: per day the all-day row and the timed segments (rows of 15 minutes, 1–97)."""
    tz = model.user_tz(ctx)
    start, _ = recur.day_bounds(a, tz)
    end, _ = recur.day_bounds(b, tz)
    occs = _visible(ctx, prefs, model.occurrences(ctx, start, end))
    ex = extras(ctx, prefs, a, b)
    today = ctx.now().date()
    days = []
    d = a
    while d < b:
        days.append({"date": d, "iso": d.isoformat(), "is_today": d == today, "weekday": WORDS[lang(ctx)]["short"][d.weekday()].rstrip(".").upper(),
                     "allday": [], "segs": [], "past": d < today})
        d += timedelta(days=1)
    by_day = {x["date"]: x for x in days}
    for h in ex["holidays"]:
        if h["day"] in by_day:
            by_day[h["day"]]["allday"].append({"kind": "holiday", "title": h["title"]})
    for o in occs:
        it = item(ctx, o, tz)
        if o["all_day"]:
            d = max(o["start"], a)
            while d < min(o["end"], b):
                by_day[d]["allday"].append({**it, "cont_left": d > o["start"], "cont_right": d + timedelta(days=1) < o["end"]})
                d += timedelta(days=1)
            continue
        s, e = o["start"].astimezone(tz), o["end"].astimezone(tz)
        d = max(s.date(), a)
        while d < b and d <= e.date():
            day_a = datetime.combine(d, time(0), tzinfo=tz)
            seg_s = max(s, day_a)
            seg_e = min(e, datetime.combine(d + timedelta(days=1), time(0), tzinfo=tz))
            if seg_e > seg_s or (seg_e == seg_s and s == e):
                m0 = (seg_s.hour * 60 + seg_s.minute)
                m1 = (seg_e - day_a).total_seconds() / 60 if seg_e.date() == d else 24 * 60
                r0 = m0 // SLOT + 1
                r1 = max(r0 + 2, int(-(-m1 // SLOT)) + 1)
                r1 = min(r1, 97)
                r0 = min(r0, 95)
                by_day[d]["segs"].append({**it, "r0": int(r0), "r1": int(r1), "short": (seg_e - seg_s) <= timedelta(minutes=45),
                                          "cont_top": seg_s > s, "cont_bottom": seg_e < e})
            d += timedelta(days=1)
    for t in ex["tasks"]:
        x = by_day.get(t["day"])
        if x is None:
            continue
        task = {"kind": "task", "title": t["title"], "link": t["link"], "id": t["id"], "list": t.get("list") or "", "done": t.get("done")}
        if t.get("time"):
            h, mi = (int(v) for v in t["time"].split(":"))
            r0 = (h * 60 + mi) // SLOT + 1
            x["segs"].append({**task, "r0": r0, "r1": min(97, r0 + 2), "time": t["time"], "short": True})
        else:
            x["allday"].append(task)
    for m in ex["meals"]:
        x = by_day.get(m["day"])
        if x is not None:
            x["allday"].append(meal_entry(m))
    for x in days:
        x["allday"].sort(key=lambda i: ({"holiday": 0, "event": 1, "task": 2, "meal": 3}[i["kind"]], i.get("time") or ""))
        _lanes(x["segs"])
    now = ctx.now()
    now_row = (now.hour * 60 + now.minute) // SLOT + 1
    hours = [{"label": f"{h:02d}:00", "row": h * 4 + 1} for h in range(24)]
    tz2 = prefs.get("tz2") or ""
    if tz2:
        z2 = recur.zone(tz2)
        for h in hours:
            local = datetime.combine(a, time(int(h["label"][:2])), tzinfo=tz)
            h["label2"] = local.astimezone(z2).strftime("%H:%M")
    return {"days": days, "hours": hours, "now_row": now_row, "now_label": now.strftime("%H:%M"),
            "has_allday": any(x["allday"] for x in days), "tz2": tz2.split("/")[-1].replace("_", " ") if tz2 else ""}


def month_grid(ctx, prefs, d: date) -> dict:
    a, b = view_range("month", d, prefs["week_start"])
    tz = model.user_tz(ctx)
    start, _ = recur.day_bounds(a, tz)
    end, _ = recur.day_bounds(b, tz)
    occs = _visible(ctx, prefs, model.occurrences(ctx, start, end))
    ex = extras(ctx, prefs, a, b)
    today = ctx.now().date()
    cells = {}
    x = a
    while x < b:
        cells[x] = {"date": x, "iso": x.isoformat(), "in_month": x.month == d.month, "is_today": x == today, "entries": [],
                    "label": (f"{x.day} {MONTH_SHORT[lang(ctx)][x.month - 1]}" if x.day == 1 else str(x.day))}
        x += timedelta(days=1)
    for h in ex["holidays"]:
        if h["day"] in cells:
            cells[h["day"]]["entries"].append({"kind": "holiday", "title": h["title"], "order": 0})
    for o in occs:
        it = item(ctx, o, tz)
        if o["all_day"]:
            y = max(o["start"], a)
            while y < min(o["end"], b):
                cells[y]["entries"].append({**it, "order": 1, "cont_left": y > o["start"], "cont_right": y + timedelta(days=1) < o["end"]})
                y += timedelta(days=1)
        else:
            s, e = o["start"].astimezone(tz), o["end"].astimezone(tz)
            y = max(s.date(), a)
            last = (e - timedelta(seconds=1)).date() if e > s else s.date()
            while y <= min(last, b - timedelta(days=1)):
                cells[y]["entries"].append({**it, "order": 2 if y == s.date() else 1, "spans": s.date() != last,
                                          "cont_left": y > s.date(), "cont_right": y < last})
                y += timedelta(days=1)
    for t in ex["tasks"]:
        if t["day"] in cells:
            cells[t["day"]]["entries"].append({"kind": "task", "title": t["title"], "link": t["link"], "id": t["id"], "order": 3,
                                             "time": t.get("time") or "", "done": t.get("done")})
    for m in ex["meals"]:
        if m["day"] in cells:
            cells[m["day"]]["entries"].append(meal_entry(m, order=4))
    weeks = []
    keys = sorted(cells)
    for i in range(0, len(keys), 7):
        row = []
        for k in keys[i:i + 7]:
            c = cells[k]
            c["entries"].sort(key=lambda it: (it["order"], it.get("time", "")))
            c["more"] = max(0, len(c["entries"]) - 3)
            c["shown"] = c["entries"][:3] if c["more"] else c["entries"]
            row.append(c)
        weeks.append(row)
    heads = [WORDS[lang(ctx)]["short"][k.weekday()].rstrip(".").upper() for k in keys[:7]]
    return {"weeks": weeks, "heads": heads}


def schedule(ctx, prefs, d: date, days=30) -> dict:
    """The planning: the days that have something, from ``d``, for ``days`` days."""
    tz = model.user_tz(ctx)
    a, b = d, d + timedelta(days=days)
    start, _ = recur.day_bounds(a, tz)
    end, _ = recur.day_bounds(b, tz)
    occs = _visible(ctx, prefs, model.occurrences(ctx, start, end))
    ex = extras(ctx, prefs, a, b)
    today = ctx.now().date()
    groups = {}

    def group(day):
        return groups.setdefault(day, {"date": day, "iso": day.isoformat(), "is_today": day == today, "entries": [],
                                       "weekday": WORDS[lang(ctx)]["short"][day.weekday()].upper(),
                                       "month": MONTH_SHORT[lang(ctx)][day.month - 1].upper()})
    for h in ex["holidays"]:
        group(h["day"])["entries"].append({"kind": "holiday", "title": h["title"], "order": 0, "sort": ""})
    for o in occs:
        it = item(ctx, o, tz)
        if o["all_day"]:
            y = max(o["start"], a)
            while y < min(o["end"], b):
                group(y)["entries"].append({**it, "order": 1, "sort": "", "when": ctx.t("cal.all_day")})
                y += timedelta(days=1)
        else:
            s = o["start"].astimezone(tz)
            if s.date() >= a:
                group(s.date())["entries"].append({**it, "order": 2, "sort": it["time"], "when": f"{it['time']} – {it['until']}"})
    for t in ex["tasks"]:
        group(t["day"])["entries"].append({"kind": "task", "title": t["title"], "link": t["link"], "id": t["id"], "order": 3,
                                         "sort": t.get("time") or "", "list": t.get("list") or ctx.t("cal.inbox"), "done": t.get("done")})
    for m in ex["meals"]:
        group(m["day"])["entries"].append(meal_entry(m, order=4))
    out = []
    for day in sorted(groups):
        g = groups[day]
        g["entries"].sort(key=lambda it: (it["order"] if it["order"] != 3 else 2.5, it["sort"]))
        out.append(g)
    return {"groups": out, "until": b, "next_days": days + 30}


def mini_month(ctx, prefs, d: date, view: str) -> dict:
    first = d.replace(day=1)
    a, b = view_range("month", first, prefs["week_start"])
    sel_a, sel_b = view_range(view, d, prefs["week_start"]) if view in ("day", "week") else (d, d + timedelta(days=1))
    today = ctx.now().date()
    cells = []
    x = a
    while x < b:
        cells.append({"date": x, "iso": x.isoformat(), "day": x.day, "in_month": x.month == first.month, "is_today": x == today,
                      "selected": sel_a <= x < sel_b})
        x += timedelta(days=1)
    heads = [WORDS[lang(ctx)]["short"][c["date"].weekday()][0].upper() for c in cells[:7]]
    return {"title": month_title(ctx, first), "weeks": [cells[i:i + 7] for i in range(0, len(cells), 7)], "heads": heads,
            "prev": step("month", first, -1).isoformat(), "next": step("month", first, 1).isoformat()}
