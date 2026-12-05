"""What Trips gives the core: the Today card (the trip under way, or the next one within 60 days), "Needs you" pills
(online check-in open, a document to sort, a serious remark of the check, "starts tomorrow"), the morning summary,
the reminders (check-in, departures, leaving the hotel, the day before, documents), recents, search, palette commands
("voyage Lisbonne du 10 au 14 décembre", "dépense 45 € dîner"), the actions of the assistant and Hermes (each change
with Undo), and Ask AI's context. Every hook only sees the trips the person owns or that are shared with them."""
from __future__ import annotations

import re
from datetime import date, datetime, time as dtime, timedelta

from oustal_sdk import AgendaItem, Attention, CardLine, CommandResult, Day, RecentItem, Reminder, SearchResult, TodayCard

from . import airports, links, logic, model, packing as packing_mod, quick, views
from . import tz as tzm
from .text import fold

TODAY_DAYS = 60
CHECKIN_BEFORE = timedelta(hours=24)
FLIGHT_BEFORE = timedelta(hours=3)
OTHER_BEFORE = timedelta(hours=1)

AI_BRIEF = """Trips (Voyages) keeps the person's trips and the ones shared with them: bookings, the day-by-day programme, ideas, packing, money shared between travellers and travel documents. You work like an experienced travel agent, without web access.
Which trip: every action takes trip (an id or words of the title or a destination). Leave it out only for the trip under way or the next one; when the action says it is ambiguous, ask one short question.
Times: a booking's times are the LOCAL wall times printed on the ticket at that place, with the IANA zone of that place (start_tz / end_tz, e.g. Europe/Lisbon). Never convert to the person's zone. For flights give from_code / to_code (IATA): known airports fill the zone. A flight landing the next day just has an end the next day.
Never invent a booking, a confirmation number, a seat or a price. Estimates (activity costs, budgets) are fine marked "≈", in activities or notes, never as bookings.
You have no web access: say so when it matters. Opening hours, prices and entry rules change: give what you know as "à vérifier" and send the person to the official sites (for people leaving France: the "Conseils aux voyageurs" of the French foreign ministry, diplomatie.gouv.fr, and the destination's official site). Passport rule of thumb: valid at least 6 months after the return; inside the Schengen area an identity card is often enough. Vaccinations: a travel clinic 6–8 weeks before.
Planning days (plan_days, many days in one call): 2 to 4 main activities a day (fewer on the arrival day, after a night flight or with children), grouped by neighbourhood, mornings for busy sights, a meal at lunch and dinner, 30–60 min of margin between areas. Jet lag: after 5 zones or more, keep the first day light. Many museums close on Mondays or Tuesdays: say "à vérifier". Give each activity a type (activity, food, transport, stay, flight, note), a realistic duration_min, place and area, an estimated cost when useful and travel_after ("10 min à pied"). Bookings already in the trip appear in day_plan: do not plan over them.
Ideas: places "we could see" → add_ideas with area, priority (must, want, maybe), hours and book_ahead; place_item puts one on a day.
Budget per person per day, flights aside (≈): cheap destinations 30–60 / mid 80–150 / comfort 200+ €; Southern and Eastern Europe 60–100 / 150–250 / 350+; Western and Northern Europe, Japan, USA 100–150 / 250–400 / 500+; say which level you assumed. set_budget sets it per category.
Packing: add_packing with a template (essentials, city, beach, ski, business, baby, hiking, camping, winter) and/or items fitted to the length (pack for a week and plan a wash beyond), the usual climate of the season (no forecast) and the activities. Mark essentials.
Money: add_expenses (who paid, split equally among some or all, or exact amounts); a foreign currency needs a rate set by hand (set_rates: units for 1 unit of the trip's currency) — ask the person for it, you cannot look it up. settle_up gives the fewest transfers; record_settlement when someone pays back.
Documents: add_documents for passports, ID cards, visas, insurance… keep only the LAST 4 characters of any number. trip_check lists conflicts, nights without a bed, tight connections and document problems — use it, never do date or money arithmetic in your head.
"Me", "I", "my" mean the person you talk with (their own traveller). Every change can be undone. Answer in a few concrete lines: what you did, your assumptions, what to book or check next."""


# --- Plumbing --------------------------------------------------------------------------------------------------------------

def _visible(ctx, conn):
    return model.trips_for(conn, ctx.user.id)


def featured(ctx, conn=None, horizon=TODAY_DAYS):
    """The trip under way, else the next one starting within ``horizon`` days (None)."""
    conn = conn or ctx.db
    today = ctx.now().date()
    best = None
    for t in _visible(ctx, conn):
        if t["status"] == "done" or not t["start_date"]:
            continue
        s, e = date.fromisoformat(t["start_date"]), date.fromisoformat(t["end_date"] or t["start_date"])
        if s <= today <= e:
            return t
        if today < s and (s - today).days <= horizon and (best is None or s < date.fromisoformat(best["start_date"])):
            best = t
    return best


class TripError(ValueError):
    pass


def resolve(ctx, conn, trip=None, write=False) -> dict:
    """The trip an action is about: an id, words of the title or of a destination; when left out, the trip under way,
    else the next one, else the only one. Raises TripError (with the trips listed) when it cannot tell."""
    trips = _visible(ctx, conn)
    if trip not in (None, ""):
        tid = model._int(trip)
        if tid is not None and any(t["id"] == tid for t in trips):
            return model.trip_for(conn, ctx.user.id, tid, write=write)
        want = fold(str(trip)).strip()
        hits = []
        for t in trips:
            dests = [fold(d[0]) for d in conn.execute("SELECT name FROM destinations WHERE trip_id = ?", (t["id"],))]
            hay = " ".join([fold(t["title"])] + dests)
            if want and all(w in hay for w in want.split()):
                hits.append(t)
        if len(hits) == 1:
            return model.trip_for(conn, ctx.user.id, hits[0]["id"], write=write)
        raise TripError(f"{'several' if hits else 'no'} trips match {trip!r}; trips: " + _trip_list_text(hits or trips))
    f = featured(ctx, conn, horizon=3650)
    if f is not None:
        return model.trip_for(conn, ctx.user.id, f["id"], write=write)
    live = [t for t in trips if t["status"] != "done"]
    if len(live) == 1:
        return model.trip_for(conn, ctx.user.id, live[0]["id"], write=write)
    if len(trips) == 1:
        return model.trip_for(conn, ctx.user.id, trips[0]["id"], write=write)
    raise TripError("say which trip: " + (_trip_list_text(trips) or "there is no trip yet (create_trip)"))


def _trip_list_text(trips):
    return "; ".join(f"{t['id']} {t['title']} ({t['start_date'] or 'no dates'})" for t in trips[:12])


def load_for(ctx, conn, trip_id):
    return model.load(conn, model.trip_for(conn, ctx.user.id, trip_id))


# --- Today, the day, "Needs you" -------------------------------------------------------------------------------------------

def _moment_line(ctx, m, now, lg):
    when = views.in_time(m["at"], now, lg) if (m["at"] - now) < timedelta(hours=48) else views.at_text(m, lg)
    return CardLine(text=views.moment_text(ctx, m, lg), detail=when, link=f"/t/{m.get('trip_id', '')}/plan?d={m['date']}")


def today_card(ctx):
    conn = ctx.db
    t = featured(ctx, conn)
    if t is None:
        return []
    data = model.load(conn, t)
    lg = views.lang(ctx)
    now = ctx.now()
    lines = [CardLine(text=views.countdown(ctx, data, now.date()), detail=views.range_label(data["start_date"], data["end_date"], lg, year=False),
                      link=f"/t/{t['id']}/plan")]
    for m in logic.next_moments(data, now, now.tzinfo, limit=3):
        m["trip_id"] = t["id"]
        lines.append(_moment_line(ctx, m, now, lg))
    pk = logic.packing_progress(data)
    if pk["total"]:
        lines.append(CardLine(text=ctx.t("trips.card.packing"), detail=f"{pk['packed']}/{pk['total']}", link=f"/t/{t['id']}/packing",
                              done=pk["packed"] == pk["total"]))
    return TodayCard(key="trips", title=f"{data['emoji']} {data['title']}", icon="plane", link=f"/t/{t['id']}/plan",
                     link_label=ctx.t("trips.card.open"), lines=lines)


def day(ctx):
    conn = ctx.db
    now = ctx.now()
    today = now.date()
    lg = views.lang(ctx)
    bits, agenda, highlights = [], [], []
    for t in _visible(ctx, conn):
        if t["status"] == "done" or not t["start_date"]:
            continue
        s, e = date.fromisoformat(t["start_date"]), date.fromisoformat(t["end_date"] or t["start_date"])
        if today < s and (s - today).days <= 7:
            bits.append(ctx.t("trips.day.soon", title=t["title"], n=(s - today).days) if (s - today).days > 1 else ctx.t("trips.day.tomorrow", title=t["title"]))
        elif s <= today <= e:
            data = model.load(conn, t)
            p = logic.phase(data, today)
            bits.append(ctx.t("trips.day.during", title=t["title"], day=p["day"], of=p["of"]))
            iso = today.isoformat()
            for row in logic.day_rows(data, iso, now.tzinfo):
                if row["kind"] == "booking":
                    b = row["booking"]
                    at = row["at"]
                    title = views.moment_text(ctx, {"kind": "booking", "booking": b, "edge": row["edge"]}, lg)
                else:
                    it = row["item"]
                    at = logic.item_instant(data, iso, it.get("time"), now.tzinfo)
                    title = it["title"]
                    if it.get("type") == "note":
                        continue
                agenda.append(AgendaItem(title=title, at=at, link=f"/t/{t['id']}/plan?d={iso}"))
                if at is None:
                    highlights.append(title)
    if not bits:
        return None
    return Day(summary=bits, agenda=agenda, highlights=highlights)


def _checkin_due(data, now, fallback):
    out = []
    for b in data["bookings"]:
        if b["type"] == "flight" and logic.active(b) and b.get("start_local"):
            dep = tzm.instant(b["start_local"], b.get("start_tz"), fallback)
            if dep and dep - CHECKIN_BEFORE <= now < dep - FLIGHT_BEFORE + timedelta(hours=2):
                out.append((b, dep))
    return out


def attention(ctx):
    conn = ctx.db
    now = ctx.now()
    today = now.date()
    lg = views.lang(ctx)
    out = []
    for t in _visible(ctx, conn):
        if t["status"] == "done" or not t["start_date"]:
            continue
        s, e = date.fromisoformat(t["start_date"]), date.fromisoformat(t["end_date"] or t["start_date"])
        if today > e or (s - today).days > 45:
            continue
        data = model.load(conn, t)
        for b, dep in _checkin_due(data, now, now.tzinfo):
            out.append(Attention(title=ctx.t("trips.attn.checkin"), detail=logic.booking_label(b, lg), level="warn", icon="plane",
                                 link=f"/t/{t['id']}/bookings?b={b['id']}", card="trips", priority=10, key=f"trip{t['id']}:checkin:{b['id']}"))
        if (s - today).days == 1:
            out.append(Attention(title=ctx.t("trips.attn.tomorrow", title=t["title"]), level="info", icon="luggage", link=f"/t/{t['id']}/plan",
                                 card="trips", priority=30, key=f"trip{t['id']}:tomorrow"))
        if (s - today).days <= 30:
            seen = 0
            for c in logic.checks(data, now.tzinfo, today, lg):
                if c["kind"] not in logic.SERIOUS or seen >= 2:
                    continue
                seen += 1
                link = f"/t/{t['id']}/documents" if c.get("document_id") else (
                    f"/t/{t['id']}/bookings?b={c['booking_ids'][0]}" if c.get("booking_ids") else f"/t/{t['id']}/check")
                out.append(Attention(title=views.check_text(ctx, c, lg), detail=t["title"], level="danger" if c["severity"] == "error" else "warn",
                                     icon="triangle-alert", link=link, card="trips", priority=20 if c["severity"] == "error" else 50,
                                     key=f"trip{t['id']}:check:{c['kind']}:{c.get('document_id') or c.get('day') or (c.get('booking_ids') or [''])[0]}"))
    return out


# --- Reminders ---------------------------------------------------------------------------------------------------------------

def trip_reminders(ctx, data, now, tzinfo, lg):
    """Every reminder of one trip (the core keeps those inside its window and sends each key once)."""
    out = []
    tid = data["id"]
    many_link = f"/t/{tid}/plan"
    for b in data["bookings"]:
        if not logic.active(b) or not b.get("start_local"):
            continue
        label = logic.booking_label(b, lg)
        dep = tzm.instant(b["start_local"], b.get("start_tz"), tzinfo)
        body_bits = [views.day_label(b["start_local"], lg) + " " + views.local_time(b["start_local"], b.get("start_tz"))]
        if b.get("terminal"):
            body_bits.append(f"T{b['terminal']}")
        if b.get("confirmation"):
            body_bits.append(ctx.t("trips.rem.ref", ref=b["confirmation"]))
        if b.get("seat"):
            body_bits.append(ctx.t("trips.rem.seat", seat=b["seat"]))
        body = " · ".join(body_bits)
        link = f"/t/{tid}/bookings?b={b['id']}"
        if b["type"] == "flight":
            out.append(Reminder(key=f"trip{tid}:checkin:{b['id']}:{b['start_local']}", title=ctx.t("trips.rem.checkin", what=label),
                                at=dep - CHECKIN_BEFORE, body=body, link=link))
            out.append(Reminder(key=f"trip{tid}:flight:{b['id']}:{b['start_local']}", title=ctx.t("trips.rem.flight", what=label),
                                at=dep - FLIGHT_BEFORE, body=body, link=link))
        elif b["type"] in ("car", "train", "bus", "ferry", "tour", "ticket", "other"):
            out.append(Reminder(key=f"trip{tid}:soon:{b['id']}:{b['start_local']}", title=ctx.t(f"trips.rem.soon.{b['type']}", what=label),
                                at=dep - OTHER_BEFORE, body=body, link=link))
        if b["type"] == "stay" and b.get("end_local"):
            co = tzm.instant(b["end_local"], b.get("end_tz") or b.get("start_tz"), tzinfo)
            if co is not None:
                due = co.replace(hour=8, minute=0) if co.hour >= 9 else co - timedelta(hours=1)
                out.append(Reminder(key=f"trip{tid}:checkout:{b['id']}:{b['end_local']}", title=ctx.t("trips.rem.checkout", what=label),
                                    at=due, body=ctx.t("trips.rem.checkout_body", time=tzm.time_of(b["end_local"])), link=link))
    start = data.get("start_date")
    if start:
        s = date.fromisoformat(start)
        zone = logic.day_zone(data, start)
        home = tzinfo
        due = datetime.combine(s - timedelta(days=1), dtime(18, 0), tzinfo=home)
        first = next((m for m in logic.next_moments(data, datetime.combine(s, dtime(0, 0), tzinfo=tzm.zone(zone, home)), home, limit=1)), None)
        body = ctx.t("trips.rem.first", what=views.moment_text(ctx, first, lg), time=first["time"]) if first and first.get("time") else ctx.t("trips.rem.first_none")
        out.append(Reminder(key=f"trip{tid}:start:{start}", title=ctx.t("trips.rem.tomorrow", title=data["title"]), at=due, body=body, link=many_link))
        if s > now.date():
            warn_from = max(now.replace(second=0, microsecond=0) - timedelta(minutes=1),
                            datetime.combine(s - timedelta(days=90), dtime(9, 0), tzinfo=home))
            for c in logic.document_issues(data, now.date()):
                if c["kind"] in ("passport_validity", "doc_expires") and c.get("document_id"):
                    out.append(Reminder(key=f"trip{tid}:doccheck:{c['document_id']}:{c['params'].get('expires')}:{start}",
                                        title=ctx.t("trips.rem.doc_check"), at=warn_from, body=views.check_text(ctx, c, lg), link=f"/t/{tid}/documents"))
    names = logic.traveller_names(data)
    for doc in data["documents"]:
        if doc["status"] == "done":
            continue
        what = doc["title"] or ctx.t(f"trips.doc.type.{doc['type']}")
        if names.get(doc["traveller_id"]):
            what = f"{what} ({names[doc['traveller_id']]})"
        when = None
        if doc.get("remind_on"):
            when = datetime.combine(date.fromisoformat(doc["remind_on"]), dtime(9, 0), tzinfo=tzinfo)
        elif start and doc["type"] in ("visa", "eta", "insurance", "driving_permit", "vaccination", "passport", "id_card"):
            when = datetime.combine(date.fromisoformat(start) - timedelta(days=21), dtime(9, 0), tzinfo=tzinfo)
        if when is not None:
            out.append(Reminder(key=f"trip{tid}:doctodo:{doc['id']}:{doc.get('remind_on') or start}", title=ctx.t("trips.rem.doc_todo", what=what),
                                at=when, body=(doc.get("notes") or ctx.t("trips.rem.doc_todo_body"))[:300], link=f"/t/{tid}/documents"))
    return out


def reminders(ctx, start, end):
    conn = ctx.db
    now = ctx.now()
    tzinfo = now.tzinfo
    lg = views.lang(ctx)
    lo, hi = (start - timedelta(days=2)).date(), (end + timedelta(days=100)).date()
    out = []
    for t in _visible(ctx, conn):
        if t["status"] == "done" or not t["start_date"]:
            continue
        if (t["end_date"] or t["start_date"]) < lo.isoformat() or t["start_date"] > hi.isoformat():
            continue
        data = model.load(conn, t)
        for r in trip_reminders(ctx, data, now, tzinfo, lg):
            if start <= r.at <= end:
                out.append(r)
    return out


# --- Recents, search, context ------------------------------------------------------------------------------------------------

def recent(ctx, kind, entity_id):
    if kind != "trip":
        return None
    conn = ctx.db
    try:
        t = model.trip_for(conn, ctx.user.id, entity_id)
    except model.NotFound:
        return None
    return RecentItem(title=f"{t['emoji']} {t['title']}", link=f"/t/{t['id']}/plan",
                      detail=views.range_label(t["start_date"], t["end_date"], views.lang(ctx)), icon="plane")


def search(ctx, query):
    conn = ctx.db
    words = [w for w in fold(query).split() if w]
    if not words:
        return []
    lg = views.lang(ctx)
    out = []
    match = lambda *parts: all(w in fold(" ".join(str(p or "") for p in parts)) for w in words)   # noqa: E731
    for t in _visible(ctx, conn):
        data = model.load(conn, t)
        dests = " ".join(d["name"] for d in data["destinations"])
        if match(t["title"], dests, t["notes"]):
            out.append(SearchResult(title=f"{t['emoji']} {t['title']}", link=f"/t/{t['id']}/plan",
                                    detail=views.range_label(t["start_date"], t["end_date"], lg) or dests, icon="plane"))
        for b in data["bookings"]:
            if match(b["title"], b["number"], b["confirmation"], b["provider"], b["from_code"], b["to_code"], b["from_place"], b["to_place"],
                     b["address"], airports.city(b["from_code"], lg), airports.city(b["to_code"], lg)):
                out.append(SearchResult(title=logic.booking_label(b, lg), link=f"/t/{t['id']}/bookings?b={b['id']}",
                                        detail=f"{t['title']} · {views.day_label(b['start_local'], lg)}", icon=logic.TYPE_ICON.get(b["type"], "ticket")))
        for it in data["items"]:
            if match(it["title"], it["place"], it["area"], it["notes"]):
                where = f"/t/{t['id']}/plan?d={it['day']}" if it["day"] else f"/t/{t['id']}/plan?d=ideas"
                out.append(SearchResult(title=it["title"], link=where,
                                        detail=f"{t['title']} · " + (views.day_label(it["day"], lg) if it["day"] else ctx.t("trips.plan.ideas")),
                                        icon="lightbulb" if not it["day"] else logic.ITEM_ICON.get(it["type"], "map-pin")))
        if len(out) >= 12:
            break
    return out[:12]


def trip_text(ctx, data, limit=3500) -> str:
    """The trip as the assistant reads it (Ask AI's context): dates, travellers, bookings in local time, the
    programme, the check's remarks, money and packing in figures."""
    lg = views.lang(ctx)
    now = ctx.now()
    names = logic.traveller_names(data)
    lines = [f"Trip {data['id']} \"{data['title']}\" {data['emoji']}, {data['start_date'] or 'no dates'} to {data['end_date'] or '?'}, "
             f"status {logic.status(data, now.date())}, currency {data['currency']}, your role: {data.get('role', '')}.",
             "Destinations: " + (", ".join(f"{d['name']} ({d['tz'] or 'zone?'})" for d in data["destinations"]) or "none"),
             "Travellers: " + (", ".join(f"{t['id']} {t['name']}" + (" (you)" if t['user_id'] == ctx.user.id else "") for t in data["travellers"]) or "none")]
    if data["bookings"]:
        lines.append("Bookings (local times):")
        for b in data["bookings"]:
            lines.append(f"- [{b['id']}] {b['type']} {logic.booking_label(b, lg)}: {b['start_local']} {b['start_tz']} → {b['end_local']} {b['end_tz']}"
                         f"{' ' + b['status'] if b['status'] != 'confirmed' else ''}{' ref ' + b['confirmation'] if b['confirmation'] else ''}")
    days = sorted({it["day"] for it in data["items"] if it["day"]})
    for d in days:
        its = [it for it in data["items"] if it["day"] == d]
        lines.append(f"{d}: " + "; ".join(f"[{it['id']}] {it['time'] + ' ' if it['time'] else ''}{it['title']}" for it in its))
    ideas = [it for it in data["items"] if not it["day"]]
    if ideas:
        lines.append("Ideas: " + "; ".join(f"[{it['id']}] {it['title']}" + (f" ({it['area']})" if it["area"] else "") for it in ideas[:30]))
    issues = logic.checks(data, now.tzinfo, now.date(), lg)
    if issues:
        lines.append("Trip check: " + " | ".join(views.check_text(ctx, c, lg) for c in issues[:10]))
    pk = logic.packing_progress(data)
    lines.append(f"Packing: {pk['packed']}/{pk['total']} packed.")
    bs = logic.budget_status(data, now.date())
    lines.append(f"Money ({data['currency']}): booked {views.money(bs['booked'], data['currency'], lg)}, spent {views.money(bs['spent'], data['currency'], lg)}"
                 + (f", budget {views.money(bs['budget'], data['currency'], lg)}" if bs["budget"] else "") + ".")
    if data["documents"]:
        lines.append("Documents: " + "; ".join(f"[{d['id']}] {d['type']} {names.get(d['traveller_id'], '')} {d['status']} exp {d['expires'] or '?'}" for d in data["documents"]))
    return "\n".join(lines)[:limit]


def ai_context(ctx, path):
    m = re.match(r"^/t/(\d+)(?:/([a-z]+))?", path or "")
    conn = ctx.db
    if not m:
        trips = _visible(ctx, conn)
        return "Trips list on screen:\n" + "\n".join(f"- {t['id']} {t['emoji']} {t['title']} {t['start_date'] or ''} → {t['end_date'] or ''}" for t in trips[:30])
    try:
        data = load_for(ctx, conn, int(m.group(1)))
    except model.NotFound:
        return ""
    tab = m.group(2) or "plan"
    head = f"Tab on screen: {tab}."
    d = re.search(r"[?&]d=(\d{4}-\d{2}-\d{2})", path or "")
    if d:
        head += f" Day shown: {d.group(1)}."
    return head + "\n" + trip_text(ctx, data)


def to_text(ctx):
    conn = ctx.db
    trips = _visible(ctx, conn)
    return "Trips: " + ("; ".join(f"{t['id']} {t['title']} {t['start_date'] or ''}" for t in trips[:20]) or "none")


# --- Palette ---------------------------------------------------------------------------------------------------------------

def new_trip_preview(ctx, text):
    rest, start, end = quick.parse_range(text, ctx.now().date())
    if not rest:
        return ctx.t("trips.cmd.new_open"), ""
    when = views.range_label(start, end or start, views.lang(ctx)) if start else ctx.t("trips.cmd.no_dates")
    return ctx.t("trips.cmd.new_preview", title=rest[:80]), when


def new_trip_run(ctx, text):
    rest, start, end = quick.parse_range(text, ctx.now().date())
    if not rest:
        return CommandResult(message="", link="/new")
    if not start:
        from urllib.parse import quote
        return CommandResult(message="", link=f"/new?title={quote(rest[:80])}")
    people = ctx.people(include_self=True)
    tid, _token = model.create_trip(ctx.db, ctx.user.id, {"title": rest[:120], "start": start, "end": end or start,
                                                           "destinations": [{"name": rest[:120]}]}, people)
    links.kick(ctx)
    return CommandResult(message=ctx.t("trips.created", title=rest[:120]), link=f"/t/{tid}/plan")


def _expense_trip(ctx, conn):
    t = featured(ctx, conn, horizon=60)
    return t if t is not None and t["can_edit"] else None


def expense_preview(ctx, text):
    conn = ctx.db
    t = _expense_trip(ctx, conn)
    if t is None:
        return ctx.t("trips.cmd.no_trip"), ""
    amount, cur, label = quick.parse_expense(text, t["currency"])
    if not amount:
        return ctx.t("trips.cmd.expense_open", title=t["title"]), ""
    return ctx.t("trips.cmd.expense_preview", amount=views.money(amount, cur, views.lang(ctx)), label=" ".join(label.split()) or "—"), t["title"]


def expense_run(ctx, text):
    conn = ctx.db
    t = _expense_trip(ctx, conn)
    if t is None:
        return CommandResult(message=ctx.t("trips.cmd.no_trip"), link="/")
    amount, cur, label = quick.parse_expense(text, t["currency"])
    if not amount:
        return CommandResult(message="", link=f"/t/{t['id']}/money?add=1")
    label = " ".join(label.split()) or ctx.t("trips.money.expense")
    model.add_expense(conn, ctx.user.id, t["id"], {"label": label, "amount": tzm.major_text(amount, cur), "currency": cur,
                                                    "day": ctx.now().date().isoformat()})
    return CommandResult(message=ctx.t("trips.money.added", label=label, amount=views.money(amount, cur, views.lang(ctx))), link=f"/t/{t['id']}/money")


# --- Actions of the assistant (chat, AI tasks, Hermes) -----------------------------------------------------------------------

def _tool(fn):
    import functools

    @functools.wraps(fn)
    def run(ctx, **kw):
        try:
            out = fn(ctx, **kw)
        except TripError:
            raise
        except model.NotFound as exc:
            raise ValueError(f"not found: {exc}")
        except model.Forbidden:
            raise ValueError("this trip is shared with you to read only, or only its owner can do that")
        if isinstance(out, dict) and out.get("undo") is not None:
            links.kick(ctx)
        return out
    return run


def ai_undo(ctx, args, result):
    if isinstance(result, dict) and result.get("undo"):
        if model.apply_undo(ctx.db, ctx.user.id, result["undo"]):
            links.kick(ctx)


def _trip_out(ctx, t, today):
    data = model.load(ctx.db, t)
    return {"id": t["id"], "title": t["title"], "emoji": t["emoji"], "start": t["start_date"], "end": t["end_date"],
            "status": logic.status(data, today), "destinations": [d["name"] for d in data["destinations"]],
            "travellers": [x["name"] for x in data["travellers"]], "role": t["role"], "link": f"/apps/trips/t/{t['id']}/plan"}


@_tool
def ai_list_trips(ctx):
    today = ctx.now().date()
    return {"today": today.isoformat(), "trips": [_trip_out(ctx, t, today) for t in _visible(ctx, ctx.db)]}


@_tool
def ai_trip_summary(ctx, trip=None):
    conn = ctx.db
    data = model.load(conn, resolve(ctx, conn, trip))
    now = ctx.now()
    lg = views.lang(ctx)
    p = logic.phase(data, now.date())
    issues = logic.checks(data, now.tzinfo, now.date(), lg)
    bs = logic.budget_status(data, now.date())
    pk = logic.packing_progress(data)
    days = logic.trip_days(data)
    planned = {it["day"] for it in data["items"] if it["day"]}
    return {"id": data["id"], "title": data["title"], "start": data["start_date"], "end": data["end_date"], "nights": max(0, len(days) - 1),
            **p, "destinations": [{"name": d["name"], "tz": d["tz"]} for d in data["destinations"]],
            "travellers": [{"id": t["id"], "name": t["name"], "is_you": t["user_id"] == ctx.user.id} for t in data["travellers"]],
            "bookings": [{"id": b["id"], "type": b["type"], "label": logic.booking_label(b, lg), "start": b["start_local"], "start_tz": b["start_tz"],
                          "end": b["end_local"], "end_tz": b["end_tz"], "status": b["status"]} for b in data["bookings"]],
            "next_up": [{"what": views.moment_text(ctx, m, lg), "local": f"{m['date']} {m['time']}", "in": views.in_time(m["at"], now, lg)}
                        for m in logic.next_moments(data, now, now.tzinfo)],
            "days_without_plan": [d for d in days if d not in planned][:40], "ideas": sum(1 for it in data["items"] if not it["day"]),
            "packing": f"{pk['packed']}/{pk['total']}", "money": {"currency": data["currency"], "booked": tzm.to_major(bs["booked"], data["currency"]),
                                                                    "spent": tzm.to_major(bs["spent"], data["currency"]),
                                                                    "budget": tzm.to_major(bs["budget"], data["currency"]) if bs["budget"] else None},
            "check": [views.check_text(ctx, c, lg) for c in issues[:12]], "link": f"/apps/trips/t/{data['id']}/plan"}


@_tool
def ai_create_trip(ctx, title="", start="", end="", destinations=None, travellers=None, currency="EUR", emoji="", i_go=True, notes=""):
    conn = ctx.db
    people = ctx.people(include_self=True)
    by_name = {fold(p.name): p.id for p in people}
    accounts, names = [], []
    for n in travellers or []:
        pid = by_name.get(fold(str(n)))
        if pid and pid != ctx.user.id:
            accounts.append(pid)
        elif pid != ctx.user.id:
            names.append(str(n))
    dests = [d if isinstance(d, dict) else {"name": d} for d in (destinations or [])]
    tid, token = model.create_trip(conn, ctx.user.id, {"title": title, "start": start, "end": end, "destinations": dests, "accounts": accounts,
                                                        "names": names, "currency": currency, "emoji": emoji, "me": i_go, "notes": notes}, people)
    t = model.trip_for(conn, ctx.user.id, tid)
    return {"created": _trip_out(ctx, t, ctx.now().date()), "undo": token}


@_tool
def ai_update_trip(ctx, trip=None, **fields):
    conn = ctx.db
    t = resolve(ctx, conn, trip, write=True)
    token = model.update_trip(conn, ctx.user.id, t["id"], {k: v for k, v in fields.items() if v is not None})
    return {"updated": _trip_out(ctx, model.trip_for(conn, ctx.user.id, t["id"]), ctx.now().date()), "undo": token}


@_tool
def ai_duplicate_trip(ctx, trip=None, start="", title=""):
    conn = ctx.db
    t = resolve(ctx, conn, trip)
    new, token = model.duplicate_trip(conn, ctx.user.id, t["id"], start=start, title=title)
    return {"created": _trip_out(ctx, model.trip_for(conn, ctx.user.id, new), ctx.now().date()),
            "note": "places, travellers, programme, ideas and packing copied; not the bookings, money or documents", "undo": token}


@_tool
def ai_delete_trip(ctx, trip=None):
    conn = ctx.db
    t = resolve(ctx, conn, trip, write=True)
    token = model.delete_trip(conn, ctx.user.id, t["id"])
    return {"deleted": t["title"], "undo": token}


@_tool
def ai_add_bookings(ctx, bookings, trip=None):
    conn = ctx.db
    t = resolve(ctx, conn, trip, write=True)
    data = model.load(conn, t)
    rows = []
    for b in bookings or []:
        b = dict(b or {})
        if isinstance(b.get("travellers"), list):
            ids = {fold(x["name"]): x["id"] for x in data["travellers"]}
            b["travellers"] = [ids.get(fold(str(n)), n) for n in b["travellers"]]
        rows.append(b)
    got = model.add_bookings(conn, ctx.user.id, t["id"], rows, source="ai")
    data = model.load(conn, t)
    lg = views.lang(ctx)
    issues = [views.check_text(ctx, c, lg) for c in logic.checks(data, ctx.now().tzinfo, ctx.now().date(), lg) if c.get("booking_ids")
              and set(c["booking_ids"]) & set(got["added"] + got["updated"])]
    return {**got, "check": issues[:8], "trip": t["title"]}


@_tool
def ai_update_booking(ctx, id, trip=None, **fields):
    conn = ctx.db
    t = resolve(ctx, conn, trip, write=True)
    warn, token = model.update_booking(conn, ctx.user.id, t["id"], id, {k: v for k, v in fields.items() if v is not None})
    return {"updated": id, "warnings": warn, "undo": token}


@_tool
def ai_delete_booking(ctx, id, trip=None):
    conn = ctx.db
    t = resolve(ctx, conn, trip, write=True)
    token = model.delete_booking(conn, ctx.user.id, t["id"], id)
    return {"deleted": id, "undo": token}


@_tool
def ai_day_plan(ctx, date, trip=None):
    conn = ctx.db
    data = model.load(conn, resolve(ctx, conn, trip))
    day = tzm.norm_day(date)
    if not day:
        raise ValueError("date must be YYYY-MM-DD")
    lg = views.lang(ctx)
    rows = []
    for r in logic.day_rows(data, day, ctx.now().tzinfo):
        if r["kind"] == "booking":
            rows.append({"kind": "booking", "booking_id": r["booking"]["id"], "time": r["time"],
                         "title": views.moment_text(ctx, {"kind": "booking", "booking": r["booking"], "edge": r["edge"]}, lg)})
        else:
            it = r["item"]
            rows.append({"kind": "activity", "id": it["id"], "time": it["time"], "title": it["title"], "type": it["type"], "duration_min": it["duration_min"],
                         "place": it["place"], "area": it["area"], "status": it["status"], "travel_after": it["travel_after"]})
    stay = logic.stay_for_night(data, day)
    meta = data["days"].get(day) or {}
    return {"date": day, "theme": meta.get("theme", ""), "time_zone": logic.day_zone(data, day), "place": logic.place_of_day(data, day),
            "night_at": logic.booking_label(stay, lg) if stay else None, "entries": rows}


@_tool
def ai_plan_days(ctx, days, trip=None, replace=False):
    conn = ctx.db
    t = resolve(ctx, conn, trip, write=True)
    return model.plan_days(conn, ctx.user.id, t["id"], days, replace=bool(replace))


@_tool
def ai_add_ideas(ctx, ideas, trip=None):
    conn = ctx.db
    t = resolve(ctx, conn, trip, write=True)
    rows = [{**(i or {}), "day": ""} for i in ideas or []]
    ids, token = model.add_items(conn, ctx.user.id, t["id"], rows, kind="ideas_added")
    return {"added": ids, "undo": token}


@_tool
def ai_place_item(ctx, id, date="", trip=None):
    conn = ctx.db
    t = resolve(ctx, conn, trip, write=True)
    token = model.place_item(conn, ctx.user.id, t["id"], id, tzm.norm_day(date))
    return {"placed": id, "date": tzm.norm_day(date) or "ideas", "undo": token}


@_tool
def ai_update_item(ctx, id, trip=None, **fields):
    conn = ctx.db
    t = resolve(ctx, conn, trip, write=True)
    token = model.update_item(conn, ctx.user.id, t["id"], id, {k: v for k, v in fields.items() if v is not None})
    return {"updated": id, "undo": token}


@_tool
def ai_delete_item(ctx, id, trip=None):
    conn = ctx.db
    t = resolve(ctx, conn, trip, write=True)
    return {"deleted": id, "undo": model.delete_item(conn, ctx.user.id, t["id"], id)}


@_tool
def ai_add_packing(ctx, template="", items=None, trip=None):
    conn = ctx.db
    t = resolve(ctx, conn, trip, write=True)
    if template and template not in packing_mod.NAMES:
        raise ValueError(f"template must be one of {', '.join(packing_mod.NAMES)}")
    data = model.load(conn, t)
    ids = {fold(x["name"]): x["id"] for x in data["travellers"]}
    rows = []
    for it in items or []:
        it = dict(it) if isinstance(it, dict) else {"name": it}
        if it.get("traveller"):
            it["traveller_id"] = ids.get(fold(str(it.pop("traveller"))))
        rows.append(it)
    n, token = model.add_packing(conn, ctx.user.id, t["id"], template, rows, views.lang(ctx))
    return {"added": n, "undo": token}


@_tool
def ai_packing_list(ctx, trip=None):
    conn = ctx.db
    data = model.load(conn, resolve(ctx, conn, trip))
    names = logic.traveller_names(data)
    pk = logic.packing_progress(data)
    return {"packed": pk["packed"], "total": pk["total"], "essentials_left": pk["essentials_left"],
            "items": [{"id": p["id"], "name": p["name"], "category": p["category"], "for": names.get(p["traveller_id"], "common"),
                       "qty": p["qty"], "packed": bool(p["packed"]), "essential": bool(p["essential"])} for p in data["packing"]]}


@_tool
def ai_check_packing(ctx, ids=None, packed=True, all=False, trip=None):     # noqa: A002
    conn = ctx.db
    t = resolve(ctx, conn, trip, write=True)
    if not ids and not all:
        raise ValueError("give ids, or all=true")
    n, token = model.set_packed(conn, ctx.user.id, t["id"], [] if all else ids, bool(packed))
    return {"changed": n, "undo": token}


def _traveller_id(data, name_or_id, uid=None):
    if name_or_id in (None, ""):
        return None
    if str(name_or_id).lower() in ("me", "moi", "i", "je"):
        me = model.my_traveller(data, uid)
        return me["id"] if me else None
    n = model._int(name_or_id)
    ids = {t["id"] for t in data["travellers"]}
    if n in ids:
        return n
    f = fold(str(name_or_id)).strip()
    return next((t["id"] for t in data["travellers"] if fold(t["name"]).strip() == f), None)


@_tool
def ai_add_expenses(ctx, expenses, trip=None):
    conn = ctx.db
    t = resolve(ctx, conn, trip, write=True)
    data = model.load(conn, t)
    rows = []
    for e in expenses or []:
        e = dict(e or {})
        if "date" in e:
            e["day"] = e.pop("date")
        if "paid_by" in e:
            e["paid_by"] = _traveller_id(data, e["paid_by"], ctx.user.id)
            if e["paid_by"] is None:
                e.pop("paid_by")
        if e.get("among"):
            e["among"] = [x for x in (_traveller_id(data, n, ctx.user.id) for n in e["among"]) if x]
        if isinstance(e.get("exact"), dict):
            e["split"] = "exact"
            e["shares"] = {_traveller_id(data, k, ctx.user.id): v for k, v in e.pop("exact").items()}
        rows.append(e)
    got = model.add_expenses(conn, ctx.user.id, t["id"], rows)
    data = model.load(conn, t)
    missing = logic.missing_rates(data)
    if missing:
        got["note"] = f"no exchange rate for {', '.join(missing)}: ask the person for one (set_rates)"
    return got


@_tool
def ai_settle_up(ctx, trip=None):
    conn = ctx.db
    data = model.load(conn, resolve(ctx, conn, trip))
    s = logic.settle_up(data)
    cur, lg = data["currency"], views.lang(ctx)
    return {"currency": cur, "balances": [{"name": b["name"], "paid": views.money(b["paid"], cur, lg), "balance": views.money(b["balance"], cur, lg)}
                                          for b in s["balances"]],
            "transfers": [{"from": x["from"], "to": x["to"], "amount": views.money(x["amount"], cur, lg), "amount_minor": x["amount"]} for x in s["transfers"]],
            "settled": s["settled"], "not_counted": len(s["skipped"])}


@_tool
def ai_record_settlement(ctx, from_traveller, to_traveller, amount, trip=None):
    conn = ctx.db
    t = resolve(ctx, conn, trip, write=True)
    data = model.load(conn, t)
    f, to = _traveller_id(data, from_traveller, ctx.user.id), _traveller_id(data, to_traveller, ctx.user.id)
    minor = tzm.to_minor(amount, data["currency"])
    sid, token = model.add_settlement(conn, ctx.user.id, t["id"], f, to, minor, ctx.now().date().isoformat())
    return {"recorded": sid, "undo": token}


@_tool
def ai_budget_status(ctx, trip=None):
    conn = ctx.db
    data = model.load(conn, resolve(ctx, conn, trip))
    bs = logic.budget_status(data, ctx.now().date())
    cur, lg = data["currency"], views.lang(ctx)
    m = lambda v: views.money(v, cur, lg) if v is not None else None   # noqa: E731
    return {"currency": cur, "budget": m(bs["budget"]), "booked": m(bs["booked"]), "spent": m(bs["spent"]), "actual": m(bs["actual"]),
            "remaining": m(bs["remaining"]), "planned_estimates": m(bs["planned"]), "missing_rates": bs["missing_rates"],
            "categories": [{"category": c["category"], "budget": m(c["budget"]), "actual": m(c["actual"]), "over": c["over"]} for c in bs["categories"]]}


@_tool
def ai_set_budget(ctx, lines, trip=None):
    conn = ctx.db
    t = resolve(ctx, conn, trip, write=True)
    return {"set": {k: v for k, v in (lines or {}).items() if k in model.CATEGORIES},
            "undo": model.set_budget(conn, ctx.user.id, t["id"], lines)}


@_tool
def ai_set_rates(ctx, rates, trip=None):
    conn = ctx.db
    t = resolve(ctx, conn, trip, write=True)
    return {"set": rates, "per": f"units for 1 {t['currency']}", "undo": model.set_rates(conn, ctx.user.id, t["id"], rates, ctx.now().date().isoformat())}


@_tool
def ai_add_documents(ctx, documents, trip=None):
    conn = ctx.db
    t = resolve(ctx, conn, trip, write=True)
    data = model.load(conn, t)
    rows = []
    for d in documents or []:
        d = dict(d or {})
        if "traveller" in d:
            d["traveller_id"] = _traveller_id(data, d.pop("traveller"), ctx.user.id)
        rows.append(d)
    got = model.add_documents(conn, ctx.user.id, t["id"], rows)
    got["note"] = "only the last 4 characters of a number are kept"
    return got


@_tool
def ai_trip_check(ctx, trip=None):
    conn = ctx.db
    data = model.load(conn, resolve(ctx, conn, trip))
    now = ctx.now()
    lg = views.lang(ctx)
    return {"trip": data["title"], "remarks": [{"severity": c["severity"], "text": views.check_text(ctx, c, lg),
                                                 "booking_ids": c.get("booking_ids", []), "document_id": c.get("document_id")}
                                                for c in logic.checks(data, now.tzinfo, now.date(), lg)]}
