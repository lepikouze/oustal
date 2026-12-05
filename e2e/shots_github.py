"""Screenshots for the GitHub README: a fresh Oustal with every first-party app and a made-up household ("Camille & Sam"),
seeded through the apps' public actions, captured in English at device scale 2 (desktop 1440×900, phone 390×844).

Not a test: run it by hand, then curate (downscale and compress) into docs/screenshots.

    ~/.venv/e2e/bin/python e2e/shots_github.py [raw-output-folder]      (default e2e/output/github)
    ~/.venv/e2e/bin/python e2e/shots_github.py --curate <raw-output-folder> [docs/screenshots]

Nothing reaches the internet: the feeds come from a local fixture server, the "AI" from the fake model server of the
tests (tests/fake_llm.py), with English answers written here. Every name, address, brand and number is made up.
Emojis need a colour emoji font on the machine (Noto Color Emoji in ~/.fonts, for example).
"""
from __future__ import annotations

import io
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.request
import zlib
from datetime import date, timedelta
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from playwright.sync_api import expect, sync_playwright  # noqa: E402

from fake_llm import FakeLLM  # noqa: E402
from oustal_sdk.testing import password_for  # noqa: E402

def free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


APPS = ("tasks", "notes", "calendar", "daily", "meals", "trips", "domus")
DESKTOP = {"width": 1440, "height": 900}
PHONE = {"width": 390, "height": 844}
ADMIN = {"username": "camille", "display_name": "Camille", "email": "camille@example.org", "password": password_for("camille")}
SAM = ("sam", "Sam", password_for("sam"))
TODAY = date.today()


def day(n):
    return (TODAY + timedelta(days=n)).isoformat()


# --- The made-up web: news feeds -----------------------------------------------------------------------------------------------

TECH = [
    ("repair", "New right-to-repair rules make phone batteries easy to swap again", "Makers have two years to adapt their designs."),
    ("chips", "A new generation of laptop chips doubles battery life in tests", "Independent benchmarks confirm the claims."),
    ("router", "Why your home router deserves an update this winter", "Old firmware is the most common weak spot at home."),
    ("selfhost", "Self-hosting is having a moment: five apps families actually use", "Photos, notes and recipes lead the list."),
    ("models", "Small open models now run comfortably on a mini PC", "Local assistants get faster and cheaper to run."),
    ("passkeys", "Passkeys reach most popular websites", "Passwords are slowly becoming the backup option."),
]
SCIENCE = [
    ("comet", "A bright comet will be visible to the naked eye next month", "Best seen just after sunset, looking west."),
    ("sleep", "Study: a regular bedtime matters more than total sleep", "Researchers followed 60,000 adults for seven years."),
    ("ocean", "Ocean robots map a hidden reef off the Atlantic coast", "The reef stretches for more than 80 kilometres."),
    ("models2", "Small open models now run on a mini PC, a second look", "A second angle on the same news."),
    ("bees", "Urban beekeeping helps wild bees too, survey finds", "Gardens with varied flowers make the difference."),
]
HOME = [
    ("frost", "Protect your pots before the first hard frost", "Five simple steps for terracotta and tender plants."),
    ("heat", "Heat pumps: what to check before the cold weeks", "Filters, pressure and the outdoor unit."),
    ("soup", "Ten winter soups that freeze well", "Batch cooking for busy weeknights."),
    ("compost", "Composting in a small garden, without the smell", "A beginner's guide in four steps."),
    ("bulbs", "It is not too late to plant spring bulbs", "Tulips can still go in until mid-December."),
]
WORLD = [
    ("summit", "Climate summit ends with a late-night agreement", "Commitments remain modest, observers say."),
    ("rail", "Night trains return on three European routes", "Tickets go on sale next week."),
    ("rates", "Central bank keeps rates unchanged for December", "Inflation is described as under control."),
    ("space", "A European probe lands on an asteroid", "A first for the agency."),
    ("flu", "Flu season starts earlier than expected", "Health authorities urge vaccination."),
]
FEEDS = {"/tech.xml": ("The Daily Circuit", "tech", TECH), "/science.xml": ("Open Science Weekly", "science", SCIENCE),
         "/home.xml": ("Green Thumb Journal", "home", HOME), "/world.xml": ("World Desk", "world", WORLD)}


class Feeds:
    def __init__(self):
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        feeds = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                body, ctype = feeds.answer(self.path)
                self.send_response(200 if body is not None else 404)
                self.send_header("Content-Type", ctype)
                self.end_headers()
                self.wfile.write((body or "not found").encode())
        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, path):
        if path in FEEDS:
            title, slug, items = FEEDS[path]
            now = time.time()
            out = "".join(f"<item><title>{t}</title><link>{self.url}/a/{slug}/{s}</link><pubDate>{formatdate(now - 600 - i * 2300)}</pubDate>"
                          f"<description>{d}</description></item>" for i, (s, t, d) in enumerate(items))
            return (f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>{title}</title><link>{self.url}/</link>'
                    f"{out}</channel></rss>"), "application/rss+xml"
        if path.startswith("/a/"):
            slug = path.rsplit("/", 1)[-1]
            title, desc = next(((t, d) for _, _, items in FEEDS.values() for s, t, d in items if s == slug), ("Article", ""))
            paras = "".join(f"<p>{desc} {p}</p>" for p in (
                "The story has been building for months, and the details published this week give a clearer picture.",
                "Experts interviewed for this article agree on the main points, with a few cautious reservations.",
                "What it means in practice depends on where you live and how you use the things concerned.",
                "We will follow up as more information becomes available."))
            return (f"<!doctype html><html><head><title>{title}</title></head><body><article><h1>{title}</h1>{paras}</article>"
                    "</body></html>"), "text/html; charset=utf-8"
        return None, "text/plain"

    def stop(self):
        self.server.shutdown()


# --- The made-up model: English answers ----------------------------------------------------------------------------------------

ASK_TODAY = ("Here is your weekend, Camille:\n\n"
             "- **Today** — Farmers' market at 10:00, then Léo's swimming lesson at 15:30.\n"
             "- **Tonight** — Mushroom risotto is on the menu; the shopping list already has the arborio rice.\n"
             "- **Tomorrow** — Brunch with Alex & Jordan at 11:00.\n\n"
             "Two tasks are due today: **book the boiler service** and **renew the car insurance**. "
             "Lisbon is in 20 days, and both passports are valid. ✈️")


class DemoLLM(FakeLLM):
    """The fake model server of the tests, answering in English for the screenshots."""

    @staticmethod
    def news_answer(prompt):
        heads = re.findall(r"^\[(\d+)\] ([^\n(]+)", prompt, re.M)
        if "puces" in prompt or "bullets" in prompt:
            lines = [f"- {t.strip().rstrip('.')} [{n}]" for n, t in heads[:6]]
            return {"chunks": ["\n".join(lines)]}
        titles = re.findall(r"^\[(\d+)\][^\n]*\n([^\n]+)", prompt, re.M)
        first = titles[0][1].strip().rstrip(".") if titles else "this story"
        return {"chunks": [f"SUMMARY: {first}. The article explains what changes, who is concerned and what comes next.\n"
                           "POINTS:\n- What changes, in plain words\n- Who is concerned\n- What to watch in the coming weeks"]}

    def answer(self, body):
        msgs = body.get("messages") or []
        system = next((m.get("content") or "" for m in msgs if m.get("role") == "system"), "")
        if "chat titles" in system:
            return {"chunks": ["My weekend"]}
        if "summarise the news" in system or "résumes l'actualité" in system:
            return self.news_answer(msgs[-1].get("content") or "" if msgs else "")
        first_user = next((m.get("content") or "" for m in reversed(msgs) if m.get("role") == "user"), "")
        if isinstance(first_user, str) and "weekend" in first_user.lower():
            if msgs and msgs[-1].get("role") == "tool":
                return {"chunks": [ASK_TODAY[i:i + 40] for i in range(0, len(ASK_TODAY), 40)]}
            return {"chunks": [], "tool_calls": [{"name": "calendar__list_events", "arguments": {"start": day(0), "end": day(2)}}]}
        return super().answer(body)


# --- Made-up files -------------------------------------------------------------------------------------------------------------

def food_photo(kind, size=(1200, 800)):
    """A top-down dish on a table, drawn so that the recipe box does not look empty."""
    import math
    import random
    from PIL import Image, ImageDraw, ImageFilter
    rnd = random.Random(kind)
    styles = {
        "risotto": ((92, 70, 52), (236, 222, 190), [(214, 196, 150), (120, 92, 60), (96, 128, 58)]),
        "curry": ((60, 76, 92), (244, 240, 232), [(222, 150, 50), (196, 110, 40), (96, 140, 70)]),
        "salad": ((176, 150, 120), (250, 248, 242), [(110, 160, 70), (220, 70, 60), (240, 220, 120)]),
        "pancakes": ((120, 150, 170), (248, 246, 240), [(222, 176, 110), (150, 40, 70), (90, 70, 140)]),
        "soup": ((70, 90, 70), (246, 242, 234), [(220, 130, 50), (250, 240, 220), (96, 128, 58)]),
        "tart": ((140, 110, 86), (240, 236, 228), [(214, 170, 100), (200, 60, 60), (240, 200, 120)]),
        "pasta": ((90, 60, 50), (246, 244, 238), [(236, 206, 130), (200, 60, 40), (80, 140, 60)]),
        "chili": ((50, 60, 70), (238, 232, 222), [(150, 50, 30), (120, 70, 40), (240, 220, 140)]),
    }
    table, plate, (base, a, b) = styles[kind]
    w, h = size
    im = Image.new("RGB", size, table)
    d = ImageDraw.Draw(im)
    for x in range(0, w, 60):                                   # planks
        shade = rnd.randint(-10, 10)
        d.rectangle([x, 0, x + 58, h], fill=tuple(max(0, min(255, c + shade)) for c in table))
    d.rectangle([w * 0.06, h * 0.62, w * 0.36, h * 0.98], fill=(232, 228, 218))   # a napkin
    cx, cy, r = int(w * 0.54), h // 2, int(h * 0.40)
    d.ellipse([cx - r - 10, cy - r + 6, cx + r + 18, cy + r + 22], fill=tuple(max(0, c - 40) for c in table))  # shadow
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=plate)
    d.ellipse([cx - r + 36, cy - r + 36, cx + r - 36, cy + r - 36], fill=tuple(max(0, c - 14) for c in plate))
    inner = r - 70
    d.ellipse([cx - inner, cy - inner, cx + inner, cy + inner], fill=base)
    for _ in range(140):
        ang, rad = rnd.random() * 6.283, inner * (rnd.random() ** 0.6) * 0.92
        x, y = cx + rad * math.cos(ang), cy + rad * math.sin(ang)
        s = rnd.randint(10, 30)
        col = a if rnd.random() < 0.55 else b
        col = tuple(max(0, min(255, c + rnd.randint(-18, 18))) for c in col)
        d.ellipse([x - s, y - s * 0.7, x + s, y + s * 0.7], fill=col)
    d.line([w * 0.9, h * 0.12, w * 0.93, h * 0.88], fill=(200, 200, 205), width=16)   # a fork
    im = im.filter(ImageFilter.GaussianBlur(2.2))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=88)
    return out.getvalue()


def pdf(lines):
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


# --- The server ----------------------------------------------------------------------------------------------------------------

def start_server(base: Path):
    from oustal.appsys.store import publish_local
    registry, data = base / "registry", base / "data"
    for app in APPS:
        publish_local(ROOT / "apps" / app, registry)
    port = free_port()
    official = base / "official"                    # an empty official registry: the shots never reach GitHub
    official.mkdir(exist_ok=True)
    env = {**os.environ, "OUSTAL_DATA": str(data), "OUSTAL_STORE_DIR": str(registry),
           "OUSTAL_SECRET_KEY": secrets.token_hex(32), "OUSTAL_OFFICIAL_REGISTRY": f"local:{official}",
           "OUSTAL_REMINDERS_LOOP": "0", "PYTHONPATH": str(ROOT)}
    env.pop("OUSTAL_BOOTSTRAP_ADMIN", None)
    log = open(base / "server.log", "w")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "--factory", "oustal.main:factory", "--host", "127.0.0.1",
                             "--port", str(port)], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    for _ in range(150):
        try:
            urllib.request.urlopen(url + "/health", timeout=1)
            return proc, url
        except OSError:
            time.sleep(0.1)
    proc.kill()
    raise RuntimeError((base / "server.log").read_text())


# --- Driving the pages ---------------------------------------------------------------------------------------------------------

class Demo:
    def __init__(self, browser, url, out):
        self.browser, self.url, self.out = browser, url, out
        self.ctx = self.context(DESKTOP)
        self.page = self.ctx.new_page()

    def context(self, viewport, scheme="light", phone=False, storage=None):
        return self.browser.new_context(viewport=viewport, color_scheme=scheme, locale="en-GB", is_mobile=phone,
                                        has_touch=phone, device_scale_factor=2, storage_state=storage)

    def go(self, path, page=None):
        page = page or self.page
        page.goto(self.url + path)
        page.wait_for_load_state("networkidle")
        return page

    def csrf(self, page=None):
        return (page or self.page).locator('meta[name="csrf"]').get_attribute("content")

    def tool(self, name, args):
        r = self.page.request.post(self.url + "/api/ai/tools/" + name, data=args,
                                   headers={"X-CSRF-Token": self.csrf()})
        got = r.json()
        assert "result" in got, (name, got)
        return got["result"]

    def post(self, path, data=None, form=None, multipart=None):
        headers = {"X-CSRF-Token": self.csrf(), "X-Requested-With": "fetch", "Accept": "application/json"}
        r = self.page.request.post(self.url + path, headers=headers, data=data, form=form, multipart=multipart)
        assert r.status < 400, (path, r.status, r.text()[:500])
        try:
            return r.json()
        except Exception:
            return {}

    def shot(self, name, page=None, full=False):
        page = page or self.page
        page.wait_for_load_state("networkidle")
        page.evaluate("document.querySelectorAll('.o-toast').forEach(t => t.remove())")
        page.mouse.move(1, 1)
        page.wait_for_timeout(250)
        page.screenshot(path=str(self.out / f"{name}.png"), animations="disabled", full_page=full)
        print("shot", name, flush=True)

    def theme(self, theme, page=None):
        page = page or self.page
        r = page.request.post(self.url + "/account/theme", form={"_csrf": self.csrf(page), "theme": theme},
                              headers={"X-Requested-With": "fetch"})
        assert r.ok, r.text()


def setup(demo):
    page = demo.go("/")
    for name in ("username", "display_name", "email", "password"):
        page.fill(f'input[name="{name}"]', ADMIN[name])
    page.fill('input[name="confirm"]', ADMIN["password"])
    page.click('button[type="submit"]')
    expect(page).to_have_url(re.compile(r"/today$"))
    demo.theme("light")
    r = page.request.post(demo.url + "/admin/users/create", form={
        "_csrf": demo.csrf(), "username": SAM[0], "display_name": SAM[1], "email": f"{SAM[0]}@example.org", "password": SAM[2],
        "role": "member"})
    assert r.ok
    # The local model, from Settings → Models.
    demo.go("/admin?tab=models")
    page.locator("[data-add-provider]").click()
    dlg = page.locator("#o-add-provider")
    dlg.locator('label.o-kind-tile:has(input[value="openai_compatible"])').click()
    dlg.locator("[data-addprov-name]").fill("Home server")
    dlg.locator("[data-addprov-url]").fill(demo.llm_url)
    with page.expect_response(lambda r: r.url.endswith("/admin/providers") and r.request.method == "POST"):
        dlg.locator("[data-addprov-submit]").click()
    page.wait_for_load_state("networkidle")
    # Every app from the store, on Camille's page and pinned in the sidebar.
    for app in APPS:
        demo.go("/apps/store")
        card = page.locator(f'article[data-app="{app}"]')
        b = card.locator('[data-action="install"]')
        if b.count():
            b.click()
            page.wait_for_load_state("networkidle")
        demo.go("/apps/store")
        b = page.locator(f'article[data-app="{app}"] form[action="/my-apps/{app}/add"] button')
        if b.count():
            b.click()
            page.wait_for_load_state("networkidle")
    for app in APPS:
        demo.post(f"/my-apps/{app}/pin", form={"pinned": "1"})


# --- The household's data ------------------------------------------------------------------------------------------------------

def seed_calendar(demo):
    demo.go("/apps/calendar/")                                   # the default calendar
    weekday = TODAY.weekday()
    monday = TODAY - timedelta(days=weekday)

    def at(offset, hm):
        return f"{(monday + timedelta(days=offset)).isoformat()}T{hm}"
    events = [
        ("Team planning", at(0, "09:30"), at(0, "11:00"), "Office"),
        ("Dentist — Sam", at(0, "17:00"), at(0, "17:45"), "Riverside Dental"),
        ("Yoga", at(1, "12:15"), at(1, "13:00"), "Studio Lumen"),
        ("Parents' evening", at(1, "18:30"), at(1, "19:30"), "Willow Primary School"),
        ("Lunch with Priya", at(2, "12:30"), at(2, "13:45"), "Café des Arts"),
        ("Plumber visit", at(2, "08:00"), at(2, "09:00"), "Home"),
        ("Yoga", at(3, "12:15"), at(3, "13:00"), "Studio Lumen"),
        ("Book club", at(3, "20:00"), at(3, "21:30"), "Library"),
        ("Car service", at(4, "08:30"), at(4, "10:00"), "Garage Martin & Fils"),
        ("Movie night", at(4, "20:30"), at(4, "22:30"), "Home"),
        ("Farmers' market", at(5, "10:00"), at(5, "11:30"), "Market square"),
        ("Swimming lesson — Léo", at(5, "15:30"), at(5, "16:30"), "Aquatic centre"),
        ("Brunch with Alex & Jordan", at(6, "11:00"), at(6, "13:30"), "Their place"),
        ("Call grandma", at(6, "18:00"), at(6, "18:30"), ""),
    ]
    events += [
        ("Team planning", at(7, "09:30"), at(7, "11:00"), "Office"),
        ("Yoga", at(8, "12:15"), at(8, "13:00"), "Studio Lumen"),
        ("Léo's school play", at(9, "18:00"), at(9, "19:30"), "Willow Primary School"),
        ("Dinner at the Hendersons'", at(11, "19:30"), at(11, "23:00"), ""),
        ("Swimming lesson — Léo", at(12, "15:30"), at(12, "16:30"), "Aquatic centre"),
        ("Christmas market", at(13, "15:00"), at(13, "18:00"), "Old town"),
        ("Yoga", at(15, "12:15"), at(15, "13:00"), "Studio Lumen"),
        ("Haircut", at(16, "17:30"), at(16, "18:15"), "Salon Bel Air"),
        ("Office party", at(18, "19:00"), at(18, "23:00"), "Office"),
        ("Grandma arrives", at(19, "14:00"), at(19, "15:00"), "Train station"),
        ("Christmas dinner", at(23, "19:00"), at(23, "23:30"), "Home"),
        ("Yoga", at(-6, "12:15"), at(-6, "13:00"), "Studio Lumen"),
        ("Book club", at(-4, "20:00"), at(-4, "21:30"), "Library"),
    ]
    for title, start, end, where in events:
        demo.tool("calendar__create_event", {"title": title, "start": start, "end": end, "location": where})
    demo.tool("calendar__create_event", {"title": "Winter holidays start", "start": (monday + timedelta(days=14)).isoformat(),
                                         "all_day": True})


def seed_tasks(demo):
    demo.tool("tasks__add_tasks", {"tasks": [
        {"title": "Book the boiler service", "due": day(0), "priority": 1, "tags": ["home"]},
        {"title": "Renew the car insurance", "due": day(0), "time": "18:00", "tags": ["admin"]},
        {"title": "Return the library books", "due": day(-1), "tags": ["errands"]},
        {"title": "Buy a birthday present for Léo", "due": day(3), "priority": 2, "steps": ["Ask about the Lego set", "Order online", "Wrap it"]},
        {"title": "Water the plants", "due": day(0), "repeat": {"freq": "weekly", "interval": 1}, "tags": ["home"]},
        {"title": "Send the school photo form", "due": day(1), "tags": ["school"]},
        {"title": "Check the passports for Lisbon", "due": day(6), "tags": ["travel"]},
        {"title": "Fix the bathroom tap", "tags": ["home"]},
        {"title": "Plan the Christmas menu", "due": day(10)},
        {"title": "Pick up the dry cleaning", "due": day(0), "time": "11:30", "tags": ["errands"]},
        {"title": "Call the bank about the savings account", "due": day(0), "tags": ["admin"]},
        {"title": "Order the Christmas tree", "due": day(2), "tags": ["home"]},
        {"title": "Pay the swimming club fees", "due": day(4), "tags": ["school"]},
    ]})
    done = demo.tool("tasks__find_tasks", {"query": "library"})
    ids = [t["id"] for t in (done.get("tasks") if isinstance(done, dict) else done) or []][:1]
    if ids:
        demo.tool("tasks__complete_tasks", {"ids": ids})


def seed_notes(demo):
    demo.tool("notes__create_note", {"title": "Gift ideas", "items": ["Board game for the Hendersons", "Scarf for Mum", "Plant for Priya",
                                                                       "Concert tickets for Sam"], "color": "blossom", "pinned": True})
    demo.tool("notes__create_note", {"title": "Wi-Fi for guests", "text": "Network: TilleulsGuest\nPassword is on the fridge 🙂",
                                     "color": "mint", "pinned": True})
    demo.tool("notes__create_note", {"title": "Books to read", "items": ["The Overstory", "Piranesi", "Braiding Sweetgrass",
                                                                         "A Psalm for the Wild-Built"], "color": "sand"})
    demo.tool("notes__create_note", {"title": "Garden plan 🌱", "text": "Tomatoes along the south wall, basil in pots.\n"
                                     "Try dwarf beans this year. Compost ready in March.", "color": "sage", "tags": ["garden"]})
    demo.tool("notes__create_note", {"title": "Paint colours", "text": "Living room: Linen White (matt)\nHall: Sage Mist\n"
                                     "Léo's room: Soft Sky — 2 tins", "color": "fog", "tags": ["home"]})
    demo.tool("notes__create_note", {"title": "Weekend ideas", "items": ["Forest walk + picnic", "Science museum", "Bake bread",
                                                                         "Bike ride to the lake"], "color": "peach"})
    demo.tool("notes__create_note", {"title": "Babysitter", "text": "Emma — available Tuesdays and Fridays after 6 pm.\n"
                                     "Bedtime 8:30, story first.", "color": "dusk"})
    demo.tool("notes__create_note", {"title": "Car", "text": "Next service at 60,000 km.\nTyres changed in October.", "color": "storm"})


RECIPES = [
    ("Mushroom risotto", "risotto", "Creamy, earthy and ready in half an hour.", 4, 10, 25,
     "300 g of arborio rice\n400 g mushrooms, sliced\n1 onion, chopped\n1 l of vegetable stock\n50 g of parmesan\n30 g of butter\n10 cl of dry white wine",
     "Soften the onion in the butter.\nAdd the rice and stir for two minutes, then the wine.\nAdd the stock a ladle at a time, stirring.\n"
     "Brown the mushrooms in a separate pan.\nFold in the mushrooms and the parmesan, rest two minutes and serve.", "Weeknight"),
    ("Chickpea and spinach curry", "curry", "A quick, mild curry the whole family likes.", 4, 10, 20,
     "2 tins chickpeas\n200 g of fresh spinach\n1 tin coconut milk\n1 onion, chopped\n2 cloves garlic, minced\n2 tbsp curry paste\n1 lime, halved",
     "Fry the onion and garlic.\nStir in the curry paste for a minute.\nAdd the chickpeas and coconut milk, simmer 15 minutes.\n"
     "Wilt the spinach, squeeze the lime and serve with rice.", "Vegetarian"),
    ("Summer salad bowl", "salad", "Crunchy, fresh and colourful.", 2, 15, 0,
     "1 cucumber, diced\n250 g of cherry tomatoes\n150 g of feta\n1 handful olives\n2 tbsp olive oil\n1 lemon, juiced and zested",
     "Chop the vegetables.\nCrumble the feta over.\nDress with oil and lemon.", "Vegetarian"),
    ("Sunday pancakes", "pancakes", "Fluffy pancakes with berries.", 4, 10, 20,
     "250 g of flour\n2 large eggs\n30 cl of milk\n1 tbsp sugar\n1 tsp baking powder\n150 g of fresh berries",
     "Whisk the dry ingredients.\nAdd the eggs and milk.\nCook small rounds in a hot pan.\nServe with the berries.", "Brunch"),
    ("Butternut squash soup", "soup", "Velvety and warming.", 4, 15, 30,
     "1 large butternut squash\n1 onion, chopped\n1 l of vegetable stock\n10 cl of cream\n1 pinch ground nutmeg",
     "Peel and dice the squash.\nCook with the onion in the stock for 25 minutes.\nBlend with the cream and nutmeg.", "Weeknight"),
    ("Tomato and goat cheese tart", "tart", "A crisp tart for lunch.", 6, 20, 35,
     "1 sheet of puff pastry\n4 medium tomatoes, sliced\n150 g of goat cheese\n2 tbsp mustard\n1 sprig thyme",
     "Spread the mustard on the pastry.\nLay the tomatoes and the cheese.\nBake 35 minutes at 200 °C.", "Vegetarian"),
    ("Pasta with pesto and peas", "pasta", "Ten minutes, one pan.", 4, 5, 10,
     "400 g of pasta\n150 g of frozen peas\n4 tbsp pesto\n50 g of parmesan",
     "Cook the pasta, add the peas for the last two minutes.\nDrain and stir in the pesto and parmesan.", "Weeknight"),
    ("Three-bean chili", "chili", "Batch-cook friendly.", 6, 15, 45,
     "1 tin kidney beans\n1 tin black beans\n1 tin borlotti beans\n2 tins chopped tomatoes\n1 onion, diced\n1 red pepper, diced\n2 tsp ground cumin",
     "Soften the onion and pepper.\nAdd the spices, tomatoes and beans.\nSimmer 40 minutes.", "Batch cooking"),
]


def seed_meals(demo):
    demo.go("/apps/meals/")
    ids = {}
    for title, kind, desc, serv, prep, cook, ings, steps, tag in RECIPES:
        r = demo.page.request.post(demo.url + "/apps/meals/new", headers={"X-CSRF-Token": demo.csrf()}, multipart={
            "_csrf": demo.csrf(), "title": title, "description": desc, "servings": str(serv), "prep_min": str(prep),
            "cook_min": str(cook) if cook else "", "ingredients": ings, "steps": steps, "new_tag": tag,
            "photo": {"name": f"{kind}.jpg", "mimeType": "image/jpeg", "buffer": food_photo(kind)}}, max_redirects=0)
        assert r.status < 400, r.text()[:300]
        found = demo.tool("meals__find_recipes", {"query": title})
        lst = found.get("recipes") if isinstance(found, dict) else found
        ids[title] = lst[0]["id"]
    monday = TODAY - timedelta(days=TODAY.weekday())
    nxt = monday + timedelta(days=7)
    week = ["Butternut squash soup", "Chickpea and spinach curry", "Pasta with pesto and peas", "Three-bean chili",
            "Tomato and goat cheese tart", "Mushroom risotto", "Summer salad bowl"]
    entries = [{"date": TODAY.isoformat(), "slot": "dinner", "recipe_id": ids["Mushroom risotto"]},
               {"date": day(1), "slot": "lunch", "recipe_id": ids["Sunday pancakes"]},
               {"date": day(1), "slot": "dinner", "recipe_id": ids["Butternut squash soup"]}]
    entries += [{"date": (nxt + timedelta(days=i)).isoformat(), "slot": "dinner", "recipe_id": ids[t]} for i, t in enumerate(week)]
    entries += [{"date": (nxt + timedelta(days=6)).isoformat(), "slot": "lunch", "recipe_id": ids["Sunday pancakes"]},
                {"date": (nxt + timedelta(days=5)).isoformat(), "slot": "lunch", "recipe_id": ids["Summer salad bowl"]},
                {"date": (nxt + timedelta(days=2)).isoformat(), "slot": "lunch", "recipe_id": ids["Three-bean chili"]}]
    demo.tool("meals__fill_week", {"entries": entries})
    demo.tool("meals__add_to_shopping_list", {"recipe_id": ids["Mushroom risotto"], "servings": 4})
    demo.tool("meals__add_to_shopping_list", {"recipe_id": ids["Sunday pancakes"], "servings": 4})
    demo.tool("meals__add_to_shopping_list", {"items": ["Coffee beans", "Dish soap", "Apples"]})
    return ids


def seed_daily(demo, feeds):
    page = demo.go("/apps/daily/profile")
    for name, kw in (("Tech", "open models, self-hosting"), ("Science", "comet"), ("Home & garden", "frost, soup"), ("World", "")):
        form = page.locator("form.dl-topic-new")
        form.locator('input[name="name"]').fill(name)
        form.locator('input[name="keywords"]').fill(kw)
        with page.expect_navigation():
            form.locator('button[type="submit"]').click()
    demo.go("/apps/daily/sources")
    for url, topic in (("/tech.xml", "Tech"), ("/science.xml", "Science"), ("/home.xml", "Home & garden"), ("/world.xml", "World")):
        form = page.locator("form[data-add-source]")
        form.locator('input[name="url"]').fill(feeds.url + url)
        form.locator('select[name="topic_id"]').select_option(label=topic)
        with page.expect_navigation():
            form.locator('button[type="submit"]').click()
    demo.go("/apps/daily/")
    with page.expect_navigation(timeout=240000):
        with page.expect_response(lambda r: r.url.endswith("/apps/daily/refresh") and r.request.method == "POST"):
            page.locator(".o-appbar-primary").click()
    page.wait_for_load_state("networkidle")


def seed_trips(demo):
    start = TODAY + timedelta(days=20)
    d = [(start + timedelta(days=i)).isoformat() for i in range(5)]
    trip = demo.tool("trips__create_trip", {"title": "Lisbon", "start": d[0], "end": d[4], "destinations": ["Lisbon"],
                                            "travellers": ["Sam"], "currency": "EUR", "emoji": "🇵🇹"})
    tid = str(trip["created"]["id"])
    demo.tool("trips__add_bookings", {"trip": tid, "bookings": [
        {"type": "flight", "title": "Paris → Lisbon", "provider": "Example Air", "number": "EX 437", "from_code": "ORY", "to_code": "LIS",
         "start": f"{d[0]}T09:05", "end": f"{d[0]}T10:35", "cost": 360, "currency": "EUR", "paid": True, "confirmation": "QX7K2M"},
        {"type": "stay", "title": "Casa do Limoeiro", "address": "Rua das Flores, Lisbon", "start": f"{d[0]}T15:00",
         "end": f"{d[4]}T11:00", "cost": 520, "currency": "EUR", "paid": True},
        {"type": "flight", "title": "Lisbon → Paris", "provider": "Example Air", "number": "EX 438", "from_code": "LIS", "to_code": "ORY",
         "start": f"{d[4]}T17:20", "end": f"{d[4]}T20:45", "currency": "EUR"},
    ]})
    demo.tool("trips__plan_days", {"trip": tid, "days": [
        {"date": d[0], "theme": "Arrival and Baixa", "items": [
            {"title": "Walk down Rua Augusta to the river", "time": "16:30", "duration_min": 90, "type": "activity", "area": "Baixa",
             "travel_after": "10 min on foot", "priority": "want"},
            {"title": "Dinner at a tasca", "time": "20:00", "duration_min": 90, "type": "food", "area": "Chiado", "cost": 45}]},
        {"date": d[1], "theme": "Belém", "items": [
            {"title": "Jerónimos Monastery", "time": "10:00", "duration_min": 120, "type": "activity", "area": "Belém", "cost": 24,
             "book_ahead": True, "priority": "must", "status": "booked", "hours": "10:00–18:00", "travel_after": "5 min on foot"},
            {"title": "Custard tarts by the garden", "time": "12:15", "duration_min": 30, "type": "food", "area": "Belém", "cost": 8,
             "travel_after": "15 min on foot"},
            {"title": "Belém Tower", "time": "13:00", "duration_min": 60, "type": "activity", "area": "Belém", "priority": "want",
             "travel_after": "Tram 15, 25 min"},
            {"title": "Sunset at a miradouro", "time": "17:30", "duration_min": 60, "type": "activity", "area": "Graça", "priority": "maybe"},
            {"title": "Fado dinner", "time": "20:30", "duration_min": 150, "type": "food", "area": "Alfama", "cost": 80,
             "book_ahead": True, "status": "planned"}]},
        {"date": d[2], "theme": "Alfama and the castle", "items": [
            {"title": "Tram 28 to the castle", "time": "09:30", "duration_min": 40, "type": "transport", "area": "Alfama"},
            {"title": "São Jorge Castle", "time": "10:15", "duration_min": 120, "type": "activity", "area": "Alfama", "cost": 30}]},
        {"date": d[3], "theme": "Day trip to Sintra", "items": [
            {"title": "Train to Sintra", "time": "09:10", "duration_min": 40, "type": "transport", "cost": 10},
            {"title": "Pena Palace", "time": "10:30", "duration_min": 180, "type": "activity", "cost": 40, "book_ahead": True}]},
    ]})
    demo.tool("trips__add_ideas", {"trip": tid, "ideas": [{"title": "LX Factory market", "type": "activity", "area": "Alcântara"},
                                                         {"title": "Oceanarium", "type": "activity", "area": "Parque das Nações"}]})
    demo.tool("trips__add_packing", {"trip": tid, "template": "city"})
    demo.tool("trips__add_expenses", {"trip": tid, "expenses": [
        {"label": "Flights", "amount": 360, "category": "flights", "paid_by": "me"},
        {"label": "Casa do Limoeiro", "amount": 520, "category": "stays", "paid_by": "Sam"}]})
    return tid, d


def seed_domus(demo):
    place = demo.tool("domus__create_place", {"name": "Linden House", "kind": "house", "address": "12 Linden Lane, Exampleton"})
    pid = place["id"]
    lv = next(p for p in demo.tool("domus__list_places", {})["places"] if p["id"] == pid)["levels"][0]["id"]
    base = f"/apps/domus/p/{pid}"
    shapes = {
        "Living room": [[0, 0], [600, 0], [600, 450], [0, 450]],
        "Kitchen": [[600, 0], [950, 0], [950, 450], [800, 450], [800, 250], [600, 250]],
        "Hall": [[600, 250], [800, 250], [800, 450], [600, 450]],
        "Bathroom": [[950, 0], [1200, 0], [1200, 250], [950, 250]],
        "WC": [[950, 250], [1050, 250], [1050, 450], [950, 450]],
        "Laundry": [[1050, 250], [1200, 250], [1200, 450], [1050, 450]],
        "Garage": [[0, 450], [500, 450], [500, 800], [0, 800]],
        "Office": [[500, 450], [800, 450], [800, 800], [500, 800]],
        "Terrace": [[800, 450], [1200, 450], [1200, 800], [800, 800]],
    }
    demo.go(base + f"/plan?level={lv}")
    demo.post(base + "/rooms", data={"rooms": [{"name": n, "level_id": lv, "points": pts} for n, pts in shapes.items()]})
    demo.tool("domus__add_items", {"place": str(pid), "items": [
        {"name": "Washing machine", "category": "appliances", "room": "Laundry", "brand": "Fictiwash", "model": "FW-8", "serial": "FW8-20431",
         "bought_on": day(-712), "bought_at": "Electro Example", "price_eur": 499, "warranty_end": day(18)},
        {"name": "Gas boiler", "category": "heating", "room": "Laundry", "brand": "Thermexample", "model": "TX 24", "bought_on": "2019-10-02"},
        {"name": "Corner sofa", "category": "furniture", "room": "Living room", "price_eur": 1290, "bought_on": "2022-05-21"},
        {"name": "Television", "category": "media", "room": "Living room", "brand": "Visionex", "model": "VX-55", "price_eur": 799,
         "bought_on": "2024-11-29", "warranty_months": 24},
        {"name": "Record player", "category": "media", "room": "Living room", "brand": "Spinwell"},
        {"name": "Cordless drill", "category": "tools", "room": "Garage", "spot": "Workbench", "brand": "Toolio"},
        {"name": "Lawn mower", "category": "garden", "room": "Garage", "brand": "Grassly", "state": "broken"},
        {"name": "Road bike", "category": "sport", "room": "Garage", "spot": "Bike rack"},
        {"name": "Internet box", "category": "computing", "room": "Office"},
        {"name": "Printer", "category": "computing", "room": "Office", "brand": "Inkly"},
        {"name": "Dishwasher", "category": "appliances", "room": "Kitchen", "brand": "Fictiwash", "bought_on": "2023-02-10", "warranty_months": 36},
        {"name": "Oven", "category": "appliances", "room": "Kitchen", "brand": "Cookwell"},
        {"name": "Towel radiator", "category": "heating", "room": "Bathroom"},
        {"name": "Garden table", "category": "furniture", "room": "Terrace"},
        {"name": "Barbecue", "category": "garden", "room": "Terrace", "brand": "Grillo"},
    ]})
    # The fridge with its invoice: what "Read an invoice" would fill in.
    demo.tool("domus__add_items", {"place": str(pid), "items": [
        {"name": "Fridge-freezer", "category": "appliances", "room": "Kitchen", "brand": "Frigexample", "model": "FX-300",
         "serial": "FX300-778812", "bought_on": "2025-03-14", "bought_at": "Electro Example", "price_eur": 649, "warranty_months": 24,
         "notes": "Door seal replaced under warranty in September."}]})
    fridge = next(f["id"] for f in demo.tool("domus__find", {"query": "fridge"})["found"] if f["kind"] == "item")
    demo.post(base + "/papers", multipart={"attach": f"i{fridge}", "kind": "invoice", "title": "Fridge invoice", "doc_date": "2025-03-14",
                                           "paper": {"name": "invoice-fridge.pdf", "mimeType": "application/pdf",
                                                     "buffer": pdf(["ELECTRO EXAMPLE", "INVOICE 2025-0412", "Fridge-freezer Frigexample FX-300",
                                                                    "Serial FX300-778812", "Warranty 24 months", "Total 649.00 EUR"])}})
    demo.post(base + "/papers", multipart={"attach": f"i{fridge}", "kind": "manual", "title": "FX-300 user manual",
                                           "paper": {"name": "manual-fx300.pdf", "mimeType": "application/pdf",
                                                     "buffer": pdf(["Frigexample FX-300", "User manual", "1. Installation", "2. Settings"])}})
    demo.tool("domus__add_upkeep", {"place": str(pid), "templates": ["smoke"], "upkeep": [
        {"title": "Boiler service", "every_months": 12, "item": "Gas boiler", "required": True, "next_due": day(12)},
        {"title": "Clean the ventilation", "every_months": 6, "room": "Bathroom", "next_due": day(-3)},
        {"title": "Defrost the freezer", "every_months": 12, "item": "Fridge-freezer", "next_due": day(40)}]})
    return pid, lv, fridge


# --- The pictures --------------------------------------------------------------------------------------------------------------

def ask(page, text):
    page.locator("[data-askai]:visible").first.click()
    panel = page.locator("#o-askai")
    expect(panel).to_be_visible()
    box = panel.locator("[data-input]")
    box.fill(text)
    box.press("Enter")
    expect(panel.locator(".o-msg--ai").last).to_contain_text("Lisbon", timeout=20000)
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(600)


def open_story(demo):
    page = demo.go("/apps/daily/")
    row = page.locator("article.dl-row").first
    with page.expect_response(lambda r: "panel=1" in r.url):
        row.locator(".dl-row-main").click()
    expect(page.locator("#dl-reader .dl-rd")).to_be_visible()
    page.wait_for_load_state("networkidle")


def capture(demo, tid, d, pid, lv, fridge):
    page = demo.page
    demo.go("/today")
    demo.shot("today")
    demo.go("/apps/store")
    demo.shot("store")
    demo.go("/apps/tasks/")
    demo.shot("tasks")
    demo.go("/apps/tasks/upcoming")
    demo.shot("tasks-upcoming")
    demo.go("/apps/notes/")
    demo.shot("notes")
    demo.go(f"/apps/calendar/?view=week&d={TODAY.isoformat()}")
    demo.shot("calendar-week")
    demo.go(f"/apps/calendar/?view=month&d={TODAY.isoformat()}")
    demo.shot("calendar-month")
    open_story(demo)
    demo.shot("daily")
    nxt = (TODAY - timedelta(days=TODAY.weekday()) + timedelta(days=7)).isoformat()
    demo.go(f"/apps/meals/plan?w={nxt}")
    demo.shot("meals-week")
    demo.go("/apps/meals/")
    demo.shot("meals-recipes")
    rid = demo.tool("meals__find_recipes", {"query": "risotto"})
    rid = (rid.get("recipes") if isinstance(rid, dict) else rid)[0]["id"]
    demo.go(f"/apps/meals/r/{rid}")
    demo.shot("meals-recipe")
    demo.go("/apps/meals/shopping")
    demo.shot("meals-shopping")
    demo.go(f"/apps/trips/t/{tid}/plan?d={d[1]}")
    demo.shot("trips-day")
    demo.go(f"/apps/domus/p/{pid}/plan?level={lv}")
    demo.shot("domus-plan")
    demo.go(f"/apps/domus/p/{pid}/i/{fridge}")
    demo.shot("domus-item")
    demo.go(f"/apps/domus/p/{pid}/care")
    demo.shot("domus-care")

    # Ask AI beside Today.
    demo.go("/today")
    ask(page, "What does our weekend look like?")
    demo.shot("today-askai")

    # Dark.
    demo.go("/today")
    close = page.locator("#o-askai [data-ask-close]")
    if close.is_visible():
        close.click()
    demo.theme("dark")
    for name, path in (("today-dark", "/today"), ("calendar-week-dark", f"/apps/calendar/?view=week&d={TODAY.isoformat()}"),
                       ("domus-plan-dark", f"/apps/domus/p/{pid}/plan?level={lv}"), ("meals-week-dark", f"/apps/meals/plan?w={nxt}"),
                       ("daily-dark", "/apps/daily/"), ("trips-day-dark", f"/apps/trips/t/{tid}/plan?d={d[1]}")):
        demo.go(path)
        if name == "daily-dark":
            open_story(demo)
        demo.shot(name)
    demo.theme("light")

    # Phone.
    storage = demo.ctx.storage_state()
    for scheme in ("light", "dark"):
        ctx = demo.context(PHONE, scheme=scheme, phone=True, storage=storage)
        phone = ctx.new_page()
        if scheme == "dark":
            demo.go("/today", phone)
            demo.theme("dark", phone)
        pages = (("today", "/today"), ("meals-recipe", f"/apps/meals/r/{rid}"), ("trips-day", f"/apps/trips/t/{tid}/plan?d={d[1]}"),
                 ("notes", "/apps/notes/"))
        for name, path in pages if scheme == "light" else pages[:3]:
            demo.go(path, phone)
            demo.shot(f"phone-{name}-{scheme}", phone)
        if scheme == "dark":
            demo.theme("light", phone)
        ctx.close()


CURATED = {                                       # name in docs/screenshots: raw capture
    "today": "today", "ask-ai": "today-askai", "store": "store", "tasks": "tasks-upcoming", "notes": "notes",
    "calendar": "calendar-week", "daily-dark": "daily-dark", "meals-week": "meals-week", "meals-recipe": "meals-recipe",
    "trips": "trips-day", "trips-dark": "trips-day-dark", "domus-plan": "domus-plan", "domus-item": "domus-item",
}
PHONES = ("phone-today-light", "phone-meals-recipe-light", "phone-trips-day-dark")


def curate(raw: Path, dest: Path):
    """The README's pictures: desktop captures at 1920×1200 (two thirds of the capture: crisp on a
    high-density screen at the width GitHub shows), three phones side by side, as WebP."""
    from PIL import Image, ImageDraw
    dest.mkdir(parents=True, exist_ok=True)
    for name, src in CURATED.items():
        im = Image.open(raw / f"{src}.png").convert("RGB")
        im = im.resize((im.width * 2 // 3, im.height * 2 // 3), Image.LANCZOS)
        im.save(dest / f"{name}.webp", "WEBP", quality=90, method=6)
    phones = [Image.open(raw / f"{n}.png").convert("RGB") for n in PHONES]
    w, h = phones[0].width * 2 // 3, phones[0].height * 2 // 3
    gap, radius = 48, 44
    sheet = Image.new("RGBA", (3 * w + 2 * gap, h), (0, 0, 0, 0))
    for i, im in enumerate(phones):
        im = im.resize((w, h), Image.LANCZOS)
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius, fill=255)
        sheet.paste(im, (i * (w + gap), 0), mask)
    sheet.save(dest / "phones.webp", "WEBP", quality=90, method=6)


def main():
    if len(sys.argv) > 2 and sys.argv[1] == "--curate":            # e2e/shots_github.py --curate <raw> [dest]
        curate(Path(sys.argv[2]), Path(sys.argv[3]) if len(sys.argv) > 3 else ROOT / "docs" / "screenshots")
        return
    out = Path(sys.argv[1] if len(sys.argv) > 1 else HERE / "output" / "github")
    out.mkdir(parents=True, exist_ok=True)
    import tempfile
    base = Path(tempfile.mkdtemp(prefix="oustal-github-"))
    llm, feeds = DemoLLM().start(), Feeds()
    proc, url = start_server(base)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            demo = Demo(browser, url, out)
            demo.llm_url = llm.url
            setup(demo)
            seed_calendar(demo)
            seed_tasks(demo)
            seed_notes(demo)
            seed_meals(demo)
            tid, d = seed_trips(demo)
            pid, lv, fridge = seed_domus(demo)
            seed_daily(demo, feeds)
            capture(demo, tid, d, pid, lv, fridge)
            browser.close()
    finally:
        proc.terminate()
        proc.wait(10)
        feeds.stop()
        llm.stop()
        print("server log:", base / "server.log")


if __name__ == "__main__":
    main()
