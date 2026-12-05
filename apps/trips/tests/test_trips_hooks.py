"""What Trips gives the core: the Today card (the trip under way, or the next one within 60 days), the day's summary,
"Needs you", reminders at the right local time for everyone with access, search and recents, the palette commands,
the assistant's actions (each change with Undo, read-only sharing respected), Ask AI's context and per-page prompts."""
from __future__ import annotations

import re

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from trips_kit import APP, tp  # noqa: F401


def d(n):
    return (datetime.now(ZoneInfo("Europe/Paris")).date() + timedelta(days=n)).isoformat()   # the app counts days in Paris time


def spec(tp):
    return tp.core.host.loaded["trips"].spec


def load(tp, tid, user=None):
    m = tp.mod("model")
    with tp.ctx(user) as ctx:
        return m.load(ctx.db, m.trip_for(ctx.db, (user or tp.user)["id"], tid))


# --- Today, the day, "Needs you" ----------------------------------------------------------------------------------------------

def test_today_card_only_within_sixty_days(tp):
    tp.trip(where="Loin", start=d(90), end=d(95))
    with tp.ctx() as ctx:
        assert spec(tp).today(ctx) == []
    tid = tp.trip(where="Lisbonne", start=d(20), end=d(24))
    tp.post(f"/t/{tid}/packing", {"template": "city"})
    with tp.ctx() as ctx:
        card = spec(tp).today(ctx)
    assert card.key == "trips" and "Lisbonne" in card.title and card.link == f"/t/{tid}/plan"
    assert card.lines[0].text == "Départ dans 20 jours"
    assert any(line.link == f"/t/{tid}/packing" for line in card.lines)
    sec = spec(tp).today_sections[0]
    assert (sec.key, sec.order) == ("trips", 140)


def test_today_during_the_trip_and_day_summary(tp):
    tid = tp.trip(where="Rome", start=d(-1), end=d(2))
    tp.post(f"/t/{tid}/items", {"title": "Colisée", "day": d(0), "time": "10:00"})
    with tp.ctx() as ctx:
        card = spec(tp).today(ctx)
        day = spec(tp).day(ctx)
    assert card.lines[0].text == "Jour 2 sur 4"
    assert day.summary == ["Rome, jour 2 sur 4"]
    assert [a.title for a in day.agenda] == ["Colisée"] and day.agenda[0].at.hour == 10
    assert day.agenda[0].at.utcoffset() == ZoneInfo("Europe/Rome").utcoffset(day.agenda[0].at.replace(tzinfo=None))


def test_attention_checkin_and_serious_remarks(tp):
    now = datetime.now(ZoneInfo("Europe/Paris"))
    dep = now + timedelta(hours=20)
    tid = tp.trip(where="Lisbonne", start=dep.date().isoformat(), end=(dep.date() + timedelta(days=3)).isoformat())
    tp.booking(tid, type="flight", number="TP437", from_code="ORY", to_code="LIS", start_date=dep.date().isoformat(),
               start_time=dep.strftime("%H:%M"), end_date=(dep + timedelta(hours=2)).date().isoformat(), end_time=(dep + timedelta(hours=1)).strftime("%H:%M"))
    with tp.ctx() as ctx:
        items = spec(tp).attention(ctx)
    titles = [a.title for a in items]
    assert "Enregistrement en ligne ouvert" in titles
    assert any("Pas de logement" in t for t in titles)                    # nights without a stay are serious
    assert all(a.card == "trips" and a.key for a in items)


# --- Reminders -----------------------------------------------------------------------------------------------------------------

def test_reminders_local_times_and_everyone_with_access(tp):
    bea, _cb = tp.add_user("bea")
    tid = tp.trip(where="Tokyo", start=d(10), end=d(20), **{"accounts[]": [str(bea["id"])]})
    tp.booking(tid, type="flight", number="AF276", from_code="CDG", to_code="HND", start_date=d(10), start_time="23:30",
               end_date=d(11), end_time="19:05")
    tp.booking(tid, type="stay", title="Hôtel Shinjuku", start_date=d(11), start_time="15:00", end_date=d(20), end_time="11:00")
    start = datetime.now(ZoneInfo("UTC"))
    end = start + timedelta(days=30)
    with tp.ctx() as ctx:
        mine = spec(tp).reminders(ctx, start, end)
    with tp.ctx(bea) as ctx:
        hers = spec(tp).reminders(ctx, start, end)
    keys = {r.key for r in mine}
    assert keys == {r.key for r in hers}                                  # shared: Bea is reminded too
    by = {r.key.split(":")[1]: r for r in mine}
    dep = datetime.fromisoformat(f"{d(10)}T23:30").replace(tzinfo=ZoneInfo("Europe/Paris"))
    assert by["checkin"].at == dep - timedelta(hours=24)
    assert by["flight"].at == dep - timedelta(hours=3)
    co = by["checkout"].at
    assert co.tzinfo is not None and co.astimezone(ZoneInfo("Asia/Tokyo")).hour == 8          # 8:00 in Tokyo, not in Paris
    assert by["start"].at.hour == 18 and by["start"].at.date().isoformat() == d(9)
    assert "AF276" in by["flight"].title


# --- Search, recents, commands -----------------------------------------------------------------------------------------------

def test_search_recent_and_commands(tp):
    tid = tp.trip(where="Lisbonne", start=d(20), end=d(24))
    tp.booking(tid, type="flight", number="TP437", from_code="ORY", to_code="LIS", start_date=d(20), start_time="09:05",
               end_date=d(20), end_time="10:40", confirmation="XK7Q2P")
    with tp.ctx() as ctx:
        assert [r.link for r in spec(tp).search(ctx, "lisbonne")][0] == f"/t/{tid}/plan"
        assert any("TP437" in r.title for r in spec(tp).search(ctx, "xk7q2p"))
        assert spec(tp).recent(ctx, "trip", str(tid)).link == f"/t/{tid}/plan"
        assert spec(tp).recent(ctx, "trip", "999") is None
    _bea, cb = tp.add_user("bea")
    tp.client.get(APP + f"/t/{tid}/plan")
    cmds = {c.name: c for c in spec(tp).commands}
    with tp.ctx() as ctx:
        title, when = cmds["trip"].preview(ctx, "Rome du 3 au 7 mai")
        assert title == "Créer le voyage « Rome »" and when
        res = cmds["trip"].run(ctx, "Rome du 3 au 7 mai")
    assert res.link.startswith("/t/")
    new = int(res.link.split("/")[2])
    data = load(tp, new)
    assert data["title"] == "Rome" and data["start_date"].endswith("-05-03") and data["end_date"].endswith("-05-07")
    with tp.ctx() as ctx:
        title, where = cmds["expense"].preview(ctx, "45,50 € dîner au port")
        assert "45,50" in title.replace(" ", " ") and "dîner au port" in title and where == "Lisbonne"
        res = cmds["expense"].run(ctx, "45,50 € dîner au port")
    e = load(tp, tid)["expenses"][0]
    assert (e["amount"], e["label"], e["currency"]) == (4550, "dîner au port", "EUR")


# --- The assistant's actions -----------------------------------------------------------------------------------------------------

def test_ai_actions_with_undo(tp):
    tp.trip(where="Lisbonne", start=d(20), end=d(24))
    got = tp.run("create_trip", title="Kyoto", start=d(40), end=d(45), destinations=["Kyoto"], travellers=["Léa"])
    tid = got["created"]["id"]
    assert got["undo"] and got["created"]["travellers"][1] == "Léa"
    with pytest.raises(ValueError):
        tp.run("trip_summary", trip="Paris")                             # no such trip: the list in the error
    s = tp.run("trip_summary", trip="kyoto")
    assert s["phase"] == "before" and s["days_to_go"] == 40
    b = tp.run("add_bookings", trip="Kyoto", bookings=[
        {"type": "flight", "number": "JL46", "from_code": "CDG", "to_code": "HND", "start": f"{d(40)}T20:00", "end": f"{d(41)}T15:30"},
        {"type": "stay", "title": "Ryokan", "start": f"{d(41)}T15:00", "end": f"{d(43)}T11:00"}])
    assert len(b["added"]) == 2
    again = tp.run("add_bookings", trip=str(tid), bookings=[{"type": "flight", "number": "JL46", "start": f"{d(40)}T20:10", "seat": "22A"}])
    assert again["updated"] and not again["added"]                       # the same flight: updated, not copied
    plan = tp.run("plan_days", trip=str(tid), days=[{"date": d(42), "theme": "Higashiyama", "items": [
        {"title": "Kiyomizu-dera", "time": "08:30", "duration_min": 90, "area": "Higashiyama"}, {"title": "Déjeuner", "type": "food", "time": "12:30"}]}])
    assert len(plan["added"]) == 2
    dp = tp.run("day_plan", trip=str(tid), date=d(42))
    assert [e["title"] for e in dp["entries"]] == ["Kiyomizu-dera", "Déjeuner"] and dp["time_zone"] == "Asia/Tokyo"
    ideas = tp.run("add_ideas", trip=str(tid), ideas=[{"title": "Fushimi Inari", "priority": "must"}])
    tp.run("place_item", trip=str(tid), id=ideas["added"][0], date=d(43))
    pk = tp.run("add_packing", trip=str(tid), template="city", items=[{"name": "Adaptateur type A", "category": "tech", "essential": True}])
    assert pk["added"] > 5
    ex = tp.run("add_expenses", trip=str(tid), expenses=[{"label": "Taxi", "amount": 3000, "currency": "JPY", "paid_by": "me"}])
    assert "set_rates" in ex["note"]
    tp.run("set_rates", trip=str(tid), rates={"JPY": 160})
    st = tp.run("settle_up", trip=str(tid))
    assert st["transfers"] and st["transfers"][0]["to"] == tp.user["display_name"] or st["transfers"][0]["to"]
    docs = tp.run("add_documents", trip=str(tid), documents=[{"type": "passport", "traveller": "me", "number": "19XY99887", "expires": d(100)}])
    assert load(tp, tid)["documents"][0]["number_end"] == "9887" and docs["added"]
    remarks = [r["text"] for r in tp.run("trip_check", trip=str(tid))["remarks"]]
    assert any("mois de validité" in r for r in remarks)
    # Undo through the core's undo hook takes back the last change only
    action = next(a for a in spec(tp).ai_actions if a.name == "add_documents")
    with tp.ctx() as ctx:
        action.undo(ctx, {}, docs)
    assert load(tp, tid)["documents"] == []
    deleted = tp.run("delete_trip", trip=str(tid))
    with tp.ctx() as ctx:
        next(a for a in spec(tp).ai_actions if a.name == "delete_trip").undo(ctx, {}, deleted)
    assert load(tp, tid)["title"] == "Kyoto"


def test_ai_respects_read_only_sharing(tp):
    bea, _cb = tp.add_user("bea")
    tid = tp.trip(start=d(10), end=d(12))
    tp.post(f"/t/{tid}/sharing", {f"role_{bea['id']}": "read"})
    assert tp.run("trip_summary", user=bea, trip=str(tid))["title"] == "Lisbonne"
    with pytest.raises(ValueError, match="read only"):
        tp.run("add_ideas", user=bea, trip=str(tid), ideas=[{"title": "x"}])
    with pytest.raises(ValueError):
        tp.run("delete_trip", user=bea, trip=str(tid))


def test_ai_context_and_prompts(tp):
    tid = tp.trip(where="Lisbonne", start=d(20), end=d(24))
    with tp.ctx() as ctx:
        text = spec(tp).ai_context(ctx, f"/t/{tid}/plan?d={d(21)}")
        assert "Lisbonne" in text and f"Day shown: {d(21)}" in text
        assert "Lisbonne" in spec(tp).ai_context(ctx, "/")
        day = spec(tp).ai_prompts(ctx, f"/t/{tid}/plan?d={d(21)}")
        assert day[0].label == "Vérifier ce jour" and d(21) in day[0].message
        assert not re.search(r"\d{4}-\d{2}-\d{2}", day[-1].label), day[-1].label    # a day people read, not ISO
        assert spec(tp).ai_prompts(ctx, f"/t/{tid}/packing")[0].label == "Préparer la valise"
        assert spec(tp).ai_prompts(ctx, f"/t/{tid}/money")[1].label == "Proposer un budget"
        assert spec(tp).ai_prompts(ctx, f"/t/{tid}/documents")[0].label == "De quels documents a-t-on besoin ?"
        assert spec(tp).ai_prompts(ctx, "/")[0].fill
        assert "travel agent" in spec(tp).ai_brief
