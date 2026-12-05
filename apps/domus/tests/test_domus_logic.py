"""Domus' pure functions, without a core: shapes and areas (an L-shaped room), the next date of an upkeep (every N
months, once a year on a date), warranties (end, state, reminders only from 6 months), deadlines, the quick list of a
catch-all box, amounts, the checks on what the model reads (dates, amounts and serials written in the document; rooms;
things in a box), and the files (types, reduced pictures without their metadata, the text and picture of a PDF)."""
from __future__ import annotations

import io
from datetime import date

import pytest

from domus_kit import jpeg, pdf, png, pure

logic = pure("logic")
model = pure("model")
vision = pure("vision")
files = pure("files")
views = pure("views")

TODAY = date(2026, 12, 4)


def test_shapes_and_areas():
    rect = [[0, 0], [400, 0], [400, 300], [0, 300]]
    assert logic.area_cm2(rect) == 120000
    assert logic.room_area({"pts": rect, "area_typed": None}) == 12.0
    ell = [[0, 0], [600, 0], [600, 300], [300, 300], [300, 500], [0, 500]]      # an L: 6 × 3 + 3 × 2 = 24 m²
    assert logic.room_area({"pts": ell, "area_typed": None}) == 24.0
    assert logic.inside(logic.label_spot(ell), ell)
    assert logic.room_area({"pts": [], "area_typed": 1250}) == 12.5             # written area when not drawn
    assert logic.clean_points([[0, 0], [10, 0]]) == []                           # fewer than 3 corners: no shape
    assert logic.clean_points("nonsense") == []
    assert logic.clean_points([[0, 0], [1e9, 0], [0, 10]]) == []                 # out of the ±100 m box
    assert len(logic.clean_points([[i, i * i] for i in range(80)])) == 0 or len(logic.clean_points([[i, i * i] for i in range(80)])) <= 64
    edges = logic.edges(rect)
    assert sorted(e[4] for e in edges) == [3.0, 3.0, 4.0, 4.0]
    box = logic.level_box([{"pts": rect}], None)
    assert box[0] < 0 and box[2] >= 600


def test_pins_stay_inside_the_room():
    room = {"pts": [[0, 0], [400, 0], [400, 300], [0, 300]]}
    items = [{"id": i, "pos_x": None, "pos_y": None} for i in range(1, 6)] + [{"id": 9, "pos_x": 50.0, "pos_y": 60.0}]
    pins = logic.pins(room, items)
    assert pins[9] == (50.0, 60.0)
    assert all(logic.inside(pins[i], room["pts"]) for i in range(1, 6))


def test_next_due():
    assert logic.next_due(None, 12, None, TODAY) == TODAY.isoformat()           # never done: due now
    assert logic.next_due("2026-03-10", 12, None, TODAY) == "2027-03-10"
    assert logic.next_due("2026-08-31", 6, None, TODAY) == "2027-02-28"         # end of month kept
    assert logic.next_due(None, 12, "10-15", TODAY) == "2027-10-15"              # once a year: the next such day
    assert logic.next_due(None, 12, "12-20", TODAY) == "2026-12-20"
    assert logic.next_due("2026-10-10", 12, "10-15", TODAY, done_today=True) == "2027-10-15"   # done a few days early
    assert logic.next_due(None, 12, "02-29", date(2027, 1, 5)) == "2027-02-28"


def test_warranties():
    it = {"bought_on": "2025-01-20", "warranty_months": 24, "warranty_end": None, "state": "in_use"}
    assert logic.warranty_end(it) == "2027-01-20"
    assert logic.warranty_state(it, TODAY) == "soon"
    assert logic.warranty_state(it, date(2026, 6, 1)) == "running"
    assert logic.warranty_state(it, date(2027, 2, 1)) == "ended"
    assert logic.warranty_state({"bought_on": None, "warranty_months": None, "warranty_end": None}, TODAY) == ""
    assert logic.warranty_remindable(it)
    assert not logic.warranty_remindable({**it, "warranty_months": 3})          # under 6 months: no reminder
    assert not logic.warranty_remindable({**it, "state": "thrown"})
    assert logic.warranty_remindable({"bought_on": None, "warranty_months": None, "warranty_end": "2027-05-01"})


def test_deadlines_and_where():
    data = {"name": "Cave", "upkeep": [{"id": 1, "title": "Ramonage", "active": 1, "next_due": "2026-12-10", "item_id": None, "required": 1},
                                       {"id": 2, "title": "VMC", "active": 1, "next_due": "2026-11-30", "item_id": None, "required": 0},
                                       {"id": 3, "title": "Loin", "active": 1, "next_due": "2027-06-01", "item_id": None, "required": 0},
                                       {"id": 4, "title": "Pause", "active": 0, "next_due": "2026-12-05", "item_id": None, "required": 0}],
            "items": [{"id": 7, "kind": "thing", "name": "Four", "state": "in_use", "bought_on": "2025-01-01", "warranty_months": 24, "warranty_end": "2026-12-20",
                       "room_id": 1, "spot_id": 2}],
            "room_by_id": {1: {"name": "Étagère"}}, "spot_by_id": {2: {"name": "Carton 3"}}, "item_by_id": {}}
    got = logic.deadlines(data, TODAY)
    assert [d["title"] for d in got] == ["VMC", "Ramonage", "Four"]
    assert got[0]["late"] and not got[1]["late"]
    assert [d["title"] for d in logic.deadlines(data, TODAY, past=False)] == ["Ramonage", "Four"]
    assert logic.where(data, data["items"][0]) == "Cave › Étagère › Carton 3"


def test_quick_list_and_amounts():
    got = model.parse_loose("3 guirlandes\nboules de Noël x20\n- sapin artificiel\n2 × valises; perceuse (2)\n\n")
    assert got == [{"name": "guirlandes", "qty": 3}, {"name": "boules de Noël", "qty": 20}, {"name": "sapin artificiel", "qty": 1},
                   {"name": "valises", "qty": 2}, {"name": "perceuse", "qty": 2}]
    assert model.parse_loose("4 saisons") == [{"name": "saisons", "qty": 4}] or model.parse_loose("4 saisons")[0]["name"]
    assert model.cents("1 299,90") == 129990 and model.cents("1.299,90") == 129990 and model.cents("1,299.90") == 129990
    assert model.cents("499") == 49900 and model.cents("abc") is None
    assert views.money(129990, "fr").replace("\u202f", " ").replace("\xa0", " ") == "1 299,90 €" and views.money(129990, "en") == "€1,299.90"
    assert views.money_input(129990) == "1299,90" and views.money_input(50000) == "500"
    assert views.area(12.5, "fr") == "12,5\xa0m²" and views.area(12.5, "en") == "12.5\xa0m²"


def test_invoice_checks_keep_only_what_is_written():
    text = "MAGASIN FICTIF\nFacture du 12/03/2025\nLave-linge XL 900\nN° série : SN-0042-ABC\nTotal TTC 499,00 €"
    raw = {"name": "Lave-linge", "category": "appliances", "brand": "Fictif", "model": "XL 900", "serial": "SN-0042-ABC",
           "bought_on": "2025-03-12", "bought_at": "Magasin Fictif", "price": 499, "warranty_months": 24, "paper": "invoice"}
    out, dropped = vision.check_invoice(raw, text, TODAY)
    assert out["bought_on"] == "2025-03-12" and out["price"] == 49900 and out["serial"] == "SN-0042-ABC" and not dropped
    bad = {**raw, "bought_on": "2025-03-13", "price": 549, "serial": "SN-9999"}
    out, dropped = vision.check_invoice(bad, text, TODAY)
    assert set(dropped) == {"bought_on", "price", "serial"} and "price" not in out and "bought_on" not in out
    out, dropped = vision.check_invoice({**raw, "bought_on": "2027-01-01"}, "", TODAY)         # a picture: no text to check
    assert "bought_on" in dropped                                                              # but never in the future
    out, dropped = vision.check_invoice({**raw, "bought_on": "1970-01-01", "warranty_months": 600, "price": -3}, "", TODAY)
    assert {"bought_on", "warranty_months", "price"} <= set(dropped)
    assert vision.check_invoice("not json", "", TODAY) == ({}, ["all"])
    assert vision.check_invoice({"name": "x", "category": "rockets"}, "", TODAY)[0].get("category") is None
    assert vision._date_written("2025-03-12", "le 12 mars 2025") and vision._date_written("2025-03-12", "March 12, 2025")
    assert vision._amount_written(129990, "Total 1 299,90 €") and vision._amount_written(129990, "1,299.90")


def test_rooms_and_things_checks():
    raw = vision.parse_json('Voici : ```json\n[{"name": "Séjour", "level": "RDC", "area": "24,5"}, {"name": "séjour"}, '
                            '{"name": "WC", "area": 1.2}, {"name": "", "area": 3}, {"name": "Grenier", "area": 9999}]\n```')
    rooms = vision.check_rooms(raw, existing_names=["WC"])
    assert rooms == [{"name": "Séjour", "level": "RDC", "area": 24.5}, {"name": "Grenier", "level": "", "area": None}]
    things = vision.check_things({"things": [{"name": "Guirlande", "qty": 3}, "Boule", {"name": "guirlande", "qty": 1}, {"name": "x", "qty": 99999}]})
    assert things == [{"name": "Guirlande", "qty": 3}, {"name": "Boule", "qty": 1}, {"name": "x", "qty": 999}]
    assert vision.parse_json("rien") is None


def test_files(tmp_path):
    assert files.sniff(png()) == "png" and files.sniff(jpeg()) == "jpg" and files.sniff(pdf()) == "pdf" and files.sniff(b"GIF89a") == ""
    with pytest.raises(files.BadFile):
        files.save(tmp_path, b"<html>", "x.html")
    with pytest.raises(files.BadFile):
        files.save(tmp_path, b"%PDF-" + b"0" * (25 * 1024 * 1024), "big.pdf")
    stored = files.save(tmp_path, pdf(), "Facture.pdf")
    assert files.STORED.match(stored["stored"]) and stored["mime"] == "application/pdf"
    with pytest.raises(FileNotFoundError):
        files.read(tmp_path, "../secret.pdf")
    small, w, h = files.reduce(jpeg(3000, 2000, exif_place=True), side=1600)
    from PIL import Image
    im = Image.open(io.BytesIO(small))
    assert max(im.size) == 1600 and (w, h) == (3000, 2000)
    assert not im.getexif()                                      # no position, no camera
    text = files.pdf_text(pdf(["Facture du 12/03/2025", "Total TTC 499,00 EUR"]))
    assert "12/03/2025" in text and "499,00" in text
    pic = jpeg()
    assert files.pdf_image(pdf(["Scan"], image=pic)) == pic
    text, picture = files.for_ai(pdf(["x"], image=pic))
    assert picture and files.sniff(picture) == "jpg"
    if files.sniff(b"\x00\x00\x00\x18ftypheic") == "heic":
        try:
            import pillow_heif  # noqa: F401
        except ImportError:
            with pytest.raises(files.BadFile):
                files.save(tmp_path, b"\x00\x00\x00\x18ftypheic" + b"0" * 100, "IMG.HEIC")


def test_plan_labels_fit_small_rooms():
    big = {"name": "Séjour", "pts": [[0, 0], [600, 0], [600, 450], [0, 450]]}
    small = {"name": "Buanderie", "pts": [[0, 0], [100, 0], [100, 200], [0, 200]]}
    assert logic.label_size(big) == "" and logic.label_size(small) in ("sm", "xs")
    cx, cy = logic.label_spot(big["pts"])
    pins = logic.pins(big, [{"id": i} for i in range(4)])
    assert all(not (-40 <= y - cy <= 62 and abs(x - cx) < 70) for x, y in pins.values())     # not over the name
    assert logic.edges(small["pts"]) == []                                                  # no dimensions over it
    assert len(logic.edges(big["pts"])) == 4
    assert all(logic.inside((e[5], e[6]), big["pts"]) for e in logic.edges(big["pts"]))      # written inside the room
    two = logic.pins(small, [{"id": 1}, {"id": 2}])
    assert len(set(two.values())) == 2 and all(logic.inside(p, small["pts"]) for p in two.values())
