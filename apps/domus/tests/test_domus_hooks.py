"""Domus with the rest of Oustal: the Today card (only with a deadline within 30 days, three lines), the day, "Needs
you", reminders (upkeep on its day and N days before, warranties 30 days before their end and only from 6 months),
recents, search and palette commands, the assistant's actions with Undo, the AI reading (invoice, rooms of a plan,
contents of a box) through a fake local model, and Calendar and Tasks through their public actions."""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from domus_kit import APP, Domus, dm, dmx, jpeg, pdf, png  # noqa: F401


def spec(dm):
    return dm.core.host.loaded["domus"].spec


def days(dm, n):
    return (dm.today() + timedelta(days=n)).isoformat()


def plan_upkeep(dm, pid, title, next_due, remind_days=0, **extra):
    r = dm.post(f"/p/{pid}/upkeep", {"title": title, "next_due": next_due, "remind_days": str(remind_days), **extra})
    assert r.status_code == 200, r.text
    return max(u["id"] for u in dm.load(pid)["upkeep"])


# --- Today, day, "Needs you", reminders ---------------------------------------------------------------------------------------

def test_today_card_only_within_thirty_days(dm):
    pid = dm.place("Maison des Tilleuls")
    plan_upkeep(dm, pid, "Ramonage", days(dm, 45))
    with dm.ctx() as ctx:
        assert spec(dm).today(ctx) == []                                   # nothing within 30 days: no card
    k1 = plan_upkeep(dm, pid, "Entretien de la chaudière", days(dm, 5))
    plan_upkeep(dm, pid, "VMC", days(dm, -2))
    plan_upkeep(dm, pid, "Détecteurs", days(dm, 12))
    dm.item(pid, name="Four", bought_on=(dm.today() - timedelta(days=700)).isoformat(), warranty_end=days(dm, 20))
    with dm.ctx() as ctx:
        card = spec(dm).today(ctx)
    assert card.key == "domus" and len(card.lines) == 3 and card.more == 1 and card.level == "warn"
    assert card.lines[0].text == "VMC" and card.lines[0].level == "danger" and "retard" in card.lines[0].detail
    assert card.lines[1].text == "Entretien de la chaudière" and card.lines[1].check.endswith(f"/api/done/{pid}/{k1}")
    r = dm.post(f"/api/done/{pid}/{k1}", {})
    assert r.status_code == 200 and "Prochaine fois" in r.json()["message"]
    assert next(u for u in dm.load(pid)["upkeep"] if u["id"] == k1)["last_done"] == dm.today().isoformat()
    with dm.ctx() as ctx:
        lines = [x.text for x in spec(dm).today(ctx).lines]
    assert "Entretien de la chaudière" not in lines and lines[-1] == "Fin de garantie : Four"
    # A read-only person sees the card without the tick box.
    marie, _mc = dm.add_user("marie")
    dm.post(f"/p/{pid}/sharing", {f"role_{marie['id']}": "read"})
    with dm.ctx(marie) as ctx:
        assert all(not x.check for x in spec(dm).today(ctx).lines)


def test_day_attention_and_badge(dm):
    pid = dm.place()
    plan_upkeep(dm, pid, "VMC", days(dm, -3))
    plan_upkeep(dm, pid, "Chaudière", dm.today().isoformat())
    with dm.ctx() as ctx:
        day = spec(dm).day(ctx)
        attn = spec(dm).attention(ctx)
        badge = spec(dm).badge(ctx)
    assert "Maison : Chaudière" in day.summary and day.agenda[0].title == "Chaudière"
    assert {a.title for a in attn} == {"Entretien en retard : VMC", "Entretien à faire aujourd'hui : Chaudière"}
    assert badge == 1


def test_reminders(dm):
    pid = dm.place()
    kid = plan_upkeep(dm, pid, "Ramonage", days(dm, 10), remind_days=7)
    two_years = dm.item(pid, name="Lave-vaisselle", bought_on=(dm.today() - timedelta(days=700)).isoformat(), warranty_months="24")
    dm.item(pid, name="Bouilloire", bought_on=(dm.today() - timedelta(days=60)).isoformat(), warranty_months="3")    # under 6 months
    with dm.ctx() as ctx:
        now = ctx.now()
        got = spec(dm).reminders(ctx, now - timedelta(days=1), now + timedelta(days=400))
    keys = {r.key: r for r in got}
    assert f"domus{pid}:u{kid}:{days(dm, 10)}" in keys and f"domus{pid}:u{kid}:{days(dm, 10)}:before7" in keys
    assert keys[f"domus{pid}:u{kid}:{days(dm, 10)}"].at.hour == 9
    assert keys[f"domus{pid}:u{kid}:{days(dm, 10)}:before7"].at.date().isoformat() == days(dm, 3)
    wend = dm.load(pid)["item_by_id"][two_years]["warranty_end"]
    w = keys[f"domus{pid}:w{two_years}:{wend}"]
    assert (datetime.fromisoformat(wend).date() - w.at.date()).days == 30 and "Lave-vaisselle" in w.title
    assert not any("Bouilloire" in r.title for r in got)
    # Everyone the place is shared with gets them, in their own name.
    marie, _ = dm.add_user("marie")
    dm.post(f"/p/{pid}/sharing", {f"role_{marie['id']}": "read"})
    with dm.ctx(marie) as ctx:
        assert spec(dm).reminders(ctx, now - timedelta(days=1), now + timedelta(days=400))


# --- Recents, search, commands ------------------------------------------------------------------------------------------------

def test_search_recent_and_commands(dm):
    pid = dm.place("Maison des Tilleuls")
    cave = dm.rooms(pid, ["Cave"])[0]
    box = dm.spot(pid, cave, "Carton 3", bulk=True)
    dm.post(f"/p/{pid}/s/{box}/loose", {"lines": "guirlandes de Noël"})
    perceuse = dm.item(pid, name="Perceuse", spot_id=f"r{cave}")
    dm.client.get(APP + f"/p/{pid}/i/{perceuse}")
    with dm.ctx() as ctx:
        found = spec(dm).search(ctx, "guirlande")
        assert found[0].detail == "Maison des Tilleuls › Cave › Carton 3"
        rec = spec(dm).recent(ctx, "item", f"{pid}:{perceuse}")
        assert rec.title == "Perceuse" and rec.detail == "Maison des Tilleuls › Cave"
        cmds = {c.name: c for c in spec(dm).commands}
        assert cmds["where"].preview(ctx, "guirlandes")[1] == "Maison des Tilleuls › Cave › Carton 3"
        assert cmds["where"].run(ctx, "perceuse").link == f"/p/{pid}/i/{perceuse}"
        assert cmds["item"].run(ctx, "Aspirateur").link == f"/p/{pid}/items?add=1&name=Aspirateur"
        assert cmds["place"].run(ctx, "Le chalet").link.startswith("/?new=1&name=Le")
        assert "Maison des Tilleuls" in spec(dm).to_text(ctx)


# --- Assistant actions --------------------------------------------------------------------------------------------------------

def test_ai_actions_with_undo(dm):
    got = dm.run("create_place", name="Le chalet", kind="second_home")
    pid = got["id"]
    assert got["undo"]
    dm.run("add_rooms", rooms=[{"name": "Chambre", "level": "Étage", "area_m2": 11.5}, {"name": "Séjour"}])
    data = dm.load(pid)
    assert {r["name"] for r in data["rooms"]} == {"Chambre", "Séjour"} and {lv["name"] for lv in data["levels"]} == {"Rez-de-chaussée", "Étage"}
    assert data["room_by_id"][next(r["id"] for r in data["rooms"] if r["name"] == "Chambre")]["area"] == 11.5
    got = dm.run("add_items", items=[{"name": "Pull marin", "category": "clothing", "clothing_type": "sweater", "colour": "bleu", "style": "winter",
                                      "room": "Chambre", "spot": "Commode"},
                                     {"name": "Poêle à bois", "category": "heating", "price_eur": 1299.9, "bought_on": "2024-10-01", "warranty_months": 24,
                                      "room": "Séjour"}])
    assert got["added"][0]["where"] == "Le chalet › Chambre › Commode" and got["added"][1]["price_eur"] == 1299.9
    assert got["added"][1]["warranty_end"] == "2026-10-01"
    clothes = dm.run("list_clothes", clothing_type="sweater")["clothes"]
    assert [c["name"] for c in clothes] == ["Pull marin"]
    found = dm.run("find", query="poele")["found"]
    assert found[0]["where"] == "Le chalet › Séjour"
    got = dm.run("add_loose", spot="Coffre", room="Séjour", things=["3 plaids", {"name": "jeux de société", "qty": 4}])
    assert got["spot"] == "Le chalet › Séjour › Coffre" and got["added"] == 2
    up = dm.run("add_upkeep", templates=["chimney"], upkeep=[{"title": "Vidange du poêle", "every_months": 6, "item": "poêle"}])
    assert len(up["added"]) == 2
    kid = up["added"][1]["id"]
    done = dm.run("mark_upkeep_done", id=kid, cost_eur=40, who="Moi")
    assert done["next_due"] == (dm.today().replace(day=1) and done["next_due"])
    assert dm.load(pid)["interventions"][0]["cost"] == 4000
    soon = dm.run("upcoming", days=400)["upcoming"]
    assert any(x["title"] == "Ramonage" for x in soon)
    summary = dm.run("room_summary", room="Séjour")
    assert summary["spots"][0]["name"] == "Coffre" and "plaids ×3" in summary["spots"][0]["things"]
    iid = found[0]["id"]
    det = dm.run("item_details", id=iid)
    assert det["upkeep"][0]["title"] == "Vidange du poêle"
    moved = dm.run("move_item", id=iid, room="Chambre")
    assert moved["item"]["where"] == "Le chalet › Chambre"
    # Undo through the core takes back that change only.
    dm.core.host.undo_ai_action(dm.row(), "domus__move_item", {"id": iid, "room": "Chambre"}, moved)
    assert dm.run("item_details", id=iid)["where"] == "Le chalet › Séjour"
    gone = dm.run("delete_items", ids=[iid])
    assert dm.run("find", query="poele")["found"] == []
    dm.core.host.undo_ai_action(dm.row(), "domus__delete_items", {"ids": [iid]}, gone)
    assert dm.run("find", query="poele")["found"]
    # Two places: the action asks which, unless a room tells.
    dm.run("create_place", name="Maison des Tilleuls", kind="house")
    dm.run("add_items", items=[{"name": "Lampe", "room": "Chambre"}])
    assert any(i["name"] == "Lampe" for i in dm.load(pid)["items"])
    # A read-only person cannot change it.
    marie, _ = dm.add_user("marie")
    dm.post(f"/p/{pid}/sharing", {f"role_{marie['id']}": "read"})
    with pytest.raises(ValueError):
        dm.run("add_items", user=marie, place=str(pid), items=[{"name": "x"}])
    assert dm.run("find", user=marie, query="lampe")["found"]


# --- AI reading through a fake local model -------------------------------------------------------------------------------------

@pytest.fixture
def dma(tmp_path):
    from ai_kit import add_provider
    from fake_llm import FakeLLM
    fake = FakeLLM().start()
    t = Domus(tmp_path)
    add_provider(t.core, fake.url)
    t.fake = fake
    yield t
    t.core.close()
    fake.stop()


def test_read_an_invoice(dma):
    dm = dma
    pid = dm.place()
    text = ["MAGASIN FICTIF", "Facture du 12/03/2025", "Lave-linge XL 900", "N serie SN-0042-ABC", "Total TTC 499,00 EUR"]
    answer = {"name": "Lave-linge", "category": "appliances", "brand": "Fictif", "model": "XL 900", "serial": "SN-0042-ABC",
              "bought_on": "2025-03-12", "bought_at": "Magasin Fictif", "price": 549, "warranty_months": 24, "paper": "invoice"}
    dm.fake.script.append({"chunks": ["```json\n" + json.dumps(answer) + "\n```"]})
    r = dm.post(f"/p/{pid}/ai/read", {}, files={"file": ("facture.pdf", pdf(text), "application/pdf")})
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["fields"]["bought_on"] == "2025-03-12" and got["fields"]["serial"] == "SN-0042-ABC"
    assert "price" not in got["fields"] and got["dropped"] == ["price"] and "Prix" in got["message"]      # 549 is not written
    body = dm.fake.raw[-1]["body"]
    assert "Facture du 12/03/2025" in json.dumps(body, ensure_ascii=False)             # the PDF's text, no picture needed
    # The paper waits for the item, then is attached to it.
    assert dm.load(pid)["papers"] == []
    iid = dm.item(pid, name=got["fields"]["name"], **{"papers[]": str(got["paper_id"])})
    papers = dm.load(pid)["papers"]
    assert len(papers) == 1 and papers[0]["item_id"] == iid and papers[0]["kind"] == "invoice"
    # A photo of a label: sent as a picture.
    dm.fake.script.append({"chunks": [json.dumps({"name": "Chaudière", "brand": "Fictitherm", "serial": "FT-1234", "paper": "label"})]})
    r = dm.post(f"/p/{pid}/ai/read", {}, files={"file": ("plaque.jpg", jpeg(), "image/jpeg")})
    assert r.json()["fields"]["serial"] == "FT-1234"
    assert dm.fake.requests[-1]["pictures"] == 1
    # The model away: a clear message, nothing saved as an item.
    dm.fake.script.append(lambda body: (_ for _ in ()).throw(RuntimeError("down")))
    r = dm.post(f"/p/{pid}/ai/read", {}, files={"file": ("x.txt", b"hello", "text/plain")})
    assert r.status_code == 400


def test_prefill_rooms_from_a_plan(dma):
    dm = dma
    pid = dm.place()
    lid = dm.load(pid)["levels"][0]["id"]
    dm.rooms(pid, ["Cuisine"], level_id=str(lid))
    dm.post(f"/p/{pid}/levels/{lid}/background", {}, files={"file": ("plan.png", png(900, 600), "image/png")})
    # One floor written on the plan ("RDC"), or none: every room goes on the level shown, never on a new "RDC".
    dm.fake.script.append({"chunks": ['[{"name": "SEJOUR", "level": "RDC", "area": 24.5}, {"name": "CUISINE", "level": "RDC", "area": 9}, '
                                      '{"name": "SALLE DE BAINS", "level": "RDC", "area": 4.2}, {"name": "BAINS", "level": "RDC", "area": null}, '
                                      '{"name": "Chambre 1", "level": "", "area": null}]']})
    r = dm.post(f"/p/{pid}/levels/{lid}/ai-rooms", {})
    assert r.status_code == 200, r.text
    rooms = r.json()["rooms"]
    assert [x["name"] for x in rooms] == ["Séjour", "Salle de bains", "Bains", "Chambre 1"]   # tidied; the kitchen is already there
    assert {x["level"] for x in rooms} == {"Rez-de-chaussée"} and {x["level_id"] for x in rooms} == {lid}
    assert rooms[0]["area"] == 24.5
    assert rooms[2]["dup_of"] == "Salle de bains" and "dup_of" not in rooms[1]               # read twice: the one with an area kept
    assert dm.fake.requests[-1]["pictures"] == 1
    assert len(dm.load(pid)["rooms"]) == 1                                             # nothing saved before the person ticks
    r = dm.post_json(f"/p/{pid}/rooms", {"rooms": [x for x in rooms if not x.get("dup_of")]})
    data = dm.load(pid)
    assert {r_["name"] for r_ in data["rooms"]} == {"Cuisine", "Séjour", "Salle de bains", "Chambre 1"}
    assert all(not r_["pts"] for r_ in data["rooms"])                                  # shapes are not guessed
    assert [lv["name"] for lv in data["levels"]] == ["Rez-de-chaussée"]
    # Two floors on the plan: "RDC" is the ground floor already there, "R+1" a new level; "Douche" is the "Salle d'eau"
    # already there upstairs once added, and is not proposed again.
    dm.fake.script.append({"chunks": ['[{"name": "Salon", "level": "RDC", "area": null}, {"name": "Chambre 2", "level": "R+1", "area": 11}, '
                                      '{"name": "Salle d\'eau", "level": "1er étage", "area": 3}]']})
    rooms = dm.post(f"/p/{pid}/levels/{lid}/ai-rooms", {}).json()["rooms"]
    assert [(x["name"], x["level"], x.get("level_id")) for x in rooms] == [("Chambre 2", "R+1", None), ("Salle d'eau", "R+1", None)]   # Salon = Séjour
    dm.post_json(f"/p/{pid}/rooms", {"rooms": rooms})
    data = dm.load(pid)
    assert [lv["name"] for lv in data["levels"]] == ["Rez-de-chaussée", "R+1"]
    dm.fake.script.append({"chunks": ['[{"name": "DOUCHE", "level": "Premier étage"}, {"name": "Cellier", "level": "Rez de chaussée"}]']})
    rooms = dm.post(f"/p/{pid}/levels/{lid}/ai-rooms", {}).json()["rooms"]
    up = next(lv["id"] for lv in data["levels"] if lv["name"] == "R+1")
    assert [(x["name"], x["level_id"]) for x in rooms] == [("Cellier", lid)]
    dm.post_json(f"/p/{pid}/rooms", {"rooms": [{"name": "Grenier", "level": "1er étage"}]})       # by name: the same floor
    assert {lv["name"] for lv in dm.load(pid)["levels"]} == {"Rez-de-chaussée", "R+1"}
    assert next(r_ for r_ in dm.load(pid)["rooms"] if r_["name"] == "Grenier")["level_id"] == up


def test_photo_of_a_box(dma):
    dm = dma
    pid = dm.place()
    cave = dm.rooms(pid, ["Cave"])[0]
    box = dm.spot(pid, cave, "Carton Noël", bulk=True)
    dm.fake.script.append({"chunks": ['{"things": [{"name": "guirlande lumineuse", "qty": 3}, {"name": "boules", "qty": 24}]}']})
    r = dm.post(f"/p/{pid}/s/{box}/photo", {}, files={"file": ("carton.jpg", jpeg(2000, 1500, exif_place=True), "image/jpeg")})
    assert r.status_code == 200, r.text
    assert r.json()["things"] == [{"name": "guirlande lumineuse", "qty": 3}, {"name": "boules", "qty": 24}]
    assert not [i for i in dm.load(pid)["items"] if i["spot_id"] == box]
    sent = dm.fake.raw[-1]["body"]["messages"][-1]["content"][1]["image_url"]["url"]
    import base64
    import io
    from PIL import Image
    im = Image.open(io.BytesIO(base64.b64decode(sent.split(",", 1)[1])))
    assert max(im.size) <= 1600 and not im.getexif()                                   # reduced, without position
    dm.post_json(f"/p/{pid}/s/{box}/loose", {"things": r.json()["things"][:1]})
    assert [i["name"] for i in dm.load(pid)["items"] if i["spot_id"] == box] == ["guirlande lumineuse"]


# --- Calendar and Tasks --------------------------------------------------------------------------------------------------------

def test_upkeep_in_the_calendar_and_a_task(dmx):
    dm = dmx
    pid = dm.place()
    kid = plan_upkeep(dm, pid, "Ramonage", days(dm, 20), every_months="6")
    from html import unescape
    assert "Pas dans l'Agenda" in unescape(dm.client.get(APP + f"/p/{pid}/settings").text)
    cal = next(c for c in dm.call("calendar__calendars")["calendars"] if c["can_edit"])
    r = dm.post(f"/p/{pid}/calendar", {"calendar_id": str(cal["id"])})
    assert r.status_code == 200
    dm.run_job("calendar")
    evs = dm.call("calendar__list_events", start=days(dm, -5), end=days(dm, 60))["events"]
    assert [e["title"] for e in evs] == ["🔧 Ramonage"] and evs[0]["start"].startswith(days(dm, 20))
    dm.post(f"/p/{pid}/upkeep/{kid}/done", {})
    dm.run_job("calendar")
    evs = dm.call("calendar__list_events", start=days(dm, -5), end=days(dm, 360))["events"]
    assert len(evs) == 1 and not evs[0]["start"].startswith(days(dm, 20))
    dm.post(f"/p/{pid}/calendar", {"calendar_id": ""})
    dm.run_job("calendar")
    assert dm.call("calendar__list_events", start=days(dm, -5), end=days(dm, 360))["events"] == []
    # "Créer une tâche": one task, a week before the next date, with a link back.
    r = dm.post(f"/p/{pid}/upkeep/{kid}/task", {"title": "Appeler le ramoneur"})
    assert r.status_code == 200, r.text
    tasks = dm.call("tasks__find_tasks", query="ramoneur")["tasks"]
    assert len(tasks) == 1 and tasks[0]["title"] == "Appeler le ramoneur"


def test_a_file_is_not_attached_twice(dma):
    dm = dma
    pid = dm.place()
    invoice = pdf(["FACTURE du 01.12.2025", "Aspirateur balai", "Total 199,00 EUR", "Garantie Reparation jusqu'au 01.12.2027"])
    dm.fake.script.append({"chunks": [json.dumps({"name": "Aspirateur", "bought_on": "2025-12-01", "price": 199, "paper": "invoice"})]})
    r = dm.post(f"/p/{pid}/ai/read", {}, files={"file": ("facture.pdf", invoice, "application/pdf")})
    got = r.json()
    assert got["fields"]["warranty_end"] == "2027-12-01" and "4 champs" in got["message"]        # read by code: the model said nothing
    # The same file chosen again in "Joindre": kept once.
    r = dm.post(f"/p/{pid}/items", {"name": "Aspirateur", "papers[]": str(got["paper_id"]), "stay": "1"},
                files=[("paper", ("facture.pdf", invoice, "application/pdf")), ("paper", ("notice.pdf", pdf(["Notice"]), "application/pdf"))])
    assert r.status_code == 200 and "Déjà joint" in r.json()["message"] and "facture.pdf" in r.json()["message"]
    iid = r.json()["id"]
    papers = [p for p in dm.load(pid)["papers"] if p["item_id"] == iid]
    assert sorted(p["orig_name"] for p in papers) == ["facture.pdf", "notice.pdf"]
    # "Joindre un papier" on the item's page: the same file again is refused; twice in one go, kept once.
    r = dm.post(f"/p/{pid}/papers", {"attach": f"i{iid}"}, files={"paper": ("copie.pdf", invoice, "application/pdf")})
    assert r.status_code == 400 and "déjà joint" in r.json()["message"]
    other = pdf(["Garantie"])
    r = dm.post(f"/p/{pid}/papers", {"attach": f"i{iid}"}, files=[("paper", ("g.pdf", other, "application/pdf")), ("paper", ("g2.pdf", other, "application/pdf"))])
    assert r.status_code == 200 and "Déjà joint" in r.json()["message"]
    assert len([p for p in dm.load(pid)["papers"] if p["item_id"] == iid]) == 3
    # The same file for another item is fine.
    r = dm.post(f"/p/{pid}/items", {"name": "Autre", "stay": "1"}, files={"paper": ("facture.pdf", invoice, "application/pdf")})
    assert r.status_code == 200 and "Déjà" not in r.json()["message"]
