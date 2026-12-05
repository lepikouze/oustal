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
names = pure("names")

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
    left = logic.pins(room, [{"id": 7, "pos_x": 900.0, "pos_y": 60.0}])      # a saved position the room no longer covers
    assert logic.inside(left[7], room["pts"])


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


def test_level_names_that_stand_for_the_same_floor():
    groups = [("RDC", "Rez-de-chaussée", "Rez de chaussée", "rez-de-chaussee", "Ground floor", "GF", "0", "Niveau 0", "NIVEAU : RDC", "R+0"),
              ("R+1", "1er étage", "1ER ETAGE", "Premier étage", "Étage", "First floor", "1st floor", "1", "Niveau 1"),
              ("R+2", "2e étage", "2ème étage", "Deuxième étage", "Second floor", "2nd floor", "2"),
              ("Sous-sol", "sous sol", "SS", "Cave", "Basement", "-1", "R-1", "Niveau -1"),
              ("Combles", "Grenier", "Attic")]
    keys = []
    for g in groups:
        assert len({names.level_key(n) for n in g}) == 1, (g, [names.level_key(n) for n in g])
        keys.append(names.level_key(g[0]))
    assert len(set(keys)) == len(groups)
    assert names.level_key("Mezzanine") not in keys and names.same_level("Mezzanine", "mezzanine")
    levels = [{"id": 1, "name": "Rez-de-chaussée"}, {"id": 2, "name": "Étage"}]
    assert names.find_level(levels, "RDC")["id"] == 1 and names.find_level(levels, "R+1")["id"] == 2
    assert names.find_level(levels, "Sous-sol") is None


def test_room_names_read_in_capitals_are_tidied():
    cases = {"ENTREE": "Entrée", "SEJOUR": "Séjour", "DEGAGEMENTS": "Dégagements", "SALLE D'EAU": "Salle d'eau", "SALLE D’EAU": "Salle d'eau",
             "CHAMBRE 1": "Chambre 1", "WC": "WC", "W.C.": "W.C.", "PL": "Placards", "PLACARDS": "Placards", "DEGT": "Dégagement",
             "RANGEMENT/CELLIER": "Rangement / cellier", "LOGGIA/BALCON": "Loggia / balcon", "SALLE A MANGER": "Salle à manger",
             "LIVING ROOM": "Living room", "BEDROOM 2": "Bedroom 2", "VERANDA": "Véranda", "SDB": "Salle de bains"}
    for raw, want in cases.items():
        assert names.tidy_room(raw) == want, (raw, names.tidy_room(raw))
    for kept in ("Salle de bains", "Bains", "Chambre d'amis", "wc du haut", "Cuisine SUD", "12", ""):
        assert names.tidy_room(kept) == kept


def test_room_synonyms():
    same = [("Bains", "SALLE DE BAINS", "Salle de bain", "Bathroom"), ("Douche", "Salle d'eau", "SALLE D'EAU", "SDE"),
            ("Séjour", "Salon", "Living", "Living room"), ("Dégagement", "Dégagements", "Couloir", "DEGT"),
            ("Placard", "Placards", "PL"), ("Cuisine", "Kitchen"), ("Chambre 1", "Bedroom 1", "CHAMBRE 1")]
    for g in same:
        assert len({names.room_key(n) for n in g}) == 1, (g, [names.room_key(n) for n in g])
    assert len({names.room_key(g[0]) for g in same}) == len(same)
    assert names.room_key("Chambre 1") != names.room_key("Chambre 2")
    assert names.room_key("Palier") != names.room_key("Dégagement") and names.room_key("Entrée") != names.room_key("Séjour")


def test_prefill_duplicates_and_levels():
    raw = [{"name": "SALLE DE BAINS", "level": "RDC", "area": 3.49}, {"name": "SALLE D'EAU", "level": "RDC", "area": 2.07},
           {"name": "DOUCHE", "level": "RDC", "area": None}, {"name": "Bains", "level": "RDC", "area": None},
           {"name": "PL", "level": "RDC"}, {"name": "PLACARDS", "level": "RDC", "area": 4.5}, {"name": "DEGT", "level": "RDC"},
           {"name": "Couloir", "level": "RDC"}, {"name": "WC", "level": "RDC", "area": 1.69}]
    current = {"id": 7, "name": "Rez-de-chaussée"}
    rooms = vision.check_rooms(raw, existing_names=[("Rez-de-chaussée", "Toilettes")], levels=[current], current=current)
    by = {r["name"]: r for r in rooms}
    assert list(by) == ["Salle de bains", "Salle d'eau", "Douche", "Bains", "Placards", "Dégagement", "Couloir"]   # WC = Toilettes
    assert by["Douche"]["dup_of"] == "Salle d'eau" and by["Bains"]["dup_of"] == "Salle de bains"
    assert [r["name"] for r in rooms if "dup_of" not in r] == ["Salle de bains", "Salle d'eau", "Placards", "Dégagement"]
    assert by["Placards"]["area"] == 4.5 and by["Couloir"]["dup_of"] == "Dégagement"       # no area either side: the longest name
    assert {r["level_id"] for r in rooms} == {7}
    # Two floors: synonyms on different floors are two rooms; a room already there on another floor does not count.
    rooms = vision.check_rooms([{"name": "WC", "level": "RDC"}, {"name": "Toilettes", "level": "R+1"}, {"name": "Douche", "level": "R+1"}],
                               existing_names=[("Rez-de-chaussée", "Salle d'eau")], levels=[current], current=current)
    assert [(r["name"], r["level"], r.get("level_id"), r.get("dup_of")) for r in rooms] == [
        ("WC", "Rez-de-chaussée", 7, None), ("Toilettes", "R+1", None, None), ("Douche", "R+1", None, None)]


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


def test_pdf_text_follows_each_fonts_encoding():
    from domus_kit import pdf_raw
    helv = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /%s >>"
    # MacRoman: 0x8E is "é", 0x88 "à", 0xDE the "fi" ligature (the bytes a Mac writes); WinAnsi: 0xE9 is "é".
    content = (b"BT /F1 11 Tf 50 780 Td (Conservez pr\x8Ecieusement) Tj 0 -16 Td (cette facture \x88 l'of\xDE ce) Tj "
               b"/F2 11 Tf 0 -16 Td (Garantie jusqu'au 01.12.2027, \xE9t\xE9 \x80) Tj ET")
    text = files.pdf_text(pdf_raw(content, {"F1": helv % b"MacRomanEncoding", "F2": helv % b"WinAnsiEncoding"}))
    assert "Conservez précieusement" in text and "à l'office" in text and "Garantie jusqu'au 01.12.2027, été €" in text
    assert text.count("\n") == 2
    # StandardEncoding: 0xAE and 0xAF are the fi / fl ligatures, 0x27 a right quote.
    text = files.pdf_text(pdf_raw(b"BT /F1 9 Tf (\xAEche d'entretien, \xAFexible) Tj ET", {"F1": helv % b"StandardEncoding"}))
    assert text == "fiche d’entretien, flexible"
    # /Differences: glyph names give the letters (accents, ligatures, uniXXXX), the rest of WinAnsi stays.
    enc = b"<< /Type /Encoding /BaseEncoding /WinAnsiEncoding /Differences [1 /eacute /fi /egrave 4 /uni00E7 /f_l /ccedilla] >>"
    font = b"<< /Type /Font /Subtype /Type1 /BaseFont /ABCDEF+Fictive /Encoding 6 0 R >>"
    text = files.pdf_text(pdf_raw(b"BT /F1 9 Tf [(R\x01paration) -300 (\x02ltre \x03 la)] TJ (\x04a \x05eur \x06a) ' ET", {"F1": font}, extra=[enc]))
    assert text == "Réparation filtre è la\nça fleur ça"
    # A two-byte font with a /ToUnicode map (hex strings), and a TJ array with kerning.
    cmap = (b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap 1 begincodespacerange <0000> <FFFF> endcodespacerange "
            b"2 beginbfchar <0001> <0047> <0002> <FB01> endbfchar 1 beginbfrange <0010> <0012> <00E9> endbfrange endcmap end end")
    tu = b"<< /Length %d >>\nstream\n" % len(cmap) + cmap + b"\nendstream"
    font = b"<< /Type /Font /Subtype /Type0 /BaseFont /ABCDEF+Fictive /Encoding /Identity-H /ToUnicode 6 0 R >>"
    text = files.pdf_text(pdf_raw(b"BT /F1 9 Tf [<0001> 20 <00020011>] TJ <0012> Tj ET", {"F1": font}, extra=[tu]))
    assert text == "Gfiêë"
    # No page tree to follow (a damaged file): every text stream is read as WinAnsi; a stream without text gives "".
    raw = pdf_raw(b"BT /F1 9 Tf (Facture n\xB0 12) Tj ET", {"F1": helv % b"WinAnsiEncoding"}).replace(b"/Type /Page ", b"/Type /Leaf ")
    assert files.pdf_text(raw) == "Facture n° 12"
    assert files.pdf_text(pdf_raw(b"0 0 m 10 10 l S", {})) == "" and files.pdf_text(b"%PDF-1.4 garbage (((") == ""


def test_warranty_end_read_on_an_invoice():
    text = "FACTURE du 01.12.2025\nAspirateur balai\nTotal 199,00 EUR\nGarantie Réparation jusqu'au 01.12.2027"
    base = {"name": "Aspirateur", "bought_on": "2025-12-01", "price": 199}
    # The model gives the end date: kept, written in the text, in the future (unlike a purchase).
    out, dropped = vision.check_invoice({**base, "warranty_end": "2027-12-01"}, text, TODAY)
    assert out["warranty_end"] == "2027-12-01" and out["bought_on"] == "2025-12-01" and not dropped
    # Consistent length and end: both kept; inconsistent: the written end wins.
    out, _d = vision.check_invoice({**base, "warranty_end": "2027-12-01", "warranty_months": 24}, text, TODAY)
    assert out["warranty_months"] == 24 and out["warranty_end"] == "2027-12-01"
    out, _d = vision.check_invoice({**base, "warranty_end": "2027-12-01", "warranty_months": 12}, text, TODAY)
    assert "warranty_months" not in out and out["warranty_end"] == "2027-12-01"
    # Not written, before the purchase, too far ahead, not a date: dropped.
    for bad in ("2028-12-01", "2025-11-01", "2050-01-01", "bientôt"):
        out, dropped = vision.check_invoice({**base, "warranty_end": bad}, text + "\n2025-11-01 2050-01-01", TODAY)
        assert "warranty_end" in dropped, bad
        assert out.get("warranty_end") in (None, "2027-12-01")       # the code still reads the written one
    # The model says nothing about the warranty: the code finds it in the text.
    out, dropped = vision.check_invoice(base, text, TODAY)
    assert out["warranty_end"] == "2027-12-01" and "warranty_months" not in out
    out, _d = vision.check_invoice("not json", text, TODAY)
    assert out == {"warranty_end": "2027-12-01"}
    # Other ways of writing it.
    cases = {
        "Produit garanti jusqu'au 15/06/2028": {"warranty_end": "2028-06-15"},
        "Fin de garantie : 1er mars 2029": {"warranty_end": "2029-03-01"},
        "Warranty valid until March 3, 2028": {"warranty_end": "2028-03-03"},
        "Warranty expiry date: 2028-04-30": {"warranty_end": "2028-04-30"},
        "Garantie 2 ans pièces et main d'œuvre": {"warranty_months": 24},
        "Garantie constructeur : 6 mois": {"warranty_months": 6},
        "2-year warranty": {"warranty_months": 24},
        "Total 12 ans d'expérience": {},
    }
    for sentence, want in cases.items():
        assert vision.warranty_in_text(sentence) == want, sentence
    out, _d = vision.check_invoice({"name": "Four", "bought_on": "2025-12-01"}, "FACTURE du 01.12.2025\nGarantie 2 ans", TODAY)
    assert out["warranty_months"] == 24 and "warranty_end" not in out


def test_pdf_text_in_forms_and_never_less_than_before():
    from domus_kit import pdf_raw

    def stream(head: bytes, body: bytes) -> bytes:
        return b"<< " + head + b" /Length %d >>\nstream\n" % len(body) + body + b"\nendstream"
    win = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    mac = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /MacRomanEncoding >>"
    # The page draws form 6 (its own MacRoman font 7), which draws form 8 (no resources: its parent's) and itself (a cycle).
    form = stream(b"/Type /XObject /Subtype /Form /BBox [0 0 595 842] /Resources << /Font << /F9 7 0 R >> /XObject << /Fm2 8 0 R /Fm1 6 0 R >> >>",
                  b"BT /F9 9 Tf (Conservez pr\x8Ecieusement \x88 l'of\xDE ce) Tj ET /Fm2 Do /Fm1 Do")
    inner = stream(b"/Type /XObject /Subtype /Form /BBox [0 0 595 842]", b"BT /F9 9 Tf (Garantie R\x8Eparation jusqu'au 01.12.2027) Tj ET")
    raw = pdf_raw(b"BT /F1 9 Tf (FACTURE du 01.12.2025) Tj ET q /Fm1 Do Q", {"F1": win}, extra=[form, mac, inner], xobjects={"Fm1": 6})
    assert files.pdf_text(raw) == "FACTURE du 01.12.2025\nConservez précieusement à l'office\nGarantie Réparation jusqu'au 01.12.2027"
    # Text the page structure does not reach (a stream no page draws): the flat read of 1.0 wins, never less text.
    orphan = stream(b"", b"BT /F1 9 Tf (Mentions l\xE9gales, conditions de garantie et de retour du produit) Tj ET")
    raw = pdf_raw(b"BT /F1 9 Tf (A) Tj ET", {"F1": win}, extra=[orphan])
    text = files.pdf_text(raw)
    assert "Mentions légales, conditions de garantie" in text and len(text) >= len(pure("pdftext").flat_text(raw))
