"""Lot 5 in a real browser, against the fake model server and the fake Hermes of the fixtures: the administrator sets
a "Compatible OpenAI" provider (lot 5.1) and Maya's Hermes; Maya chats (streaming, a Markdown table and code, another model), asks for a task
(tool call shown, the task is in the Tasks app), a deletion waits for her "yes", she uses Ask AI from a note, creates
and runs an AI task whose report lands in her inbox, talks to "Mon Hermes", creates and revokes an MCP token, finds
her chat in the sidebar and in the palette (with the Date filter), and the Calendar's 07:00 label is visible.
Screenshots light/dark, desktop 1440×900 and mobile 390×844, in $E2E_SHOTS/lot5. Every wait is on a response or an
element, never a fixed delay.

Runs after the earlier journeys (same server) or on its own (it then does the first-run setup itself).
"""
from __future__ import annotations

import re

import httpx
from playwright.sync_api import expect

from test_journey import DESKTOP, MOBILE, Journey, add_compatible_provider
from test_lot1_journey import open_palette, sign_in, type_in_palette
from test_lot2_journey import create_user, login_as
from test_lot3_journey import set_theme
from oustal_sdk.testing import password_for

MAYA = ("maya", "Maya", password_for("maya"))


def settle(page):
    page.wait_for_load_state("networkidle")


def shot(folder, name, page):
    settle(page)
    page.screenshot(path=str(folder / f"{name}.png"), animations="disabled")


def ensure_installed(page, url, app):
    page.goto(url + "/apps/store")
    card = page.locator(f'article[data-app="{app}"]')
    expect(card).to_be_visible()
    for action in ("install", "update"):
        b = card.locator(f'[data-action="{action}"]')
        if b.count():
            b.click()
            settle(page)
            card = page.locator(f'article[data-app="{app}"]')


def ensure_added(page, url, app):
    page.goto(url + "/apps/store")
    b = page.locator(f'article[data-app="{app}"] form[action="/my-apps/{app}/add"] button')
    if b.count():
        b.click()
        settle(page)


def pick_model(page, text):
    page.locator("[data-model-btn]").click()
    page.locator(f'#o-model-menu [data-model-text="{text}"]').click()
    expect(page.locator("[data-model-label]")).to_have_text(text)


def chat_send(page, text):
    """Types a message in the chat and waits until its answer is complete (the Stop button goes away)."""
    box = page.locator("#o-chat [data-input]")
    box.fill(text)
    with page.expect_response(lambda r: r.url.endswith("/api/chat/send")) as sent:
        box.press("Enter")
    assert sent.value.ok, sent.value.text()
    expect(page.locator("#o-chat [data-stop]")).to_be_hidden(timeout=20000)
    return page.locator("#o-chat .o-msg--ai").last


def top_label_visible(page, text=None):
    """The first hour label shown at the top of the week grid is whole, below the all-day row (lot 4 bug: 07:00 was
    clipped). ``text`` checks which hour it is."""
    scroller = page.locator(".cal-tg-scroll").first
    expect(scroller).to_be_visible()
    page.wait_for_load_state("networkidle")                     # calendar.js has set the grid's first position
    top = scroller.bounding_box()["y"]
    labels = page.locator(".cal-tg-hour")
    first = None
    for i in range(labels.count()):
        box = labels.nth(i).bounding_box()
        if box and box["y"] >= top - 8:          # the label of the top line (the one above is scrolled away)
            first = (labels.nth(i), box)
            break
    assert first is not None
    label, box = first
    assert box["y"] >= top - 0.5, f"{label.inner_text()} is clipped under the all-day row ({box['y']} < {top})"
    if text:
        expect(label).to_contain_text(text)


def themed(page, folder, name, theme_list=("light", "dark"), before=None):
    for theme in theme_list:
        set_theme(page, theme)
        page.reload()
        settle(page)
        if before:
            before()
        shot(folder, f"{name}-{theme}-desktop", page)
    set_theme(page, "light")


def test_lot5_journey(browser, server, shots, fake_llm, hermes_fake):
    folder = shots / "lot5"
    folder.mkdir(parents=True, exist_ok=True)
    j = Journey(browser, server, folder)
    page = j.page
    sign_in(j)
    set_theme(page, "light")

    # 1. The administrator connects the model server and sets Maya's Hermes.
    j.go("/admin?tab=models")
    add_compatible_provider(page, fake_llm.url)
    card = page.locator('.o-prov-card[data-kind="openai_compatible"]').first
    expect(card.locator("[data-counts]")).to_contain_text("3 modèles au catalogue")
    expect(card.locator('[data-status="ok"]')).to_be_visible()
    expect(card.locator("[data-queue]")).to_be_visible()
    shot(folder, "01-admin-models-light-desktop", page)
    for app in ("tasks", "notes", "calendar"):
        ensure_installed(page, j.url, app)
    create_user(j, MAYA[0], MAYA[1], MAYA[2])
    j.go("/admin?tab=hermes")
    panel = page.locator('[data-hermes="maya"]')
    panel.locator('input[name="url"]').fill(hermes_fake.url)
    panel.locator('input[name="token"]').fill("hermes-e2e-key")
    panel.locator('button[value="save"]').click()
    settle(page)
    panel = page.locator('[data-hermes="maya"]')
    expect(panel.locator(".o-chip--ok")).to_be_visible()
    panel.locator('button[value="test"]').click()
    settle(page)
    expect(page.locator(".o-toast")).to_contain_text("1")
    shot(folder, "02-admin-hermes-light-desktop", page)

    # 2. Maya starts a new chat: streaming, a Markdown table and code, then another model.
    m_ctx, m = login_as(j, MAYA[0], MAYA[2])
    for app in ("tasks", "notes", "calendar"):
        ensure_added(m, j.url, app)
    m.goto(j.url + "/chat")
    expect(m.locator("#o-chat [data-empty]")).to_be_visible()
    expect(m.locator("[data-model-label]")).to_have_text("gemma-4-26b-a4b")
    shot(folder, "03-chat-empty-light-desktop", m)
    box = m.locator("#o-chat [data-input]")
    box.fill("Réponds lentement, mot après mot")
    box.press("Enter")
    live = m.locator("#o-chat .o-msg.is-live [data-md]")
    expect(live).to_contain_text("mot3", timeout=15000)                 # words arrive while the answer is written
    expect(m.locator("#o-chat [data-stop]")).to_be_visible()
    shot(folder, "04-chat-streaming-light-desktop", m)
    expect(m.locator("#o-chat [data-stop]")).to_be_hidden(timeout=20000)
    expect(m).to_have_url(re.compile(r"/chat/\d+$"))
    conv_url = m.url
    answer = chat_send(m, "Montre-moi un tableau des repas")
    expect(answer.locator(".o-md table th").first).to_have_text("Jour")
    expect(answer.locator(".o-md td").first).to_have_text("Lundi")
    expect(answer.locator(".o-md pre code.language-python")).to_contain_text('print("bonjour")')
    expect(m.locator("#o-chat [data-title]")).to_have_text("Titre de test")
    pick_model(m, "qwen3.8-27b")
    answer = chat_send(m, "Et avec un autre modèle ?")
    expect(answer.locator(".o-md")).to_contain_text("Réponse de qwen3.8-27b")
    pick_model(m, "gemma-4-26b-a4b")

    # 3. A task through the tool layer: the tool call is shown, the task is in the Tasks app.
    answer = chat_send(m, "Crée une tâche : Acheter des croissants")
    expect(answer.locator(".o-tools summary")).to_contain_text("add tasks")
    answer.locator(".o-tools summary").click()
    expect(answer.locator(".o-tool--done .o-tool-label")).to_contain_text("add tasks")
    expect(answer.locator('[data-act="undo"]')).to_be_visible()
    themed(m, folder, "05-chat-tool")
    m.goto(j.url + "/apps/tasks/upcoming")
    expect(m.locator("body")).to_contain_text("Acheter des croissants")

    # 4. Deleting waits for Maya's confirmation.
    m.goto(conv_url)
    box = m.locator("#o-chat [data-input]")
    box.fill("Supprime la tâche Acheter des croissants")
    box.press("Enter")
    confirm = m.locator("#o-chat .o-tool--confirm")
    expect(confirm.locator(".o-confirm-q")).to_be_visible(timeout=15000)
    expect(confirm).to_contain_text("delete tasks")
    shot(folder, "06-chat-confirm-light-desktop", m)
    with m.expect_response(lambda r: r.url.endswith("/confirm")):
        confirm.locator('[data-approve="1"]').click()
    expect(m.locator("#o-chat [data-stop]")).to_be_hidden(timeout=20000)
    expect(m.locator("#o-chat .o-msg--ai").last.locator(".o-md")).to_contain_text("supprimée")
    m.goto(j.url + "/apps/tasks/upcoming")
    expect(m.locator("body")).not_to_contain_text("Acheter des croissants")

    # 5. Ask AI from a note.
    r = m.request.post(j.url + "/api/ai/tools/notes__create_note", data={"title": "Vacances", "text": "Réserver le gîte en Ardèche"},
                       headers={"X-CSRF-Token": j.csrf(m)})
    note_id = r.json()["result"]["id"]
    m.goto(j.url + f"/apps/notes/n/{note_id}")
    note = m.locator("#nt-note")
    expect(note.locator("[data-editor]")).to_be_visible()
    note.locator('button[popovertarget^="nt-pop-more"]').click()     # the note is a modal dialog: Ask AI is in its ⋯ menu
    note.locator("[data-more-menu] [data-askai]").click()
    panel = m.locator("#o-askai")
    expect(panel).to_be_visible()
    expect(panel.locator(".o-aipanel-title")).to_have_text("Demander à Notes")
    with m.expect_response(lambda r: r.url.endswith("/api/ask") and r.request.method == "POST"):
        panel.locator("[data-suggest]").first.click()
    expect(panel.locator("[data-stop]")).to_be_hidden(timeout=20000)
    expect(panel.locator(".o-msg--ai .o-md").last).to_contain_text("Réponse de gemma")
    expect(panel.locator(".o-msg--user .o-msg-bubble").last).to_have_text("Résume cette note")
    shot(folder, "07-askai-note-light-desktop", m)
    set_theme_dark = None  # the note dialog reopens on reload; the dark view is taken from the app's home below
    m.goto(j.url + "/apps/notes/")
    expect(m.locator("#o-askai")).to_be_visible()                     # the panel stays open from page to page
    expect(m.locator(".o-appbar [data-askai]")).to_have_attribute("aria-pressed", "true")
    expect(m.locator("#o-askai .o-msg--ai").first).to_be_visible()
    themed(m, folder, "07b-askai-notes-home", before=lambda: expect(m.locator("#o-askai")).to_be_visible())

    # 6. An AI task, run now; its report lands in the inbox.
    m.goto(j.url + "/ai-task")
    expect(m.locator(".o-aitask-empty")).to_be_visible()
    themed(m, folder, "08-aitask-empty")
    m.locator('[data-dialog="task-starter-morning"]').click()
    dlg = m.locator("#task-starter-morning")
    expect(dlg).to_be_visible()
    expect(dlg.locator('input[name="title"]')).to_have_value("Point du matin")
    expect(dlg.locator("#o-askai")).to_be_visible()          # 0.5.7: the panel left open goes into the dialog, usable
    shot(folder, "09-aitask-form-light-desktop", m)
    dlg.get_by_role("button", name="Créer la tâche").click()
    expect(m).to_have_url(re.compile(r"/ai-task/\d+$"))
    m.locator('button[value="run"]').click()
    expect(m.locator(".o-report")).to_be_visible(timeout=20000)          # the page follows the run, then shows it
    expect(m.locator(".o-reader-bar .o-runpill--success")).to_be_visible()
    themed(m, folder, "10-aitask-report")
    m.locator(".o-bell").click()
    expect(m.locator("#o-inbox .o-inbox-item").first).to_contain_text("Rapport prêt : Point du matin")
    shot(folder, "11-inbox-report-light-desktop", m)
    m.keyboard.press("Escape")
    m.goto(j.url + "/ai-task")
    expect(m.locator(".o-taskcard")).to_contain_text("Point du matin")
    themed(m, folder, "12-aitask-list")
    m.goto(j.url + "/ai-task?tab=prompts")
    m.locator('[data-dialog="item-new-prompt"]').first.click()
    shot(folder, "13-aitask-prompt-editor-light-desktop", m)
    m.keyboard.press("Escape")

    # 7. "Mon Hermes" in a chat.
    m.goto(j.url + "/chat")
    m.locator("[data-model-btn]").click()
    m.locator('#o-model-menu [data-model-value="hermes"]').click()
    expect(m.locator("[data-model-label]")).to_have_text("Mon Hermes")
    answer = chat_send(m, "Liste mes tâches")
    expect(answer.locator(".o-md")).to_contain_text("Hermes ici")
    expect(answer.locator(".o-tools")).to_be_visible()
    shot(folder, "14-chat-hermes-light-desktop", m)

    # 8. An MCP token is created, works, and is revoked.
    m.goto(j.url + "/account#hermes")
    m.locator('#hermes button[type="submit"]').filter(has_text="Créer un jeton").click()
    settle(m)
    token = m.locator("[data-new-token]").inner_text().strip()
    assert token.startswith("oustal_mcp_")
    shot(folder, "15-account-mcp-light-desktop", m)
    ok = httpx.post(j.url + "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers={"Authorization": f"Bearer {token}"})
    assert ok.status_code == 200 and any(t["name"] == "tasks__add_tasks" for t in ok.json()["result"]["tools"])
    m.reload()
    expect(m.locator("[data-new-token]")).to_have_count(0)                # shown once
    expect(m.locator("[data-mcp-tokens] .o-row").first).to_contain_text("utilisé")
    m.locator("[data-mcp-tokens] .o-row").first.locator('button[name="action"]').click()
    expect(m.locator("#o-confirm")).to_be_visible()
    m.locator("#o-confirm [data-confirm-ok]").click()
    settle(m)
    expect(m.locator("[data-mcp-tokens] .o-row").first).to_contain_text("révoqué")
    assert httpx.post(j.url + "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                      headers={"Authorization": f"Bearer {token}"}).status_code == 401

    # 9. The conversation is in the sidebar recents and in the palette search (with the Date filter).
    m.goto(j.url + "/today")
    conv_path = conv_url[len(j.url):]
    recent = m.locator(f'.o-recents a[href="{conv_path}"]')
    expect(recent).to_have_text("Titre de test")
    themed(m, folder, "16-today-recents")
    pal = open_palette(m)
    type_in_palette(m, "tableau")
    expect(pal.locator(".o-pal-group").first).to_contain_text("Discussions")
    expect(pal.locator(f'a.o-pal-row[href="{conv_path}"]')).to_be_visible()
    shot(folder, "17-palette-chats-light-desktop", m)
    pal.locator(".o-pal-date-btn").click()
    with m.expect_response(lambda r: "/api/palette" in r.url and "when=today" in r.url):
        pal.locator('[data-when="today"]').click()
    expect(pal.locator(".o-pal-date.is-on")).to_be_visible()
    expect(pal.locator(f'a.o-pal-row[href="{conv_path}"]')).to_be_visible()
    shot(folder, "18-palette-date-light-desktop", m)
    m.keyboard.press("Escape")

    # 10. The Calendar's first hour label (07:00) is visible below the all-day row (desktop and phone).
    from datetime import date, timedelta
    next_week = (date.today() + timedelta(days=7 - date.today().weekday())).isoformat()   # a week without "now": opens at 07:00
    for page_ in (m,):
        page_.goto(j.url + f"/apps/calendar/?view=week&d={next_week}")
        top_label_visible(page_, "07:00")
        page_.goto(j.url + "/apps/calendar/?view=week")                                  # this week: two hours before now
        top_label_visible(page_)
    m.goto(j.url + f"/apps/calendar/?view=week&d={next_week}")
    shot(folder, "19-calendar-week-light-desktop", m)

    # Phone: chat, Ask AI panel, AI tasks, calendar week (light and dark).
    for scheme in ("light", "dark"):
        p_ctx, p = login_as(j, MAYA[0], MAYA[2], viewport=MOBILE, scheme=scheme)
        r = p.request.post(j.url + "/account/theme", form={"_csrf": j.csrf(p), "theme": "system"})   # follow the phone's scheme
        assert r.ok
        p.goto(j.url + conv_path)
        expect(p.locator("#o-chat .o-msg--ai").first).to_be_visible()
        p.locator("#o-chat [data-scroll]").evaluate("el => el.scrollTop = el.scrollHeight")
        shot(folder, f"20-chat-{scheme}-mobile", p)
        p.goto(j.url + f"/apps/notes/n/{note_id}")
        p.locator('#nt-note button[popovertarget^="nt-pop-more"]').click()
        p.locator("#nt-note [data-more-menu] [data-askai]").click()
        expect(p.locator("#o-askai .o-msg--ai").first).to_be_visible()
        shot(folder, f"21-askai-{scheme}-mobile", p)
        p.goto(j.url + "/ai-task")
        shot(folder, f"22-aitask-{scheme}-mobile", p)
        p.goto(j.url + f"/apps/calendar/?view=week&d={next_week}")
        top_label_visible(p, "07:00")
        shot(folder, f"23-calendar-week-{scheme}-mobile", p)
        p.goto(j.url + "/chat")
        shot(folder, f"24-chat-empty-{scheme}-mobile", p)
        p_ctx.close()
    # Dark desktop of the chat with its table.
    set_theme(m, "dark")
    m.goto(j.url + conv_path)
    shot(folder, "25-chat-table-dark-desktop", m)
    set_theme(m, "light")
    j.go("/admin?tab=usage")
    expect(page.locator("[data-usage]")).to_contain_text("gemma-4-26b-a4b")
    shot(folder, "26-admin-usage-light-desktop", page)
    m_ctx.close()
    assert not [e for e in j.errors if "favicon" not in e], j.errors
