"""Trips in a throw-away core: pages (no inline script or style, translations complete), the new-trip form, bookings
with local times and zones, the programme (activities, ideas, "Placer le…", order), packing, money (equal and exact
splits, settle-up, rates, budget), documents (only the last 4 characters), sharing and access, undo, duplicate and
delete, and plain form posts without JavaScript."""
from __future__ import annotations

import json
import re
from datetime import date, timedelta

from trips_kit import APP, APP_DIR, VERSION, tp  # noqa: F401


def d(n):
    return (date.today() + timedelta(days=n)).isoformat()


def text_of(tp, path, client=None):
    """The page's text with non-breaking spaces as plain ones (amounts are written "1 234,50 €")."""
    from html import unescape
    return unescape((client or tp.client).get(APP + path).text).replace("\u202f", " ").replace("\xa0", " ")


def load(tp, tid):
    m = tp.mod("model")
    with tp.ctx() as ctx:
        return m.load(ctx.db, m.trip_for(ctx.db, tp.user["id"], tid))


# --- Pages, CSP, translations --------------------------------------------------------------------------------------------------

def test_pages_render_without_inline_script_or_style(tp):
    tid = tp.trip(start=d(20), end=d(24))
    bid = tp.booking(tid, type="flight", number="TP437", from_code="ORY", to_code="LIS", start_date=d(20), start_time="09:05",
                     end_date=d(20), end_time="10:40")
    paths = ["/", "/new", "/?show=past", f"/t/{tid}/plan", f"/t/{tid}/plan?d=ideas", f"/t/{tid}/plan?d={d(21)}&add=1",
             f"/t/{tid}/bookings", f"/t/{tid}/bookings?b={bid}", f"/t/{tid}/bookings?add=1", f"/t/{tid}/bookings?paste=1&f=flight",
             f"/t/{tid}/documents?add=1", f"/t/{tid}/packing", f"/t/{tid}/packing?hide=1&who=common", f"/t/{tid}/money?add=1",
             f"/t/{tid}/check", f"/t/{tid}/settings"]
    for path in paths:
        r = tp.client.get(APP + path)
        assert r.status_code == 200, path
        html = r.text
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), path
        assert " style=" not in html and "<style" not in html, path
        assert not re.search(r"<[^>]+\son[a-z]+=", html), path
        assert "trips." not in re.sub(r'(href|src|action|data-[a-z-]+)="[^"]*"', "", html).replace("trips.css", "").replace("trips.js", ""), path
    for name in ("trips.js", "trips.css"):
        assert tp.client.get(APP + f"/static/{VERSION}/{name}").status_code == 200
    assert "border-left" not in (APP_DIR / "static" / "trips.css").read_text()


def test_tab_redirects_and_trip_tabs(tp):
    assert tp.client.get(APP + "/plan", follow_redirects=False).headers["location"].endswith("/apps/trips/")
    tid = tp.trip(start=d(5), end=d(8))
    for tab in ("plan", "bookings", "packing", "money"):
        r = tp.client.get(APP + f"/{tab}", follow_redirects=False)
        assert r.headers["location"].endswith(f"/t/{tid}/{tab}")
    html = tp.client.get(APP + f"/t/{tid}/money").text
    assert f'href="/apps/trips/t/{tid}/packing"' in html            # tabs lead to this trip
    assert f'/apps/trips/t/{tid}/money?add=1' in html                # the main button adds an expense


def test_translations_complete_and_english(tp):
    fr = json.loads((APP_DIR / "locales" / "fr.json").read_text())
    en = json.loads((APP_DIR / "locales" / "en.json").read_text())
    assert set(fr) == set(en)
    for k in fr:
        assert type(fr[k]) is type(en[k]), k
    for kind in ("arrives_before", "no_stay", "no_stays", "tight_connection", "passport_validity", "overlap", "missing_rate"):
        assert f"trips.check.{kind}" in fr


def test_not_member_and_other_peoples_trips(tp):
    tid = tp.trip()
    _u, c = tp.add_user("bea")
    assert c.get(APP + f"/t/{tid}/plan").status_code == 404           # someone else's trip does not exist for her
    assert tp.post(f"/t/{tid}/items", {"title": "x", "day": d(1)}, client=c).status_code == 404
    _v, c2 = tp.add_user("carl", add_app=False)
    r = c2.get(APP + "/")
    assert r.status_code == 403 and "Voyages" in r.text
    assert tp.post("/new", {"destinations": "Rome"}, client=c2).status_code == 403


# --- New trip, bookings ------------------------------------------------------------------------------------------------------------

def test_new_trip_with_travellers_and_sharing(tp):
    bea, cb = tp.add_user("bea")
    r = tp.post("/new", {"destinations": "Lisbonne, Porto", "start": d(30), "end": d(36), "me": "1", "accounts[]": [str(bea["id"])],
                         "names": "Léa, Tom", "currency": "EUR", "emoji": "🏝️"})
    assert r.status_code == 200 and r.json()["undo"]
    tid = int(re.search(r"/t/(\d+)/", r.json()["redirect"]).group(1))
    data = load(tp, tid)
    assert data["title"] == "Lisbonne" and [x["name"] for x in data["destinations"]] == ["Lisbonne", "Porto"]
    assert data["destinations"][0]["tz"] == "Europe/Lisbon"
    assert [x["name"] for x in data["travellers"]] == [tp.user["display_name"] or tp.user["username"], "Bea", "Léa", "Tom"]
    page = cb.get(APP + f"/t/{tid}/plan")                             # shared with Bea, read and write
    assert page.status_code == 200 and "Lisbonne" in page.text
    assert tp.post(f"/t/{tid}/items", {"title": "Tram 28", "day": d(31)}, client=cb).status_code == 200
    assert "Lisbonne" in cb.get(APP + "/").text
    # undo of the creation removes the trip
    assert tp.post(r.json()["undo"].removeprefix(APP)).status_code == 200
    assert tp.client.get(APP + f"/t/{tid}/plan").status_code == 404


def test_new_trip_without_javascript(tp):
    r = tp.form("/new", {"destinations": "Rome", "start": d(10), "end": d(12), "me": "1"})
    assert r.status_code == 303 and "/t/" in r.headers["location"] and "undo=" in r.headers["location"]
    page = tp.client.get(r.headers["location"])
    assert "Annuler" in page.text and "Rome" in page.text
    assert tp.form("/new", {"destinations": ""}).status_code == 303   # nothing given: back with a message


def test_flight_keeps_local_times_and_zones(tp):
    tid = tp.trip(where="Tokyo", start=d(40), end=d(50))
    bid = tp.booking(tid, type="flight", number="af 276", from_code="cdg", to_code="HND", start_date=d(40), start_time="23:30",
                     end_date=d(41), end_time="19:05", seat="32K", confirmation="ABC123", cost="812,40", currency="EUR")
    b = next(x for x in load(tp, tid)["bookings"] if x["id"] == bid)
    assert (b["start_local"], b["start_tz"], b["end_local"], b["end_tz"]) == (f"{d(40)}T23:30", "Europe/Paris", f"{d(41)}T19:05", "Asia/Tokyo")
    assert b["number"] == "AF276" and b["cost"] == 81240
    html = text_of(tp, f"/t/{tid}/bookings?b={bid}")
    assert "AF276" in html and "Asia/Tokyo" in html and "812,40" in html
    plan = tp.client.get(APP + f"/t/{tid}/plan?d={d(41)}").text
    assert "Arrivée : AF276" in plan                                 # the landing shows on the arrival day
    # 23:30 Paris → 19:05 Tokyo the next day is 11 h 35 min, not negative
    assert "11 h 35" in html
    # an arrival before the departure is caught
    tp.post(f"/t/{tid}/bookings/{bid}", {"end_date": d(40), "end_time": "10:00"})
    assert "arrive avant de partir" in tp.client.get(APP + f"/t/{tid}/check").text


def test_booking_update_delete_and_undo(tp):
    tid = tp.trip(start=d(10), end=d(12))
    bid = tp.booking(tid, type="stay", title="Hôtel Alfama", address="Rua 1, Lisboa", start_date=d(10), start_time="15:00",
                     end_date=d(12), end_time="11:00")
    r = tp.post(f"/t/{tid}/bookings/{bid}", {"delete": "1"})
    assert r.status_code == 200 and r.json()["undo"]
    assert not load(tp, tid)["bookings"]
    tp.post(r.json()["undo"].removeprefix(APP))
    assert load(tp, tid)["bookings"][0]["title"] == "Hôtel Alfama"
    bad = tp.post(f"/t/{tid}/bookings", {"type": "flight", "from_code": "ORY"})
    assert bad.status_code == 400


# --- Programme -------------------------------------------------------------------------------------------------------------------

def test_programme_ideas_place_and_order(tp):
    tid = tp.trip(start=d(10), end=d(13))
    for title, t in (("Musée", "10:00"), ("Déjeuner", "12:30")):
        assert tp.post(f"/t/{tid}/items", {"title": title, "day": d(11), "time": t, "type": "activity"}).status_code == 200
    tp.post(f"/t/{tid}/items", {"title": "Belém", "day": "", "priority": "must", "area": "Belém"})
    data = load(tp, tid)
    idea = next(i for i in data["items"] if i["title"] == "Belém")
    assert idea["day"] is None and idea["status"] == "idea"
    page = tp.client.get(APP + f"/t/{tid}/plan?d=ideas").text
    assert "Belém" in page and "Placer le…" in page
    r = tp.post(f"/t/{tid}/items/{idea['id']}/place", {"day": d(12)})
    assert r.status_code == 200 and "Placé le" in r.json()["message"]
    it = next(i for i in load(tp, tid)["items"] if i["id"] == idea["id"])
    assert it["day"] == d(12) and it["status"] == "planned"
    tp.post(f"/t/{tid}/items/{idea['id']}/place", {"day": ""})
    assert next(i for i in load(tp, tid)["items"] if i["id"] == idea["id"])["status"] == "idea"
    lunch = next(i for i in data["items"] if i["title"] == "Déjeuner")
    tp.post(f"/t/{tid}/items/{lunch['id']}/up")
    day = [i["title"] for i in load(tp, tid)["items"] if i["day"] == d(11)]
    assert day == ["Déjeuner", "Musée"]
    tp.post(f"/t/{tid}/days/{d(11)}", {"sort": "1"})
    assert [i["title"] for i in load(tp, tid)["items"] if i["day"] == d(11)] == ["Musée", "Déjeuner"]
    tp.post(f"/t/{tid}/days/{d(11)}", {"theme": "Alfama", "tz": ""})
    assert "Alfama" in tp.client.get(APP + f"/t/{tid}/plan?d={d(11)}").text
    r = tp.post(f"/t/{tid}/items/{lunch['id']}/delete")
    assert r.json()["undo"]


def test_night_without_a_stay_is_flagged(tp):
    tid = tp.trip(start=d(10), end=d(13))
    tp.booking(tid, type="stay", title="Hôtel A", start_date=d(10), start_time="15:00", end_date=d(12), end_time="11:00")
    page = tp.client.get(APP + f"/t/{tid}/plan?d={d(12)}").text
    assert "Pas de logement" in page
    check = tp.client.get(APP + f"/t/{tid}/check").text
    assert "Pas de logement pour la nuit du" in check


# --- Packing --------------------------------------------------------------------------------------------------------------------

def test_packing_template_per_traveller_and_toggle(tp):
    tid = tp.trip(start=d(10), end=d(13), names="Léa")
    r = tp.post(f"/t/{tid}/packing", {"template": "beach"})
    n = int(re.search(r"(\d+)", r.json()["message"]).group(1))
    assert n > 10
    again = tp.post(f"/t/{tid}/packing", {"template": "beach"})
    assert "0" in again.json()["message"]                           # nothing added twice
    data = load(tp, tid)
    personal = [p for p in data["packing"] if p["traveller_id"] is not None]
    assert {p["traveller_id"] for p in personal} == {t["id"] for t in data["travellers"]}
    pid = data["packing"][0]["id"]
    r = tp.post(f"/t/{tid}/packing/{pid}/toggle", {"packed": "1"})
    assert r.json()["progress"]["packed"] == 1
    tp.post(f"/t/{tid}/packing", {"name": "Masque de plongée\nTuba", "category": "gear"})
    assert {"Masque de plongée", "Tuba"} <= {p["name"] for p in load(tp, tid)["packing"]}
    r = tp.post(f"/t/{tid}/packing-all", {"op": "unpack"})
    assert not any(p["packed"] for p in load(tp, tid)["packing"]) and r.json()["undo"]


# --- Money -------------------------------------------------------------------------------------------------------------------------

def test_expenses_split_settle_and_rates(tp):
    bea, _cb = tp.add_user("bea")
    tid = tp.trip(start=d(1), end=d(5), **{"accounts[]": [str(bea["id"])]})
    data = load(tp, tid)
    me, b = data["travellers"][0]["id"], data["travellers"][1]["id"]
    tp.post(f"/t/{tid}/expenses", {"label": "Dîner", "amount": "90", "currency": "EUR", "paid_by": str(me), "split": "equal",
                                   "among[]": [str(me), str(b)], "category": "food"})
    tp.post(f"/t/{tid}/expenses", {"label": "Taxi", "amount": "30", "paid_by": str(b), "split": "exact", f"share_{me}": "10", f"share_{b}": "20"})
    html = text_of(tp, f"/t/{tid}/money")
    assert "Bea doit 35,00 € à" in html
    s = tp.mod("logic").settle_up(load(tp, tid))
    assert [(x["from_id"], x["to_id"], x["amount"]) for x in s["transfers"]] == [(b, me, 3500)]
    tp.post(f"/t/{tid}/settle", {"from_id": str(b), "to_id": str(me), "amount_minor": "3500"})
    assert "Tout le monde est quitte" in text_of(tp, f"/t/{tid}/money")
    # a foreign currency waits for a rate typed by hand
    tp.post(f"/t/{tid}/expenses", {"label": "Musée", "amount": "20", "currency": "USD", "paid_by": str(me), "split": "equal"})
    assert "Pas de taux de change pour USD" in text_of(tp, f"/t/{tid}/money")
    tp.post(f"/t/{tid}/rates", {"rate_USD": "1,25"})
    e = next(x for x in load(tp, tid)["expenses"] if x["label"] == "Musée")
    assert e["rate"] == 1.25 and tp.mod("logic").expense_home(load(tp, tid), e) == 1600
    tp.post(f"/t/{tid}/budget", {"budget_food": "300", "budget_stays": "500"})
    assert load(tp, tid)["budget"] == {"food": 30000, "stays": 50000}
    assert tp.post(f"/t/{tid}/expenses", {"label": "x", "amount": "0"}).status_code == 400


# --- Documents ------------------------------------------------------------------------------------------------------------------

def test_documents_keep_last_four_and_check_validity(tp):
    tid = tp.trip(where="Tokyo", start=d(30), end=d(40))
    me = load(tp, tid)["travellers"][0]["id"]
    tp.booking(tid, type="flight", from_code="CDG", to_code="HND", start_date=d(30), start_time="10:00", end_date=d(31), end_time="06:00")
    r = tp.post(f"/t/{tid}/documents", {"type": "passport", "traveller_id": str(me), "number": "18AB 12345", "expires": d(100), "status": "done"})
    assert r.status_code == 200
    doc = load(tp, tid)["documents"][0]
    assert doc["number_end"] == "2345"
    with tp.conn() as c:
        assert "18AB" not in json.dumps([dict(x) for x in c.execute("SELECT * FROM documents")])
    page = tp.client.get(APP + f"/t/{tid}/documents").text
    assert "•••• 2345" in page and "mois de validité" in page
    tp.post(f"/t/{tid}/documents/{doc['id']}", {"expires": d(400), "number": ""})
    assert load(tp, tid)["documents"][0]["number_end"] == "2345"          # left empty: kept
    assert "mois de validité" not in tp.client.get(APP + f"/t/{tid}/documents").text


# --- Sharing ---------------------------------------------------------------------------------------------------------------------

def test_read_only_sharing_and_owner_only(tp):
    bea, cb = tp.add_user("bea")
    tid = tp.trip(start=d(10), end=d(12))
    assert tp.post(f"/t/{tid}/sharing", {f"role_{bea['id']}": "read"}).status_code == 200
    page = cb.get(APP + f"/t/{tid}/plan").text
    assert "Lecture seule" in page and 'data-dialog="tp-add"' not in page
    r = tp.post(f"/t/{tid}/items", {"title": "x", "day": d(10)}, client=cb)
    assert r.status_code == 400 and "lecture seule" in r.json()["message"]
    assert tp.post(f"/t/{tid}/delete", client=cb).status_code == 400
    tp.post(f"/t/{tid}/sharing", {f"role_{bea['id']}": "write"})
    assert tp.post(f"/t/{tid}/items", {"title": "x", "day": d(10)}, client=cb).status_code == 200
    assert tp.post(f"/t/{tid}/delete", client=cb).status_code == 400           # only the owner deletes
    tp.post(f"/t/{tid}/sharing", {})
    assert cb.get(APP + f"/t/{tid}/plan").status_code == 404


def test_duplicate_and_delete_with_undo(tp):
    tid = tp.trip(start=d(10), end=d(12))
    tp.post(f"/t/{tid}/items", {"title": "Musée", "day": d(11)})
    tp.booking(tid, type="stay", title="Hôtel", start_date=d(10), end_date=d(12))
    r = tp.post(f"/t/{tid}/duplicate", {"start": d(100), "title": "Lisbonne bis"})
    new = int(re.search(r"/t/(\d+)/", r.json()["redirect"]).group(1))
    copy = load(tp, new)
    assert copy["title"] == "Lisbonne bis" and copy["start_date"] == d(100) and not copy["bookings"]
    assert copy["items"][0]["day"] == d(101)
    r = tp.post(f"/t/{tid}/delete")
    assert r.status_code == 200 and tp.client.get(APP + f"/t/{tid}/plan").status_code == 404
    tp.post(r.json()["undo"].removeprefix(APP))
    assert load(tp, tid)["bookings"][0]["title"] == "Hôtel"


def test_settings_and_tags(tp):
    tid = tp.trip(start=d(10), end=d(12))
    tp.post(f"/t/{tid}/settings", {"title": "Lisbonne 2027", "start": d(11), "end": d(15), "currency": "usd", "passport_months": "3"})
    data = load(tp, tid)
    assert (data["title"], data["start_date"], data["currency"], data["passport_months"]) == ("Lisbonne 2027", d(11), "USD", 3)
    tp.post(f"/t/{tid}/destinations", {"dname[]": ["Lisbonne", "Sintra"], "dtz[]": ["", ""], "dstart[]": ["", ""], "dend[]": ["", ""]})
    assert [x["name"] for x in load(tp, tid)["destinations"]] == ["Lisbonne", "Sintra"]
    tp.post(f"/t/{tid}/travellers", {"name": "Zoé", "kind": "child"})
    assert load(tp, tid)["travellers"][-1]["kind"] == "child"
    tp.post(f"/t/{tid}/tags", {"new_tag": "Famille"})
    home = tp.client.get(APP + "/").text
    assert "Famille" in home
    tag = re.search(r'\?tag=(\d+)', home).group(1)
    assert "Lisbonne 2027" in tp.client.get(APP + f"/?tag={tag}").text
