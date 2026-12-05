"""Oustal 0.6.2 in a real browser (bug fixes), on a server of its own with the fake model server and the fake services
of tests/fake_services.py.

1. Settings → Assistant: a service switched on while another one's address is typed and not saved: the typed address
   stays (and a card switched off then on again keeps what was typed in it).
2. Whisper's model chooser: the list of the server (speaches: speech models only; llama-swap: every model, the
   "whisper" one chosen), "Other" for a free name, the free field when the list cannot be read; saved and tested.
3. Dictation warm-up: pressing the microphone (chat and Ask AI) calls the warm-up, which the fake server receives as a
   short WAV; recording starts at once even when the warm-up is slow.
4. The sidebar button after expanding a new Ask AI conversation to the full page (1280 × 1000 and 1440 × 900), and
   after expanding one with messages.
5. An invoice PDF attached in the chat: its items, prices and date reach the model, one table row per line.

Screenshots in $E2E_SHOTS/0.6.2 (light, device scale 1). Every wait is on a response or an element, never a delay.
"""
from __future__ import annotations

import re
import sys
import time

import pytest
from playwright.sync_api import expect

from conftest import ROOT, oustal_server
from test_journey import Journey, add_compatible_provider
from test_lot13_061_journey import FAKE_MIC
from test_lot1_journey import sign_in
from test_lot5_journey import ensure_added, ensure_installed

sys.path.insert(0, str(ROOT / "tests"))
from fake_services import WHISPER_MODEL, FakeServices  # noqa: E402
from test_062 import ITEMS, browser_like_invoice  # noqa: E402


@pytest.fixture(scope="module")
def server062(tmp_path_factory):
    with oustal_server(tmp_path_factory.mktemp("oustal-062"), apps=("notes",)) as srv:
        yield srv


@pytest.fixture(scope="module")
def services():
    fake = FakeServices().start()
    yield fake
    fake.stop()


def card(page, name):
    return page.locator(f'[data-integration="{name}"]')


def switch(page, name, on):
    box = page.locator(f'[data-integration-switch="{name}"]')
    assert box.is_checked() != on
    with page.expect_response(lambda r: r.url.endswith(f"/admin/assistant/{name}") and r.request.method == "POST"):
        box.click()
    expect(page.locator(f'[data-integration-switch="{name}"]')).to_be_checked(checked=on)
    expect(card(page, name).locator('[name="url"]')).to_have_count(1 if on else 0)
    expect(page.locator(f'[data-integration-switch="{name}"]')).to_be_enabled()


def models_answer(page):
    return page.expect_response(lambda r: r.url.endswith("/admin/assistant/whisper/models"))


def test_062_settings_assistant(browser, server062, shots, fake_llm, services):
    folder = shots / "0.6.2"
    folder.mkdir(parents=True, exist_ok=True)
    j = Journey(browser, server062, folder)
    page = j.page
    sign_in(j)
    j.go("/admin?tab=assistant")

    # 1. Typed and not saved: kept when another service is switched on (the reported case), and in every card
    switch(page, "searxng", True)
    card(page, "searxng").locator('[name="url"]').fill("http://searxng.example.com:8080")
    switch(page, "docling", True)
    expect(card(page, "searxng").locator('[name="url"]')).to_have_value("http://searxng.example.com:8080")
    card(page, "docling").locator('[name="url"]').fill("http://docling.example.com:5001")
    card(page, "docling").locator('[name="api_key"]').fill("docling-key")
    with models_answer(page):
        switch(page, "whisper", True)
        card(page, "whisper").locator('[name="url"]').fill("http://whisper.invalid:8000")
        card(page, "whisper").locator('[name="model"]').press("Tab")
    expect(card(page, "searxng").locator('[name="url"]')).to_have_value("http://searxng.example.com:8080")
    expect(card(page, "docling").locator('[name="url"]')).to_have_value("http://docling.example.com:5001")
    expect(card(page, "docling").locator('[name="api_key"]')).to_have_value("docling-key")
    # Off then on again: what was typed in that card comes back; nothing was saved meanwhile
    switch(page, "docling", False)
    expect(card(page, "searxng").locator('[name="url"]')).to_have_value("http://searxng.example.com:8080")
    switch(page, "docling", True)
    expect(card(page, "docling").locator('[name="url"]')).to_have_value("http://docling.example.com:5001")
    expect(card(page, "whisper").locator('[name="url"]')).to_have_value("http://whisper.invalid:8000")
    j.shot("01-assistant-typed-kept", full=True)
    # The Whisper address cannot be reached: the free field stays, with a word why
    expect(card(page, "whisper").locator("[data-whisper-status]")).to_contain_text("saisissez le nom du modèle")
    expect(card(page, "whisper").locator("[data-whisper-models]")).to_be_hidden()
    expect(card(page, "whisper").locator('[name="model"]')).to_be_visible()

    # 2. The model chooser, from a speaches server: speech models only, the known one chosen
    url = card(page, "whisper").locator('[name="url"]')
    with models_answer(page):
        url.fill(services.url)
        url.press("Tab")
    chooser = card(page, "whisper").locator("[data-whisper-models]")
    expect(chooser).to_be_visible()
    options = [o.strip() for o in chooser.locator("option").all_text_contents()]
    assert options == [WHISPER_MODEL, "Systran/faster-whisper-small", "Autre (saisir le nom)…"]
    expect(chooser).to_have_value(WHISPER_MODEL)
    expect(card(page, "whisper").locator('[name="model"]')).to_be_hidden()
    expect(card(page, "whisper").locator("[data-whisper-status]")).to_contain_text("2 modèles")
    j.shot("02-whisper-model-chooser")
    chooser.select_option("Systran/faster-whisper-small")
    expect(card(page, "whisper").locator('[name="model"]')).to_have_value("Systran/faster-whisper-small")
    # "Other": a free name
    chooser.select_option("__other")
    model = card(page, "whisper").locator('[name="model"]')
    expect(model).to_be_visible()
    model.fill("my/own-model")
    j.shot("03-whisper-model-other")
    chooser.select_option(WHISPER_MODEL)
    expect(model).to_be_hidden()
    # A llama-swap proxy (no hints, language models too): everything listed, the "whisper" one first and chosen
    services.models_style = "llama-swap"
    with models_answer(page):
        url.fill(services.url + "/v1")
        url.press("Tab")
    expect(chooser.locator("option").first).to_have_text("whisper-large-v3-turbo")
    expect(chooser.locator("option")).to_have_count(5)
    # the model typed before (not listed by this server) is kept as "Other"
    expect(chooser).to_have_value("__other")
    expect(model).to_have_value(WHISPER_MODEL)
    chooser.select_option("whisper-large-v3-turbo")
    j.shot("04-whisper-llama-swap")
    services.models_style = "speaches"
    # Saved with the others' typed values left aside (each card is its own form): Test saves and reaches the server
    with page.expect_navigation():
        card(page, "whisper").locator('button[value="test"]').click()
    expect(page.locator("body")).to_contain_text("ne propose pas le modèle")      # llama-swap's name, speaches now
    with models_answer(page):
        page.reload()
    expect(chooser).to_have_value("__other")
    chooser.select_option(WHISPER_MODEL)
    with page.expect_navigation():
        card(page, "whisper").locator('button[value="test"]').click()
    expect(page.locator("body")).to_contain_text("Le service répond.")
    expect(card(page, "whisper").locator("[data-whisper-models]")).to_have_value(WHISPER_MODEL)
    page.evaluate("document.querySelectorAll('.o-toast').forEach(t => t.remove())")
    j.shot("05-whisper-saved", full=True)
    assert not j.errors, j.errors


def set_up_services(j, services, fake_llm):
    page = j.page
    j.go("/admin?tab=models")
    add_compatible_provider(page, fake_llm.url)
    j.go("/admin?tab=assistant")
    for name in ("docling", "whisper"):
        if not page.locator(f'[data-integration-switch="{name}"]').is_checked():
            switch(page, name, True)
    whisper = card(page, "whisper")
    whisper.locator('[name="url"]').fill(services.url)
    whisper.locator('[name="url"]').press("Tab")
    expect(whisper.locator("[data-whisper-models]")).to_be_visible()
    whisper.locator("[data-whisper-models]").select_option(WHISPER_MODEL)
    with page.expect_navigation():
        whisper.locator('button[value="save"]').click()
    with page.expect_navigation():
        card(page, "docling").locator('[name="url"]').fill(services.url)
        card(page, "docling").locator('button[value="save"]').click()


def test_062_warmup_and_pdf(browser, server062, shots, fake_llm, services):
    folder = shots / "0.6.2"
    folder.mkdir(parents=True, exist_ok=True)
    j = Journey(browser, server062, folder)
    page = j.page
    page.add_init_script(FAKE_MIC)
    sign_in(j)
    set_up_services(j, services, fake_llm)

    # 3. Warm-up: the microphone calls it, the server gets a short WAV, the recording does not wait for it
    services.warmups = 0
    j.go("/chat")
    page.evaluate("""() => {           // a slow warm-up: its answer comes 3 s late
      const orig = window.fetch;
      window.fetch = function (url, opts) {
        const p = orig.apply(this, arguments);
        return String(url).endsWith("/api/transcribe/warmup") ? p.then((r) => new Promise((ok) => setTimeout(() => ok(r), 3000))) : p;
      };
    }""")
    mic = page.locator("#o-chat [data-mic]")
    with page.expect_request(lambda r: r.url.endswith("/api/transcribe/warmup") and r.method == "POST"):
        started = time.monotonic()
        mic.click()
        expect(mic).to_have_class(re.compile("is-recording"), timeout=1500)       # before the slow warm-up answers
    assert time.monotonic() - started < 1.5
    with page.expect_response(lambda r: r.url.endswith("/api/transcribe")):
        mic.click()
    expect(page.locator("#o-chat [data-input]")).to_have_value(re.compile("^Bonjour, ceci est une dictée"))
    deadline = time.monotonic() + 10
    while services.warmups < 1 and time.monotonic() < deadline:
        page.wait_for_timeout(50)
    assert services.warmups == 1
    # The Ask AI panel's microphone warms up too (the server keeps it to once a minute)
    j.go("/today")
    page.locator("[data-askai]:visible").first.click()
    panel = page.locator("#o-askai")
    with page.expect_response(lambda r: r.url.endswith("/api/transcribe/warmup")) as warm:
        panel.locator("[data-mic]").click()
    assert warm.value.ok and warm.value.json()["started"] is False
    with page.expect_response(lambda r: r.url.endswith("/api/transcribe")):
        panel.locator("[data-mic]").click()
    expect(panel.locator("[data-input]")).to_have_value(re.compile("^Bonjour"))
    panel.locator("[data-ask-close]").click()
    assert services.warmups == 1

    # 5. An invoice PDF: docling-serve takes its body for a picture (only the legal line), the core's reader wins
    services.docling_text = "<!-- image -->\n\nExemple Market SAS - RCS Paris 000 000 000 - Conservez ce document."
    j.go("/chat")
    invoice = j.shots.parent / "facture-exemple-market.pdf"
    invoice.write_bytes(browser_like_invoice())
    page.locator("[data-file-input]").set_input_files(str(invoice))
    expect(page.locator("[data-attachments] .o-msg-file")).to_have_count(1)
    expect(page.locator("[data-attachments] .is-uploading")).to_have_count(0)
    page.locator("#o-chat [data-input]").fill("Décris cette facture : date, articles et prix.")
    page.locator("#o-chat [data-send]").click()
    expect(page.locator('.o-msg--ai:not(.is-live)')).to_have_count(1, timeout=15000)
    expect(page.locator(".o-msg--ai").last).to_contain_text("Fichiers lus : facture-exemple-market.pdf")
    sent = [r for r in fake_llm.requests if "facture-exemple-market.pdf" in str(r)][-1]["messages"][-1]["content"]
    sent = sent if isinstance(sent, str) else " ".join(p.get("text", "") for p in sent if isinstance(p, dict))
    assert "14/11/2026" in sent and "FACTURE N° F-2026-118734" in sent
    for name, qty, price in ITEMS:
        assert f"{name}\t{qty}\t{price}" in sent
    services.docling_text = None
    j.shot("06-chat-invoice-pdf")
    assert not j.errors, j.errors


def sidebar_width(page):
    return page.evaluate("document.querySelector('.o-sidebar').getBoundingClientRect().width")


@pytest.mark.parametrize("width,height", [(1280, 1000), (1440, 900)])
@pytest.mark.parametrize("with_messages", [False, True])
def test_062_sidebar_after_expanding_ask_ai(browser, server062, shots, fake_llm, width, height, with_messages):
    folder = shots / "0.6.2"
    folder.mkdir(parents=True, exist_ok=True)
    j = Journey(browser, server062, folder)
    page = j.page
    page.set_viewport_size({"width": width, "height": height})
    sign_in(j)
    j.go("/admin?tab=models")
    add_compatible_provider(page, fake_llm.url)
    ensure_installed(page, j.url, "notes")
    ensure_added(page, j.url, "notes")
    for path in ("/today", "/apps/notes/"):
        page.evaluate("sessionStorage.clear()")
        j.go(path)
        assert "404" not in page.title()
        if "is-collapsed" in (page.locator(".o-shell").get_attribute("class") or ""):     # start unfolded
            page.locator(".o-shell form.js-collapse button:visible").first.click()
            expect(page.locator(".o-shell")).not_to_have_class(re.compile("is-collapsed"))
        page.locator("[data-askai]:visible").first.click()
        panel = page.locator("#o-askai")
        expect(panel).to_be_visible()
        if with_messages:
            panel.locator("[data-input]").fill("Bonjour")
            panel.locator("[data-input]").press("Enter")
            expect(panel.locator(".o-msg--ai:not(.is-live)")).to_have_count(1, timeout=15000)
        with page.expect_navigation():
            panel.locator("[data-ask-open]").click()
        page.wait_for_load_state("networkidle")
        assert re.search(r"/chat(/\d+)?$", page.url)
        expect(page.locator("html")).not_to_have_class(re.compile(r"\baskai-fold\b"))
        assert sidebar_width(page) > 200                                                # unfolded, as left
        if not with_messages and path == "/today":
            j.shot(f"07-chat-after-expand-{width}")
        toggle = page.locator(".o-shell form.js-collapse button:visible").first
        toggle.click()
        expect(page.locator(".o-shell")).to_have_class(re.compile("is-collapsed"))
        page.wait_for_function("document.querySelector('.o-sidebar').getBoundingClientRect().width < 100")
        if not with_messages and path == "/today":
            j.shot(f"08-chat-sidebar-folded-{width}")
        page.locator(".o-shell form.js-collapse button:visible").first.click()
        expect(page.locator(".o-shell")).not_to_have_class(re.compile("is-collapsed"))
        page.wait_for_function("document.querySelector('.o-sidebar').getBoundingClientRect().width > 200")
    assert not j.errors, j.errors
