"""What Domus gives the core: the Today card "Maison" (the next three deadlines, shown only when one falls within 30
days, with "Fait" on an upkeep), the morning summary ("Entretien de la chaudière cette semaine"), "Needs you" pills
(late upkeep, a warranty ending within two weeks), reminders (an upkeep on its day and N days before when asked, a
warranty 30 days before its end when it lasts 6 months or more), the badge (late upkeep), recents, search over every
place ("Cave › Étagère du fond › Carton 3"), palette commands, the actions of the assistant and Hermes (each change
with Undo) and Ask AI's context. Every hook only sees the places the person owns or that are shared with them."""
from __future__ import annotations

import functools
import re
from datetime import datetime, time as dtime, timedelta

from oustal_sdk import AgendaItem, Attention, CardLine, CommandResult, Day, RecentItem, Reminder, SearchResult, TodayCard

from . import links, logic, model, views
from .text import fold, line

TODAY_DAYS = 30
REMIND_AT = dtime(9, 0)

AI_BRIEF = """Domus is the house inventory: the person's places (house, flat, second home, cellar, garage, box) and those shared with them; each place has levels, rooms (with an area), storage spots in rooms (a wardrobe, a shelf, "carton 3": one level only, some are catch-all boxes of loose things), and items: equipment with brand, model, serial number, purchase date and price (euros), warranty (months and end date), papers (invoices, warranties, manuals kept as files), planned upkeep (every N months or once a year on a date) and what was done.
Where things are: find (every place) answers "where are the Christmas lights?" with the path "Cave › Étagère du fond › Carton 3"; room_summary tells what one room or spot holds.
Clothes left in another home are items of category "clothing" with clothing_type (sweater, jeans, trousers, shirt, tshirt, jacket, coat, dress, skirt, shorts, shoes, swimwear, sportswear, nightwear, underwear, accessory, other), colour and style (dressy, casual, sport, winter, summer, all_seasons): use list_clothes to answer "what jumpers do I already have in Brittany?" before telling someone to bring or buy one.
Adding: add_items (rooms and spots by name; a warranty of N months fills the end date from the purchase date; legal warranty in France is 24 months for new goods, only say so, never invent a purchase date or a price); add_loose for loose things in a box or on a shelf (one line each, with a quantity); move_item for "move the drill to the garage".
Upkeep: add_upkeep (templates boiler, chimney, vmc, smoke, softener, aircon, or your own title and period), mark_upkeep_done, upcoming for upkeep due and warranties ending (computed by code: never do date arithmetic in your head).
You have no web access: you cannot look up a manual, a price or a warranty online; the person adds the PDF themselves. Every change can be undone. Answer in a few concrete lines."""


# --- Plumbing --------------------------------------------------------------------------------------------------------------

def _visible(ctx, conn):
    return model.places_for(conn, ctx.user.id)


def _loaded(ctx, conn):
    return [model.load(conn, p) for p in _visible(ctx, conn)]


def _at(day, tzinfo):
    from datetime import date
    return datetime.combine(date.fromisoformat(day), REMIND_AT, tzinfo=tzinfo)


def deadline_line(ctx, data, d, today, lg):
    pid = data["id"]
    if d["kind"] == "upkeep":
        text = d["title"] + (f" · {d['item']}" if d["item"] and fold(d["item"]) not in fold(d["title"]) else "")
        return CardLine(text=text, detail=f"{data['emoji']} {views.when(ctx, d['date'], today)}", link=f"/p/{pid}/care?u={d['id']}",
                        check=f"/api/done/{pid}/{d['id']}" if data["can_edit"] else "", level="danger" if d["late"] else "")
    return CardLine(text=ctx.t("domus.card.warranty", name=d["title"]), detail=f"{data['emoji']} {views.when(ctx, d['date'], today)}",
                    link=f"/p/{pid}/i/{d['item_id']}")


def all_deadlines(ctx, conn, horizon=TODAY_DAYS, places=None):
    today = ctx.now().date()
    out = []
    for data in places if places is not None else _loaded(ctx, conn):
        for d in logic.deadlines(data, today, horizon):
            out.append((data, d))
    out.sort(key=lambda x: (x[1]["date"], x[1]["kind"] != "upkeep"))
    return out


# --- Today, the day, "Needs you", badge ----------------------------------------------------------------------------------------

def today_card(ctx):
    conn = ctx.db
    today = ctx.now().date()
    found = all_deadlines(ctx, conn)
    if not found:
        return []                                  # decision 12 of the spec: only with a deadline within 30 days
    lg = views.lang(ctx)
    lines = [deadline_line(ctx, data, d, today, lg) for data, d in found[:3]]
    first = found[0][0]
    return TodayCard(key="domus", title=ctx.t("domus.card.title"), icon="house", link=f"/p/{first['id']}/care",
                     link_label=ctx.t("domus.card.open"), lines=lines, more=max(0, len(found) - 3),
                     level="warn" if any(d["late"] for _p, d in found) else "")


def day(ctx):
    conn = ctx.db
    today = ctx.now().date()
    week = [(p, d) for p, d in all_deadlines(ctx, conn, horizon=7) if d["kind"] == "upkeep"]
    if not week:
        return None
    late = [x for x in week if x[1]["late"]]
    soon = [x for x in week if not x[1]["late"]]
    bits = []
    if len(soon) == 1:
        bits.append(ctx.t("domus.day.one", title=soon[0][1]["title"]))
    elif soon:
        bits.append(ctx.t("domus.day.many", n=len(soon)))
    if late:
        bits.append(ctx.t("domus.day.late", n=len(late)))
    agenda = [AgendaItem(title=d["title"], at=None, link=f"/p/{p['id']}/care?u={d['id']}", due=True)
              for p, d in week if d["date"] == today.isoformat()]
    return Day(summary=bits, agenda=agenda, highlights=[d["title"] for _p, d in week if d["date"] == today.isoformat()])


def attention(ctx):
    conn = ctx.db
    today = ctx.now().date()
    out = []
    for p, d in all_deadlines(ctx, conn, horizon=14):
        if d["kind"] == "upkeep" and d["late"]:
            out.append(Attention(title=ctx.t("domus.attn.late", title=d["title"]), detail=f"{p['emoji']} {p['name']} · {views.when(ctx, d['date'], today)}",
                                 level="warn", icon="wrench", link=f"/p/{p['id']}/care?u={d['id']}", card="domus", priority=20,
                                 key=f"domus{p['id']}:late:{d['id']}:{d['date']}"))
        elif d["kind"] == "upkeep" and d["date"] == today.isoformat():
            out.append(Attention(title=ctx.t("domus.attn.today", title=d["title"]), detail=f"{p['emoji']} {p['name']}", level="info",
                                 icon="wrench", link=f"/p/{p['id']}/care?u={d['id']}", card="domus", priority=30,
                                 key=f"domus{p['id']}:today:{d['id']}:{d['date']}"))
        elif d["kind"] == "warranty":
            out.append(Attention(title=ctx.t("domus.attn.warranty", name=d["title"]), detail=views.when(ctx, d["date"], today),
                                 level="info", icon="shield-alert", link=f"/p/{p['id']}/i/{d['item_id']}", card="domus", priority=50,
                                 key=f"domus{p['id']}:warranty:{d['item_id']}:{d['date']}"))
    return out[:4]


def badge(ctx):
    conn = ctx.db
    n = sum(1 for _p, d in all_deadlines(ctx, conn, horizon=0) if d["late"])
    return n or None


# --- Reminders ---------------------------------------------------------------------------------------------------------------

def place_reminders(ctx, data, tzinfo):
    """Every reminder of one place (the core keeps those inside its window and sends each key once)."""
    out = []
    pid = data["id"]
    lg = views.lang(ctx)
    for u in data["upkeep"]:
        if not u["active"] or not u.get("next_due"):
            continue
        item = data["item_by_id"].get(u.get("item_id")) if u.get("item_id") else None
        body = f"{data['emoji']} {data['name']}" + (f" · {item['name']}" if item else "")
        link = f"/p/{pid}/care?u={u['id']}"
        out.append(Reminder(key=f"domus{pid}:u{u['id']}:{u['next_due']}", title=ctx.t("domus.rem.upkeep", title=u["title"]),
                            at=_at(u["next_due"], tzinfo), body=body, link=link))
        if u.get("remind_days"):
            at = _at(u["next_due"], tzinfo) - timedelta(days=u["remind_days"])
            out.append(Reminder(key=f"domus{pid}:u{u['id']}:{u['next_due']}:before{u['remind_days']}",
                                title=ctx.t("domus.rem.upkeep_soon", title=u["title"], when=views.day_label(u["next_due"], lg, year=False)),
                                at=at, body=body, link=link))
    for it in data["items"]:
        if it["kind"] != "thing" or not logic.warranty_remindable(it):
            continue
        end = logic.warranty_end(it)
        if not end:
            continue
        at = _at(end, tzinfo) - timedelta(days=logic.WARRANTY_REMIND)
        out.append(Reminder(key=f"domus{pid}:w{it['id']}:{end}", title=ctx.t("domus.rem.warranty", name=it["name"]), at=at,
                            body=ctx.t("domus.rem.warranty_body", day=views.day_label(end, lg), place=data["name"]), link=f"/p/{pid}/i/{it['id']}"))
    return out


def reminders(ctx, start, end):
    conn = ctx.db
    tzinfo = ctx.now().tzinfo
    out = []
    for data in _loaded(ctx, conn):
        for r in place_reminders(ctx, data, tzinfo):
            if start <= r.at <= end:
                out.append(r)
    return out


# --- Recents, search, context ------------------------------------------------------------------------------------------------

def recent(ctx, kind, entity_id):
    conn = ctx.db
    try:
        if kind == "place":
            p = model.place_for(conn, ctx.user.id, entity_id)
            return RecentItem(title=f"{p['emoji']} {p['name']}", link=f"/p/{p['id']}/plan", detail=ctx.t(f"domus.kind.{p['kind']}"), icon="house")
        if kind == "item":
            pid, iid = str(entity_id).split(":", 1)
            data = model.load(conn, model.place_for(conn, ctx.user.id, pid))
            it = data["item_by_id"].get(int(iid))
            if it is None:
                return None
            return RecentItem(title=it["name"], link=f"/p/{data['id']}/i/{it['id']}", detail=logic.where(data, it),
                              icon=logic.CATEGORY_ICON.get(it["category"], "package"))
    except (model.NotFound, ValueError):
        return None
    return None


def search_places(ctx, conn, query, place_id=None, limit=40) -> list[dict]:
    """Items, rooms, spots and papers of every place (or one) matching all the words: [{kind, title, where, link, icon,
    data, row}], items first."""
    words = [w for w in fold(query).split() if w]
    if not words:
        return []
    hits = []
    match = lambda *parts: all(w in fold(" ".join(str(p or "") for p in parts)) for w in words)   # noqa: E731
    lg = views.lang(ctx)
    for data in _loaded(ctx, conn):
        if place_id is not None and data["id"] != place_id:
            continue
        pid = data["id"]
        for it in data["items"]:
            extra = [ctx.t(f"domus.cat.{it['category']}") if it["category"] else "", ctx.t(f"domus.cloth.{it['clothing_type']}") if it["clothing_type"] else "",
                     ctx.t(f"domus.style.{it['style']}") if it["style"] else ""]
            if match(it["name"], it["brand"], it["model"], it["serial"], it["notes"], it["colour"], it["bought_at"], *extra):
                hits.append({"kind": "item", "title": it["name"] + (f" ×{it['qty']}" if it["qty"] > 1 else ""), "where": logic.where(data, it),
                             "link": f"/p/{pid}/i/{it['id']}", "icon": logic.CATEGORY_ICON.get(it["category"], "package"), "data": data, "row": it})
        for r in data["rooms"]:
            if match(r["name"], r["notes"]):
                hits.append({"kind": "room", "title": r["name"], "where": data["name"], "link": f"/p/{pid}/r/{r['id']}", "icon": "door-open",
                             "data": data, "row": r})
        for s in data["spots"]:
            if match(s["name"], s["notes"]):
                room = data["room_by_id"].get(s["room_id"])
                hits.append({"kind": "spot", "title": s["name"], "where": " › ".join(x for x in (data["name"], room["name"] if room else "") if x),
                             "link": f"/p/{pid}/r/{s['room_id']}#s{s['id']}", "icon": "archive", "data": data, "row": s})
        for p in data["papers"]:
            if match(p["title"], p["orig_name"], ctx.t(f"domus.paper.{p['kind']}")):
                owner = data["item_by_id"].get(p["item_id"]) if p["item_id"] else None
                hits.append({"kind": "paper", "title": p["title"], "where": f"{data['name']}" + (f" › {owner['name']}" if owner else ""),
                             "link": f"/p/{pid}/papers?paper={p['id']}", "icon": "file-text", "data": data, "row": p})
        if match(data["name"], data["notes"], data["address"]):
            hits.append({"kind": "place", "title": f"{data['emoji']} {data['name']}", "where": ctx.t(f"domus.kind.{data['kind']}"),
                         "link": f"/p/{pid}/plan", "icon": "house", "data": data, "row": data})
        if len(hits) >= limit * 2:
            break
    order = {"item": 0, "spot": 1, "room": 2, "paper": 3, "place": 4}
    hits.sort(key=lambda h: order[h["kind"]])
    _ = lg
    return hits[:limit]


def search(ctx, query):
    return [SearchResult(title=h["title"], link=h["link"], detail=h["where"], icon=h["icon"]) for h in search_places(ctx, ctx.db, query, limit=12)]


def place_text(ctx, data, limit=3800) -> str:
    """One place as the assistant reads it: levels and rooms (areas), spots, items with where they are and warranty ends,
    upkeep with next dates."""
    today = ctx.now().date()
    lines = [f"Place {data['id']} \"{data['name']}\" ({data['kind']}){', ' + data['address'] if data['address'] else ''}, your role: {data['role']}."]
    for lv in data["levels"]:
        rooms = [r for r in data["rooms"] if r["level_id"] == lv["id"]]
        lines.append(f"Level {lv['id']} {lv['name']}: " + (", ".join(f"[{r['id']}] {r['name']}" + (f" {r['area']} m²" if r["area"] else "") for r in rooms) or "no room"))
    loose_rooms = [r for r in data["rooms"] if r["level_id"] is None]
    if loose_rooms:
        lines.append("Rooms: " + ", ".join(f"[{r['id']}] {r['name']}" for r in loose_rooms))
    if data["spots"]:
        lines.append("Spots: " + ", ".join(f"[{s['id']}] {s['name']} ({data['room_by_id'].get(s['room_id'], {}).get('name', '')})" for s in data["spots"]))
    for it in data["items"][:120]:
        bits = [f"[{it['id']}] {it['name']}"]
        if it["qty"] > 1:
            bits.append(f"×{it['qty']}")
        if it["category"]:
            bits.append(it["category"])
        if it["category"] == "clothing":
            bits.append(" ".join(x for x in (it["clothing_type"], it["colour"], it["style"]) if x))
        if it["brand"] or it["model"]:
            bits.append(f"{it['brand']} {it['model']}".strip())
        end = logic.warranty_end(it)
        if end:
            bits.append(f"warranty until {end}")
        bits.append("in " + (logic.where(data, it, with_place=False) or "no room"))
        lines.append("- " + " ".join(bits))
    for u in data["upkeep"]:
        if u["active"]:
            lines.append(f"Upkeep [{u['id']}] {u['title']}: next {u['next_due']} ({logic.upkeep_state(u, today)}), last {u['last_done'] or 'never'}")
    return "\n".join(lines)[:limit]


def ai_context(ctx, path):
    m = re.match(r"^/p/(\d+)(?:/([a-z]+)(?:/(\d+))?)?", path or "")
    conn = ctx.db
    if not m:
        return "Places: " + "; ".join(f"{p['id']} {p['name']}" for p in _visible(ctx, conn))
    try:
        data = model.load(conn, model.place_for(conn, ctx.user.id, int(m.group(1))))
    except model.NotFound:
        return ""
    head = f"Tab on screen: {m.group(2) or 'plan'}."
    if m.group(2) == "i" and m.group(3):
        it = data["item_by_id"].get(int(m.group(3)))
        if it:
            head += f" Item shown: [{it['id']}] {it['name']} in {logic.where(data, it)}."
    if m.group(2) == "r" and m.group(3):
        r = data["room_by_id"].get(int(m.group(3)))
        if r:
            head += f" Room shown: [{r['id']}] {r['name']}."
    return head + "\n" + place_text(ctx, data)


def to_text(ctx):
    conn = ctx.db
    return "Domus places: " + ("; ".join(f"{p['id']} {p['name']} ({p['kind']})" for p in _visible(ctx, conn)) or "none")


# --- Palette ---------------------------------------------------------------------------------------------------------------

def current_place(ctx, conn, write=False):
    """The place last opened (kept per person), else the first one; None when there is none."""
    places = _visible(ctx, conn)
    if write:
        places = [p for p in places if p["can_edit"]]
    if not places:
        return None
    try:
        last = ctx.get_state("last_place")
    except Exception:
        last = None
    return next((p for p in places if p["id"] == last), places[0])


def item_preview(ctx, text):
    p = current_place(ctx, ctx.db, write=True)
    if p is None:
        return ctx.t("domus.cmd.no_place"), ""
    name = line(text, 80)
    return (ctx.t("domus.cmd.item_preview", name=name) if name else ctx.t("domus.cmd.item_open")), f"{p['emoji']} {p['name']}"


def item_run(ctx, text):
    from urllib.parse import quote
    p = current_place(ctx, ctx.db, write=True)
    if p is None:
        return CommandResult(message="", link="/?new=1")
    name = line(text, 80)
    return CommandResult(message="", link=f"/p/{p['id']}/items?add=1" + (f"&name={quote(name)}" if name else ""))


def where_preview(ctx, text):
    hits = [h for h in search_places(ctx, ctx.db, text, limit=3) if h["kind"] in ("item", "spot")]
    if not hits:
        return ctx.t("domus.cmd.where_none", q=line(text, 60)), ""
    return hits[0]["title"], hits[0]["where"]


def where_run(ctx, text):
    from urllib.parse import quote
    hits = [h for h in search_places(ctx, ctx.db, text, limit=3) if h["kind"] in ("item", "spot")]
    if len(hits) == 1:
        return CommandResult(message="", link=hits[0]["link"])
    p = current_place(ctx, ctx.db)
    return CommandResult(message="", link=f"/search?q={quote(line(text, 80))}" if p else "/")


def place_run(ctx, text):
    from urllib.parse import quote
    name = line(text, 80)
    return CommandResult(message="", link="/?new=1" + (f"&name={quote(name)}" if name else ""))


# --- Actions of the assistant (chat, AI tasks, Hermes) -----------------------------------------------------------------------

class PlaceError(ValueError):
    pass


def resolve(ctx, conn, place=None, write=False, room=None) -> dict:
    """The place an action is about: an id or words of its name; when left out, the only place, else the only one with
    a room called ``room``, else the one last opened. Raises PlaceError (with the places listed) when it cannot tell."""
    places = _visible(ctx, conn)
    if place not in (None, ""):
        pid = model._int(place)
        if pid is not None and any(p["id"] == pid for p in places):
            return model.place_for(conn, ctx.user.id, pid, write=write)
        want = fold(str(place)).strip()
        hits = [p for p in places if want and all(w in fold(p["name"] + " " + p["address"] + " " + ctx.t(f"domus.kind.{p['kind']}")) for w in want.split())]
        if len(hits) == 1:
            return model.place_for(conn, ctx.user.id, hits[0]["id"], write=write)
        raise PlaceError(f"{'several' if hits else 'no'} places match {place!r}; places: " + _list(hits or places))
    if len(places) == 1:
        return model.place_for(conn, ctx.user.id, places[0]["id"], write=write)
    if not places:
        raise PlaceError("there is no place yet (create_place)")
    if room not in (None, ""):
        want = fold(str(room)).strip()
        with_room = [p for p in places if conn.execute("SELECT 1 FROM rooms WHERE place_id = ? AND lower(name) = lower(?)", (p["id"], str(room))).fetchone()
                     or any(fold(r[0]).strip() == want for r in conn.execute("SELECT name FROM rooms WHERE place_id = ?", (p["id"],)))]
        if len(with_room) == 1:
            return model.place_for(conn, ctx.user.id, with_room[0]["id"], write=write)
    try:
        last = ctx.get_state("last_place")
    except Exception:
        last = None
    if any(p["id"] == last for p in places):
        return model.place_for(conn, ctx.user.id, last, write=write)
    raise PlaceError("say which place: " + _list(places))


def _list(places):
    return "; ".join(f"{p['id']} {p['name']}" for p in places[:12]) or "none"


def _item_place(ctx, conn, iid, write=False):
    row = conn.execute("SELECT place_id FROM items WHERE id = ?", (model._int(iid, -1),)).fetchone()
    if row is None:
        raise model.NotFound(iid)
    return model.place_for(conn, ctx.user.id, row[0], write=write)


def _tool(fn):
    @functools.wraps(fn)
    def run(ctx, **kw):
        try:
            out = fn(ctx, **kw)
        except PlaceError:
            raise
        except model.NotFound as exc:
            raise ValueError(f"not found: {exc}")
        except model.Forbidden:
            raise ValueError("this place is shared with you to read only, or only its owner can do that")
        if isinstance(out, dict) and out.get("undo"):
            links.kick(ctx)
        return out
    return run


def ai_undo(ctx, args, result):
    if isinstance(result, dict) and result.get("undo"):
        if model.apply_undo(ctx.db, ctx.user.id, result["undo"]):
            links.kick(ctx)


def _room_spot(conn, data, room=None, spot=None, create=False, uid=None):
    """(room id, spot id) from names or ids in a place; a room or spot named but missing is created when ``create``."""
    rid = sid = None
    if room not in (None, ""):
        rid = model._int(room)
        if rid is None or rid not in data["room_by_id"]:
            want = fold(str(room)).strip()
            rid = next((r["id"] for r in data["rooms"] if fold(r["name"]).strip() == want), None) or \
                next((r["id"] for r in data["rooms"] if want and want in fold(r["name"])), None)
            if rid is None and create:
                rid = model.add_rooms(conn, uid, data["id"], [{"name": str(room)}])[0][0]
                data["room_by_id"][rid] = {"id": rid, "name": str(room)}
            elif rid is None:
                raise ValueError(f"no room {room!r}; rooms: " + ", ".join(r["name"] for r in data["rooms"]))
    if spot not in (None, ""):
        sid = model._int(spot)
        if sid is None or sid not in data["spot_by_id"]:
            want = fold(str(spot)).strip()
            cands = [s for s in data["spots"] if (rid is None or s["room_id"] == rid)]
            sid = next((s["id"] for s in cands if fold(s["name"]).strip() == want), None) or \
                next((s["id"] for s in cands if want and want in fold(s["name"])), None)
            if sid is None and create and rid is not None:
                sid = model.add_spot(conn, uid, data["id"], rid, str(spot))[0]
            elif sid is None:
                raise ValueError(f"no spot {spot!r}" + ("" if rid else " (give the room to create it)"))
        if sid in data["spot_by_id"]:
            rid = data["spot_by_id"][sid]["room_id"]
    return rid, sid


def _item_out(data, it):
    return {"id": it["id"], "name": it["name"], "kind": it["kind"], "qty": it["qty"], "category": it["category"], "where": logic.where(data, it),
            "brand": it["brand"], "model": it["model"], "serial": it["serial"], "bought_on": it["bought_on"], "bought_at": it["bought_at"],
            "price_eur": it["price"] / 100 if it["price"] is not None else None, "warranty_end": logic.warranty_end(it), "state": it["state"],
            "clothing": {"type": it["clothing_type"], "colour": it["colour"], "style": it["style"]} if it["category"] == "clothing" else None,
            "link": f"/apps/domus/p/{data['id']}/i/{it['id']}"}


@_tool
def ai_list_places(ctx):
    out = []
    for data in _loaded(ctx, ctx.db):
        out.append({"id": data["id"], "name": data["name"], "kind": data["kind"], "role": data["role"],
                    "levels": [{"id": lv["id"], "name": lv["name"]} for lv in data["levels"]],
                    "rooms": [{"id": r["id"], "name": r["name"], "level": data["level_by_id"].get(r["level_id"], {}).get("name", ""), "area_m2": r["area"],
                               "spots": [s["name"] for s in data["spots"] if s["room_id"] == r["id"]]} for r in data["rooms"]],
                    "items": len(data["items"])})
    return {"places": out}


@_tool
def ai_create_place(ctx, name, kind="house", address="", share=True):
    people = ctx.people()
    pid, token = model.create_place(ctx.db, ctx.user.id, {"name": name, "kind": kind, "address": address,
                                                          "share": [p.id for p in people] if share else [],
                                                          "levels": [ctx.t("domus.level.ground")] if kind in ("house", "flat", "second_home") else []}, people)
    return {"id": pid, "undo": token, "link": f"/apps/domus/p/{pid}/plan"}


@_tool
def ai_add_rooms(ctx, rooms, place=None):
    conn = ctx.db
    p = resolve(ctx, conn, place, write=True)
    ids, token = model.add_rooms(conn, ctx.user.id, p["id"], [{"name": r.get("name"), "level": r.get("level"), "area": r.get("area_m2"),
                                                               "notes": r.get("notes")} for r in rooms])
    return {"place": p["name"], "added": ids, "undo": token}


@_tool
def ai_find(ctx, query, place=None):
    conn = ctx.db
    pid = resolve(ctx, conn, place)["id"] if place not in (None, "") else None
    hits = search_places(ctx, conn, query, place_id=pid, limit=25)
    return {"query": query, "found": [{"kind": h["kind"], "id": h["row"]["id"], "title": h["title"], "where": h["where"],
                                       "link": "/apps/domus" + h["link"]} for h in hits]}


@_tool
def ai_item_details(ctx, id):
    conn = ctx.db
    p = _item_place(ctx, conn, id)
    data = model.load(conn, p)
    it = data["item_by_id"][int(id)]
    out = _item_out(data, it)
    out["notes"] = it["notes"]
    out["papers"] = [{"id": x["id"], "kind": x["kind"], "title": x["title"], "date": x["doc_date"]} for x in data["papers"] if x["item_id"] == it["id"]]
    out["upkeep"] = [{"id": u["id"], "title": u["title"], "next_due": u["next_due"], "last_done": u["last_done"]} for u in data["upkeep"] if u["item_id"] == it["id"]]
    out["history"] = [{"day": n["day"], "title": n["title"], "who": n["who"], "cost_eur": n["cost"] / 100 if n["cost"] is not None else None}
                      for n in data["interventions"] if n["item_id"] == it["id"]]
    return out


def _item_args(conn, data, raw, uid):
    row = {k: raw[k] for k in ("name", "category", "brand", "model", "serial", "bought_on", "bought_at", "warranty_months", "warranty_end", "qty",
                               "state", "notes", "clothing_type", "colour", "style") if k in raw and raw[k] is not None}
    if raw.get("price_eur") is not None:
        row["price"] = raw["price_eur"]
    if "room" in raw or "spot" in raw:
        rid, sid = _room_spot(conn, data, raw.get("room"), raw.get("spot"), create=True, uid=uid)
        row["room_id"], row["spot_id"] = rid, sid
    if row.get("category") == "clothing":
        row["kind"] = "thing"
    return row


@_tool
def ai_add_items(ctx, items, place=None):
    conn = ctx.db
    rooms = {str(raw.get("room")) for raw in items if raw.get("room")}
    p = resolve(ctx, conn, place, write=True, room=rooms.pop() if len(rooms) == 1 else None)
    data = model.load(conn, p)
    rows = [_item_args(conn, data, raw, ctx.user.id) for raw in items]
    ids, token = model.add_items(conn, ctx.user.id, p["id"], rows)
    data = model.load(conn, p)
    return {"place": p["name"], "added": [_item_out(data, data["item_by_id"][i]) for i in ids], "undo": token}


@_tool
def ai_update_item(ctx, id, **fields):
    conn = ctx.db
    p = _item_place(ctx, conn, id, write=True)
    data = model.load(conn, p)
    row = _item_args(conn, data, fields, ctx.user.id)
    token = model.update_item(conn, ctx.user.id, p["id"], id, row)
    data = model.load(conn, p)
    return {"item": _item_out(data, data["item_by_id"][int(id)]), "undo": token}


@_tool
def ai_move_item(ctx, id, place=None, room=None, spot=None):
    conn = ctx.db
    src = _item_place(ctx, conn, id, write=True)
    dest = resolve(ctx, conn, place, write=True) if place not in (None, "") else src
    data = model.load(conn, dest)
    rid, sid = _room_spot(conn, data, room, spot, create=True, uid=ctx.user.id)
    pid, token = model.move_item(conn, ctx.user.id, src["id"], id, dest["id"], rid, sid)
    data = model.load(conn, model.place_for(conn, ctx.user.id, pid))
    return {"item": _item_out(data, data["item_by_id"][int(id)]), "undo": token}


@_tool
def ai_delete_items(ctx, ids):
    conn = ctx.db
    tokens = []
    by_place: dict[int, list] = {}
    for i in ids:
        by_place.setdefault(_item_place(ctx, conn, i, write=True)["id"], []).append(i)
    if len(by_place) > 1:
        raise ValueError("delete the items of one place at a time")
    for pid, its in by_place.items():
        tokens.append(model.delete_items(conn, ctx.user.id, pid, its))
    return {"deleted": ids, "undo": tokens[0] if tokens else ""}


@_tool
def ai_add_loose(ctx, things, spot, room=None, place=None):
    conn = ctx.db
    p = resolve(ctx, conn, place, write=True, room=room)
    data = model.load(conn, p)
    _rid, sid = _room_spot(conn, data, room, spot, create=True, uid=ctx.user.id)
    rows = []
    for th in things:
        if isinstance(th, str):
            rows += model.parse_loose(th)
        else:
            rows.append({"name": th.get("name"), "qty": th.get("qty") or 1, "category": th.get("category")})
    ids, token = model.add_loose(conn, ctx.user.id, p["id"], sid, rows)
    data = model.load(conn, p)
    return {"spot": logic.where(data, {"room_id": data["spot_by_id"][sid]["room_id"], "spot_id": sid}), "added": len(ids), "undo": token}


@_tool
def ai_add_upkeep(ctx, place=None, templates=None, upkeep=None):
    conn = ctx.db
    p = resolve(ctx, conn, place, write=True)
    data = model.load(conn, p)
    rows = []
    for key in templates or []:
        if key in model.TEMPLATES:
            months, required = model.TEMPLATES[key]
            rows.append({"title": ctx.t(f"domus.tpl.{key}"), "every_months": months, "required": required, "template": key})
    for u in upkeep or []:
        row = {k: u[k] for k in ("title", "every_months", "month_day", "last_done", "next_due", "remind_days", "required", "notes") if k in u}
        if u.get("item") not in (None, ""):
            iid = model._int(u["item"])
            if iid is None or iid not in data["item_by_id"]:
                hits = [i for i in data["items"] if fold(str(u["item"])) in fold(i["name"])]
                iid = hits[0]["id"] if hits else None
            row["item_id"] = iid
        if u.get("room") not in (None, ""):
            row["room_id"] = _room_spot(conn, data, u["room"])[0]
        rows.append(row)
    ids, token = model.add_upkeep(conn, ctx.user.id, p["id"], rows, ctx.now().date())
    data = model.load(conn, p)
    return {"added": [{"id": u["id"], "title": u["title"], "next_due": u["next_due"]} for u in data["upkeep"] if u["id"] in ids], "undo": token}


@_tool
def ai_mark_upkeep_done(ctx, id, day=None, cost_eur=None, who="", notes=""):
    conn = ctx.db
    row = conn.execute("SELECT place_id FROM upkeep WHERE id = ?", (model._int(id, -1),)).fetchone()
    if row is None:
        raise model.NotFound(id)
    nxt, token = model.mark_done(conn, ctx.user.id, row[0], id, ctx.now().date(), {"day": day, "cost": cost_eur, "who": who, "notes": notes})
    return {"id": id, "next_due": nxt, "undo": token}


@_tool
def ai_upcoming(ctx, days=90, place=None):
    conn = ctx.db
    days = max(1, min(int(days or 90), 3650))
    places = [model.load(conn, resolve(ctx, conn, place))] if place not in (None, "") else None
    out = []
    for data, d in all_deadlines(ctx, conn, horizon=days, places=places):
        out.append({"kind": d["kind"], "date": d["date"], "title": d["title"], "late": d["late"], "place": data["name"],
                    "id": d["id"], "item": d["item"]})
    return {"today": ctx.now().date().isoformat(), "days": days, "upcoming": out}


@_tool
def ai_room_summary(ctx, room, place=None):
    conn = ctx.db
    p = resolve(ctx, conn, place, room=room)
    data = model.load(conn, p)
    rid = None
    sid = None
    try:
        rid, _ = _room_spot(conn, data, room=room)
    except ValueError:
        _rid, sid = _room_spot(conn, data, spot=room)
        rid = _rid
    r = data["room_by_id"][rid]
    spots = [s for s in data["spots"] if s["room_id"] == rid and (sid is None or s["id"] == sid)]
    its = [i for i in data["items"] if i["room_id"] == rid and (sid is None or i["spot_id"] == sid)]
    return {"room": r["name"], "area_m2": r.get("area"), "level": data["level_by_id"].get(r.get("level_id"), {}).get("name", ""),
            "spots": [{"name": s["name"], "things": [f"{i['name']} ×{i['qty']}" if i["qty"] > 1 else i["name"] for i in its if i["spot_id"] == s["id"]]}
                      for s in spots],
            "items": [_item_out(data, i) for i in its if i["spot_id"] is None],
            "papers": [x["title"] for x in data["papers"] if x["room_id"] == rid], "notes": r.get("notes", "")}


@_tool
def ai_list_clothes(ctx, place=None, clothing_type=None, colour=None):
    conn = ctx.db
    places = [model.load(conn, resolve(ctx, conn, place))] if place not in (None, "") else _loaded(ctx, conn)
    out = []
    for data in places:
        for it in data["items"]:
            if it["category"] != "clothing" or it["state"] in ("given", "thrown"):
                continue
            if clothing_type and it["clothing_type"] != clothing_type:
                continue
            if colour and fold(colour) not in fold(it["colour"]):
                continue
            out.append({"id": it["id"], "name": it["name"], "type": it["clothing_type"], "colour": it["colour"], "style": it["style"],
                        "qty": it["qty"], "where": logic.where(data, it)})
    return {"clothes": out}
