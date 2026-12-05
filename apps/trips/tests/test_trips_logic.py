"""Pure parts of Trips, without a core: local times and zones (clock changes included), the airport table, amounts in
minor units, the palette's plain language, settle-up with the fewest transfers, the trip check, the nine packing
lists, and the checks made on what the local model read from a pasted confirmation."""
from __future__ import annotations

from datetime import date, timedelta

from trips_kit import pure

tzm = pure("tz")
airports = pure("airports")
logic = pure("logic")
quick = pure("quick")
confirm = pure("confirm")
packing = pure("packing")


def trip(**kw):
    base = {"id": 1, "title": "T", "start_date": "2027-03-10", "end_date": "2027-03-14", "currency": "EUR", "status": "planning",
            "destinations": [{"name": "Lisbonne", "tz": "Europe/Lisbon", "start_date": None, "end_date": None}],
            "travellers": [{"id": 1, "name": "Ana", "user_id": 1}, {"id": 2, "name": "Bo", "user_id": None}, {"id": 3, "name": "Cy", "user_id": None}],
            "bookings": [], "days": {}, "items": [], "packing": [], "expenses": [], "settlements": [], "documents": [], "rates": {},
            "budget": {}, "passport_months": 6}
    base.update(kw)
    return base


def bk(i, type_, start, end, stz="Europe/Paris", etz=None, **kw):
    return {"id": i, "type": type_, "status": "confirmed", "start_local": start, "start_tz": stz, "end_local": end, "end_tz": etz or stz,
            "traveller_ids": [], "title": kw.pop("title", ""), "number": kw.pop("number", ""), "from_code": kw.pop("from_code", ""),
            "to_code": kw.pop("to_code", ""), "from_place": "", "to_place": "", "provider": "", **kw}


def test_local_times_and_clock_changes():
    a = tzm.instant("2027-03-28T02:30", "Europe/Paris")
    assert tzm.in_gap("2027-03-28T02:30", "Europe/Paris") and a is not None
    dur = tzm.duration("2027-03-10T23:30", "Europe/Paris", "2027-03-11T19:05", "Asia/Tokyo")
    assert dur == timedelta(hours=11, minutes=35)
    assert tzm.norm_local("2027-03-10 9:05") == "2027-03-10T09:05"
    assert tzm.valid_zone("Europe/Nowhere") == "" and tzm.valid_zone("Asia/Tokyo") == "Asia/Tokyo"


def test_airports_and_money():
    assert airports.zone_of("lis") == "Europe/Lisbon" and airports.zone_of("HAN") == "Asia/Ho_Chi_Minh"
    assert airports.city("CDG", "fr") and airports.get("XXX") is None
    assert len(airports.AIRPORTS) > 200 and all(tzm.valid_zone(a[3]) for a in airports.AIRPORTS.values())
    assert tzm.to_minor("1 234,56", "EUR") == 123456 and tzm.to_minor("3000", "JPY") == 3000
    assert tzm.fmt_money(123450, "EUR", "fr").replace(" ", " ").replace("\xa0", " ") == "1 234,50 €"
    assert tzm.fmt_money(123450, "EUR", "en") == "€1,234.50"


def test_palette_plain_language():
    today = date(2026, 12, 4)
    assert quick.parse_range("Lisbonne du 10 au 14 décembre", today) == ("Lisbonne", "2026-12-10", "2026-12-14")
    assert quick.parse_range("Rome du 28 décembre au 3 janvier", today) == ("Rome", "2026-12-28", "2027-01-03")
    assert quick.parse_range("trip to Rome from May 3 to 7", today)[1:] == ("2027-05-03", "2027-05-07")
    assert quick.parse_range("Porto", today) == ("Porto", "", "")
    assert quick.parse_expense("45 € dîner", "EUR") == (4500, "EUR", "dîner")
    assert quick.parse_expense("taxi 12.50 USD", "EUR") == (1250, "USD", "taxi")
    assert quick.parse_expense("30 dollars musée", "EUR")[:2] == (3000, "USD")


def test_settle_up_fewest_transfers_and_exact_cents():
    t = trip(expenses=[
        {"id": 1, "paid_by": 1, "amount": 10000, "currency": "EUR", "rate": 1.0, "split": "equal", "shares": {}},
        {"id": 2, "paid_by": 2, "amount": 100, "currency": "EUR", "rate": 1.0, "split": "equal", "shares": {}},
        {"id": 3, "paid_by": 3, "amount": 3000, "currency": "EUR", "rate": 1.0, "split": "exact", "shares": {1: 1000, 3: 2000}},
    ])
    s = logic.settle_up(t)
    assert sum(b["balance"] for b in s["balances"]) == 0
    assert len(s["transfers"]) <= 2
    assert logic.allocate(100, [1, 1, 1]) in ([34, 33, 33], [33, 34, 33], [33, 33, 34])
    usd = trip(expenses=[{"id": 4, "paid_by": 1, "amount": 2000, "currency": "USD", "rate": None, "split": "equal", "shares": {}}])
    assert logic.missing_rates(usd) == ["USD"] and logic.settle_up(usd)["skipped"] == [4]


def test_trip_check_finds_what_does_not_fit():
    t = trip(bookings=[
        bk(1, "flight", "2027-03-10T09:00", "2027-03-10T10:30", "Europe/Paris", "Europe/Lisbon", number="TP1", from_code="ORY", to_code="LIS"),
        bk(2, "flight", "2027-03-10T11:00", "2027-03-10T12:00", "Europe/Lisbon", "Europe/Lisbon", number="TP2", from_code="LIS", to_code="OPO"),
        bk(3, "stay", "2027-03-10T15:00", "2027-03-12T11:00", "Europe/Lisbon", title="Hôtel"),
        bk(4, "train", "2027-03-12T10:00", "2027-03-12T09:00", "Europe/Lisbon", title="CP"),
    ], documents=[{"id": 9, "type": "passport", "traveller_id": 1, "expires": "2027-06-01", "status": "done", "title": ""}])
    kinds = {c["kind"] for c in logic.checks(t, None, date(2027, 1, 1))}
    assert {"tight_connection", "no_stays", "arrives_before", "passport_validity", "id_missing"} <= kinds
    nights = logic.nights_without_stay(t)
    assert nights == ["2027-03-12", "2027-03-13"]
    serious = [c for c in logic.checks(t, None, date(2027, 1, 1)) if c["severity"] == "error"]
    assert serious and logic.checks(t, None, date(2027, 1, 1))[0]["severity"] == "error"


def test_nine_packing_lists_in_both_languages():
    assert len(packing.NAMES) == 9
    for name in packing.NAMES:
        fr, en = packing.entries(name, "fr"), packing.entries(name, "en")
        assert fr and len(fr) == len(en) and all(e[1] in packing.CATEGORIES for e in fr)
        assert packing.label(name, "fr") != packing.label(name, "en") or name == "camping"
    assert any("Carte Vitale" in e[0] or "carte européenne" in e[0].lower() for e in packing.entries("essentials", "fr"))


def test_confirmation_checked_against_the_text():
    text = "Booking ref XK7Q2P. Flight TP437 from Paris Orly (ORY) to Lisbon (LIS) on 10 March 2027 at 09:05. Passenger: ANA MARTIN"
    answer = '```json\n{"bookings": [{"type": "flight", "number": "TP437", "confirmation": "XK7Q2P", "from_code": "ORY", "to_code": "LIS", ' \
             '"start": "2027-03-10T09:05", "travellers": ["Ana Martin"]}, {"type": "flight", "number": "TP999", "confirmation": "ZZZ", ' \
             '"from_code": "MAD", "start": "2027-03-14T18:00"}]}\n```'
    rows = confirm.parse_answer(answer)
    clean, notes = confirm.clean(rows, text, [{"id": 1, "name": "Ana"}, {"id": 2, "name": "Bo"}])
    assert clean[0]["number"] == "TP437" and clean[0]["travellers"] == [1]
    assert "number" not in clean[1] and "confirmation" not in clean[1] and "from_code" not in clean[1]
    assert len(notes) == 3
    assert confirm.parse_answer("no json here") == []
