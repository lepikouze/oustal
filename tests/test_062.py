"""Oustal 0.6.2 (bug fixes): Settings → Assistant switches saved without a reload, Whisper's model chosen from the
server's list, the dictation warm-up, and PDF attachments read whole (filters, two-byte fonts, kerning, tables,
docling-serve checked against the core's reader).

The services are fakes on 127.0.0.1 (tests/fake_services.py); the PDFs are made here, byte by byte, the way common
generators write them (a browser's "print to PDF", fpdf-style two-byte fonts, ReportLab's ASCII85 + Flate streams)."""
from __future__ import annotations

import base64
import io
import json
import time
import zlib

import pytest

from ai_kit import ai, llm_server, post_json, token  # noqa: F401
from fake_services import WHISPER_MODEL, FakeServices
from oustal import config, integrations, pdftext
from oustal.ai import files as files_mod


@pytest.fixture
def svc():
    fake = FakeServices().start()
    yield fake
    fake.stop()


@pytest.fixture(autouse=True)
def _fresh_warmups():
    integrations._warm.clear()
    yield
    integrations._warm.clear()


# --- Settings → Assistant -----------------------------------------------------------------------------------------------

def test_switch_from_the_page_answers_json_without_a_flash(ai):
    c, core = ai.client, ai.core
    r = c.post("/admin/assistant/searxng", data={"_csrf": token(c), "action": "toggle", "enabled": "1"},
               headers={"X-Requested-With": "fetch"}, follow_redirects=False)
    assert r.status_code == 200 and r.json() == {"ok": True, "enabled": True}
    assert core.settings.get("searxng")["enabled"] is True
    page = c.get("/admin?tab=assistant").text
    assert "o-toast" not in page                                   # no flash left for the next page
    assert 'data-assistant-settings' in page and "/static/integrations.js" in page
    assert "data-autosubmit" not in page                           # the switches are integrations.js's
    r = c.post("/admin/assistant/searxng", data={"_csrf": token(c), "action": "toggle"}, headers={"X-Requested-With": "fetch"})
    assert r.json() == {"ok": True, "enabled": False}
    # Without the header (no script): the redirect and its flash, as before
    r = c.post("/admin/assistant/searxng", data={"_csrf": token(c), "action": "toggle", "enabled": "1"}, follow_redirects=False)
    assert r.status_code == 303


def models(client, url, **extra):
    return post_json(client, "/admin/assistant/whisper/models", {"url": url, **extra})


def test_whisper_models_speaches_keeps_speech_recognition(ai, svc):
    r = models(ai.client, svc.url)
    assert r.status_code == 200
    d = r.json()
    assert d == {"models": [WHISPER_MODEL, "Systran/faster-whisper-small"], "selected": WHISPER_MODEL, "filtered": True}
    # The current model is kept selected; an address given with /v1 works too
    d = models(ai.client, svc.url + "/v1/", model="Systran/faster-whisper-small").json()
    assert d["selected"] == "Systran/faster-whisper-small"


def test_whisper_models_llama_swap_lists_everything_whisper_first(ai, svc):
    svc.models_style = "llama-swap"
    d = models(ai.client, svc.url).json()
    assert d["filtered"] is False and d["selected"] == "whisper-large-v3-turbo"
    assert d["models"] == ["whisper-large-v3-turbo", "qwen3-30b-a3b", "gemma-3-12b", "nomic-embed"]
    # No hint and no "whisper" in any name: nothing preselected
    d = integrations.whisper_models(ai.core, svc.url, current="")
    assert d["selected"] == "whisper-large-v3-turbo"
    svc.models_style = "empty"
    r = models(ai.client, svc.url)
    assert r.status_code == 200 and "liste de ses modèles" in r.json()["error"]
    svc.models_style = "none"
    assert "liste de ses modèles" in models(ai.client, svc.url).json()["error"]


def test_whisper_models_key_errors_and_access(ai, svc):
    c, core = ai.client, ai.core
    svc.key = "wk"
    assert "refuse la clé" in models(c, svc.url).json()["error"]
    assert models(c, svc.url, api_key="wk").json()["models"]
    assert [h.get("Authorization") for p, h, _ in svc.requests if p == "/v1/models"][-1] == "Bearer wk"
    core.settings.save("whisper", {"api_key": "wk"})                # the saved key, when none is typed
    assert models(c, svc.url).json()["selected"] == WHISPER_MODEL
    assert "http://" in models(c, "ftp://x").json()["error"]
    assert "http://" in models(c, "").json()["error"]
    assert "injoignable" in models(c, "http://127.0.0.1:9").json()["error"]
    # CSRF and administrators only
    assert c.post("/admin/assistant/whisper/models", json={"url": svc.url}).status_code == 403
    r = post_json(ai.member, "/admin/assistant/whisper/models", {"url": svc.url})
    assert r.status_code in (403, 303, 404)


def test_whisper_settings_page_has_the_chooser(ai, svc):
    c, core = ai.client, ai.core
    core.settings.save("whisper", {"enabled": True, "url": svc.url, "model": WHISPER_MODEL})
    page = c.get("/admin?tab=assistant").text
    assert "data-whisper-models" in page and 'name="model"' in page and "data-whisper-status" in page
    assert "Autre (saisir le nom)" in page


# --- Dictation warm-up ------------------------------------------------------------------------------------------------

def wait_for(check, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return check()


def test_warmup_sends_a_silent_wav_once_a_minute(ai, svc):
    c, core = ai.client, ai.core
    hdr = {"X-CSRF-Token": token(c)}
    assert c.post("/api/transcribe/warmup", headers=hdr).status_code == 404            # Whisper off
    core.settings.save("whisper", {"enabled": True, "url": svc.url, "model": WHISPER_MODEL, "api_key": "wk"})
    svc.key = "wk"
    assert c.post("/api/transcribe/warmup").status_code == 403                         # CSRF header
    r = c.post("/api/transcribe/warmup", headers=hdr)
    assert r.status_code == 202 and r.json() == {"ok": True, "started": True}
    assert wait_for(lambda: svc.warmups == 1)
    path, headers, raw = [x for x in svc.requests if x[0] == "/v1/audio/transcriptions"][-1]
    assert headers["Authorization"] == "Bearer wk" and WHISPER_MODEL.encode() in raw and b'name="language"\r\n\r\nfr' in raw
    # Again at once: nothing sent (once a minute per server), for anyone
    r = c.post("/api/transcribe/warmup", headers=hdr)
    assert r.status_code == 200 and r.json()["started"] is False
    assert ai.member.post("/api/transcribe/warmup", headers={"X-CSRF-Token": token(ai.member)}).json()["started"] is False
    time.sleep(0.2)
    assert svc.warmups == 1
    # A minute later: again
    assert integrations.warm_up(core, now=time.monotonic() + integrations.WARMUP_EVERY + 1) is True
    assert wait_for(lambda: svc.warmups == 2)


def test_warmup_never_fails(ai, svc):
    core = ai.core
    core.settings.save("whisper", {"enabled": True, "url": "http://127.0.0.1:9", "model": "m"})
    assert integrations.warm_up(core) is True                    # unreachable: started, its error ignored
    core.settings.save("whisper", {"url": svc.url})
    svc.key = "other"                                            # refused key: ignored too
    assert integrations.warm_up(core) is True
    assert wait_for(lambda: any(p == "/v1/audio/transcriptions" for p, _, _ in svc.requests))
    assert svc.warmups == 0
    core.settings.save("whisper", {"enabled": False})
    assert integrations.warm_up(core) is False


def test_silent_wav_is_valid():
    import wave
    with wave.open(io.BytesIO(integrations.silent_wav()), "rb") as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, 16000) and w.getnframes() == 8000


# --- PDF attachments read whole ----------------------------------------------------------------------------------------

ITEMS = [("Lait demi-écrémé 1 L x6", "1", "6,54 €"), ("Pain de campagne 400 g", "2", "3,10 €"),
         ("Pommes Golden 1 kg", "1", "2,49 €"), ("Café moulu pur arabica 250 g", "3", "11,97 €"),
         ("Lessive liquide 2 L", "1", "8,90 €"), ("Yaourts nature x12", "1", "3,25 €"),
         ("Beurre doux 250 g", "2", "5,18 €"), ("Eau minérale 6 x 1,5 L", "1", "2,94 €")]
HEADER = ["FACTURE N° F-2026-118734", "Magasin Exemple Market — 12 rue de l'Exemple, 75000 Paris",
          "Date de la facture : 14/11/2026 — Caisse 4 — Ticket 0087"]
LEGAL = "Exemple Market SAS - RCS Paris 000 000 000 - Conservez ce document."


def build_pdf(objects: list[bytes], pages: list[int], root_extra=b"") -> bytes:
    """A PDF from numbered object bodies (object i+1 is ``objects[i]``; streams included); ``pages`` are the numbers
    of the page objects (their /Parent is filled in). Object 1 is the catalogue, 2 the page tree: leave them None."""
    objects = list(objects)
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R " + root_extra + b">>"
    objects[1] = b"<< /Type /Pages /Kids [" + b" ".join(b"%d 0 R" % p for p in pages) + b"] /Count %d >>" % len(pages)
    out = io.BytesIO()
    out.write(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, body in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % i + body + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for o in offsets:
        out.write(b"%010d 00000 n \n" % o)
    out.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref))
    return out.getvalue()


def stream(data: bytes, filters=("FlateDecode",), extra=b"") -> bytes:
    raw = data
    for f in reversed(filters):
        if f == "FlateDecode":
            raw = zlib.compress(raw)
        elif f == "ASCII85Decode":
            raw = base64.a85encode(raw, wrapcol=72) + b"~>"
        elif f == "ASCIIHexDecode":
            raw = raw.hex().encode() + b">"
    names = b" ".join(b"/" + f.encode() for f in filters)
    flt = (b"/Filter [" + names + b"] " if len(filters) > 1 else b"/Filter " + names + b" ") if filters else b""
    return b"<< " + flt + extra + b"/Length %d >>\nstream\n" % len(raw) + raw + b"\nendstream"


class CidFont:
    """A two-byte (Type0, Identity-H) font as PDF writers embed a subset: codes 1, 2, 3… given in the order the
    characters are first met, a /ToUnicode map and a /W widths array (no glyphs: this reader never draws)."""

    def __init__(self, text: str):
        self.codes = {}
        for ch in text:
            self.codes.setdefault(ch, len(self.codes) + 1)

    def width(self, ch):
        return 280 if ch == " " else 300 if ch in ".,:;'" else 560

    def encode(self, text: str) -> bytes:
        return b"".join(self.codes[ch].to_bytes(2, "big") for ch in text)

    def literal(self, text: str) -> bytes:
        raw = self.encode(text)
        return b"(" + raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)").replace(b"\r", b"\\r") + b")"

    def hexa(self, text: str) -> bytes:
        return b"<" + self.encode(text).hex().upper().encode() + b">"

    def objects(self, first: int, filters=("FlateDecode",)) -> list[bytes]:
        """[font, descendant, ToUnicode] numbered first, first + 1, first + 2."""
        pairs = sorted((c, ch) for ch, c in self.codes.items())
        cmap = (b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n/CMapName /Adobe-Identity-UCS def\n"
                b"1 begincodespacerange <0000> <FFFF> endcodespacerange\n%d beginbfchar\n" % len(pairs)
                + b"".join(b"<%04X> <%s>\n" % (c, ch.encode("utf-16-be").hex().upper().encode()) for c, ch in pairs)
                + b"endbfchar\nendcmap\nCMapName currentdict /CMap defineresource pop end end")
        widths = b" ".join(b"%d" % self.width(ch) for _, ch in pairs)
        return [b"<< /Type /Font /Subtype /Type0 /BaseFont /AAAAAA+DejaVuSans /Encoding /Identity-H "
                b"/DescendantFonts [%d 0 R] /ToUnicode %d 0 R >>" % (first + 1, first + 2),
                b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /AAAAAA+DejaVuSans /CIDSystemInfo << /Registry (Adobe) "
                b"/Ordering (Identity) /Supplement 0 >> /DW 1000 /W [1 [" + widths + b"]] /CIDToGIDMap /Identity >>",
                stream(cmap, filters)]

    def advance(self, text, size):
        return sum(self.width(ch) for ch in text) / 1000 * size


def everything():
    return " ".join(HEADER + ["Article Qté Montant TTC", "Total TTC : 37,37 €", "Payé par carte bancaire le 14/11/2026"]
                    + [" ".join(r) for r in ITEMS])


def fpdf_like_invoice() -> bytes:
    """The body in a two-byte font written as literal strings (fpdf2 and others), the table drawn cell by cell, the
    legal line at the bottom in Helvetica. Reader 0.6.1 gave the model symbols for the body and only this line."""
    font = CidFont(everything())
    ops = [b"BT /F1 16.00 Tf ET", b"BT 31.18 794.57 Td " + font.literal(HEADER[0]) + b" Tj ET", b"BT /F1 10.00 Tf ET"]
    ops += [b"BT 31.18 %.2f Td " % (770 - 14 * i) + font.literal(line) + b" Tj ET" for i, line in enumerate(HEADER[1:])]
    y = 720
    for row in [("Article", "Qté", "Montant TTC")] + ITEMS:
        for x, cell in zip((31.18, 330.0, 450.0), row):
            ops.append(b"28.35 %.2f 179.53 20.00 re S" % (y - 7))
            ops.append(b"BT %.2f %.2f Td " % (x, y) + font.literal(cell) + b" Tj ET")
        y -= 20
    ops += [b"BT %.2f %.2f Td " % (330.0, y - 10) + font.literal("Total TTC : 37,37 €") + b" Tj ET",
            b"BT 31.18 %.2f Td " % (y - 30) + font.literal("Payé par carte bancaire le 14/11/2026") + b" Tj ET",
            b"BT /F2 7.00 Tf ET", b"BT 31.18 40.00 Td (" + LEGAL.encode("latin-1") + b") Tj ET"]
    objs = [None, None,
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595.28 841.89] /Contents 4 0 R /Resources 5 0 R >>",
            stream(b"\n".join(ops)),
            b"<< /Font << /F1 6 0 R /F2 9 0 R >> /ProcSet [/PDF /Text] >>"]
    objs += font.objects(6)
    objs += [b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    return build_pdf(objs, [3])


def browser_like_invoice() -> bytes:
    """As a browser prints a page: a flipped, scaled matrix, hex strings in a two-byte font, words cut where the font
    kerns them and placed with "x 0 Td" (no space between), each table cell its own text block, the columns drawn
    one after the other, the legal text first in the stream."""
    font = CidFont(everything() + LEGAL)
    ops = [b".23999999 0 0 -.23999999 0 841.89 cm", b"q", b"3.125 0 0 3.125 0 0 cm",
           b"BT /F4 7 Tf 1 0 0 -1 30 1080 Tm " + font.hexa(LEGAL) + b" Tj ET"]

    def kerned(text, x, y, size):
        parts = [text[:1], text[1:8], text[8:]]                    # "F" | "ACTURE " | "N° F-…": cut inside words
        out = [b"BT /F4 %d Tf 1 0 0 -1 %.2f %.2f Tm" % (size, x, y)]
        for i, p in enumerate(parts):
            if i:
                out.append(b"%.6f 0 Td" % font.advance(parts[i - 1], size))
            out.append(font.hexa(p) + b" Tj")
        return b" ".join(out) + b" ET"
    ops.append(kerned(HEADER[0], 30, 49, 20))
    ops += [kerned(line, 30, 77 + 13 * i, 11) for i, line in enumerate(HEADER[1:])]
    for col, x in enumerate((30, 520, 640)):
        for k, row in enumerate([("Article", "Qté", "Montant TTC")] + ITEMS):
            ops.append(b"BT /F4 11 Tf 1 0 0 -1 %d %d Tm " % (x, 140 + 28 * k) + font.hexa(row[col]) + b" Tj ET")
    ops += [b"BT /F4 12 Tf 1 0 0 -1 520 420 Tm " + font.hexa("Total TTC : 37,37 €") + b" Tj ET",
            b"BT /F4 11 Tf 1 0 0 -1 30 440 Tm " + font.hexa("Payé par carte bancaire le 14/11/2026") + b" Tj ET", b"Q"]
    objs = [None, None,
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595.92 842.88] /Contents 4 0 R "
            b"/Resources << /Font << /F4 5 0 R >> >> >>",
            stream(b"\n".join(ops))]
    objs += font.objects(5)
    return build_pdf(objs, [3])


def reportlab_like_invoice() -> bytes:
    """ReportLab's way: ASCII85 then Flate on every stream (0.6.1 read none of them), standard Helvetica without
    widths, the body in a Form XObject placed with a matrix, the legal lines drawn before it."""
    body = [b"BT /F1 18 Tf 1 0 0 1 40 790 Tm (" + HEADER[0].encode("cp1252") + b") Tj ET"]
    body += [b"BT /F1 10 Tf 1 0 0 1 40 %d Tm (" % (770 - 14 * i) + line.encode("cp1252").replace(b"'", b"\\'") + b") Tj ET"
             for i, line in enumerate(HEADER[1:])]
    for k, row in enumerate([("Article", "Qté", "Montant TTC")] + ITEMS):
        y = 720 - 18 * k
        body.append(b"BT /F1 10 Tf 1 0 0 1 40 %d Tm (" % y + row[0].encode("cp1252") + b") Tj ET")
        body.append(b"BT /F1 10 Tf 1 0 0 1 400 %d Tm (" % y + row[1].encode("cp1252") + b") Tj T* ET")
        body.append(b"BT /F1 10 Tf 1 0 0 1 480 %d Tm (" % y + row[2].encode("cp1252") + b") Tj ET")
    body += [b"BT /F1 11 Tf 1 0 0 1 400 540 Tm (Total TTC : 37,37 \x80) Tj ET",
             b"BT /F1 9 Tf 1 0 0 1 40 520 Tm (Pay\xe9 par carte bancaire le 14/11/2026) Tj ET"]
    page = b"BT /F1 6 Tf 1 0 0 1 40 40 Tm (" + LEGAL.encode("cp1252") + b") Tj ET\nq 1 0 0 1 0 -10 cm /FormXob.1 Do Q"
    a85 = ("ASCII85Decode", "FlateDecode")
    objs = [None, None,
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595.27 841.89] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> /XObject << /FormXob.1 6 0 R >> >> >>",
            stream(page, a85),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding /Name /F1 >>",
            stream(b"\n".join(body), a85, extra=b"/Type /XObject /Subtype /Form /BBox [0 0 595.27 841.89] "
                   b"/Matrix [1 0 0 1 0 10] /Resources << /Font << /F1 5 0 R >> >> ")]
    return build_pdf(objs, [3])


def assert_whole(text):
    for line in HEADER:
        assert line in text, line
    for name, qty, price in ITEMS:
        assert f"{name}\t{qty}\t{price}" in text, name                 # one row per line, its cells in order
    assert "Article\tQté\tMontant TTC" in text
    assert "Total TTC : 37,37 €" in text and "Payé par carte bancaire le 14/11/2026" in text
    assert LEGAL in text


@pytest.mark.parametrize("make", [fpdf_like_invoice, browser_like_invoice, reportlab_like_invoice])
def test_invoices_are_read_whole(make):
    data = make()
    text = pdftext.text_of(data, limit=31000)
    assert_whole(text)
    lines = text.splitlines()
    assert lines[0] == HEADER[0] and lines[-1] == LEGAL                  # top to bottom, as the page shows it
    assert "F ACTURE" not in text and "\x00" not in text


def test_filters_and_predictors():
    content = b"BT /F1 12 Tf 72 700 Td (Bonjour le monde) Tj ET"
    font = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    page = b"<< /Type /Page /Parent 2 0 R /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>"
    for filters in [(), ("ASCIIHexDecode",), ("ASCII85Decode",), ("ASCII85Decode", "FlateDecode"),
                    ("ASCIIHexDecode", "FlateDecode")]:
        assert pdftext.text_of(build_pdf([None, None, page, stream(content, filters), font], [3])) == "Bonjour le monde", filters
    # LZW (as old Acrobat wrote it) and Flate with a PNG predictor
    lzw = _lzw_encode(content)
    obj = b"<< /Filter /LZWDecode /Length %d >>\nstream\n" % len(lzw) + lzw + b"\nendstream"
    assert pdftext.text_of(build_pdf([None, None, page, obj, font], [3])) == "Bonjour le monde"
    cols = 8
    rows = [content[i:i + cols].ljust(cols, b" ") for i in range(0, len(content), cols)]
    png = b"".join(b"\x02" + bytes((r[j] - (rows[k - 1][j] if k else 0)) & 0xFF for j in range(cols)) for k, r in enumerate(rows))
    obj = stream(png, extra=b"/DecodeParms << /Predictor 12 /Columns %d >> " % cols)
    assert pdftext.text_of(build_pdf([None, None, page, obj, font], [3])) == "Bonjour le monde"
    # A picture filter: no text, no failure
    obj = b"<< /Filter /DCTDecode /Length 4 >>\nstream\n\xff\xd8\xff\xe0\nendstream"
    assert pdftext.text_of(build_pdf([None, None, page, obj, font], [3])) == ""


def _lzw_encode(data: bytes) -> bytes:
    """LZW with 9 to 12 bit codes and early change, as PDF writes it (enough for a short text)."""
    table = {bytes([i]): i for i in range(256)}
    codes, w = [256], b""
    for ch in data:
        wc = w + bytes([ch])
        if wc in table:
            w = wc
        else:
            codes.append(table[w])
            table[wc] = len(table) + 2
            w = bytes([ch])
    codes += [table[w], 257]
    out, buf, nbits, size, n = bytearray(), 0, 0, 9, 258
    for i, code in enumerate(codes):
        buf, nbits = (buf << size) | code, nbits + size
        while nbits >= 8:
            nbits -= 8
            out.append((buf >> nbits) & 0xFF)
        if 0 < i < len(codes) - 2:
            n += 1
            if n + 1 >= (1 << size) and size < 12:
                size += 1
    if nbits:
        out.append((buf << (8 - nbits)) & 0xFF)
    return bytes(out)


def test_kerning_and_word_gaps():
    """Words cut for kerning stay whole; words placed one by one (no space character) get their space."""
    font = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    page = b"<< /Type /Page /Parent 2 0 R /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>"
    content = (b"BT /F1 10 Tf 72 700 Td [(F) 80 (ACTURE)] TJ ET\n"
               b"BT /F1 10 Tf 72 680 Td (Total) Tj 26 0 Td (TTC) Tj ET\n"            # "Total" is 24.5 wide: a space
               b"BT /F1 10 Tf 72 660 Td [(Mon) -300 (tant)] TJ ET")                  # a wide gap inside TJ: a space
    text = pdftext.text_of(build_pdf([None, None, page, stream(content), font], [3]))
    assert text.splitlines() == ["FACTURE", "Total TTC", "Mon tant"]


def test_attached_pdf_reaches_the_model_whole(ai):
    c = ai.client
    f = c.post("/api/chat/files", files={"file": ("ticket.pdf", fpdf_like_invoice(), "application/pdf")},
               headers={"X-CSRF-Token": token(c)}).json()
    assert f["kind"] == "text" and not f["truncated"] and not f["empty"]
    with ai.core.db.tx() as conn:
        row = files_mod.get(conn, ai.admin["id"], f["id"])
    assert_whole(row["text"])
    block = files_mod.document_block(row)
    assert block.startswith('<file name="ticket.pdf">') and "Café moulu pur arabica 250 g\t3\t11,97 €" in block


def test_docling_is_checked_against_the_core_reader(ai, svc):
    core = ai.core
    data = browser_like_invoice()
    core.settings.save("docling", {"enabled": True, "url": svc.url})
    # docling reads the whole page: its Markdown is kept
    svc.docling_text = "# Facture\n\n" + pdftext.text_of(data, 31000).replace("\t", " | ")
    assert files_mod.read_text(core, "f.pdf", data, "application/pdf").startswith("# Facture")
    # docling takes the body for a picture and gives the legal line only: the core's reader is used
    svc.docling_text = "<!-- image -->\n\n" + LEGAL
    assert_whole(files_mod.read_text(core, "f.pdf", data, "application/pdf"))
    # docling fails: the core's reader too
    svc.docling_fail = True
    assert_whole(files_mod.read_text(core, "f.pdf", data, "application/pdf"))
    # …unless the PDF has no text of its own (a scan): then docling's error is said
    scan = build_pdf([None, None, b"<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>", stream(b"q 1 0 0 1 0 0 cm Q")], [3])
    with pytest.raises(files_mod.FileError) as err:
        files_mod.read_text(core, "scan.pdf", scan, "application/pdf")
    assert err.value.key == "chat.files.err.docling"
    svc.docling_fail = False
    svc.docling_text = "Texte reconnu par OCR, ligne après ligne."
    assert files_mod.read_text(core, "scan.pdf", scan, "application/pdf") == svc.docling_text
    # docling off: the core's reader
    core.settings.save("docling", {"enabled": False})
    assert_whole(files_mod.read_text(core, "f.pdf", data, "application/pdf"))


def test_cut_documents_say_so():
    row = {"name": "long.pdf", "text": "x" * files_mod.TEXT_LIMIT, "truncated": 1}
    block = files_mod.document_block(row)
    assert f"cut after {files_mod.TEXT_LIMIT} characters: only its beginning is given here" in block


def test_version():
    assert config.VERSION == "0.6.2"
