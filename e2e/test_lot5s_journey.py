"""Lot 5.1 in a real browser, on its own server started like a fresh image: the first-party apps shipped with it
(OUSTAL_BUNDLED_DIR), PUBLIC_URL set, a short background loop. A fresh install shows Tasks, Notes and Calendar; the
public address is read-only; the administrator adds a fake OpenAI-compatible provider (OpenRouter type) and a fake
Anthropic provider, selects models, sets the defaults, and chats with a model of each; a list and a note shared
read-only cannot be changed by Maya; a note reminder lands in the inbox; an image is pasted into a note; the connected
calendar account shows on the account page. Screenshots light/dark, desktop 1440×900 and mobile 390×844, in
$E2E_SHOTS/lot5-1. Every wait is on a response or an element, never a fixed delay.
"""
from __future__ import annotations

import base64
import os
import re
import struct
import subprocess
import sys
import time
import urllib.request
import zlib
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from playwright.sync_api import expect

from conftest import free_port
from test_journey import DESKTOP, MOBILE, Journey
from test_lot2_journey import create_user, login_as
from test_lot3_journey import set_theme
from test_lot4_journey import dav
from oustal_sdk.testing import password_for

ROOT = Path(__file__).resolve().parent.parent
ADMIN = {"username": "louis", "display_name": "Louis", "email": "louis@example.org", "password": password_for("louis")}
MAYA = ("maya", "Maya", password_for("maya"))


@pytest.fixture(scope="module")
def fresh(tmp_path_factory):
    """A server started like the image on a fresh volume: bundled apps, PUBLIC_URL, no registry, a 3 s loop."""
    from oustal.appsys.store import publish_local
    base = tmp_path_factory.mktemp("oustal-e2e-51")
    bundled, data = base / "bundled", base / "data"
    for app in ("tasks", "notes", "calendar"):
        publish_local(ROOT / "apps" / app, bundled)
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    env = {**os.environ, "OUSTAL_DATA": str(data), "OUSTAL_BUNDLED_DIR": str(bundled), "PUBLIC_URL": url,
           "OUSTAL_REMINDERS_LOOP": "1", "OUSTAL_LOOP_SECONDS": "3", "PYTHONPATH": str(ROOT)}
    for name in ("OUSTAL_BOOTSTRAP_ADMIN", "OUSTAL_STORE_DIR", "OUSTAL_STORE_URL"):
        env.pop(name, None)
    log = open(base / "server.log", "w")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "--factory", "oustal.main:factory", "--host", "127.0.0.1",
                             "--port", str(port)], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    for _ in range(150):
        try:
            urllib.request.urlopen(url + "/health", timeout=1)
            break
        except OSError:
            time.sleep(0.1)
    else:
        proc.kill()
        raise RuntimeError("the server did not start: " + (base / "server.log").read_text())
    yield {"url": url, "data": data, "log": base / "server.log"}
    proc.terminate()
    proc.wait(10)
    log.close()


@pytest.fixture(scope="module")
def openrouter_fake():
    sys.path.insert(0, str(ROOT / "tests"))
    from fake_llm import FakeLLM
    fake = FakeLLM(token="sk-or-e2e-key-0001").start()
    yield fake
    fake.stop()


@pytest.fixture(scope="module")
def anthropic_fake():
    sys.path.insert(0, str(ROOT / "tests"))
    from fake_llm import FakeLLM
    fake = FakeLLM(protocol="anthropic", token="sk-ant-e2e-key-0002").start()
    yield fake
    fake.stop()


def settle(page):
    page.wait_for_load_state("networkidle")


def shot(folder, name, page, full=False):
    settle(page)
    page.screenshot(path=str(folder / f"{name}.png"), animations="disabled", full_page=full)


def themed(page, folder, name, before=None, full=False):
    for theme in ("light", "dark"):
        set_theme(page, theme)
        page.reload()
        settle(page)
        if before:
            before()
        shot(folder, f"{name}-{theme}-desktop", page, full=full)
    set_theme(page, "light")


def picture():
    """A 96×64 PNG (a warm gradient)."""
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    rows = b"".join(b"\x00" + b"".join(bytes((217, 119 + y, 87 + x // 2)) for x in range(96)) for y in range(64))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 96, 64, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def add_provider(page, kind, name, url, key):
    page.locator("[data-add-provider]").first.click()
    dlg = page.locator("#o-add-provider")
    expect(dlg).to_be_visible()
    dlg.locator(f'label.o-kind-tile:has(input[value="{kind}"])').click()
    dlg.locator("[data-addprov-name]").fill(name)
    dlg.locator("[data-addprov-key]").fill(key)
    dlg.locator("[data-addprov-url]").fill(url)
    with page.expect_response(lambda r: r.url.endswith("/admin/providers") and r.request.method == "POST"):
        dlg.locator("[data-addprov-submit]").click()
    settle(page)
    return page.locator(".o-prov-card", has_text=name)


def pick_model(page, group, text):
    page.locator("[data-model-btn]").click()
    menu = page.locator("#o-model-menu")
    expect(menu.locator(f'[data-model-group="{group}"]')).to_be_visible()
    menu.locator(f'[data-model-text="{text}"]').click()
    expect(page.locator("[data-model-label]")).to_have_text(text)


def chat_send(page, text):
    box = page.locator("#o-chat [data-input]")
    box.fill(text)
    with page.expect_response(lambda r: r.url.endswith("/api/chat/send")) as sent:
        box.press("Enter")
    assert sent.value.ok, sent.value.text()
    expect(page.locator("#o-chat [data-stop]")).to_be_hidden(timeout=20000)
    return page.locator("#o-chat .o-msg--ai").last


def open_note(page, url, note_id):
    page.goto(url + f"/apps/notes/n/{note_id}")
    note = page.locator("#nt-note")
    expect(note.locator("[data-editor]")).to_be_visible()
    return note


def test_lot51_journey(browser, fresh, shots, openrouter_fake, anthropic_fake, caldav_server):
    folder = shots / "lot5-1"
    folder.mkdir(parents=True, exist_ok=True)
    j = Journey(browser, fresh, folder)
    page = j.page

    # 1. A fresh install: the setup page, then Tasks, Notes and Calendar are already installed and on the admin's page.
    j.go("/")
    expect(page).to_have_url(re.compile(r"/setup$"))
    for name in ("username", "display_name", "email", "password"):
        page.fill(f'input[name="{name}"]', ADMIN[name])
    page.fill('input[name="confirm"]', ADMIN["password"])
    page.click('button[type="submit"]')
    expect(page).to_have_url(re.compile(r"/today$"))
    set_theme(page, "light")
    j.go("/apps")
    for app in ("tasks", "notes", "calendar"):
        expect(page.locator(f'a[href="/apps/{app}/"]').first).to_be_visible()
    expect(page.locator('a[href="/apps/hello/"]')).to_have_count(0)
    themed(page, folder, "01-apps-fresh-install")
    j.go("/apps/store")
    expect(page.locator('article[data-app="tasks"] [data-installed]')).to_be_visible()
    expect(page.locator('article[data-app="notes"] [data-bundled-chip]')).to_be_visible()
    shot(folder, "02-store-bundled-light-desktop", page)

    # 2. The public address set by PUBLIC_URL is shown, read-only; every switch toggles from its label.
    j.go("/admin?tab=signin")
    field = page.locator('input[name="public_url"]')
    expect(field).to_have_value(fresh["url"])
    expect(field).to_have_attribute("readonly", "")
    expect(page.locator(".o-forced")).to_contain_text("Fixée par la variable PUBLIC_URL")
    switch = page.locator('input[name="enabled"][role="switch"]')
    before = switch.is_checked()
    page.locator("label:has(input[name='enabled']) .o-row-title").click()
    assert switch.is_checked() != before
    page.locator("label:has(input[name='enabled']) .o-row-title").click()
    themed(page, folder, "03-signin-public-url-readonly")

    # 3. Settings → Models: an OpenAI-compatible provider (OpenRouter type) and Anthropic, models chosen, defaults.
    j.go("/admin?tab=models")
    expect(page.locator("[data-providers-empty]")).to_be_visible()
    shot(folder, "04-models-empty-light-desktop", page)
    page.locator("[data-add-provider]").first.click()
    dlg = page.locator("#o-add-provider")
    dlg.locator('label.o-kind-tile:has(input[value="anthropic"])').click()
    expect(dlg.locator("[data-addprov-keylink]")).to_have_attribute("href", "https://console.anthropic.com/settings/keys")
    dlg.locator('label.o-kind-tile:has(input[value="ollama"])').click()
    expect(dlg.locator("[data-addprov-key]")).to_be_disabled()
    dlg.locator('label.o-kind-tile:has(input[value="openrouter"])').click()
    shot(folder, "05-add-provider-light-desktop", page)
    dlg.locator("[data-close]").first.click()
    openrouter = add_provider(page, "openrouter", "OpenRouter", openrouter_fake.url, "sk-or-e2e-key-0001")
    expect(openrouter.locator("[data-counts]")).to_contain_text("3 modèles au catalogue")
    expect(openrouter.locator("[data-key]")).to_have_text("sk-or-…0001")
    expect(openrouter.locator('[data-status="ok"]')).to_be_visible()
    claude = add_provider(page, "anthropic", "Claude", anthropic_fake.url, "sk-ant-e2e-key-0002")
    expect(claude.locator("[data-counts]")).to_contain_text("2 modèles au catalogue")
    expect(claude.locator(".o-prov-badge").first).to_have_text("Anthropic")
    with page.expect_response(lambda r: "/admin/providers/" in r.url):
        claude.locator("[data-test]").click()
    settle(page)
    expect(page.locator(".o-toast")).to_contain_text("Connecté · 2 modèles disponibles")
    claude = page.locator(".o-prov-card", has_text="Claude")
    claude.locator("[data-choose]").click()
    pick = claude.locator("dialog[open] [data-pick]")
    expect(pick).to_be_visible()
    pick.locator("[data-pick-filter]").fill("haiku")
    expect(pick.locator("[data-pick-row]:visible")).to_have_count(1)
    pick.locator("[data-pick-none]").click()
    expect(pick.locator("[data-pick-count]")).to_contain_text("1 sur 2")
    shot(folder, "06-select-models-light-desktop", page)
    with page.expect_response(lambda r: "/admin/providers/" in r.url):
        pick.locator("[data-pick-save]").click()
    settle(page)
    claude = page.locator(".o-prov-card", has_text="Claude")
    expect(claude.locator("[data-counts]")).to_contain_text("1 sélectionné pour la discussion")
    themed(page, folder, "07-models-connections", full=True)
    j.go("/admin?tab=models&sub=defaults")
    for role, label in (("chat", "gemma-4-26b-a4b"), ("small", "qwen3.8-flash-next")):
        page.locator(f'select[name="{role}"]').select_option(label=label)
        page.locator(f'[data-save-defaults="{role}"]').click()
        expect(page.locator(".o-toast")).to_contain_text("Enregistré")
        expect(page.locator(f'select[name="{role}"] option:checked')).to_have_text(label)
    themed(page, folder, "08-models-defaults")
    j.go("/admin?tab=models&sub=custom")
    expect(page.locator("[data-custom-empty]")).to_be_visible()
    page.locator("[data-custom-new]").click()
    cdlg = page.locator("#o-custom-new")
    cdlg.locator('input[name="name"]').fill("Cuisinier")
    cdlg.locator('input[name="description"]').fill("Recettes de saison et listes de courses")
    cdlg.locator('select[name="base"]').select_option(label="Claude Sonnet 4 5")
    cdlg.locator('textarea[name="system_prompt"]').fill("Tu proposes des recettes simples de saison.")
    cdlg.locator('button[type="submit"]').click()
    settle(page)
    expect(page.locator('[data-custom="1"]')).to_contain_text("Cuisinier")
    themed(page, folder, "09-models-custom")
    j.go("/admin?tab=models&sub=local")
    expect(page.locator("[data-local-empty]")).to_be_visible()
    themed(page, folder, "10-models-local")

    # 4. The chat: models grouped by provider; one answer from each protocol family.
    j.go("/chat")
    expect(page.locator("[data-model-label]")).to_have_text("gemma-4-26b-a4b")
    page.locator("[data-model-btn]").click()
    menu = page.locator("#o-model-menu")
    expect(menu.locator('[data-model-group="p1"]')).to_have_text("OpenRouter")
    expect(menu.locator('[data-model-group="p2"]')).to_have_text("Claude")
    expect(menu.locator('[data-model-group="custom"]')).to_be_visible()
    expect(menu.locator('[data-model-text="Claude Haiku 4 5"]')).to_have_count(0)        # not selected for the chat
    shot(folder, "11-chat-model-groups-light-desktop", page)
    page.keyboard.press("Escape")
    answer = chat_send(page, "Bonjour depuis OpenRouter")
    expect(answer.locator(".o-md")).to_contain_text("Réponse de gemma-4-26b-a4b")
    assert any(r["headers"].get("Authorization") == "Bearer sk-or-e2e-key-0001" for r in openrouter_fake.raw)
    pick_model(page, "p2", "Claude Sonnet 4 5")
    answer = chat_send(page, "Et maintenant Claude ?")
    expect(answer.locator(".o-md")).to_contain_text("Réponse de claude-sonnet-4-5")
    expect(answer.locator(".o-msg-model")).to_have_text("Claude Sonnet 4 5")
    assert any(r["headers"].get("x-api-key") == "sk-ant-e2e-key-0002" for r in anthropic_fake.raw)
    answer = chat_send(page, "Crée une tâche : Acheter des clémentines")
    expect(answer.locator(".o-tools summary")).to_contain_text("add tasks")
    themed(page, folder, "12-chat-anthropic")

    # 5. Shared read-only: a Tasks list and a note Maya can read but not change.
    create_user(j, MAYA[0], MAYA[1], MAYA[2])
    j.go("/apps/tasks/lists")
    page.locator('[data-dialog="tk-list-new"]').click()
    ldlg = page.locator("#tk-list-new")
    ldlg.locator('input[name="name"]').fill("Courses de la maison")
    row = ldlg.locator(".tk-person--role", has_text="Maya")
    row.locator('input[type="checkbox"]').check()
    row.locator("select").select_option("read")
    shot(folder, "13-list-share-role-light-desktop", page)
    ldlg.locator('button[type="submit"]').click()
    expect(page).to_have_url(re.compile(r"/apps/tasks/lists/\d+$"))
    list_url = page.url[len(j.url):]
    quick = page.locator('.tk-quick-wrap input[name="text"]')
    with page.expect_response(lambda r: r.url.endswith("/apps/tasks/add")):
        quick.fill("pommes demain")
        quick.press("Enter")
    expect(page.locator(".tk-title", has_text="pommes")).to_be_visible()
    r = page.request.post(j.url + "/apps/notes/notes", data={"title": "Menus de la semaine", "body": "<p>lundi : soupe</p>"},
                          headers={"X-CSRF-Token": j.csrf(), "X-Requested-With": "fetch"})
    note_id = r.json()["id"]
    note = open_note(page, j.url, note_id)
    note.locator("[data-open-share]").first.click()
    share = note.locator("dialog[open][data-share]")
    srow = share.locator(".nt-person--role", has_text="Maya")
    srow.locator('input[type="checkbox"]').check()
    srow.locator("select").select_option("read")
    shot(folder, "14-note-share-role-light-desktop", page)
    with page.expect_response(lambda r: r.url.endswith("/share")):
        share.locator("[data-share-submit]").click()

    m_ctx, m = login_as(j, MAYA[0], MAYA[2])
    for app in ("tasks", "notes"):
        m.goto(j.url + "/apps/store")
        b = m.locator(f'article[data-app="{app}"] form[action="/my-apps/{app}/add"] button')
        if b.count():
            b.click()
            settle(m)
    m.goto(j.url + list_url)
    expect(m.locator(".tk-title", has_text="pommes")).to_be_visible()
    expect(m.locator("[data-readonly]")).to_be_visible()
    expect(m.locator(".tk-quick-wrap")).to_have_count(0)
    expect(m.locator(".tk-row form.tk-check-form")).to_have_count(0)
    themed(m, folder, "15-list-readonly-member")
    m.locator(".tk-title", has_text="pommes").click()
    expect(m.locator("[data-readonly].tk-ed-body")).to_be_visible()
    expect(m.locator("form[data-editor-form]")).to_have_count(0)
    shot(folder, "16-task-readonly-member-light-desktop", m)
    m.keyboard.press("Escape")
    tid = m.locator(".tk-row", has_text="pommes").first.get_attribute("data-task")
    toggle = m.request.post(j.url + f"/apps/tasks/t/{tid}/toggle", headers={"X-CSRF-Token": j.csrf(m), "X-Requested-With": "fetch"})
    assert toggle.status == 403                                                   # refused on the server too
    mnote = open_note(m, j.url, note_id)
    expect(mnote.locator("[data-readonly]")).to_be_visible()
    expect(mnote.locator('[data-body][contenteditable="true"]')).to_have_count(0)
    expect(mnote.locator("[data-image-input]")).to_have_count(0)
    shot(folder, "17-note-readonly-member-light-desktop", m)
    blocked = m.request.post(j.url + f"/apps/notes/n/{note_id}", data={"title": "changé", "revision": 1},
                             headers={"X-CSRF-Token": j.csrf(m), "X-Requested-With": "fetch"})
    assert blocked.status == 403

    # 6. A note reminder lands in the inbox (the core's reminders, delivered by the background loop).
    note = open_note(page, j.url, note_id)
    note.locator("[data-remind-btn]").click()
    pop = page.locator("[data-remind-pop]:popover-open")
    expect(pop).to_be_visible()
    now = datetime.now(ZoneInfo("Europe/Paris"))
    pop.locator("[data-remind-due]").fill(now.date().isoformat())
    pop.locator("[data-remind-time]").fill(now.strftime("%H:%M"))
    shot(folder, "18-note-remind-me-light-desktop", page)
    with page.expect_response(lambda r: r.url.endswith("/reminder")):
        pop.locator("[data-remind-save]").click()
    note = page.locator("#nt-note")
    expect(note.locator("[data-reminder-chip]")).to_be_visible()
    page.wait_for_function("""async () => {
        const r = await fetch('/notifications', {credentials: 'same-origin'});
        return (await r.text()).includes('Rappel : Menus de la semaine');
    }""", polling=1000, timeout=60000)
    page.goto(j.url + "/apps/notes/reminders")
    expect(page.locator(".nt-card", has_text="Menus de la semaine")).to_be_visible()
    themed(page, folder, "19-notes-reminders-view")
    j.go("/today")
    page.locator(".o-bell").first.click()
    expect(page.locator("#o-inbox .o-inbox-item").first).to_contain_text("Rappel : Menus de la semaine")
    shot(folder, "20-inbox-note-reminder-light-desktop", page)
    page.keyboard.press("Escape")

    # 7. A picture pasted into a note.
    note = open_note(page, j.url, note_id)
    data = base64.b64encode(picture()).decode()
    with page.expect_response(lambda r: r.url.endswith("/images") and r.request.method == "POST") as up:
        page.evaluate("""(b64) => {
            const bin = atob(b64), bytes = new Uint8Array(bin.length);
            for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
            const dt = new DataTransfer();
            dt.items.add(new File([bytes], 'collé.png', {type: 'image/png'}));
            const body = document.querySelector('#nt-note [data-body]');
            body.focus();
            body.dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, bubbles: true, cancelable: true}));
        }""", data)
    assert up.value.ok, up.value.text()
    note = page.locator("#nt-note")
    expect(note.locator(".nt-image img")).to_be_visible()
    shot(folder, "21-note-pasted-image-light-desktop", page)
    page.keyboard.press("Escape")
    page.goto(j.url + "/apps/notes/")
    expect(page.locator(".nt-card-images img").first).to_be_visible()
    themed(page, folder, "22-notes-card-image")
    expect(m.locator("body")).to_be_visible()
    mnote = open_note(m, j.url, note_id)
    expect(mnote.locator(".nt-image img")).to_be_visible()                     # Maya sees it (read-only)
    expect(mnote.locator("[data-image-delete]")).to_have_count(0)

    # 8. A connected calendar account on the account page.
    cal_url = caldav_server["url"] + "alice/maison51/"
    dav("MKCALENDAR", cal_url, caldav_server["user"], caldav_server["password"],
        b'<?xml version="1.0"?><c:mkcalendar xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:set><d:prop>'
        b'<d:displayname>Maison 5.1</d:displayname></d:prop></d:set></c:mkcalendar>', {"Content-Type": "application/xml"})
    page.goto(j.url + "/apps/calendar/settings")
    page.locator("#add-caldav > summary").click()
    add = page.locator("#add-caldav form")
    add.locator('input[name="url"]').fill(caldav_server["url"])
    add.locator('input[name="username"]').fill(caldav_server["user"])
    add.locator('input[name="password"]').fill(caldav_server["password"])
    add.locator('button[type="submit"]').click()
    settle(page)
    account = page.locator(".cal-account").first
    expect(account).to_contain_text("alice")
    account.locator('label:has-text("Maison 5.1") input[type="checkbox"]').check()
    account.locator('.cal-account-cals button[type="submit"]').first.click()
    settle(page)
    page.goto(j.url + "/account#connected")
    entry = page.locator('#connected [data-connected="calendar"]').first
    expect(entry).to_contain_text("alice")
    expect(entry.locator("[data-status]")).to_have_attribute("data-status", "ok")
    expect(entry).to_have_attribute("href", "/apps/calendar/settings")
    themed(page, folder, "23-account-connected", before=lambda: page.locator("#connected").scroll_into_view_if_needed())

    # Phone, light and dark: the models page, the chat, a note with its picture, the read-only list.
    for scheme in ("light", "dark"):
        p_ctx, p = login_as(j, ADMIN["username"], ADMIN["password"], viewport=MOBILE, scheme=scheme)
        assert p.request.post(j.url + "/account/theme", form={"_csrf": j.csrf(p), "theme": "system"}).ok
        p.goto(j.url + "/admin?tab=models")
        expect(p.locator(".o-prov-card").first).to_be_visible()
        shot(folder, f"24-models-{scheme}-mobile", p)
        p.locator("[data-add-provider]").first.click()
        expect(p.locator("#o-add-provider")).to_be_visible()
        shot(folder, f"25-add-provider-{scheme}-mobile", p)
        p.goto(j.url + "/admin?tab=signin")
        shot(folder, f"26-signin-{scheme}-mobile", p)
        p.goto(j.url + "/chat")
        p.locator("[data-model-btn]").click()
        expect(p.locator("#o-model-menu")).to_be_visible()
        shot(folder, f"27-chat-models-{scheme}-mobile", p)
        p.goto(j.url + f"/apps/notes/n/{note_id}")
        expect(p.locator("#nt-note .nt-image img")).to_be_visible()
        shot(folder, f"28-note-image-{scheme}-mobile", p)
        p.goto(j.url + "/account#connected")
        shot(folder, f"29-account-connected-{scheme}-mobile", p)
        p_ctx.close()
        q_ctx, q = login_as(j, MAYA[0], MAYA[2], viewport=MOBILE, scheme=scheme)
        assert q.request.post(j.url + "/account/theme", form={"_csrf": j.csrf(q), "theme": "system"}).ok
        q.goto(j.url + list_url)
        expect(q.locator("[data-readonly]")).to_be_visible()
        shot(folder, f"30-list-readonly-{scheme}-mobile", q)
        q_ctx.close()
    m_ctx.close()
    assert not [e for e in j.errors if "favicon" not in e], j.errors
