"""Domus 1.0.0 in a real browser, on a server of its own (fresh data, Domus published to the local registry next to
Tasks and the Calendar, the fake model server of the tests as the local AI).

A made-up house, "Maison des Tilleuls": the ground floor drawn in the plan editor (a room from its dimensions, the
others saved as shapes, an L-shaped kitchen), the upstairs from an imported plan put to scale with a known length and
its rooms prefilled by the AI (names and areas only, the shapes drawn afterwards); equipment, a fridge read from its
invoice (a PDF), papers, a warranty ending within 30 days, upkeep from the templates (one late, one done), a task
sent to Tasks, the upkeep in the Calendar. A second home holds the clothes left there; a cellar has a catch-all box
filled from a list and from a photo, and "Where is…?" answers with the path. Today shows Domus's card. Screenshots at
device scale 2, desktop 1440×900 and phone 390×844, light and dark, in $E2E_DOMUS_SHOTS (default
~/oustal-wt/shots/domus). Every name, address, brand and number is made up. Every wait is on a response or an element.
"""
from __future__ import annotations

import io
import json
import os
import re
import zlib
from datetime import date, timedelta
from pathlib import Path

import pytest
from playwright.sync_api import expect

from conftest import ROOT, oustal_server
from test_journey import MOBILE, Journey, add_compatible_provider
from test_lot1_journey import sign_in
from test_lot3_journey import set_theme
from test_lot5_journey import ensure_added, ensure_installed

APPS = ("tasks", "calendar")
DESKTOP = {"width": 1440, "height": 900}
APP = "/apps/domus"


class Journey2(Journey):
    """The journey of the tests, every screenshot at device scale 2 (desktop too)."""

    def new_context(self, viewport, storage=None, scheme="light", mobile=False):
        return self.browser.new_context(viewport=viewport, color_scheme=scheme, storage_state=storage, locale="fr-FR",
                                        is_mobile=mobile, has_touch=mobile, device_scale_factor=2)


@pytest.fixture(scope="module")
def server_domus(tmp_path_factory):
    with oustal_server(tmp_path_factory.mktemp("oustal-domus"), apps=APPS) as srv:
        from oustal.appsys.store import publish_local
        publish_local(ROOT / "apps" / "domus", srv["registry"])
        yield srv


@pytest.fixture(scope="module")
def domus_shots():
    folder = Path(os.environ.get("E2E_DOMUS_SHOTS", Path.home() / "oustal-wt" / "shots" / "domus"))
    folder.mkdir(parents=True, exist_ok=True)
    return folder


# --- Small files made on the fly -------------------------------------------------------------------------------------------------

def plan_png():
    """The upstairs plan of a made-up house, as an estate agent's listing would show it (1200 × 640 px, 8 m × ~4.3 m)."""
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (1200, 640), (250, 248, 243))
    d = ImageDraw.Draw(im)
    rooms = [((0, 0, 600, 480), "Chambre 1", "12,4 m²"), ((600, 0, 1050, 480), "Chambre 2", "10,8 m²"),
             ((1050, 0, 1200, 640), "Placard", ""), ((0, 480, 600, 640), "Salle d'eau", "4,6 m²"), ((600, 480, 1050, 640), "Palier", "")]
    for (x0, y0, x1, y1), name, area in rooms:
        d.rectangle((x0 + 20, y0 + 20, x1 - 20 + (20 if x1 == 1200 else 0), y1 - 20 + (20 if y1 == 640 else 0)), outline=(60, 60, 60), width=8)
        d.text(((x0 + x1) / 2 - 30, (y0 + y1) / 2 - 10), name, fill=(40, 40, 40))
        if area:
            d.text(((x0 + x1) / 2 - 20, (y0 + y1) / 2 + 8), area, fill=(90, 90, 90))
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


def box_jpeg():
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (900, 640), (176, 140, 98))
    d = ImageDraw.Draw(im)
    for i in range(6):
        d.ellipse((80 + i * 120, 220, 170 + i * 120, 310), fill=(200, 40 + i * 30, 60))
    d.line((60, 450, 840, 420), fill=(240, 220, 90), width=10)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=85)
    return out.getvalue()


def pdf(lines):
    """A minimal PDF whose page shows ``lines`` (Helvetica, compressed text operators)."""
    esc = [ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for ln in lines]
    content = "BT /F1 12 Tf 60 780 Td " + " ".join(f"({ln}) Tj 0 -18 Td" for ln in esc) + " ET"
    stream = zlib.compress(content.encode("latin-1"))
    body = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, b in enumerate(body, 1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % i + b + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(body) + 1))
    for o in offsets:
        out.write(b"%010d 00000 n \n" % o)
    out.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(body) + 1, xref))
    return out.getvalue()


INVOICE = ["ELECTRO EXEMPLE - 3 rue Fictive, 99000 Exempleville", "FACTURE N. 2026-0412", "Date : 14/03/2025",
           "Refrigerateur combine Frigexemple FX-300", "N. de serie : FX300-778812", "Garantie constructeur 24 mois", "Total TTC : 649,00 EUR",
           "Garantie reparation jusqu'au 14.03.2027"]


# --- Helpers ---------------------------------------------------------------------------------------------------------------------------

def settle(page):
    page.wait_for_load_state("networkidle")


def go(page, url):
    page.goto(url)
    settle(page)


def shot(folder, name, page):
    settle(page)
    page.wait_for_timeout(120)
    page.screenshot(path=str(folder / f"{name}.png"), animations="disabled", full_page=True)


def submit(page, button, path):
    """Clicks a submit button of a data-fetch form and waits for its answer and the page that follows."""
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.split("?")[0].endswith(path)) as got:
        button.click()
    assert got.value.status < 400, got.value.text()
    settle(page)
    return got.value


def tool(j, name, args):
    got = j.api("POST", f"/api/ai/tools/domus__{name}", args)
    assert "result" in got, got
    return got["result"]


def post(j, path, data=None, form=None, multipart=None):
    """A POST of the page script (JSON answer), from the signed-in page."""
    headers = {"X-CSRF-Token": j.csrf(), "X-Requested-With": "fetch", "Accept": "application/json"}
    r = j.page.request.post(j.url + APP + path, headers=headers, data=data, form=form, multipart=multipart)
    assert r.status < 400, (path, r.status, r.text())
    return r.json()


def no_side_scroll(page, path):
    assert page.evaluate("document.documentElement.scrollWidth") <= MOBILE["width"] + 1, path


# --- The journey ----------------------------------------------------------------------------------------------------------------------

def test_domus_journey(browser, server_domus, domus_shots, fake_llm):
    folder = domus_shots
    j = Journey2(browser, server_domus, folder)
    page, url = j.page, j.url
    sign_in(j)
    set_theme(page, "light")
    j.go("/admin?tab=models")
    add_compatible_provider(page, fake_llm.url)
    for app in APPS + ("domus",):
        ensure_installed(page, url, app)
        ensure_added(page, url, app)
    go(page, url + "/apps/calendar/")                                           # the person's default calendar
    today = date.today()

    # 1. The first place, from the dialog: a house (one level made for it).
    go(page, url + APP + "/")
    shot(folder, "00-start-desktop", page)
    page.locator('[data-testid="new-place"]:visible').first.click()
    dlg = page.locator("#dm-new")
    expect(dlg).to_be_visible()
    dlg.locator('[data-testid="new-name"]').fill("Maison des Tilleuls")
    dlg.locator('[data-testid="new-kind"]').select_option("house")
    dlg.locator('input[name="address"]').fill("12 chemin des Tilleuls, 99000 Exempleville")
    shot(folder, "01-new-place-dialog-desktop", page)
    submit(page, dlg.locator('[data-testid="new-create"]'), APP + "/new")
    expect(page).to_have_url(re.compile(r"/apps/domus/p/\d+/plan"))
    pid = int(re.search(r"/p/(\d+)/", page.url).group(1))
    base = f"{url}{APP}/p/{pid}"
    shot(folder, "02-plan-empty-desktop", page)
    places = tool(j, "list_places", {})["places"]
    ground = places[0]["levels"][0]["id"]

    # 2. The ground floor in the editor: the living room from its dimensions, then the other rooms as shapes (cm).
    go(page, base + f"/plan?level={ground}&edit=1")
    ed = page.locator("#dm-editor")
    expect(ed.locator("[data-ed-canvas] > svg")).to_be_visible()
    ed.locator('[data-testid="ed-room"]').select_option("new")
    ed.locator('[data-testid="ed-name"]').fill("Séjour")
    ed.locator('[data-testid="ed-w"]').fill("6")
    ed.locator('[data-testid="ed-h"]').fill("4,5")
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(f"/p/{pid}/rooms")) as got:
        ed.locator('[data-testid="ed-add"]').click()
    living = got.value.json()["ids"][0]
    expect(ed.locator(f'polygon[data-room="{living}"]')).to_be_visible()
    shapes = {
        "Cuisine": [[600, 0], [950, 0], [950, 450], [800, 450], [800, 250], [600, 250]],      # L-shaped
        "Entrée": [[600, 250], [800, 250], [800, 450], [600, 450]],
        "Salle de bain": [[950, 0], [1200, 0], [1200, 250], [950, 250]],
        "WC": [[950, 250], [1100, 250], [1100, 450], [950, 450]],
        "Buanderie": [[1100, 250], [1200, 250], [1200, 450], [1100, 450]],
        "Garage": [[0, 450], [500, 450], [500, 800], [0, 800]],
        "Bureau": [[500, 450], [800, 450], [800, 800], [500, 800]],
    }
    got = post(j, f"/p/{pid}/rooms", data={"rooms": [{"name": n, "level_id": ground, "points": pts} for n, pts in shapes.items()]})
    room = dict(zip(shapes, got["ids"]))
    # The living room starts where the editor put it; the plan saves it at the origin, next to the others.
    post(j, f"/p/{pid}/plan/{ground}", data={"shapes": [{"id": living, "points": [[0, 0], [600, 0], [600, 450], [0, 450]]}]})
    go(page, base + f"/plan?level={ground}&edit=1")
    expect(ed.locator("polygon.dm-ed-shape")).to_have_count(8)
    ed.locator(f'polygon[data-room="{room["Cuisine"]}"]').click()
    expect(ed.locator(".dm-ed-handle")).to_have_count(6)                      # the L's six corners
    shot(folder, "03-plan-editor-desktop", page)

    # 3. The plan as drawn, a room chosen: its panel (area from the shape).
    go(page, base + f"/plan?level={ground}")
    expect(page.locator('[data-testid="plan-svg"] a.dm-room')).to_have_count(8)
    shot(folder, "04-plan-desktop", page)

    # 4. Upstairs: an imported plan, scaled from a known length (8 m across), its rooms read by the AI.
    lid_up = int(re.search(r"level=(\d+)", post(j, f"/p/{pid}/levels", form={"name": "Étage"})["redirect"]).group(1))
    go(page, base + f"/plan?level={lid_up}&edit=1")
    page.locator('#dm-editor button[data-dialog="dm-bg"]').click()
    bgd = page.locator("#dm-bg")
    expect(bgd).to_be_visible()
    bgd.locator('[data-testid="bg-file"]').set_input_files({"name": "plan-etage.png", "mimeType": "image/png", "buffer": plan_png()})
    submit(page, bgd.locator('button[type="submit"]').last, f"/levels/{lid_up}/background")
    expect(page).to_have_url(re.compile(r"scale=1"))
    canvas = page.locator("#dm-editor [data-ed-canvas]")
    expect(page.locator("#dm-editor image[data-bg]")).to_be_visible()
    img = page.locator("#dm-editor image[data-bg]").bounding_box()
    page.once("dialog", lambda d: d.accept("8"))
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(f"/levels/{lid_up}")) as got:
        page.mouse.click(img["x"] + 2, img["y"] + img["height"] / 2)
        page.mouse.click(img["x"] + img["width"] - 2, img["y"] + img["height"] / 2)
    assert got.value.status < 400, got.value.text()
    settle(page)
    # The plan says "ÉTAGE" in capitals; its shower room is in the table of areas and drawn as "DOUCHE": the duplicate
    # comes unticked, the capitals are tidied, and every room goes on the level shown.
    fake_llm.script.append({"chunks": ['```json\n[{"name": "CHAMBRE 1", "level": "ÉTAGE", "area": 12.4}, {"name": "Chambre 2", "area": 10.8}, '
                                       '{"name": "SALLE D\'EAU", "level": "ÉTAGE", "area": 4.6}, {"name": "PALIER", "area": null}, '
                                       '{"name": "Placard", "area": null}, {"name": "DOUCHE", "level": "ÉTAGE", "area": null}]\n```']})
    page.locator('[data-testid="ed-ai"]').click()
    ai = page.locator("#dm-ai-rooms")
    expect(ai).to_be_visible()
    expect(ai.locator("li")).to_have_count(6)
    expect(ai.locator("li input[data-name]").nth(0)).to_have_value("Chambre 1")
    dup = ai.locator('[data-testid="ai-room-dup"]')
    expect(dup).to_have_count(1)
    expect(dup.locator("input[data-tick]")).not_to_be_checked()
    expect(dup).to_contain_text("Salle d'eau")
    ai.locator("li").nth(4).locator("input[data-tick]").uncheck()             # the cupboard is not a room here
    shot(folder, "05-plan-ai-rooms-desktop", page)
    with page.expect_navigation(url=re.compile(rf"level={lid_up}&edit=1$")):         # the editor again, out of scale mode
        with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(f"/p/{pid}/rooms")):
            ai.locator('[data-testid="ai-rooms-add"]').click()
    settle(page)
    rooms_up = {r["name"]: r for r in tool(j, "list_places", {})["places"][0]["rooms"] if r["level"] == "Étage"}
    assert set(rooms_up) == {"Chambre 1", "Chambre 2", "Salle d'eau", "Palier"}, rooms_up
    assert [lv["name"] for lv in tool(j, "list_places", {})["places"][0]["levels"]] == ["Rez-de-chaussée", "Étage"]
    assert rooms_up["Chambre 1"]["area_m2"] == 12.4
    # The shapes stay to draw: the first bedroom from its dimensions (saved a moment later).
    ed.locator('[data-testid="ed-room"]').select_option(label="Chambre 1")
    ed.locator('[data-testid="ed-w"]').fill("4")
    ed.locator('[data-testid="ed-h"]').fill("3,1")
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(f"/plan/{lid_up}")):
        ed.locator('[data-testid="ed-add"]').click()
    shot(folder, "06-plan-editor-upstairs-desktop", page)

    # 5. Equipment, by the assistant's action (rooms and spots by name, a spot created when new).
    soon = (today + timedelta(days=18)).isoformat()
    tool(j, "add_items", {"place": str(pid), "items": [
        {"name": "Lave-linge", "category": "appliances", "room": "Buanderie", "brand": "Fictiwash", "model": "FW-8", "serial": "FW8-20431",
         "bought_on": (today - timedelta(days=712)).isoformat(), "bought_at": "Electro Exemple", "price_eur": 499, "warranty_end": soon},
        {"name": "Chaudière gaz", "category": "heating", "room": "Buanderie", "brand": "Thermexemple", "model": "TX 24", "bought_on": "2019-10-02"},
        {"name": "Canapé d'angle", "category": "furniture", "room": "Séjour", "price_eur": 1290, "bought_on": "2022-05-21"},
        {"name": "Téléviseur", "category": "media", "room": "Séjour", "brand": "Visionex", "model": "VX-55", "price_eur": 799,
         "bought_on": "2024-11-29", "warranty_months": 24},
        {"name": "Perceuse visseuse", "category": "tools", "room": "Garage", "spot": "Établi", "brand": "Outilor"},
        {"name": "Tondeuse", "category": "garden", "room": "Garage", "brand": "Herbex", "state": "broken"},
        {"name": "Vélo de route", "category": "sport", "room": "Garage", "spot": "Râtelier"},
        {"name": "Box internet", "category": "computing", "room": "Bureau"},
        {"name": "Lit 160", "category": "furniture", "room": "Chambre 1"},
    ]})
    found = tool(j, "find", {"query": "lave-linge"})["found"]
    washer = next(f["id"] for f in found if f["kind"] == "item")

    # 6. "Lire une facture ou une étiquette": the fridge from its invoice (PDF); the code checks what the model says.
    fake_llm.script.append({"chunks": [json.dumps({"name": "Réfrigérateur combiné", "category": "appliances", "brand": "Frigexemple",
                                                   "model": "FX-300", "serial": "FX300-778812", "bought_on": "2025-03-14",
                                                   "bought_at": "Electro Exemple", "price": 649, "warranty_months": 24, "paper": "invoice"})]})
    go(page, base + "/items?add=1")
    add = page.locator("#dm-item-add")
    expect(add).to_be_visible()
    with page.expect_response(lambda r: r.url.endswith(f"/p/{pid}/ai/read")) as got:
        add.locator("input[data-ai-read]").set_input_files({"name": "facture-frigo.pdf", "mimeType": "application/pdf", "buffer": pdf(INVOICE)})
    assert got.value.status < 400, got.value.text()
    expect(add.locator('[data-testid="item-name"]')).to_have_value("Réfrigérateur combiné")
    expect(add.locator('[data-f="serial"]')).to_have_value("FX300-778812")
    expect(add.locator('[data-f="price"]')).to_have_value("649")
    expect(add.locator('[data-f="warranty_end"]')).to_have_value("2027-03-14")          # the end written on the invoice
    add.locator('[data-testid="where"]').select_option(label="Cuisine")
    # The file read is already attached: a chip says so, and the same file in "Joindre" is refused.
    chip = add.locator('[data-testid="read-paper"]')
    expect(chip).to_have_count(1)
    expect(chip).to_contain_text("facture-frigo.pdf")
    expect(chip).to_contain_text("déjà jointe")
    add.locator('[data-testid="item-paper"]').set_input_files({"name": "facture-frigo.pdf", "mimeType": "application/pdf", "buffer": pdf(INVOICE)})
    expect(add.locator("[data-plain-msg]")).to_be_visible()
    assert add.locator('[data-testid="item-paper"]').evaluate("el => el.files.length") == 0
    add.locator("[data-plain-msg]").scroll_into_view_if_needed()
    shot(folder, "07-item-add-ai-desktop", page)
    add.locator(".o-dialog-body").screenshot(path=str(folder / "07b-item-add-read-chip-desktop.png"), animations="disabled")
    submit(page, add.locator('[data-testid="item-save"]'), f"/p/{pid}/items")
    expect(page).to_have_url(re.compile(r"/i/\d+"))
    expect(page.locator('[data-testid="item-where"]')).to_contain_text("Cuisine")
    expect(page.locator(".dm-page")).to_contain_text("Facture frigo")
    expect(page.locator('a[data-testid^="paper-"]')).to_have_count(1)             # attached once
    shot(folder, "08-item-fridge-desktop", page)

    # 7. Papers: the washing machine's manual (PDF) and a photo of the boiler's plate.
    post(j, f"/p/{pid}/papers", multipart={"attach": f"i{washer}", "kind": "manual", "title": "Notice Fictiwash FW-8",
                                  "paper": {"name": "notice-fw8.pdf", "mimeType": "application/pdf",
                                            "buffer": pdf(["Fictiwash FW-8", "Notice d'utilisation", "1. Installation", "2. Programmes"])}})
    boiler = next(f["id"] for f in tool(j, "find", {"query": "chaudière"})["found"] if f["kind"] == "item")
    post(j, f"/p/{pid}/papers", multipart={"attach": f"i{boiler}", "kind": "photo", "title": "Plaque signalétique",
                                  "paper": {"name": "plaque.jpg", "mimeType": "image/jpeg", "buffer": box_jpeg()}})
    post(j, f"/p/{pid}/papers", multipart={"kind": "diagnostic", "title": "Diagnostic électrique", "doc_date": "2024-06-11",
                                  "paper": {"name": "diagnostic.pdf", "mimeType": "application/pdf",
                                            "buffer": pdf(["Diagnostic electrique", "Maison des Tilleuls", "Aucune anomalie majeure"])}})
    go(page, base + f"/i/{washer}")
    expect(page.locator('[data-testid="warranty"]').first).to_be_visible()
    shot(folder, "09-item-washer-desktop", page)
    go(page, base + "/papers")
    page.locator('[data-testid="papers"] a').first.click()
    settle(page)
    expect(page.locator('[data-testid="paper-preview"]')).to_be_visible()
    shot(folder, "10-papers-desktop", page)

    # 8. Upkeep: templates, the boiler's service in 12 days, the ventilation late; the smoke alarms done today.
    tool(j, "add_upkeep", {"place": str(pid), "templates": ["smoke"], "upkeep": [
        {"title": "Entretien chaudière", "every_months": 12, "item": "Chaudière", "required": True,
         "next_due": (today + timedelta(days=12)).isoformat(), "notes": "Contrat Chauffexemple"},
        {"title": "Nettoyage VMC", "every_months": 6, "room": "Salle de bain", "next_due": (today - timedelta(days=3)).isoformat()},
        {"title": "Détartrage chauffe-eau", "every_months": 24, "room": "Buanderie", "next_due": (today + timedelta(days=95)).isoformat()}]})
    up = tool(j, "upcoming", {"days": 400, "place": str(pid)})["upcoming"]
    smoke = next(u["id"] for u in up if u["kind"] == "upkeep" and "fumée" in u["title"].lower())
    tool(j, "mark_upkeep_done", {"id": smoke, "cost_eur": 0, "who": "Louis", "notes": "Piles changées"})
    go(page, base + "/care")
    expect(page.locator('[data-testid="care-list"]')).to_contain_text("Entretien chaudière")
    shot(folder, "11-care-desktop", page)
    go(page, base + "/care?add=1")
    expect(page.locator("#dm-care-add")).to_be_visible()
    shot(folder, "12-care-add-desktop", page)

    # 9. "Créer une tâche" from the boiler's service: one task in Tasks, with a link back.
    boiler_u = next(u for u in tool(j, "upcoming", {"days": 60, "place": str(pid)})["upcoming"] if u["title"] == "Entretien chaudière")
    go(page, base + f"/care?u={boiler_u['id']}")
    sel = page.locator("#dm-care-sel")
    expect(sel).to_be_visible()
    shot(folder, "13-care-upkeep-desktop", page)
    submit(page, sel.locator('[data-testid="make-task"]'), f"/upkeep/{boiler_u['id']}/task")
    got = j.api("POST", "/api/ai/tools/tasks__find_tasks", {"query": "chaudière"})
    assert "Entretien chaudière" in str(got), got

    # 10. Rooms, a room with its spots.
    go(page, base + "/rooms")
    expect(page.locator('[data-testid="room-row"]')).to_have_count(12)
    shot(folder, "14-rooms-desktop", page)
    go(page, base + f"/r/{room['Garage']}")
    expect(page.locator('[data-testid="spot"]')).to_have_count(2)
    shot(folder, "15-room-garage-desktop", page)
    go(page, base + "/items")
    expect(page.locator('[data-testid="items"]')).to_contain_text("Réfrigérateur combiné")
    shot(folder, "16-items-desktop", page)

    # 11. Settings: the upkeep in the default calendar (the job writes the events as the calendar's owner).
    go(page, base + "/settings")
    pick = page.locator('[data-testid="calendar"]')
    pick.select_option(index=1)
    submit(page, pick.locator("xpath=..").locator('button[type="submit"]'), f"/p/{pid}/calendar")
    shot(folder, "17-settings-desktop", page)
    page.wait_for_function("""async ([u, a, b, csrf]) => {
        const r = await fetch(u, {method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': csrf},
                                  body: JSON.stringify({start: a, end: b})});
        const t = await r.text();
        return t.includes('Entretien chaudière') && t.includes('Nettoyage VMC');
    }""", arg=[url + "/api/ai/tools/calendar__list_events", today.isoformat(), (today + timedelta(days=120)).isoformat(), j.csrf()],
        timeout=20000, polling=300)
    csv = page.request.get(base + "/export.csv")
    assert csv.status == 200 and "Lave-linge" in csv.text() and "Buanderie" in csv.text()

    # 12. The second home and the clothes left there (one added from the dialog).
    home2 = tool(j, "create_place", {"name": "Chalet des Écureuils", "kind": "second_home", "address": "Hameau Fictif, 99100 Montexemple"})["id"]
    tool(j, "add_items", {"place": str(home2), "items": [
        {"name": "Pull en laine", "category": "clothing", "clothing_type": "sweater", "colour": "bleu marine", "style": "winter", "room": "Chambre", "spot": "Armoire", "qty": 2},
        {"name": "Jean brut", "category": "clothing", "clothing_type": "jeans", "colour": "bleu", "style": "casual", "room": "Chambre", "spot": "Armoire"},
        {"name": "Doudoune", "category": "clothing", "clothing_type": "coat", "colour": "noir", "style": "winter", "room": "Entrée", "spot": "Penderie"},
        {"name": "Chaussures de randonnée", "category": "clothing", "clothing_type": "shoes", "colour": "marron", "style": "sport", "room": "Entrée", "spot": "Penderie"},
        {"name": "Maillot de bain", "category": "clothing", "clothing_type": "swimwear", "colour": "rouge", "style": "summer", "room": "Chambre", "spot": "Commode"},
        {"name": "Chemise en lin", "category": "clothing", "clothing_type": "shirt", "colour": "blanc", "style": "summer", "room": "Chambre", "spot": "Armoire"},
        {"name": "Raquettes à neige", "category": "sport", "room": "Entrée"},
    ]})
    go(page, f"{url}{APP}/p/{home2}/clothes")
    page.locator('[data-testid="cloth-add"]').click()
    cl = page.locator("#dm-cloth-add")
    expect(cl).to_be_visible()
    cl.locator('[data-testid="cloth-name"]').fill("Bonnet")
    cl.locator('[data-testid="cloth-type"]').select_option("accessory")
    cl.locator('input[name="colour"]').fill("gris")
    cl.locator('select[name="style"]').select_option("winter")
    cl.locator('[data-testid="where"]').select_option(label="Entrée")
    submit(page, cl.locator('[data-testid="cloth-save"]'), f"/p/{home2}/items")
    expect(page.locator('[data-testid="clothes"]')).to_contain_text("Bonnet")
    shot(folder, "18-clothes-desktop", page)

    # 13. The cellar: a room listed, a catch-all box filled from a list, then from a photo read by the AI.
    cellar = tool(j, "create_place", {"name": "Cave", "kind": "cellar", "address": "Sous-sol, 12 chemin des Tilleuls"})["id"]
    cbase = f"{url}{APP}/p/{cellar}"
    go(page, cbase + "/rooms?add=1")
    rd = page.locator("#dm-room-add")
    expect(rd).to_be_visible()
    rd.locator('[data-testid="room-names"]').fill("Étagère du fond\nCoin vélos")
    submit(page, rd.locator('[data-testid="room-add-save"]'), f"/p/{cellar}/rooms")
    shelf = next(r["id"] for p in tool(j, "list_places", {})["places"] if p["id"] == cellar for r in p["rooms"] if r["name"] == "Étagère du fond")
    go(page, cbase + f"/r/{shelf}?spot=1")
    sd = page.locator("#dm-spot-add")
    if not sd.is_visible():
        page.locator('[data-testid="spot-add"]').click()
    expect(sd).to_be_visible()
    sd.locator('[data-testid="spot-name"]').fill("Carton 3")
    sd.locator('[data-testid="spot-bulk"]').check()
    submit(page, sd.locator('[data-testid="spot-save"]'), f"/r/{shelf}/spots")
    page.locator('[data-testid="loose-lines"]').fill("Crèche en bois\n2 nappes de fête\nBougies")
    submit(page, page.locator('[data-testid="loose-add"]'), "/loose")
    expect(page.locator(".dm-page")).to_contain_text("Crèche en bois")
    fake_llm.script.append({"chunks": ['{"things": [{"name": "guirlande lumineuse", "qty": 3}, {"name": "boules de Noël", "qty": 24}, '
                                       '{"name": "étoile de sapin", "qty": 1}]}']})
    with page.expect_response(lambda r: r.url.endswith("/photo")) as got:
        page.locator("input[data-ai-box]").set_input_files({"name": "carton.jpg", "mimeType": "image/jpeg", "buffer": box_jpeg()})
    assert got.value.status < 400, got.value.text()
    box = page.locator('dialog[id^="dm-box-"]')
    expect(box).to_be_visible()
    expect(box.locator("li")).to_have_count(3)
    shot(folder, "19-box-photo-desktop", page)
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/loose")):
        box.locator('[data-testid="box-save"]').click()
    settle(page)
    expect(page.locator(".dm-page")).to_contain_text("guirlande lumineuse")
    shot(folder, "20-room-cellar-desktop", page)

    # 14. "Où est… ?": every place, with the path.
    go(page, url + APP + "/search?q=guirlande")
    path = page.locator('[data-testid="hit-path"]').first
    expect(path).to_contain_text("Cave")
    expect(path).to_contain_text("Carton 3")
    shot(folder, "21-search-desktop", page)
    go(page, base + f"/plan?level={ground}&room={room['Buanderie']}")
    expect(page.locator('[data-testid="room-panel"]')).to_contain_text("Lave-linge")
    expect(page.locator("a.dm-pin.is-alert")).to_have_count(1)                 # the warranty ending
    shot(folder, "25-plan-room-desktop", page)
    go(page, url + APP + "/search?q=perceuse")
    expect(page.locator('[data-testid="hit-path"]').first).to_contain_text("Garage")

    # 14b. The markers in the editor: the TV moved within the living room (mouse, then arrow keys), the sofa dragged
    # into the study (the item moves there, with Undo), one put down outside every room (it goes back).
    tv = next(f["id"] for f in tool(j, "find", {"query": "téléviseur"})["found"] if f["kind"] == "item")
    sofa = next(f["id"] for f in tool(j, "find", {"query": "canapé"})["found"] if f["kind"] == "item")
    go(page, base + f"/plan?level={ground}&edit=1")

    def drag(pin, to_x, to_y):
        b = ed.locator(f'[data-testid="ed-pin-{pin}"] circle').bounding_box()
        with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(f"/i/{pin}/pos")) as got:
            page.mouse.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
            page.mouse.down()
            page.mouse.move(to_x, to_y, steps=8)
            page.mouse.up()
        assert got.value.status < 400, got.value.text()
        return got.value.json()

    b = ed.locator(f'[data-testid="ed-pin-{tv}"] circle').bounding_box()
    target = (b["x"] + b["width"] / 2 - 90, b["y"] + b["height"] / 2 - 60)
    moved = drag(tv, *target)
    assert moved["moved"] is False and moved["room"] == living, moved
    b = ed.locator(f'[data-testid="ed-pin-{tv}"] circle').bounding_box()
    assert abs(b["x"] + b["width"] / 2 - target[0]) < 12 and abs(b["y"] + b["height"] / 2 - target[1]) < 12, (b, target)   # under the mouse
    expect(ed.locator(f'[data-testid="ed-pin-{tv}"]')).to_have_class(re.compile("is-kept"))
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(f"/i/{tv}/pos")) as got:
        page.keyboard.press("ArrowRight")
        page.keyboard.press("ArrowRight")
    assert got.value.json()["moved"] is False
    study = ed.locator(f'polygon[data-room="{room["Bureau"]}"]').bounding_box()
    moved = drag(sofa, study["x"] + study["width"] * 0.3, study["y"] + study["height"] * 0.75)
    assert moved["moved"] is True and moved["room"] == room["Bureau"] and "Bureau" in moved["message"], moved
    expect(page.locator(".o-toast").filter(has_text="Bureau").first).to_be_visible()
    shot(folder, "70-plan-marker-moved-editor-desktop", page)
    b = ed.locator(f'[data-testid="ed-pin-{tv}"] circle').bounding_box()
    before = (b["x"], b["y"])
    page.mouse.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2)
    page.mouse.down()
    page.mouse.move(b["x"] - 400, b["y"] - 300, steps=8)                       # outside the house
    page.mouse.up()
    expect(page.locator(".o-toast").filter(has_text="Posez").first).to_be_visible()
    b = ed.locator(f'[data-testid="ed-pin-{tv}"] circle').bounding_box()
    assert abs(b["x"] - before[0]) < 1 and abs(b["y"] - before[1]) < 1
    go(page, base + f"/plan?level={ground}&room={room['Bureau']}")
    expect(page.locator('[data-testid="room-panel"]')).to_contain_text("Canapé d'angle")
    shot(folder, "71-plan-marker-moved-desktop", page)

    # 14c. The side list of the editor: a room found on the plan, renamed in place, taken off the plan and placed again.
    go(page, base + f"/plan?level={ground}&edit=1")
    side = page.locator('[data-testid="ed-side"]')
    expect(side.locator('[data-testid="side-room"]')).to_have_count(8)
    row = side.locator(f'[data-row="{room["Bureau"]}"]')
    row.locator("[data-row-name]").click()
    expect(ed.locator(f'polygon[data-room="{room["Bureau"]}"]')).to_have_class(re.compile("is-sel"))
    expect(row).to_have_class(re.compile("is-sel"))
    row = side.locator(f'[data-row="{room["Buanderie"]}"]')
    row.locator('[data-testid="side-rename"]').click()
    row.locator("[data-side-input]").fill("Buanderie-cellier")
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(f"/r/{room['Buanderie']}")) as got:
        row.locator("[data-side-input]").press("Enter")
    assert got.value.status < 400, got.value.text()
    expect(row.locator("[data-row-name]")).to_have_text("Buanderie-cellier")
    expect(ed.locator("text.dm-ed-label").filter(has_text="Buanderie-cellier")).to_have_count(1)
    row = side.locator(f'[data-row="{room["WC"]}"]')
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(f"/plan/{ground}")):
        row.locator('[data-testid="side-unplace"]').click()
    expect(row).to_have_class(re.compile("is-unplaced"))
    expect(row.locator(".dm-ed-toplace")).to_be_visible()
    expect(ed.locator(f'polygon[data-room="{room["WC"]}"]')).to_have_count(0)
    shot(folder, "80-editor-side-list-desktop", page)
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(f"/plan/{ground}")):
        row.locator('[data-testid="side-place"]').click()
    expect(row).not_to_have_class(re.compile("is-unplaced"))
    expect(ed.locator(f'polygon[data-room="{room["WC"]}"]')).to_have_count(1)
    go(page, base + f"/plan?level={ground}&edit=1")                            # where "Placer" put it, until it is moved back
    post(j, f"/p/{pid}/plan/{ground}", data={"shapes": [{"id": room["WC"], "points": shapes["WC"]}]})
    go(page, base + f"/plan?level={ground}&edit=1")

    # 14d. The right-click menu: a corner added where the mouse is, then removed from its own menu; the keyboard
    # (Shift+F10, the ContextMenu key) opens the same menu on the chosen room, arrows move in it, Escape closes it.
    def inside(rid):
        """A point of the room's shape that nothing covers (no marker, no handle), in page pixels."""
        pos = page.evaluate("""(rid) => {
            const poly = document.querySelector(`#dm-editor polygon[data-room="${rid}"]`), b = poly.getBoundingClientRect();
            for (let fy = 0.08; fy < 0.95; fy += 0.07) for (let fx = 0.3; fx < 0.95; fx += 0.07) {
              const x = b.left + b.width * fx, y = b.top + b.height * fy;
              if (document.elementFromPoint(x, y) === poly) return [x, y];
            }
            return null; }""", rid)
        assert pos, rid
        return pos
    x, y = inside(room["Garage"])
    page.mouse.click(x, y, button="right")
    menu = page.locator('[data-testid="ed-menu"]')
    expect(menu).to_be_visible()
    expect(menu).to_have_attribute("role", "menu")
    expect(menu.locator("[role=menuitem]").first).to_be_focused()
    shot(folder, "81-editor-context-menu-desktop", page)
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(f"/plan/{ground}")):
        menu.locator('[data-testid="ctx-vertex"]').click()
    expect(menu).to_have_count(0)
    expect(ed.locator(".dm-ed-handle")).to_have_count(5)
    corner = ed.locator(".dm-ed-handle.is-sel").bounding_box()
    page.mouse.click(corner["x"] + corner["width"] / 2, corner["y"] + corner["height"] / 2, button="right")
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(f"/plan/{ground}")):
        menu.locator('[data-testid="ctx-unvertex"]').click()
    expect(ed.locator(".dm-ed-handle")).to_have_count(4)
    page.mouse.click(*inside(room["Entrée"]))                                 # chosen with the mouse, then the keyboard
    page.keyboard.press("Shift+F10")
    expect(menu).to_be_visible()
    expect(menu.locator('[data-testid="ctx-rename"]')).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(menu.locator('[data-testid="ctx-vertex"]')).to_be_focused()
    page.keyboard.press("Escape")
    expect(menu).to_have_count(0)
    expect(canvas).to_be_focused()
    page.keyboard.press("ContextMenu")
    expect(menu).to_be_visible()
    page.keyboard.press("End")
    expect(menu.locator('[data-testid="ctx-delete"]')).to_be_focused()
    page.keyboard.press("ArrowUp")
    expect(menu.locator('[data-testid="ctx-level"]')).to_be_focused()
    page.keyboard.press("ArrowRight")
    sub = page.locator('[data-testid="ed-submenu"]')
    expect(sub.locator(f'[data-testid="ctx-level-{lid_up}"]')).to_be_focused()
    shot(folder, "82-editor-context-submenu-desktop", page)
    page.keyboard.press("Escape")
    expect(sub).to_have_count(0)
    expect(menu.locator('[data-testid="ctx-level"]')).to_be_focused()
    page.keyboard.press("Escape")
    expect(menu).to_have_count(0)
    prevented = page.evaluate("""() => { const e = new MouseEvent("contextmenu", { bubbles: true, cancelable: true });
        document.querySelector("#dm-editor rect[data-empty]").dispatchEvent(e); return e.defaultPrevented; }""")
    assert prevented is False                                                  # the empty plan keeps the browser's own menu
    pin = ed.locator(f'[data-testid="ed-pin-{tv}"] circle').bounding_box()
    page.mouse.click(pin["x"] + pin["width"] / 2, pin["y"] + pin["height"] / 2, button="right")
    expect(menu.locator('[data-testid="ctx-open"]')).to_be_visible()
    expect(menu.locator('[data-testid="ctx-pin-auto"]')).to_be_enabled()       # its place was chosen by hand
    page.locator("#dm-ed-side-title").click()                                 # a click outside closes it
    expect(menu).to_have_count(0)

    # 14e. Levels: a "Mezzanine" merged into the upstairs from the level's menu (with Undo), a room sent to another
    # floor from the right-click menu, and deleted from the side list.
    mezz = int(re.search(r"level=(\d+)", post(j, f"/p/{pid}/levels", form={"name": "Mezzanine"})["redirect"]).group(1))
    nook = post(j, f"/p/{pid}/rooms", data={"rooms": [{"name": "Coin lecture", "level_id": mezz, "points": [[0, 600], [300, 600], [300, 800], [0, 800]]}]})["ids"][0]
    again = post(j, f"/p/{pid}/levels", form={"name": "R+1"})                 # the upstairs written otherwise: no new level
    assert f"level={lid_up}" in again["redirect"], again
    go(page, base + f"/plan?level={mezz}&edit=1")
    page.locator('[data-testid="level-menu"]').click()
    page.locator('[data-testid="level-merge"]').click()
    merge = page.locator("#dm-level-merge")
    expect(merge).to_be_visible()
    merge.locator('[data-testid="level-merge-into"]').select_option(label="Étage")
    shot(folder, "83-level-merge-desktop", page)
    with page.expect_navigation(url=re.compile(rf"level={lid_up}&edit=1$")):
        merge.locator('[data-testid="level-merge-save"]').click()
    settle(page)
    expect(page.locator(f'[data-testid="ed-side"] [data-row="{nook}"]')).to_be_visible()
    assert [lv["name"] for lv in tool(j, "list_places", {})["places"][0]["levels"]] == ["Rez-de-chaussée", "Étage"]
    with page.expect_response(lambda r: r.request.method == "POST" and "/undo/" in r.url):
        page.locator(".o-toast").filter(has_text="Étage").get_by_role("button", name="Annuler").click()
    settle(page)
    assert [lv["name"] for lv in tool(j, "list_places", {})["places"][0]["levels"]] == ["Rez-de-chaussée", "Étage", "Mezzanine"]
    post(j, f"/p/{pid}/levels/{mezz}", form={"merge_into": str(lid_up)})
    go(page, base + f"/plan?level={lid_up}&edit=1")
    page.mouse.click(*inside(nook), button="right")
    page.locator('[data-testid="ctx-level"]').click()
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(f"/r/{nook}")):
        page.locator(f'[data-testid="ctx-level-{ground}"]').click()
    expect(page.locator(f'[data-testid="ed-side"] [data-row="{nook}"]')).to_have_count(0)
    expect(ed.locator(f'polygon[data-room="{nook}"]')).to_have_count(0)
    moved = next(r for r in tool(j, "list_places", {})["places"][0]["rooms"] if r["name"] == "Coin lecture")
    assert moved["level"] == "Rez-de-chaussée", moved
    go(page, base + f"/plan?level={ground}&edit=1")
    row = page.locator(f'[data-testid="ed-side"] [data-row="{nook}"]')
    row.locator('[data-testid="side-delete"]').click()
    expect(page.locator("#o-confirm")).to_be_visible()
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith(f"/r/{nook}")):
        page.locator("#o-confirm [data-confirm-ok]").click()
    expect(row).to_have_count(0)
    assert not [r for r in tool(j, "list_places", {})["places"][0]["rooms"] if r["name"] == "Coin lecture"]

    # 15. The places, and Today: Domus's card (a deadline within 30 days).
    go(page, url + APP + "/places")
    expect(page.locator('[data-testid="place-card"]')).to_have_count(3)
    shot(folder, "22-places-desktop", page)
    go(page, url + "/today")
    expect(page.locator(f'a[href*="/apps/domus/p/{pid}/"]').first).to_be_visible()
    expect(page.locator("body")).to_contain_text("Entretien chaudière")
    shot(folder, "23-today-desktop", page)
    go(page, url + f"/apps/calendar/?view=month&d={(today + timedelta(days=12)).isoformat()}")
    expect(page.locator("body")).to_contain_text("Entretien chaudière")
    shot(folder, "24-calendar-month-desktop", page)

    # 16. Dark, desktop.
    set_theme(page, "dark")
    for name, path in (("30-plan-dark-desktop", f"/p/{pid}/plan?level={ground}&room={room['Cuisine']}"),
                       ("31-plan-editor-dark-desktop", f"/p/{pid}/plan?level={ground}&edit=1"),
                       ("32-items-dark-desktop", f"/p/{pid}/items"), ("33-item-dark-desktop", f"/p/{pid}/i/{washer}"),
                       ("34-care-dark-desktop", f"/p/{pid}/care"), ("35-papers-dark-desktop", f"/p/{pid}/papers"),
                       ("36-clothes-dark-desktop", f"/p/{home2}/clothes"), ("37-places-dark-desktop", "/places")):
        go(page, url + APP + path)
        shot(folder, name, page)
    set_theme(page, "light")

    # 17. The phone: the plan to look at (no editor), every page without sideways scrolling.
    storage = j.context.storage_state()
    for scheme, prefix in (("light", "4"), ("dark", "5")):
        set_theme(page, scheme)                                                 # the account's theme, then its cookie
        storage = j.context.storage_state()
        ctx = j.new_context(MOBILE, storage=storage, mobile=True, scheme=scheme)
        phone = ctx.new_page()
        j.watch(phone)
        pages = [("plan", f"/p/{pid}/plan?level={ground}"), ("item", f"/p/{pid}/i/{washer}"), ("care", f"/p/{pid}/care"),
                 ("places", "/places")]
        if scheme == "light":
            pages += [("plan-room", f"/p/{pid}/plan?level={ground}&room={room['Cuisine']}"), ("rooms", f"/p/{pid}/rooms"),
                      ("room", f"/r/{room['Garage']}"), ("items", f"/p/{pid}/items"), ("papers", f"/p/{pid}/papers"),
                      ("clothes", f"/p/{home2}/clothes"), ("cellar", f"/p/{cellar}/r/{shelf}"), ("search", "/search?q=guirlande"),
                      ("settings", f"/p/{pid}/settings"), ("item-add", f"/p/{pid}/items?add=1")]
        for i, (name, path) in enumerate(pages):
            if path.startswith("/r/"):
                path = f"/p/{pid}" + path
            go(phone, url + APP + path)
            if name == "plan":
                expect(phone.locator('[data-testid="plan-edit"]')).to_be_hidden()
            no_side_scroll(phone, path)
            shot(folder, f"{prefix}{chr(97 + i)}-{name}-{scheme}-phone", phone)
        go(phone, url + "/today")
        no_side_scroll(phone, "/today")
        shot(folder, f"{prefix}z-today-{scheme}-phone", phone)
        ctx.close()

    set_theme(page, "light")

    # 18. Less room: a 1260 px window with Ask AI open; the plan keeps its side column readable.
    page.set_viewport_size({"width": 1260, "height": 860})
    go(page, base + f"/plan?level={ground}")
    page.locator("[data-askai]:visible").first.click()
    expect(page.locator("#o-askai")).to_be_visible()
    page.wait_for_function("() => { const p = document.querySelector('#o-askai'); return p && p.getBoundingClientRect().width > 200; }")
    assert page.locator(".dm-plan-view").bounding_box()["width"] >= 360
    shot(folder, "60-plan-askai-1260", page)
    go(page, base + f"/i/{washer}")
    shot(folder, "61-item-askai-1260", page)
    page.locator("#o-askai [data-ask-close]").click()
    page.set_viewport_size(DESKTOP)

    assert not j.errors, j.errors
