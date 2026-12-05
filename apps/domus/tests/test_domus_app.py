"""Domus in a throw-away core: pages (no inline script or style, translations complete), places and their sharing,
rooms and the plan, storage spots and loose things, items and their filters, papers (types, size, access, headers),
upkeep, clothes, search, CSV export, undo, and plain form posts without JavaScript. Fictional data only."""
from __future__ import annotations

import re
from datetime import date, timedelta

from domus_kit import APP, APP_DIR, VERSION, dm, jpeg, pdf, png  # noqa: F401


def d(n):
    return (date.today() + timedelta(days=n)).isoformat()


def text_of(dm, path, client=None):
    from html import unescape
    return unescape((client or dm.client).get(APP + path).text).replace(" ", " ").replace("\xa0", " ")


def house(dm):
    """A small fictional house: two rooms drawn, a cellar shelf with a box of loose things, a washing machine."""
    pid = dm.place("Maison des Tilleuls")
    lid = dm.load(pid)["levels"][0]["id"]
    sejour, cuisine, cave = dm.rooms(pid, ["Séjour", "Cuisine", "Cave"], level_id=str(lid))
    r = dm.post_json(f"/p/{pid}/plan/{lid}", {"shapes": [{"id": sejour, "points": [[0, 0], [500, 0], [500, 400], [0, 400]]},
                                                      {"id": cuisine, "points": [[500, 0], [800, 0], [800, 300], [500, 300]]}]})
    assert r.status_code == 200, r.text
    box = dm.spot(pid, cave, "Carton 3", bulk=True)
    lave = dm.item(pid, name="Lave-linge", category="appliances", brand="Fictif", model="XL 900", spot_id=f"r{cuisine}",
                   bought_on="2025-03-12", price="499", warranty_months="24")
    return {"pid": pid, "lid": lid, "sejour": sejour, "cuisine": cuisine, "cave": cave, "box": box, "lave": lave}


# --- Pages, CSP, translations --------------------------------------------------------------------------------------------------

def test_pages_render_without_inline_script_or_style(dm):
    assert dm.client.get(APP + "/").status_code == 200                      # no place yet: the welcome page
    h = house(dm)
    pid = h["pid"]
    dm.post(f"/p/{pid}/s/{h['box']}/loose", {"lines": "3 guirlandes\nsapin"})
    dm.post(f"/p/{pid}/upkeep", {"tpl[]": ["boiler", "smoke"]})
    paper = dm.post(f"/p/{pid}/papers", {"attach": f"i{h['lave']}", "kind": "invoice"}, files={"paper": ("facture.pdf", pdf(), "application/pdf")})
    assert paper.status_code == 200, paper.text
    dm.item(pid, name="Pull marin", category="clothing", clothing_type="sweater", colour="bleu", style="winter")
    paths = ["/", "/places", "/?new=1", f"/p/{pid}/plan", f"/p/{pid}/plan?room={h['sejour']}", f"/p/{pid}/plan?edit=1", f"/p/{pid}/plan?edit=1&bg=1",
             f"/p/{pid}/rooms", f"/p/{pid}/rooms?add=1", f"/p/{pid}/r/{h['cave']}", f"/p/{pid}/r/{h['cuisine']}?edit=1&spot=1",
             f"/p/{pid}/items", f"/p/{pid}/items?add=1&name=Four", f"/p/{pid}/items?all=1&w=running", f"/p/{pid}/i/{h['lave']}",
             f"/p/{pid}/i/{h['lave']}?edit=1&move=1", f"/p/{pid}/papers", f"/p/{pid}/papers?paper=1&add=1", f"/p/{pid}/care",
             f"/p/{pid}/care?add=1&repair=1&u=1", f"/p/{pid}/clothes", f"/p/{pid}/settings", "/search?q=guirlande", "/search?q=zzz"]
    for path in paths:
        r = dm.client.get(APP + path)
        assert r.status_code == 200, (path, r.text[-2000:])
        html = r.text
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), path
        assert " style=" not in html and "<style" not in html, path
        assert not re.search(r"<[^>]+\son[a-z]+=", html), path
        visible = re.sub(r'(href|src|action|data-[a-z-]+)="[^"]*"', "", html).replace("domus.css", "").replace("domus.js", "")
        assert "domus." not in visible.replace("plan.js", ""), (path, re.findall(r".{40}domus\..{40}", visible)[:3])
    for name in ("domus.js", "domus.css", "plan.js"):
        assert dm.client.get(APP + f"/static/{VERSION}/{name}").status_code == 200
    css = (APP_DIR / "static" / "domus.css").read_text()
    assert "border-left" not in css and "@container main" in css


def test_english_pages(dm):
    with dm.core.db.tx() as conn:
        conn.execute("UPDATE users SET lang = 'en' WHERE id = ?", (dm.user["id"],))
    h = house(dm)
    page = text_of(dm, f"/p/{h['pid']}/items")
    assert "Equipment" in page and "Lave-linge" in page and "Under warranty" in page
    assert "Équipements" not in page


def test_tab_redirects_and_place_tabs(dm):
    assert dm.client.get(APP + "/plan", follow_redirects=False).headers["location"].endswith("/apps/domus/?new=1")
    h = house(dm)
    for tab in ("plan", "rooms", "items", "papers", "care"):
        assert dm.client.get(APP + f"/{tab}", follow_redirects=False).headers["location"].endswith(f"/p/{h['pid']}/{tab}")
    html = dm.client.get(APP + f"/p/{h['pid']}/papers").text
    assert f'href="/apps/domus/p/{h["pid"]}/care"' in html                # tabs lead to this place
    assert f"/p/{h['pid']}/papers?add=1" in html                          # the main button adds a paper there


def test_someone_without_domus_sees_why(dm):
    _u, c = dm.add_user("bob", add_app=False)
    r = c.get(APP + "/")
    assert r.status_code == 403 and "Applis" in r.text
    assert dm.post("/new", {"name": "x"}, client=c).status_code == 403


# --- Places and sharing -------------------------------------------------------------------------------------------------------

def test_a_place_is_shared_read_and_write_by_default(dm):
    marie, mc = dm.add_user("marie")
    h = house(dm)
    pid = h["pid"]
    assert "Maison des Tilleuls" in text_of(dm, "/places", mc)
    assert dm.item(pid, name="Perceuse", client=None)                     # the owner
    r = dm.post(f"/p/{pid}/items", {"name": "Aspirateur"}, client=mc)        # the other account writes too
    assert r.status_code == 200 and r.json()["ok"]
    # The owner makes it read only for Marie: she can look and download, not change.
    r = dm.post(f"/p/{pid}/sharing", {f"role_{marie['id']}": "read"})
    assert r.status_code == 200
    r = dm.post(f"/p/{pid}/items", {"name": "Tondeuse"}, client=mc)
    assert r.status_code == 400 and "lecture seule" in r.json()["message"]
    assert dm.post(f"/p/{pid}/delete", {}, client=mc).status_code == 400    # only the owner deletes
    assert dm.post(f"/p/{pid}/sharing", {f"role_{marie['id']}": "write"}, client=mc).status_code == 400
    # Without access, the place does not exist for her.
    dm.post(f"/p/{pid}/sharing", {f"role_{marie['id']}": ""})
    assert mc.get(APP + f"/p/{pid}/plan").status_code == 404
    assert mc.get(APP + f"/p/{pid}/i/{h['lave']}").status_code == 404


def test_a_place_can_be_kept_to_oneself_and_deleted_with_undo(dm):
    marie, mc = dm.add_user("marie")
    pid = dm.place("Box Sud", kind="box", share_sent="1")
    assert mc.get(APP + f"/p/{pid}/rooms").status_code == 404
    r = dm.post(f"/p/{pid}/delete", {})
    assert r.status_code == 200 and r.json()["undo"]
    assert dm.client.get(APP + f"/p/{pid}/rooms").status_code == 404
    assert dm.post(r.json()["undo"].removeprefix(APP), {}).status_code == 200
    assert dm.client.get(APP + f"/p/{pid}/rooms").status_code == 200


# --- Rooms, plan, spots --------------------------------------------------------------------------------------------------------

def test_plan_shapes_areas_and_editor(dm):
    h = house(dm)
    pid, lid = h["pid"], h["lid"]
    page = text_of(dm, f"/p/{pid}/plan")
    assert "Séjour" in page and "20 m²" in page and "9 m²" in page and 'data-testid="plan-svg"' in page
    # An L-shaped room from the editor's save; a shape with too few corners is dropped.
    r = dm.post_json(f"/p/{pid}/plan/{lid}", {"shapes": [{"id": h["sejour"], "points": [[0, 0], [600, 0], [600, 300], [300, 300], [300, 500], [0, 500]]},
                                                       {"id": h["cuisine"], "points": [[0, 0], [10, 10]]}]})
    assert r.status_code == 200 and r.json()["undo"]
    data = dm.load(pid)
    assert data["room_by_id"][h["sejour"]]["area"] == 24.0
    assert data["room_by_id"][h["cuisine"]]["pts"] == []                    # taken off the plan, still a room
    assert "pas sur le plan" in text_of(dm, f"/p/{pid}/rooms")
    editor = dm.client.get(APP + f"/p/{pid}/plan?edit=1").text
    assert "data-editor=" in editor and "plan.js" in editor
    # A new room from the editor (a rectangle with its points).
    r = dm.post_json(f"/p/{pid}/rooms", {"rooms": [{"name": "Bureau", "level_id": lid, "points": [[0, 600], [300, 600], [300, 900], [0, 900]]}]})
    assert r.status_code == 200 and len(r.json()["ids"]) == 1
    assert dm.load(pid)["room_by_id"][r.json()["ids"][0]]["area"] == 9.0
    # A written area for a room not drawn; another level.
    dm.post(f"/p/{pid}/r/{h['cave']}", {"area": "12,5", "name": "Cave"})
    assert dm.load(pid)["room_by_id"][h["cave"]]["area"] == 12.5
    r = dm.post(f"/p/{pid}/levels", {"name": "Étage"})
    assert r.status_code == 200 and "level=" in r.json()["redirect"]


def test_background_scale(dm):
    h = house(dm)
    pid, lid = h["pid"], h["lid"]
    r = dm.post(f"/p/{pid}/levels/{lid}/background", {}, files={"file": ("plan.png", png(1200, 800), "image/png")})
    assert r.status_code == 200, r.text
    lv = dm.load(pid)["level_by_id"][lid]
    assert lv["bg_paper_id"] and lv["bg_w"] == 1200 and abs(lv["bg_scale"] - 1.0) < 0.01       # 12 m wide at first
    assert dm.client.get(APP + f"/p/{pid}/levels/{lid}/background").status_code == 200
    r = dm.post_json(f"/p/{pid}/levels/{lid}", {"bg_scale": 0.85, "bg_x": -20, "bg_y": 10})
    assert r.status_code == 200
    lv = dm.load(pid)["level_by_id"][lid]
    assert lv["bg_scale"] == 0.85 and lv["bg_x"] == -20
    assert dm.post_json(f"/p/{pid}/levels/{lid}", {"bg_scale": -1}).status_code == 400
    papers = text_of(dm, f"/p/{pid}/papers")
    assert papers.count("plan") >= 1                                        # the plan imported is kept among the papers
    assert len(dm.load(pid)["papers"]) == 1                                 # its reduced copy under the drawing is not listed


def test_spots_loose_things_and_completing_a_record(dm):
    h = house(dm)
    pid, box = h["pid"], h["box"]
    r = dm.post(f"/p/{pid}/s/{box}/loose", {"lines": "3 guirlandes\nboules de Noël x20\n"})
    assert r.status_code == 200 and r.json()["undo"]
    dm.post(f"/p/{pid}/s/{box}/loose", {"lines": "2 guirlandes"})            # the same thing: quantity raised
    rows = {i["name"]: i for i in dm.load(pid)["items"] if i["spot_id"] == box}
    assert rows["guirlandes"]["qty"] == 5 and rows["guirlandes"]["kind"] == "loose"
    r = dm.post_json(f"/p/{pid}/s/{box}/loose", {"things": [{"name": "sapin", "qty": 1}]})
    assert r.status_code == 200
    page = text_of(dm, f"/p/{pid}/r/{h['cave']}")
    assert "Carton 3" in page and "guirlandes" in page and "Compléter la fiche" in page
    iid = rows["guirlandes"]["id"]
    r = dm.post(f"/p/{pid}/i/{iid}", {"kind": "thing", "name": "Guirlande LED", "brand": "Lumifictive", "qty": "5"})
    assert r.status_code == 200
    it = dm.load(pid)["item_by_id"][iid]
    assert it["kind"] == "thing" and it["brand"] == "Lumifictive" and it["spot_id"] == box
    assert dm.post(f"/p/{pid}/s/{box}/loose", {"lines": "  \n"}).status_code == 400


def test_search_answers_with_the_path(dm):
    h = house(dm)
    dm.post(f"/p/{h['pid']}/s/{h['box']}/loose", {"lines": "guirlandes de Noël"})
    page = text_of(dm, "/search?q=guirlande")
    assert "Maison des Tilleuls › Cave › Carton 3" in page
    other = dm.place("Le chalet", kind="second_home")
    dm.item(other, name="Raquettes", category="sport")
    assert "Le chalet" in text_of(dm, "/search?q=raquettes")
    assert "Rien trouvé" in text_of(dm, "/search?q=licorne")


# --- Items --------------------------------------------------------------------------------------------------------------------

def test_items_warranty_and_filters(dm):
    h = house(dm)
    pid = h["pid"]
    it = dm.load(pid)["item_by_id"][h["lave"]]
    assert it["warranty_end"] == "2027-03-12" and it["price"] == 49900 and it["room_id"] == h["cuisine"]
    dm.item(pid, name="Vieux four", bought_on="2015-01-10", warranty_months="24")
    dm.item(pid, name="Tabouret")
    assert "Lave-linge" in text_of(dm, f"/p/{pid}/items?w=running") and "Vieux four" not in text_of(dm, f"/p/{pid}/items?w=running")
    assert "Vieux four" in text_of(dm, f"/p/{pid}/items?w=ended")
    no_invoice = text_of(dm, f"/p/{pid}/items?w=no_invoice")
    assert "Lave-linge" in no_invoice
    dm.post(f"/p/{pid}/papers", {"attach": f"i{h['lave']}", "kind": "invoice"}, files={"paper": ("f.pdf", pdf(), "application/pdf")})
    assert "Lave-linge" not in text_of(dm, f"/p/{pid}/items?w=no_invoice")
    assert "Tabouret" in text_of(dm, f"/p/{pid}/items?room=&q=tabou") and "Lave-linge" not in text_of(dm, f"/p/{pid}/items?q=tabou")
    assert "Lave-linge" in text_of(dm, f"/p/{pid}/items?cat=appliances")
    other = dm.place("Le chalet", kind="second_home")
    dm.item(other, name="Raquettes")
    every = text_of(dm, f"/p/{pid}/items?all=1")
    assert "Raquettes" in every and "Tabouret" in every


def test_move_an_item_to_another_place_with_its_papers(dm):
    h = house(dm)
    pid = h["pid"]
    dm.post(f"/p/{pid}/papers", {"attach": f"i{h['lave']}"}, files={"paper": ("f.pdf", pdf(), "application/pdf")})
    chalet = dm.place("Le chalet", kind="second_home")
    rid = dm.rooms(chalet, ["Buanderie"])[0]
    r = dm.post(f"/p/{pid}/i/{h['lave']}/move", {"to": f"{chalet}:r{rid}"})
    assert r.status_code == 200 and r.json()["redirect"].endswith(f"/p/{chalet}/i/{h['lave']}")
    data = dm.load(chalet)
    assert data["item_by_id"][h["lave"]]["room_id"] == rid and len(data["papers"]) == 1
    assert dm.client.get(APP + f"/p/{pid}/i/{h['lave']}", follow_redirects=False).status_code == 303     # the old address follows
    assert dm.post(r.json()["undo"].removeprefix(APP), {}).status_code == 200
    assert h["lave"] in dm.load(pid)["item_by_id"]


def test_undo_brings_a_deleted_room_back_with_what_it_held(dm):
    h = house(dm)
    pid = h["pid"]
    r = dm.post(f"/p/{pid}/r/{h['cuisine']}", {"delete": "1"})
    assert r.status_code == 200
    assert dm.load(pid)["item_by_id"][h["lave"]]["room_id"] is None
    assert dm.post(r.json()["undo"].removeprefix(APP), {}).status_code == 200
    data = dm.load(pid)
    assert h["cuisine"] in data["room_by_id"] and data["item_by_id"][h["lave"]]["room_id"] == h["cuisine"]
    assert dm.post(r.json()["undo"].removeprefix(APP), {}).status_code == 400              # once only


def test_levels_merge_and_rooms_change_level(dm):
    h = house(dm)
    pid, lid = h["pid"], h["lid"]
    # "RDC" is the ground floor already there: no second level, the answer says so and leads to it.
    r = dm.post(f"/p/{pid}/levels", {"name": "RDC"})
    assert r.status_code == 200 and f"level={lid}" in r.json()["redirect"] and "Rez-de-chaussée" in r.json()["message"]
    assert len(dm.load(pid)["levels"]) == 1
    # A level made before 1.2.0 ("RDC" next to "Rez-de-chaussée"), holding the drawn rooms with their items and spots.
    conn = dm.conn()
    with conn:
        dup = conn.execute("INSERT INTO levels(place_id, name, position) VALUES (?, 'RDC', 1)", (pid,)).lastrowid
        conn.execute("UPDATE rooms SET level_id = ? WHERE id IN (?, ?)", (dup, h["cuisine"], h["cave"]))
    conn.close()
    page = text_of(dm, f"/p/{pid}/plan?level={dup}&edit=1")
    assert 'data-testid="level-merge"' in page and 'data-testid="ed-side"' in page and "Pièces de cet étage" in page
    assert dm.post(f"/p/{pid}/levels/{dup}", {"merge_into": str(dup)}).status_code == 400            # not into itself
    assert dm.post(f"/p/{pid}/levels/{dup}", {"name": "Rez de chaussée"}).status_code == 400          # renamed as the other one
    before = dm.load(pid)["room_by_id"][h["cuisine"]]["pts"]
    r = dm.post(f"/p/{pid}/levels/{dup}", {"merge_into": str(lid), "edit": "1"})
    assert r.status_code == 200 and r.json()["redirect"].endswith(f"level={lid}&edit=1") and r.json()["undo"]
    data = dm.load(pid)
    assert [lv["id"] for lv in data["levels"]] == [lid]
    assert {data["room_by_id"][x]["level_id"] for x in (h["cuisine"], h["cave"], h["sejour"])} == {lid}
    assert data["room_by_id"][h["cuisine"]]["pts"] == before                                         # shapes kept
    assert data["item_by_id"][h["lave"]]["room_id"] == h["cuisine"] and data["spot_by_id"][h["box"]]["room_id"] == h["cave"]
    assert dm.post(r.json()["undo"].removeprefix(APP), {}).status_code == 200
    data = dm.load(pid)
    assert len(data["levels"]) == 2 and data["room_by_id"][h["cuisine"]]["level_id"] == dup
    # One room to another level (the room's form, or "Changer d'étage" in the editor): its shape and items go along.
    r = dm.post_json(f"/p/{pid}/r/{h['cuisine']}", {"level_id": lid})
    assert r.status_code == 200 and "Rez-de-chaussée" in r.json()["message"] and r.json()["undo"]
    data = dm.load(pid)
    assert data["room_by_id"][h["cuisine"]]["level_id"] == lid and data["room_by_id"][h["cuisine"]]["pts"] == before
    assert data["item_by_id"][h["lave"]]["room_id"] == h["cuisine"]
    # Merging keeps the imported plan when the level that takes the rooms has none.
    dm.post(f"/p/{pid}/levels/{dup}/background", {}, files={"file": ("plan.png", png(900, 600), "image/png")})
    dm.post(f"/p/{pid}/levels/{dup}", {"merge_into": str(lid)})
    assert dm.load(pid)["level_by_id"][lid]["bg_paper_id"]
    # The room's name and level from the editor's side list (JSON).
    r = dm.post_json(f"/p/{pid}/r/{h['cave']}", {"name": "Cellier"})
    assert r.status_code == 200 and dm.load(pid)["room_by_id"][h["cave"]]["name"] == "Cellier"


# --- Papers and files ---------------------------------------------------------------------------------------------------------

def test_papers_types_headers_and_access(dm):
    h = house(dm)
    pid = h["pid"]
    r = dm.post(f"/p/{pid}/papers", {"attach": f"r{h['cave']}", "kind": "diagnostic", "doc_date": "2024-05-02", "amount": "120"},
                files=[("paper", ("diag.pdf", pdf(["Diagnostic"]), "application/pdf")), ("paper", ("photo.png", png(), "image/png"))])
    assert r.status_code == 200, r.text
    papers = dm.load(pid)["papers"]
    assert len(papers) == 2 and {p["mime"] for p in papers} == {"application/pdf", "image/png"}
    pp = next(p for p in papers if p["mime"] == "application/pdf")
    assert pp["room_id"] == h["cave"] and pp["amount"] == 12000 and pp["doc_date"] == "2024-05-02"
    f = dm.client.get(APP + f"/p/{pid}/f/{pp['id']}")
    assert f.status_code == 200 and f.headers["content-type"] == "application/pdf"
    assert f.headers["x-content-type-options"] == "nosniff" and "default-src 'none'" in f.headers["content-security-policy"]
    assert f.headers["content-disposition"].startswith("inline")
    assert dm.client.get(APP + f"/p/{pid}/f/{pp['id']}?dl=1").headers["content-disposition"].startswith("attachment")
    img = next(p for p in papers if p["mime"] == "image/png")
    thumb = dm.client.get(APP + f"/p/{pid}/f/{img['id']}?thumb=1")
    assert thumb.headers["content-type"] == "image/jpeg" and "sandbox" in thumb.headers["content-security-policy"]
    # Someone without access to the place gets nothing, even with the number.
    _bob, bc = dm.add_user("bob")
    dm.post(f"/p/{pid}/sharing", {})
    with dm.conn() as c:
        c.execute("DELETE FROM place_members")
        c.commit()
    assert bc.get(APP + f"/p/{pid}/f/{pp['id']}").status_code == 404
    other = dm.place("Le chalet")
    assert dm.client.get(APP + f"/p/{other}/f/{pp['id']}").status_code == 404      # a paper only through its own place
    # Refused: a page of HTML dressed as a PDF, an empty file, too big.
    r = dm.post(f"/p/{pid}/papers", {}, files={"paper": ("x.pdf", b"<html><script>alert(1)</script>", "application/pdf")})
    assert r.status_code == 400 and "PDF, JPEG, PNG ou HEIC" in r.json()["message"]
    r = dm.post(f"/p/{pid}/papers", {}, files={"paper": ("big.pdf", b"%PDF-" + b"0" * (25 * 1024 * 1024 + 10), "application/pdf")})
    assert r.status_code == 400 and "25 Mo" in r.json()["message"]
    # Delete with undo; the file stays on disk while it can come back.
    r = dm.post(f"/p/{pid}/papers/{pp['id']}", {"delete": "1"})
    assert r.status_code == 200 and (dm.files_dir() / pp["stored"]).exists()
    dm.post(r.json()["undo"].removeprefix(APP), {})
    assert dm.client.get(APP + f"/p/{pid}/f/{pp['id']}").status_code == 200


def test_item_photo_is_reduced_without_its_metadata(dm):
    h = house(dm)
    pid = h["pid"]
    r = dm.post(f"/p/{pid}/i/{h['lave']}/photo", {}, files={"file": ("IMG.jpg", jpeg(2400, 1800, exif_place=True), "image/jpeg")})
    assert r.status_code == 200, r.text
    it = dm.load(pid)["item_by_id"][h["lave"]]
    raw = dm.client.get(APP + f"/p/{pid}/f/{it['photo_paper_id']}").content
    import io
    from PIL import Image
    im = Image.open(io.BytesIO(raw))
    assert max(im.size) <= 1600 and not im.getexif()
    assert all(p["id"] != it["photo_paper_id"] for p in dm.load(pid)["papers"])     # not listed among the papers


def test_cleanup_job_removes_unclaimed_reads_and_orphans(dm):
    import os
    import time
    h = house(dm)
    files = dm.mod("files")
    folder = dm.files_dir()
    stored = files.save(folder, pdf(), "lu.pdf")
    m = dm.mod("model")
    with dm.ctx() as ctx:
        ppid, _ = m.add_paper(ctx.db, dm.user["id"], h["pid"], stored, {"kind": "invoice"}, pending=True, undo=False)
        ctx.db.execute("UPDATE papers SET created_at = ? WHERE id = ?", (time.time() - 2 * 86400, ppid))
        ctx.db.commit()
    orphan = folder / ("a" * 32 + ".pdf")
    orphan.write_bytes(pdf())
    old = time.time() - 3 * 86400
    os.utime(orphan, (old, old))
    os.utime(folder / stored["stored"], (old, old))
    got = dm.run_job("files")
    assert got["pending"] == 1 and got["removed"] == 2 and not orphan.exists()


# --- Upkeep, clothes, export, forms without JavaScript ---------------------------------------------------------------------------

def test_upkeep_templates_done_and_history(dm):
    h = house(dm)
    pid = h["pid"]
    r = dm.post(f"/p/{pid}/upkeep", {"tpl[]": ["boiler", "chimney"], "title": "Purger les radiateurs", "every_months": "12", "last_done": d(-300),
                                     "required_sent": "1", "remind_days": "10"})
    assert r.status_code == 200, r.text
    ups = {u["title"]: u for u in dm.load(pid)["upkeep"]}
    today = dm.today()
    assert ups["Entretien de la chaudière"]["required"] == 1 and ups["Entretien de la chaudière"]["next_due"] == today.isoformat()
    purge = ups["Purger les radiateurs"]
    from domus_kit import pure
    assert purge["next_due"] == pure("logic").add_months(d(-300), 12) and purge["remind_days"] == 10
    boiler = ups["Entretien de la chaudière"]["id"]
    r = dm.post(f"/p/{pid}/upkeep/{boiler}/done", {"who": "Chauffagiste Fictif", "cost": "135,50"},
                files={"paper": ("facture.pdf", pdf(), "application/pdf")})
    assert r.status_code == 200 and "Prochaine fois" in r.json()["message"]
    u = dm.load(pid)["upkeep"]
    b = next(x for x in u if x["id"] == boiler)
    assert b["last_done"] == today.isoformat() and b["next_due"] == pure("logic").add_months(today, 12)
    hist = dm.load(pid)["interventions"]
    assert hist[0]["cost"] == 13550 and hist[0]["paper_id"]
    page = text_of(dm, f"/p/{pid}/care")
    assert "Chauffagiste Fictif" in page and "135,50 €" in page
    r = dm.post(f"/p/{pid}/upkeep/{boiler}", {"title": "Chaudière", "month_day": "2027-10-15", "active_sent": "1", "active": "1"})
    assert r.status_code == 200
    b = next(x for x in dm.load(pid)["upkeep"] if x["id"] == boiler)
    assert b["month_day"] == "10-15" and b["next_due"].endswith("-10-15")
    r = dm.post(f"/p/{pid}/interventions", {"title": "Fuite réparée", "item_id": str(h["lave"]), "cost": "80"})
    assert r.status_code == 200
    assert "Fuite réparée" in text_of(dm, f"/p/{pid}/i/{h['lave']}")


def test_clothes_left_there(dm):
    chalet = dm.place("Le chalet", kind="second_home")
    for name, ty, colour, style in (("Pull marin", "sweater", "bleu marine", "winter"), ("Pull col roulé", "sweater", "écru", "winter"),
                                    ("Jean brut", "jeans", "bleu", "casual")):
        dm.item(chalet, name=name, category="clothing", clothing_type=ty, colour=colour, style=style)
    dm.item(chalet, name="Poêle à bois", category="heating")
    page = text_of(dm, f"/p/{chalet}/clothes")
    assert "Pulls" in page and "Jeans" in page and "Pull marin" in page and "Poêle à bois" not in page
    assert "3 vêtements à Le chalet" in page


def test_csv_export(dm):
    h = house(dm)
    r = dm.client.get(APP + f"/p/{h['pid']}/export.csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv") and "attachment" in r.headers["content-disposition"]
    text = r.content.decode("utf-8")
    assert text.startswith("﻿Lieu;Pièce;Rangement;Nom")
    assert "Maison des Tilleuls;Cuisine;;Lave-linge;Équipement;Électroménager;1;Fictif;XL 900;;2025-03-12;;499;2027-03-12;En service;0;" in text
    assert dm.client.get(APP + "/export.csv").status_code == 200


def test_plain_forms_without_javascript(dm):
    r = dm.form("/new", {"name": "Garage du bas", "kind": "garage"})
    assert r.status_code == 303 and "undo=" in r.headers["location"]
    pid = int(re.search(r"/p/(\d+)/", r.headers["location"]).group(1))
    page = dm.client.get(r.headers["location"]).text
    assert "Annuler" in page and "dm-banner" in page
    r = dm.form(f"/p/{pid}/rooms", {"names": "Atelier"})
    assert r.status_code == 303
    r = dm.form(f"/p/{pid}/items", {"name": "Établi"})
    assert r.status_code == 303 and "/i/" in r.headers["location"]
    r = dm.form(f"/p/{pid}/items", {"name": ""})
    assert r.status_code == 303
    assert "Il faut un nom" in dm.client.get(r.headers["location"]).text


def test_markers_moved_on_the_plan(dm):
    marie, mc = dm.add_user("marie")
    h = house(dm)
    pid, lid, lave = h["pid"], h["lid"], h["lave"]
    four = dm.item(pid, name="Four", category="appliances", spot_id=f"r{h['cuisine']}")
    spot = dm.spot(pid, h["cuisine"], "Placard")
    tv = dm.item(pid, name="Téléviseur", category="electronics", spot_id=str(spot))
    editor = text_of(dm, f"/p/{pid}/plan?edit=1")
    assert f'"id": {lave}' in editor and '"kept": false' in editor and "ed-pin-auto" in editor
    # Within its room: the position is kept, the room does not change.
    r = dm.post_json(f"/p/{pid}/i/{lave}/pos", {"x": 700, "y": 250, "level": lid})
    assert r.status_code == 200 and r.json()["moved"] is False and r.json()["undo"], r.text
    it = dm.load(pid)["item_by_id"][lave]
    assert (it["pos_x"], it["pos_y"], it["room_id"]) == (700.0, 250.0, h["cuisine"])
    assert 'cx="700.0" cy="250.0"' in text_of(dm, f"/p/{pid}/plan")
    # Into another room: the item moves there (out of its spot), with Undo.
    r = dm.post_json(f"/p/{pid}/i/{tv}/pos", {"x": 120, "y": 90, "level": lid})
    assert r.json()["moved"] is True and "Téléviseur" in r.json()["message"] and "Séjour" in r.json()["message"]
    it = dm.load(pid)["item_by_id"][tv]
    assert (it["room_id"], it["spot_id"], it["pos_x"]) == (h["sejour"], None, 120.0)
    assert dm.post(r.json()["undo"].removeprefix(APP), {}).status_code == 200
    it = dm.load(pid)["item_by_id"][tv]
    assert (it["room_id"], it["spot_id"], it["pos_x"]) == (h["cuisine"], spot, None)
    # Outside every room, or a level of another place: refused, nothing changes.
    r = dm.post_json(f"/p/{pid}/i/{four}/pos", {"x": 2000, "y": 2000, "level": lid})
    assert r.status_code == 400 and "pièce" in r.json()["message"]
    assert dm.load(pid)["item_by_id"][four]["pos_x"] is None
    other = dm.place("Autre maison")
    assert dm.post_json(f"/p/{other}/i/{four}/pos", {"x": 700, "y": 250, "level": lid}).status_code == 404
    # The room reshaped so that the marker is left outside: placed automatically again; back to automatic on demand.
    dm.post_json(f"/p/{pid}/plan/{lid}", {"shapes": [{"id": h["cuisine"], "points": [[500, 0], [650, 0], [650, 300], [500, 300]]}]})
    assert 'cx="700.0"' not in text_of(dm, f"/p/{pid}/plan")
    page = text_of(dm, f"/p/{pid}/i/{lave}")
    assert 'data-testid="pin-auto"' in page and 'data-testid="pin-auto"' not in text_of(dm, f"/p/{pid}/i/{four}")
    r = dm.post(f"/p/{pid}/i/{lave}/pos", {"auto": "1", "reload": "1"})
    assert r.status_code == 200 and r.json()["reload"] and dm.load(pid)["item_by_id"][lave]["pos_x"] is None
    r = dm.post_json(f"/p/{pid}/i/{four}/pos", {"auto": 1})
    assert isinstance(r.json()["x"], float)
    # The editor's save moves saved markers with their room.
    dm.post_json(f"/p/{pid}/i/{lave}/pos", {"x": 600, "y": 100, "level": lid})
    dm.post_json(f"/p/{pid}/plan/{lid}", {"shapes": [{"id": h["cuisine"], "points": [[600, 0], [750, 0], [750, 300], [600, 300]]}],
                                         "pins": [{"id": lave, "x": 700, "y": 100}]})
    assert dm.load(pid)["item_by_id"][lave]["pos_x"] == 700.0
    # Read only: refused.
    dm.post(f"/p/{pid}/sharing", {f"role_{marie['id']}": "read"})
    r = dm.post_json(f"/p/{pid}/i/{lave}/pos", {"x": 650, "y": 100, "level": lid}, client=mc)
    assert r.status_code == 400 and dm.load(pid)["item_by_id"][lave]["pos_x"] == 700.0

