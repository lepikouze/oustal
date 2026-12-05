"""Oustal 0.6.1 in a real browser, on a server of its own (fresh data, the fake model server, the fake web search,
document reading and Whisper services of tests/fake_services.py).

1. Settings → Assistant: three services, each off with its fields hidden; switched on, their fields show, are saved
   and tested.
2. The chat composer's "+" menu: attach files, dictate, web search (Off / Auto / Always) with its status line.
3. A PDF and a text file attached (file chooser, then a chip removed before sending); the message shows its files and
   the model read them. A picture refused for a model that does not read pictures.
4. Web search: "Always" gives numbered sources under the answer; "Auto" lets the model call the tool; "Off" sends none.
5. Dictation with a fake microphone (getUserMedia and MediaRecorder replaced in the page): the pulsing button, the
   text put in the message box (not sent); a refused microphone shows a message; the Ask AI panel has the mic too.
6. Services switched off: nothing of them is left in the chat.

Screenshots in $E2E_SHOTS/0.6.1 (light, device scale 1). Every wait is on a response or an element, never a delay.
"""
from __future__ import annotations

import io
import re
import sys
import zlib

import pytest
from playwright.sync_api import expect

from conftest import ROOT, oustal_server
from test_journey import Journey, add_compatible_provider
from test_lot1_journey import sign_in

sys.path.insert(0, str(ROOT / "tests"))
from fake_services import WHISPER_MODEL, FakeServices  # noqa: E402

FAKE_MIC = """
(() => {
  const mode = window.__micMode || "ok";
  navigator.mediaDevices.getUserMedia = async () => {
    if ((window.__micMode || mode) === "denied") { throw new DOMException("denied", "NotAllowedError"); }
    return { getTracks: () => [{ stop() {} }] };
  };
  class FakeRecorder {
    constructor(stream, opts) { this.mimeType = (opts && opts.mimeType) || "audio/webm"; this.state = "inactive"; this.l = {}; }
    static isTypeSupported(t) { return t.startsWith("audio/webm"); }
    addEventListener(name, fn) { (this.l[name] = this.l[name] || []).push(fn); }
    start() { this.state = "recording"; }
    stop() {
      this.state = "inactive";
      // __micReal: a real recording (0.5 s of a 440 Hz tone, 48 kHz WAV bytes under a webm type), decodable by the page
      const blob = window.__micReal ? (() => {
        const rate = 48000, n = rate / 2, v = new DataView(new ArrayBuffer(44 + n * 2));
        const s = (at, t) => [...t].forEach((c, i) => v.setUint8(at + i, c.charCodeAt(0)));
        s(0, "RIFF"); v.setUint32(4, 36 + n * 2, true); s(8, "WAVE"); s(12, "fmt "); v.setUint32(16, 16, true);
        v.setUint16(20, 1, true); v.setUint16(22, 1, true); v.setUint32(24, rate, true); v.setUint32(28, rate * 2, true);
        v.setUint16(32, 2, true); v.setUint16(34, 16, true); s(36, "data"); v.setUint32(40, n * 2, true);
        for (let i = 0; i < n; i++) { v.setInt16(44 + i * 2, Math.sin(i * 2 * Math.PI * 440 / rate) * 12000, true); }
        return new Blob([v.buffer], { type: "audio/webm" });
      })() : new Blob([new Uint8Array([26, 69, 223, 163, 1, 2, 3, 4])], { type: "audio/webm" });
      (this.l.dataavailable || []).forEach((fn) => fn({ data: blob }));
      setTimeout(() => (this.l.stop || []).forEach((fn) => fn()), 0);
    }
  }
  window.MediaRecorder = FakeRecorder;
})();
"""


@pytest.fixture(scope="module")
def server061(tmp_path_factory):
    with oustal_server(tmp_path_factory.mktemp("oustal-061"), apps=()) as srv:
        yield srv


@pytest.fixture(scope="module")
def services():
    fake = FakeServices().start()
    yield fake
    fake.stop()


def pdf(lines):
    content = "BT /F1 11 Tf 50 780 Td " + " ".join(f"({ln}) Tj 0 -16 Td" for ln in lines) + " ET"
    stream = zlib.compress(content.encode("latin-1"))
    body = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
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


def png():
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (64, 48), (90, 140, 200)).save(out, "PNG")
    return out.getvalue()


def go(j, path):
    j.go(path)


def switch(page, name, on):
    """0.6.2: the switch is saved without a reload, its card drawn again (integrations.js)."""
    box = page.locator(f'[data-integration-switch="{name}"]')
    if box.is_checked() != on:
        with page.expect_response(lambda r: r.url.endswith(f"/admin/assistant/{name}") and r.request.method == "POST"):
            box.click()
    expect(page.locator(f'[data-integration-switch="{name}"]')).to_be_checked(checked=on)
    expect(page.locator(f'[data-integration="{name}"] [name="url"]')).to_have_count(1 if on else 0)
    expect(page.locator(f'[data-integration-switch="{name}"]')).to_be_enabled()


def save_service(page, name, values, action="save"):
    panel = page.locator(f'[data-integration="{name}"]')
    for field, value in values.items():
        panel.locator(f'[name="{field}"]').fill(value)
    with page.expect_navigation():
        panel.locator(f'button[value="{action}"]').click()


def wait_answer(page, n):
    expect(page.locator('.o-msg--ai:not(.is-live)')).to_have_count(n, timeout=15000)
    expect(page.locator(".o-msg.is-live")).to_have_count(0)


def open_plus(page):
    page.locator("[data-plus-btn]").click()
    menu = page.locator("#o-plus-menu")
    expect(menu).to_be_visible()
    return menu


def set_web(page, mode):
    menu = open_plus(page)
    menu.locator('[data-plus="web"]').click()
    expect(menu.locator("[data-plus-web]")).to_be_visible()
    menu.locator(f'[data-web-mode="{mode}"]').click()
    expect(menu).to_be_hidden()


def test_061_journey(browser, server061, shots, fake_llm, services, tmp_path):
    folder = shots / "0.6.1"
    folder.mkdir(parents=True, exist_ok=True)
    j = Journey(browser, server061, folder)
    page = j.page
    page.add_init_script(FAKE_MIC)
    sign_in(j)
    j.go("/admin?tab=models")
    add_compatible_provider(page, fake_llm.url)

    # 1. Settings → Assistant
    j.go("/admin?tab=assistant")
    expect(page.locator('[data-integration] [name="url"]')).to_have_count(0)
    j.go("/chat")
    expect(page.locator("[data-mic]:visible")).to_have_count(0)
    expect(page.locator("[data-web-status]")).to_have_count(0)
    j.go("/admin?tab=assistant")
    for name in ("searxng", "docling", "whisper"):
        switch(page, name, True)
    expect(page.locator('[data-integration] [name="url"]')).to_have_count(3)
    save_service(page, "searxng", {"url": services.url}, action="test")
    expect(page.locator(".o-toast, .o-flash, [role=status]").filter(has_text="La recherche répond")).to_have_count(1)
    save_service(page, "docling", {"url": services.url}, action="test")
    save_service(page, "whisper", {"url": services.url, "model": WHISPER_MODEL}, action="test")
    expect(page.locator("body")).to_contain_text("Le service répond.")
    expect(page.locator(".o-chip--ok")).to_have_count(3)
    page.evaluate("document.querySelectorAll('.o-toast').forEach(t => t.remove())")
    j.shot("01-settings-assistant", full=True)

    # 2. The "+" menu and the status line
    j.go("/chat")
    expect(page.locator("[data-web-status]")).to_contain_text("Recherche web : Auto")
    menu = open_plus(page)
    expect(menu.locator('[data-plus="attach"]')).to_be_visible()
    expect(menu.locator('[data-plus="dictate"]')).to_be_visible()
    expect(menu.locator('[data-plus="web"]')).to_contain_text("Auto")
    j.shot("02-composer-plus-menu")
    menu.locator('[data-plus="web"]').click()
    expect(menu.locator('[data-web-mode="auto"]')).to_have_attribute("aria-checked", "true")
    j.shot("03-composer-web-submenu")
    page.keyboard.press("Escape")

    # 3. Files: a PDF and a text file (and one taken back), sent with the question
    notes = tmp_path / "liste-courses.txt"
    notes.write_text("Pain\nLait\nPommes\n", encoding="utf-8")
    invoice = tmp_path / "facture-edf.pdf"
    invoice.write_bytes(pdf(("Facture EDF", "Total 42 EUR")))
    extra = tmp_path / "en-trop.txt"
    extra.write_text("à retirer", encoding="utf-8")
    with page.expect_file_chooser() as fc:
        open_plus(page).locator('[data-plus="attach"]').click()
    fc.value.set_files([str(invoice), str(notes), str(extra)])
    chips = page.locator("[data-attachments] .o-msg-file")
    expect(chips).to_have_count(3)
    expect(page.locator("[data-attachments] .is-uploading")).to_have_count(0)
    with page.expect_response(lambda r: "/api/chat/files/" in r.url and r.request.method == "DELETE"):
        chips.filter(has_text="en-trop.txt").locator("[data-file-remove]").click()
    expect(chips).to_have_count(2)
    page.locator("#o-chat [data-input]").fill("Que disent ces fichiers ?")
    j.shot("04-composer-with-files")
    page.locator("#o-chat [data-send]").click()
    wait_answer(page, 1)
    user = page.locator(".o-msg--user").last
    expect(user.locator(".o-msg-file")).to_have_count(2)
    expect(page.locator(".o-msg--ai").last).to_contain_text(re.compile(r"Fichiers lus : (facture-edf\.pdf, liste-courses\.txt|liste-courses\.txt, facture-edf\.pdf)"))
    expect(page.locator("[data-attachments] .o-msg-file")).to_have_count(0)
    j.shot("05-message-with-files")
    page.reload()
    expect(page.locator(".o-msg--user").last.locator(".o-msg-file")).to_have_count(2)

    # A picture, for a model that does not read pictures: refused before sending, the chip stays
    pic = tmp_path / "photo.png"
    pic.write_bytes(png())
    page.locator("[data-file-input]").set_input_files(str(pic))
    expect(page.locator("[data-attachments] .o-msg-file--image img")).to_have_count(1)
    page.locator("#o-chat [data-input]").fill("Que vois-tu ?")
    page.locator("#o-chat [data-send]").click()
    expect(page.locator(".o-toast").filter(has_text="ne lit pas les images")).to_be_visible()
    expect(page.locator(".o-msg--user")).to_have_count(1)
    page.locator("[data-attachments] [data-file-remove]").click()
    expect(page.locator("[data-attachments]")).to_be_hidden()

    # 4. Web search: Always, then Auto, then Off
    j.go("/chat")
    set_web(page, "always")
    expect(page.locator("[data-web-status]")).to_contain_text("Recherche web : Toujours")
    page.locator("#o-chat [data-input]").fill("Quel temps fera-t-il demain ?")
    page.locator("#o-chat [data-send]").click()
    wait_answer(page, 1)
    answer = page.locator(".o-msg--ai").last
    expect(answer.locator(".o-sources-list li")).to_have_count(2)
    expect(answer.locator(".o-sources-list a").first).to_have_attribute("href", "https://example.org/1")
    expect(answer.locator(".o-sources-list a").first).to_have_attribute("target", "_blank")
    j.shot("06-answer-with-sources")
    page.reload()
    expect(page.locator("[data-web-status]")).to_contain_text("Toujours")               # kept with the conversation
    expect(page.locator(".o-sources-list li")).to_have_count(2)

    j.go("/chat")
    page.locator("#o-chat [data-input]").fill("Cherche sur le web la météo à Rodez")
    page.locator("#o-chat [data-send]").click()
    wait_answer(page, 1)
    answer = page.locator(".o-msg--ai").last
    expect(answer.locator(".o-tools")).to_contain_text("Recherche web")
    expect(answer.locator(".o-sources-list li")).to_have_count(1)
    expect(answer).to_contain_text("[1]")

    set_web(page, "off")
    expect(page.locator("[data-web-status]")).to_contain_text("Désactivée")
    page.locator("#o-chat [data-input]").fill("Cherche sur le web autre chose")
    page.locator("#o-chat [data-send]").click()
    wait_answer(page, 2)
    expect(page.locator(".o-msg--ai").last.locator(".o-sources")).to_have_count(0)
    assert "web_search" not in str(fake_llm.requests[-1].get("tools") or [])

    # 5. Dictation with a fake microphone
    j.go("/chat")
    mic = page.locator("#o-chat [data-mic]")
    expect(mic).to_be_visible()
    page.locator("#o-chat [data-input]").fill("Note :")
    mic.click()
    expect(mic).to_have_class(re.compile("is-recording"))
    expect(mic).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#o-chat [data-status]")).to_contain_text("À l'écoute")
    j.shot("07-dictation-recording")
    with page.expect_response(lambda r: r.url.endswith("/api/transcribe")) as resp:
        mic.click()
    assert resp.value.ok
    sent = [raw for path, _h, raw in services.requests if path.startswith("/v1/audio/transcriptions") and b"warmup.wav" not in raw][-1]
    assert b'filename="dictation.webm"' in sent          # not decodable by the browser: sent as recorded (0.6.2)
    expect(page.locator("#o-chat [data-input]")).to_have_value(f"Note : Bonjour, ceci est une dictée ({WHISPER_MODEL})")
    expect(mic).not_to_have_class(re.compile("is-recording"))
    expect(page.locator(".o-msg")).to_have_count(0)                                     # never sent by itself
    j.shot("08-dictation-done")
    # From the "+" menu too
    page.locator("#o-chat [data-input]").fill("")
    open_plus(page).locator('[data-plus="dictate"]').click()
    expect(mic).to_have_class(re.compile("is-recording"))
    with page.expect_response(lambda r: r.url.endswith("/api/transcribe")):
        mic.click()
    expect(page.locator("#o-chat [data-input]")).to_have_value(re.compile("^Bonjour, ceci est une dictée"))
    # A real recording is sent as 16 kHz mono WAV, which every Whisper server reads (0.6.2)
    page.evaluate("window.__micReal = true")
    page.locator("#o-chat [data-input]").fill("")
    mic.click()
    expect(mic).to_have_class(re.compile("is-recording"))
    with page.expect_response(lambda r: r.url.endswith("/api/transcribe")) as resp:
        mic.click()
    assert resp.value.ok
    sent = [raw for path, _h, raw in services.requests if path.startswith("/v1/audio/transcriptions") and b"warmup.wav" not in raw][-1]
    wav = sent[sent.index(b"RIFF"):]
    assert b'filename="dictation.wav"' in sent and b"Content-Type: audio/wav" in sent and wav[8:16] == b"WAVEfmt "
    assert int.from_bytes(wav[22:24], "little") == 1 and int.from_bytes(wav[24:28], "little") == 16000
    assert 7900 <= int.from_bytes(wav[40:44], "little") // 2 <= 8100                    # 0.5 s at 16 kHz
    expect(page.locator("#o-chat [data-input]")).to_have_value(re.compile("^Bonjour, ceci est une dictée"))
    page.evaluate("window.__micReal = false")
    # A refused microphone
    page.evaluate("window.__micMode = 'denied'")
    mic.click()
    expect(page.locator(".o-toast").filter(has_text="Le micro est bloqué")).to_be_visible()
    expect(mic).not_to_have_class(re.compile("is-recording"))
    page.evaluate("window.__micMode = 'ok'")
    # The Ask AI panel has the microphone
    j.go("/today")
    page.locator("[data-askai]").first.click()
    panel = page.locator("#o-askai")
    expect(panel).to_be_visible()
    expect(panel.locator("[data-mic]")).to_be_visible()
    expect(panel.locator("[data-plus-btn]")).to_have_count(0)
    with page.expect_response(lambda r: r.url.endswith("/api/transcribe")):
        panel.locator("[data-mic]").click()
        panel.locator("[data-mic]").click()
    expect(panel.locator("[data-input]")).to_have_value(re.compile("^Bonjour"))
    panel.locator("[data-ask-close]").click()

    # 6. Everything off: nothing left in the chat
    j.go("/admin?tab=assistant")
    for name in ("searxng", "docling", "whisper"):
        switch(page, name, False)
    expect(page.locator('[data-integration] [name="url"]')).to_have_count(0)
    j.go("/chat")
    expect(page.locator("[data-mic]")).to_have_count(0)
    expect(page.locator("[data-web-status]")).to_have_count(0)
    open_plus(page)
    expect(page.locator('#o-plus-menu [data-plus="dictate"]')).to_have_count(0)
    expect(page.locator('#o-plus-menu [data-plus="web"]')).to_have_count(0)
    expect(page.locator('#o-plus-menu [data-plus="attach"]')).to_be_visible()
    assert not j.errors, j.errors
