"""The trip's numbers and checks, computed by code (never by the model): where you are each day, what happens each
day (bookings and activities merged, in local time), what comes next, the trip check (overlaps, nights without a bed,
tight connections, documents…), who owes whom, the budget and the packing progress.

Functions take the trip as loaded by ``model.load`` and return plain data; texts are made by the caller with the
person's language (``kind`` + ``params`` of each check)."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from . import airports
from . import tz as tzm
from .model import CATEGORIES, TRANSPORT

BOOKING_CATEGORY = {"flight": "flights", "stay": "stays", "car": "transport", "train": "transport", "bus": "transport",
                    "ferry": "transport", "tour": "activities", "ticket": "activities", "insurance": "insurance", "other": "other"}
ITEM_CATEGORY = {"activity": "activities", "food": "food", "transport": "transport", "stay": "stays", "flight": "flights", "note": "other"}
TYPE_ICON = {"flight": "plane", "stay": "bed-double", "car": "car", "train": "train-front", "bus": "bus", "ferry": "ship",
             "tour": "footprints", "ticket": "ticket", "insurance": "shield-check", "other": "sticky-note"}
ITEM_ICON = {"activity": "map-pin", "food": "utensils", "transport": "route", "stay": "bed-double", "flight": "plane", "note": "sticky-note"}


def active(b) -> bool:
    return b.get("status") != "cancelled"


# --- Labels -----------------------------------------------------------------------------------------------------------------

def booking_label(b: dict, lang="fr") -> str:
    """"TP437 ORY → LIS", "Train Paris → Lyon", "Hôtel Alfama" — the title when one was given."""
    if b.get("title"):
        return b["title"]
    t = b.get("type")
    if t == "flight":
        route = f"{b.get('from_code') or b.get('from_place') or '?'} → {b.get('to_code') or b.get('to_place') or '?'}"
        return f"{b.get('number') or b.get('provider') or ''} {route}".strip()
    if t in ("train", "bus", "ferry"):
        route = " → ".join(x for x in (b.get("from_place"), b.get("to_place")) if x)
        head = " ".join(x for x in (b.get("provider"), b.get("number")) if x)
        return " ".join(x for x in (head, route) if x) or t
    return b.get("provider") or b.get("address") or t or ""


def traveller_names(data) -> dict:
    return {t["id"]: t["name"] for t in data.get("travellers", [])}


# --- Where you are -----------------------------------------------------------------------------------------------------------

def day_zone(data: dict, day: str) -> str:
    """The zone you are in on ``day``: the day's own, a destination covering it, the stay you sleep in, where the last
    journey landed, else the first destination's ("" when nothing says)."""
    d = data.get("days", {}).get(day) if isinstance(data.get("days"), dict) else None
    if d and d.get("tz"):
        return d["tz"]
    for dest in data.get("destinations", []):
        if dest.get("tz") and dest.get("start_date") and dest["start_date"] <= day <= (dest.get("end_date") or dest["start_date"]):
            return dest["tz"]
    for b in data.get("bookings", []):
        if b.get("type") == "stay" and active(b) and b.get("start_local") and (b.get("start_tz") or b.get("end_tz")):
            s, e = tzm.day_of(b["start_local"]), tzm.day_of(b.get("end_local")) or tzm.day_of(b["start_local"])
            if s <= day < e or s == day:
                return b.get("start_tz") or b.get("end_tz")
    best = None
    for b in data.get("bookings", []):
        if b.get("type") in TRANSPORT and active(b) and b.get("end_local") and b.get("end_tz"):
            if tzm.day_of(b["end_local"]) <= day and (best is None or b["end_local"] > best[0]):
                best = (b["end_local"], b["end_tz"])
    if best:
        return best[1]
    for dest in data.get("destinations", []):
        if dest.get("tz"):
            return dest["tz"]
    return ""


def place_of_day(data: dict, day: str) -> str:
    for dest in data.get("destinations", []):
        if dest.get("start_date") and dest["start_date"] <= day <= (dest.get("end_date") or dest["start_date"]):
            return dest["name"]
    stay = stay_for_night(data, day)
    if stay and stay.get("to_place"):
        return stay["to_place"]
    dests = data.get("destinations", [])
    return dests[0]["name"] if len(dests) == 1 else ""


def stay_for_night(data: dict, day: str):
    for b in data.get("bookings", []):
        if b.get("type") == "stay" and active(b) and b.get("start_local") and b.get("end_local"):
            if tzm.day_of(b["start_local"]) <= day < tzm.day_of(b["end_local"]):
                return b
    return None


def item_instant(data, day, hhmm, fallback):
    if not hhmm:
        return None
    return tzm.instant(f"{day}T{hhmm}", day_zone(data, day), fallback)


def trip_days(data) -> list[str]:
    return tzm.date_range(data.get("start_date"), data.get("end_date"))


# --- What happens each day ---------------------------------------------------------------------------------------------------

def booking_events(data: dict, fallback) -> list[dict]:
    """Each booking's moments on their local day: a flight's departure on its day and its arrival on the arrival day,
    an arrival at the hotel and a departure from it…"""
    out = []
    for b in data.get("bookings", []):
        if not active(b):
            continue
        same_day = b.get("type") in TRANSPORT + ("tour", "ticket") and tzm.day_of(b.get("start_local")) == tzm.day_of(b.get("end_local"))
        if b.get("start_local"):
            out.append({"date": tzm.day_of(b["start_local"]), "time": tzm.time_of(b["start_local"]), "edge": "start", "booking": b,
                        "at": tzm.instant(b["start_local"], b.get("start_tz"), fallback),
                        "until": tzm.time_of(b.get("end_local")) if same_day else ""})
        if b.get("end_local") and not same_day and b.get("type") != "insurance":
            out.append({"date": tzm.day_of(b["end_local"]), "time": tzm.time_of(b["end_local"]), "edge": "end", "booking": b,
                        "at": tzm.instant(b["end_local"], b.get("end_tz") or b.get("start_tz"), fallback), "until": ""})
    out.sort(key=lambda e: (e["date"], e["time"] or "99"))
    return out


def day_rows(data: dict, day: str, fallback) -> list[dict]:
    """One day in order: activities in their order, the day's booking moments slotted in by time (a booking linked to
    an activity shows once)."""
    items = [it for it in data.get("items", []) if it.get("day") == day]
    linked = {it["booking_id"] for it in items if it.get("booking_id")}
    pending = [e for e in booking_events(data, fallback) if e["date"] == day and e["booking"]["id"] not in linked]
    rows = []
    for it in items:
        if it.get("time"):
            while pending and pending[0]["time"] and pending[0]["time"] <= it["time"]:
                rows.append({"kind": "booking", **pending.pop(0)})
        rows.append({"kind": "item", "item": it, "time": it.get("time") or ""})
    rows.extend({"kind": "booking", **e} for e in pending)
    return rows


def day_summary(data, fallback) -> list[dict]:
    """The trip's days for the day list: date, place, how many things are planned, the night's stay."""
    events = booking_events(data, fallback)
    out = []
    for d in trip_days(data):
        n = sum(1 for it in data.get("items", []) if it.get("day") == d) + sum(1 for e in events if e["date"] == d)
        out.append({"date": d, "place": place_of_day(data, d), "count": n, "theme": (data.get("days", {}).get(d) or {}).get("theme", "")})
    return out


def phase(data, today: date) -> dict:
    s, e = data.get("start_date"), data.get("end_date") or data.get("start_date")
    if data.get("status") == "done":
        return {"phase": "after", "days_since": (today - date.fromisoformat(e)).days if e else 0}
    if not s:
        return {"phase": "undated"}
    sd, ed = date.fromisoformat(s), date.fromisoformat(e)
    if today < sd:
        return {"phase": "before", "days_to_go": (sd - today).days}
    if today > ed:
        return {"phase": "after", "days_since": (today - ed).days}
    return {"phase": "during", "day": (today - sd).days + 1, "of": (ed - sd).days + 1}


def status(data, today: date) -> str:
    """planning, booked, active (from the dates), done."""
    if data.get("status") == "done":
        return "done"
    p = phase(data, today)["phase"]
    if p == "during":
        return "active"
    if p == "after":
        return "done"
    return data.get("status") or "planning"


def next_moments(data, now: datetime, fallback, limit=3) -> list[dict]:
    """What is next from ``now``: booking moments and timed activities (not done), soonest first."""
    cands = []
    for e in booking_events(data, fallback):
        if e["at"] is not None and e["at"] >= now:
            cands.append({"at": e["at"], "kind": "booking", "edge": e["edge"], "booking": e["booking"], "date": e["date"], "time": e["time"]})
    for it in data.get("items", []):
        if it.get("day") and it.get("time") and it.get("status") != "done" and it.get("type") != "note":
            at = item_instant(data, it["day"], it["time"], fallback)
            if at is not None and at >= now:
                cands.append({"at": at, "kind": "item", "item": it, "date": it["day"], "time": it["time"]})
    cands.sort(key=lambda c: c["at"])
    return cands[:limit]


# --- Money -------------------------------------------------------------------------------------------------------------------

def allocate(total: int, weights: list[float]) -> list[int]:
    """``total`` split by ``weights`` so that the parts add up exactly (largest remainders first)."""
    if not weights:
        return []
    s = sum(weights)
    if s <= 0:
        weights, s = [1.0] * len(weights), float(len(weights))
    raw = [total * w / s for w in weights]
    parts = [int(r) for r in raw]
    left = total - sum(parts)
    order = sorted(range(len(raw)), key=lambda i: (-(raw[i] - parts[i]), i))
    for i in order[:abs(left)]:
        parts[i] += 1 if left > 0 else -1
    return parts


def expense_split(data, e) -> dict:
    """Who owes what of one expense, in its own currency's minor units (adds up to the amount)."""
    ids = [t["id"] for t in data.get("travellers", [])]
    shares = {k: v for k, v in (e.get("shares") or {}).items() if k in ids}
    amount = int(e.get("amount") or 0)
    if e.get("split") == "exact" and shares:
        fixed = dict(shares)
        diff = amount - sum(fixed.values())
        if diff:
            for tid, extra in zip(list(fixed), allocate(diff, [1.0] * len(fixed))):
                fixed[tid] += extra
        return fixed
    people = [k for k in ids if k in shares] or ids
    return dict(zip(people, allocate(amount, [1.0] * len(people))))


def expense_home(data, e):
    """The expense in the trip's currency, with the rate kept on the expense (else the trip's current one)."""
    rate = e.get("rate") or (data["rates"].get(e["currency"], {}) or {}).get("per_home")
    return tzm.convert(e["amount"], e["currency"], data["currency"], rate)


def missing_rates(data) -> list[str]:
    home = data["currency"]
    need = set()
    for e in data.get("expenses", []):
        if e["currency"] != home and not e.get("rate") and e["currency"] not in data["rates"]:
            need.add(e["currency"])
    for b in data.get("bookings", []):
        if active(b) and b.get("cost") and b["currency"] != home and b["currency"] not in data["rates"]:
            need.add(b["currency"])
    return sorted(need)


def _zero_sum_groups(people, bal):
    """The most groups of people whose balances add up to zero (each then squares up in size − 1 transfers: the
    fewest transfers in all). None when the balances do not add up to zero."""
    n = len(people)
    vals = [bal[p] for p in people]
    full = (1 << n) - 1
    sums = [0] * (1 << n)
    for m in range(1, full + 1):
        low = m & -m
        sums[m] = sums[m ^ low] + vals[low.bit_length() - 1]
    if sums[full] != 0:
        return None
    dp = [0] * (1 << n)
    for m in range(1, full + 1):
        best = max((dp[m ^ (1 << i)] for i in range(n) if m >> i & 1), default=0)
        dp[m] = best + (1 if sums[m] == 0 else 0)
    groups, m = [], full
    cut = full
    while m:
        want = dp[m] - (1 if sums[m] == 0 else 0)
        i = next(i for i in range(n) if m >> i & 1 and dp[m ^ (1 << i)] == want)
        m ^= 1 << i
        if sums[m] == 0:
            diff = cut & ~m
            groups.append([people[k] for k in range(n) if diff >> k & 1])
            cut = m
    return [g for g in groups if g]


def _greedy(bal, order):
    rank = {t: i for i, t in enumerate(order)}
    cred = [[t, v] for t, v in bal.items() if v > 0]
    debt = [[t, -v] for t, v in bal.items() if v < 0]
    out = []
    while cred and debt:
        cred.sort(key=lambda x: (-x[1], rank.get(x[0], 0)))
        debt.sort(key=lambda x: (-x[1], rank.get(x[0], 0)))
        c, d = cred[0], debt[0]
        amt = min(c[1], d[1])
        out.append({"from_id": d[0], "to_id": c[0], "amount": amt})
        c[1] -= amt
        d[1] -= amt
        cred = [x for x in cred if x[1] > 0]
        debt = [x for x in debt if x[1] > 0]
    return out


def settle_up(data) -> dict:
    """Balances in the trip's currency (+ = is owed money) and the fewest transfers that square everyone up."""
    names = traveller_names(data)
    order = list(names)
    paid = dict.fromkeys(order, 0)
    owed = dict.fromkeys(order, 0)
    skipped = []
    for e in data.get("expenses", []):
        payer = e.get("paid_by") if e.get("paid_by") in names else None
        total = expense_home(data, e)
        split = expense_split(data, e)
        if payer is None or total is None or not split:
            skipped.append(e["id"])
            continue
        people = list(split)
        parts = allocate(total, [float(split[p]) for p in people]) if sum(split.values()) else allocate(total, [1.0] * len(people))
        paid[payer] += total
        for p, part in zip(people, parts):
            owed[p] += part
    bal = {t: paid[t] - owed[t] for t in order}
    for s in data.get("settlements", []):
        if s["from_id"] in bal and s["to_id"] in bal:
            bal[s["from_id"]] += s["amount"]
            bal[s["to_id"]] -= s["amount"]
    people = [t for t in order if bal[t]]
    groups = _zero_sum_groups(people, bal) if 0 < len(people) <= 10 else None
    transfers = []
    for g in groups or ([people] if people else []):
        transfers.extend(_greedy({t: bal[t] for t in g}, order))
    transfers = [t for t in transfers if t["amount"] > len(order)]          # a few cents of rounding are not worth a transfer
    return {"balances": [{"id": t, "name": names[t], "paid": paid[t], "share": owed[t], "balance": bal[t]} for t in order],
            "transfers": [{**t, "from": names[t["from_id"]], "to": names[t["to_id"]]} for t in transfers],
            "skipped": skipped, "settled": not transfers}


def budget_status(data, today: date | None = None) -> dict:
    """Budget per category against what is booked (bookings with a price, unless an expense pays for them) and spent
    (expenses), plus the estimated costs of the programme not yet done."""
    lines = data.get("budget") or {}
    booked = dict.fromkeys(CATEGORIES, 0)
    spent = dict.fromkeys(CATEGORIES, 0)
    planned = dict.fromkeys(CATEGORIES, 0)
    linked = {e.get("booking_id") for e in data.get("expenses", []) if e.get("booking_id")}
    for b in data.get("bookings", []):
        if active(b) and b.get("cost") and b["id"] not in linked:
            v = tzm.convert(b["cost"], b["currency"], data["currency"], (data["rates"].get(b["currency"]) or {}).get("per_home"))
            if v is not None:
                booked[BOOKING_CATEGORY.get(b["type"], "other")] += v
    for e in data.get("expenses", []):
        v = expense_home(data, e)
        if v is not None:
            spent[e.get("category") if e.get("category") in spent else "other"] += v
    for it in data.get("items", []):
        if it.get("day") and it.get("cost") and it.get("status") != "done" and not it.get("booking_id"):
            v = tzm.convert(it["cost"], it["currency"], data["currency"], (data["rates"].get(it["currency"]) or {}).get("per_home"))
            if v is not None:
                planned[ITEM_CATEGORY.get(it.get("type"), "other")] += v
    rows = []
    for c in CATEGORIES:
        actual = booked[c] + spent[c]
        b = lines.get(c)
        if not (b or actual or planned[c]):
            continue
        rows.append({"category": c, "budget": b, "booked": booked[c], "spent": spent[c], "actual": actual, "planned": planned[c],
                     "remaining": (b - actual) if b is not None else None, "over": b is not None and actual > b,
                     "pct": min(100, round(100 * actual / b)) if b else None})
    total = sum(lines.values()) if lines else None
    actual = sum(booked.values()) + sum(spent.values())
    out = {"budget": total, "booked": sum(booked.values()), "spent": sum(spent.values()), "actual": actual,
           "planned": sum(planned.values()), "remaining": (total - actual) if total is not None else None, "categories": rows,
           "missing_rates": missing_rates(data)}
    days = trip_days(data)
    if days and today is not None:
        elapsed = max(0, min(len(days), (today - date.fromisoformat(days[0])).days + 1))
        out["days"], out["elapsed"] = len(days), elapsed
        if elapsed:
            out["per_day"] = tzm.half_up(out["spent"] / elapsed)
    return out


# --- Packing -----------------------------------------------------------------------------------------------------------------

def packing_progress(data) -> dict:
    items = data.get("packing", [])
    done = sum(1 for p in items if p.get("packed"))
    return {"packed": done, "total": len(items), "pct": round(100 * done / len(items)) if items else 0,
            "essentials_left": [p["name"] for p in items if p.get("essential") and not p.get("packed")]}


# --- Documents ---------------------------------------------------------------------------------------------------------------

def document_issues(data, today: date) -> list[dict]:
    """Passport valid long enough after the return (6 months by default), documents that expire during the trip or
    already did, documents still to do close to the departure, travellers without a passport on the list."""
    out = []
    names = traveller_names(data)
    end = data.get("end_date") or data.get("start_date")
    start = data.get("start_date")
    months = int(data.get("passport_months") if data.get("passport_months") is not None else 6)
    with_passport = set()
    for doc in data.get("documents", []):
        who = names.get(doc.get("traveller_id"), "")
        p = {"doc": doc.get("title") or "", "type": doc["type"], "who": who, "expires": doc.get("expires") or "", "end": end or "",
             "months": months}
        if doc["type"] in ("passport", "id_card"):
            with_passport.add(doc.get("traveller_id"))
        exp = doc.get("expires")
        if exp and end and exp < end:
            out.append({"severity": "error", "kind": "doc_expires", "document_id": doc["id"], "params": p})
        elif exp and end and doc["type"] == "passport" and months and date.fromisoformat(exp) < tzm.add_months(date.fromisoformat(end), months):
            out.append({"severity": "error", "kind": "passport_validity", "document_id": doc["id"], "params": p})
        elif exp and exp < today.isoformat():
            out.append({"severity": "warning", "kind": "doc_expired", "document_id": doc["id"], "params": p})
        if doc.get("status") in ("todo", "applied") and start:
            left = (date.fromisoformat(start) - today).days
            if 0 <= left <= 45:
                out.append({"severity": "error" if left <= 14 else "warning", "kind": "doc_todo", "document_id": doc["id"],
                            "params": {**p, "days": left}})
    travellers = data.get("travellers", [])
    if any(with_passport):
        for t in travellers:
            if t["id"] not in with_passport:
                out.append({"severity": "warning", "kind": "id_missing", "traveller_id": t["id"], "params": {"who": t["name"]}})
    elif start and travellers and abroad(data):
        out.append({"severity": "info", "kind": "no_passports", "params": {}})
    return out


def abroad(data) -> bool:
    """True when a flight goes outside France (by the airport table) or a destination is in another zone family:
    only then does the check talk about passports."""
    for b in data.get("bookings", []):
        if b.get("type") == "flight" and active(b):
            for code in (b.get("from_code"), b.get("to_code")):
                a = airports.get(code)
                if a and a[2] != "FR":
                    return True
    return False


# --- The trip check ----------------------------------------------------------------------------------------------------------

def _interval(b, fallback):
    a = tzm.instant(b.get("start_local"), b.get("start_tz"), fallback)
    if a is None:
        return None
    z = tzm.instant(b.get("end_local"), b.get("end_tz") or b.get("start_tz"), fallback) if b.get("end_local") else None
    if z is None or z < a:
        z = a + timedelta(hours=1)
    return a.astimezone(tzm.UTC), z.astimezone(tzm.UTC)


def _share_people(a, b) -> bool:
    x, y = set(a.get("traveller_ids") or []), set(b.get("traveller_ids") or [])
    return not x or not y or bool(x & y)


def _ranges(days):
    out = []
    for d in days:
        if out and (date.fromisoformat(d) - date.fromisoformat(out[-1][1])).days == 1:
            out[-1] = (out[-1][0], d)
        else:
            out.append((d, d))
    return out


def nights_without_stay(data) -> list[str]:
    """Nights of the trip (each evening from the first day to the day before the last) without a stay booked, an
    overnight journey, or a night planned in the programme."""
    nights = trip_days(data)[:-1]
    if not nights:
        return []
    covered = set()
    for b in data.get("bookings", []):
        if not active(b) or not b.get("start_local"):
            continue
        s = tzm.day_of(b["start_local"])
        e = tzm.day_of(b.get("end_local")) or s
        if b["type"] == "stay":
            covered.update(tzm.date_range(s, e)[:-1])
        elif b["type"] in TRANSPORT + ("other", "tour") and e > s:
            covered.update(tzm.date_range(s, e)[:-1])
    for it in data.get("items", []):
        if it.get("day") and it.get("type") == "stay":
            covered.add(it["day"])
    return [n for n in nights if n not in covered]


def checks(data, fallback, today: date, lang="fr") -> list[dict]:
    """Every remark of the trip check, the most serious first. Each: severity (error, warning, info), kind, params for
    its text, and what it is about (booking_ids, document_id, day)."""
    out = []
    bookings = [b for b in data.get("bookings", []) if active(b)]
    start, end = data.get("start_date"), data.get("end_date") or data.get("start_date")
    label = lambda b: booking_label(b, lang)   # noqa: E731

    for b in bookings:
        if b["type"] in TRANSPORT and b.get("start_local") and b.get("end_local"):
            d = tzm.duration(b["start_local"], b.get("start_tz"), b["end_local"], b.get("end_tz"), fallback)
            if d is not None and d < timedelta(0):
                out.append({"severity": "error", "kind": "arrives_before", "booking_ids": [b["id"]], "params": {"what": label(b)}})
            elif d is not None and b["type"] == "flight" and d > timedelta(hours=21):
                out.append({"severity": "warning", "kind": "long_flight", "booking_ids": [b["id"]], "params": {"what": label(b), "minutes": int(d.total_seconds() // 60)}})
        if b["type"] in TRANSPORT + ("stay",) and b.get("start_local") and (not b.get("start_tz") or (b.get("end_local") and not b.get("end_tz"))):
            out.append({"severity": "warning", "kind": "missing_tz", "booking_ids": [b["id"]], "params": {"what": label(b)}})
        for edge in ("start", "end"):
            local, zone = b.get(f"{edge}_local"), b.get(f"{edge}_tz")
            if local and zone and tzm.in_gap(local, zone):
                out.append({"severity": "warning", "kind": "no_such_time", "booking_ids": [b["id"]],
                            "params": {"what": label(b), "time": tzm.time_of(local), "day": tzm.day_of(local), "tz": zone}})
        if start and b.get("start_local") and b["type"] != "insurance":
            d0 = tzm.day_of(b["start_local"])
            if d0 < (date.fromisoformat(start) - timedelta(days=1)).isoformat() or (end and d0 > end):
                out.append({"severity": "info", "kind": "outside_trip", "booking_ids": [b["id"]], "day": d0,
                            "params": {"what": label(b), "day": d0, "start": start, "end": end}})

    moving = [(b, _interval(b, fallback)) for b in bookings if b["type"] in TRANSPORT + ("tour", "ticket") and b.get("start_local")]
    moving = [(b, s) for b, s in moving if s]
    for i in range(len(moving)):
        for j in range(i + 1, len(moving)):
            (a, sa), (b, sb) = moving[i], moving[j]
            if sa[0] < sb[1] and sb[0] < sa[1] and _share_people(a, b):
                out.append({"severity": "error", "kind": "overlap", "booking_ids": [a["id"], b["id"]], "params": {"a": label(a), "b": label(b)}})
    stays = [b for b in bookings if b["type"] == "stay" and b.get("start_local") and b.get("end_local")]
    for i in range(len(stays)):
        for j in range(i + 1, len(stays)):
            a, b = stays[i], stays[j]
            a0, a1, b0, b1 = tzm.day_of(a["start_local"]), tzm.day_of(a["end_local"]), tzm.day_of(b["start_local"]), tzm.day_of(b["end_local"])
            if a0 < b1 and b0 < a1 and _share_people(a, b):
                out.append({"severity": "warning", "kind": "double_stay", "booking_ids": [a["id"], b["id"]], "day": max(a0, b0),
                            "params": {"a": label(a), "b": label(b), "day": max(a0, b0)}})

    legs = sorted(((b, _interval(b, fallback)) for b in bookings if b["type"] in TRANSPORT and b.get("start_local") and b.get("end_local")),
                  key=lambda x: x[1][0] if x[1] else datetime.max.replace(tzinfo=tzm.UTC))
    legs = [(b, s) for b, s in legs if s]
    for (a, sa), (b, sb) in zip(legs, legs[1:]):
        if not _share_people(a, b):
            continue
        gap = sb[0] - sa[1]
        if gap < timedelta(0) or gap > timedelta(hours=12):
            continue
        p = {"a": label(a), "b": label(b), "minutes": int(gap.total_seconds() // 60), "at": a.get("to_code") or a.get("to_place") or ""}
        if a["type"] == "flight" and b["type"] == "flight":
            same = a.get("to_code") and a.get("to_code") == b.get("from_code")
            other = a.get("to_code") and b.get("from_code") and a["to_code"] != b["from_code"]
            if other and gap < timedelta(hours=3):
                out.append({"severity": "error", "kind": "airport_change", "booking_ids": [a["id"], b["id"]], "params": {**p, "to": b["from_code"]}})
            elif same and gap < timedelta(minutes=45):
                out.append({"severity": "error", "kind": "tight_connection", "booking_ids": [a["id"], b["id"]], "params": p})
            elif same and gap < timedelta(minutes=75):
                out.append({"severity": "warning", "kind": "short_connection", "booking_ids": [a["id"], b["id"]], "params": p})
        elif a["type"] == "flight" and gap < timedelta(minutes=60):
            out.append({"severity": "warning", "kind": "landing_connection", "booking_ids": [a["id"], b["id"]], "params": p})
        elif gap < timedelta(minutes=10):
            out.append({"severity": "warning", "kind": "short_connection", "booking_ids": [a["id"], b["id"]], "params": p})

    for a, z in _ranges(nights_without_stay(data)):
        out.append({"severity": "warning", "kind": "no_stay" if a == z else "no_stays", "day": a, "params": {"day": a, "from": a, "to": z}})

    journeys = [(b, s) for b, s in moving if b["type"] in TRANSPORT]
    for day in trip_days(data) or sorted({it["day"] for it in data.get("items", []) if it.get("day")}):
        items = [it for it in data.get("items", []) if it.get("day") == day]
        timed = []
        for it in items:
            at = item_instant(data, day, it.get("time"), fallback)
            if at is None:
                continue
            until = at + timedelta(minutes=it.get("duration_min") or 0)
            u0, u1 = at.astimezone(tzm.UTC), until.astimezone(tzm.UTC)
            timed.append((it, u0, u1))
            for b, (b0, b1) in journeys:
                if u0 < b1 and b0 < max(u1, u0 + timedelta(minutes=1)) and it.get("booking_id") != b["id"] and it.get("type") not in ("flight", "transport", "note"):
                    out.append({"severity": "warning", "kind": "during_journey", "day": day, "booking_ids": [b["id"]],
                                "params": {"title": it["title"], "day": day, "time": it["time"], "what": label(b)}})
        timed.sort(key=lambda x: x[1])
        for (x, x0, x1), (y, y0, _y1) in zip(timed, timed[1:]):
            if x.get("duration_min") and y0 < x1:
                out.append({"severity": "warning", "kind": "plan_overlap", "day": day, "params": {"a": x["title"], "b": y["title"], "day": day}})
        major = sum(1 for it in items if it.get("type") == "activity")
        if major > 4:
            out.append({"severity": "info", "kind": "busy_day", "day": day, "params": {"day": day, "n": major}})
    if start:
        outside = [it for it in data.get("items", []) if it.get("day") and (it["day"] < start or it["day"] > end)]
        if outside:
            out.append({"severity": "info", "kind": "plan_outside", "params": {"n": len(outside)}})

    out.extend(document_issues(data, today))
    for code in missing_rates(data):
        out.append({"severity": "warning", "kind": "missing_rate", "params": {"code": code}})
    rank = {"error": 0, "warning": 1, "info": 2}
    out.sort(key=lambda c: rank[c["severity"]])
    return out


SERIOUS = ("arrives_before", "overlap", "airport_change", "tight_connection", "no_stay", "no_stays", "doc_expires",
           "passport_validity", "doc_todo")
