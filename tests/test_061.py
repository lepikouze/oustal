"""Oustal 0.6.1: Settings → Assistant (web search, document reading, dictation, each with its switch), files attached
to chat messages, web search modes with numbered sources, dictation, the page reader's guard against local addresses.

The services are fakes on 127.0.0.1 (tests/fake_services.py), the model the fake OpenAI-compatible server."""
from __future__ import annotations

import io
import json
import re
import time
import zlib

import httpx
import pytest

from ai_kit import ai, events, last, llm_server, post_json, ref, token  # noqa: F401
from fake_services import WHISPER_MODEL, FakeServices
from oustal import config, webfetch
from oustal.ai import files as files_mod, providers, store, websearch


@pytest.fixture
def svc():
    fake = FakeServices().start()
    yield fake
    fake.stop()


def switch_on(core, svc, search=True, docling=True, whisper=True):
    if search:
        core.settings.save("searxng", {"enabled": True, "url": svc.url})
    if docling:
        core.settings.save("docling", {"enabled": True, "url": svc.url})
    if whisper:
        core.settings.save("whisper", {"enabled": True, "url": svc.url, "model": WHISPER_MODEL})


def pdf(lines=("Facture",)):
    """A minimal valid PDF whose page shows ``lines``."""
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


def png(size=(32, 24)):
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", size, (200, 120, 80)).save(out, "PNG")
    return out.getvalue()


def upload(client, name, data, mime="application/octet-stream"):
    return client.post("/api/chat/files", files={"file": (name, data, mime)}, headers={"X-CSRF-Token": token(client)})


def send(client, text, **extra):
    r = post_json(client, "/api/chat/send", {"text": text, **extra})
    assert r.status_code == 200, r.text
    res = r.json()
    return res, events(client, res["turn_id"])


# --- Settings → Assistant ----------------------------------------------------------------------------------------------

def test_settings_switches_hide_fields_and_seal_keys(ai, svc):
    c, core = ai.client, ai.core
    page = c.get("/admin?tab=assistant").text
    for name in ("searxng", "docling", "whisper"):
        assert f'data-integration-switch="{name}"' in page
    assert 'name="url"' not in page                          # every switch off: no field shown
    tok = token(c)
    for name in ("searxng", "docling", "whisper"):
        r = c.post(f"/admin/assistant/{name}", data={"_csrf": tok, "action": "toggle", "enabled": "1"}, follow_redirects=False)
        assert r.status_code == 303
    page = c.get("/admin?tab=assistant").text
    assert page.count('name="url"') == 3 and page.count('name="api_key"') == 2
    # Save with a key: sealed, never shown again
    c.post("/admin/assistant/whisper", data={"_csrf": tok, "action": "save", "url": svc.url + "/v1/", "model": WHISPER_MODEL,
                                             "api_key": "whisper-secret-key"})
    stored = core.settings.get("whisper")
    assert stored["url"] == svc.url + "/v1" and stored["api_key"] == "whisper-secret-key" and stored["has_api_key"]
    with core.db.tx() as conn:
        raw = conn.execute("SELECT value FROM settings WHERE key = 'whisper'").fetchone()[0]
    assert "whisper-secret-key" not in raw
    assert "whisper-secret-key" not in c.get("/admin?tab=assistant").text
    # A bad address is refused
    r = c.post("/admin/assistant/searxng", data={"_csrf": tok, "action": "save", "url": "ftp://x"})
    assert "http:// ou https://" in r.text
    # Off again: fields hidden, and nothing in the chat
    c.post("/admin/assistant/whisper", data={"_csrf": tok, "action": "toggle"})
    assert core.settings.get("whisper")["enabled"] is False and core.settings.get("whisper")["url"] == svc.url + "/v1"
    assert c.get("/admin?tab=assistant").text.count('name="url"') == 2
    # Only admins
    assert ai.member.get("/admin?tab=assistant").status_code in (403, 303, 404)
    assert ai.member.post("/admin/assistant/searxng", data={"_csrf": token(ai.member), "action": "toggle", "enabled": "1"},
                          follow_redirects=False).status_code in (403, 303)


def test_settings_test_buttons(ai, svc):
    c, tok = ai.client, token(ai.client)
    for name in ("searxng", "docling", "whisper"):
        c.post(f"/admin/assistant/{name}", data={"_csrf": tok, "action": "toggle", "enabled": "1"})
    r = c.post("/admin/assistant/searxng", data={"_csrf": tok, "action": "test", "url": svc.url})
    assert "La recherche répond (8 résultats)" in r.text
    svc.json_off = True
    r = c.post("/admin/assistant/searxng", data={"_csrf": tok, "action": "test", "url": svc.url})
    assert "search.formats" in r.text
    r = c.post("/admin/assistant/docling", data={"_csrf": tok, "action": "test", "url": svc.url})
    assert "Le service répond." in r.text
    r = c.post("/admin/assistant/whisper", data={"_csrf": tok, "action": "test", "url": svc.url, "model": "other/model"})
    assert "ne propose pas le modèle" in r.text
    r = c.post("/admin/assistant/whisper", data={"_csrf": tok, "action": "test", "url": svc.url, "model": WHISPER_MODEL})
    assert "Le service répond." in r.text
    svc.key = "k1"
    r = c.post("/admin/assistant/docling", data={"_csrf": tok, "action": "test", "url": svc.url})
    assert "refuse la clé" in r.text
    r = c.post("/admin/assistant/docling", data={"_csrf": tok, "action": "test", "url": svc.url, "api_key": "k1"})
    assert "Le service répond." in r.text
    assert [h.get("X-Api-Key") for p, h, _ in svc.requests if p == "/health"][-1] == "k1"
    r = c.post("/admin/assistant/searxng", data={"_csrf": tok, "action": "test", "url": "http://127.0.0.1:9"})
    assert "injoignable" in r.text


def test_chat_shows_only_what_is_switched_on(ai, svc):
    c, core = ai.client, ai.core
    page = c.get("/chat").text
    assert 'data-plus="attach"' in page and "o-plus-menu" in page        # attaching needs no service
    assert "data-mic " not in page and 'data-plus="dictate"' not in page
    assert "data-web-status" not in page and 'data-plus="web"' not in page
    switch_on(core, svc)
    page = c.get("/chat").text
    assert page.count("data-mic ") == 2                                  # the chat's composer and the Ask AI panel's
    assert 'data-plus="dictate"' in page and 'data-plus="web"' in page and "Recherche web : Auto" in page
    assert page.count("o-plus-menu") >= 1 and page.count('id="o-plus-menu"') == 1
    today = c.get("/today").text
    assert "data-mic " in today and "data-plus-btn" not in today         # the Ask AI panel: dictation only


def test_permissions_policy_allows_the_microphone_here(ai):
    assert ai.client.get("/chat").headers["permissions-policy"] == "camera=(), microphone=(self), geolocation=()"


# --- Attached files ----------------------------------------------------------------------------------------------------

def test_text_and_pdf_files_reach_the_model(ai):
    c, core = ai.client, ai.core
    a = upload(c, "notes.md", "# Courses\nPain, lait".encode(), "text/markdown").json()
    b = upload(c, "facture.pdf", pdf(("Facture EDF", "Total 42 EUR")), "application/pdf").json()
    assert a["kind"] == "text" and b["kind"] == "text" and not a["truncated"] and not b["empty"]
    res, evs = send(c, "Résume ces fichiers", files=[a["id"], b["id"]])
    html = last(evs, "done")["html"]
    assert "Fichiers lus : notes.md, facture.pdf" in html and "Courses" in html
    sent = next(r for r in ai.fake.requests if "facture.pdf" in json.dumps(r))["messages"][-1]["content"]
    assert '<file name="facture.pdf">' in sent and "Facture EDF" in sent and "Total 42 EUR" in sent
    with core.db.tx() as conn:
        msgs = store.messages(conn, res["conversation_id"])
    assert [f["name"] for f in msgs[0]["files"]] == ["notes.md", "facture.pdf"]
    page = c.get(f"/chat/{res['conversation_id']}").text
    assert "o-msg-files" in page and "facture.pdf" in page and f'href="/api/chat/files/{b["id"]}"' in page
    got = c.get(f"/api/chat/files/{a['id']}")
    assert got.status_code == 200 and got.content.startswith(b"# Courses") and "attachment" in got.headers["content-disposition"]
    # The files stay with an edited question
    q = msgs[0]["id"]
    r = post_json(c, f"/api/chat/messages/{q}/edit", {"text": "Résume-les encore"})
    events(c, r.json()["turn_id"])
    with core.db.tx() as conn:
        msgs = store.messages(conn, res["conversation_id"])
    assert [f["name"] for f in msgs[0]["files"]] == ["notes.md", "facture.pdf"]


def test_long_documents_are_cut_with_a_note(ai):
    c = ai.client
    big = ("ligne de texte " * 4000).encode()
    f = upload(c, "long.txt", big, "text/plain").json()
    assert f["truncated"]
    _, evs = send(c, "Lis ça", files=[f["id"]])
    sent = next(r for r in ai.fake.requests if "long.txt" in json.dumps(r) and "chat titles" not in json.dumps(r))["messages"][-1]["content"]
    assert f"cut after {files_mod.TEXT_LIMIT} characters" in sent
    page = ai.client.get(f"/chat/{_last_conv(ai)}").text
    assert "texte tronqué" in page


def _last_conv(ai):
    with ai.core.db.tx() as conn:
        return conn.execute("SELECT id FROM conversations ORDER BY id DESC LIMIT 1").fetchone()[0]


def test_other_documents_need_docling(ai, svc):
    c, core = ai.client, ai.core
    docx = b"PK\x03\x04" + b"\x00" * 200
    r = upload(c, "lettre.docx", docx)
    assert r.status_code == 422 and "Réglages → Assistant" in r.json()["error"]
    r = upload(c, "binaire.bin", b"\x00\x01\x02" * 10)
    assert r.status_code == 422
    switch_on(core, svc, search=False, whisper=False)
    f = upload(c, "lettre.docx", docx).json()
    assert f["kind"] == "text"
    p = upload(c, "facture.pdf", pdf(("Rien",))).json()
    with core.db.tx() as conn:
        assert files_mod.get(conn, ai.admin["id"], f["id"])["text"].startswith("# Lu par docling")
        assert "Le texte de facture.pdf" in files_mod.get(conn, ai.admin["id"], p["id"])["text"]    # PDF by docling too
    # docling down: a clear error on the chip
    core.settings.save("docling", {"url": "http://127.0.0.1:9"})
    r = upload(c, "autre.docx", docx)
    assert r.status_code == 422 and "La lecture du document a échoué" in r.json()["error"]


def test_limits_are_checked_by_the_server(ai, monkeypatch):
    c = ai.client
    monkeypatch.setattr(files_mod, "MAX_FILE_BYTES", 1000)
    r = upload(c, "gros.txt", b"a" * 1500, "text/plain")
    assert r.status_code == 413 and "dépasse" in r.json()["error"]
    monkeypatch.setattr(files_mod, "MAX_FILE_BYTES", 20 * 1024 * 1024)
    ids = [upload(c, f"f{i}.txt", b"x", "text/plain").json()["id"] for i in range(6)]
    r = post_json(c, "/api/chat/send", {"text": "trop", "files": ids})
    assert r.status_code == 422 and "5 fichiers au plus" in r.json()["error"]
    r = post_json(c, "/api/chat/send", {"text": "rien", "files": ["../etc"]})
    assert r.status_code == 422
    # without a Content-Length, refused before reading
    r = c.post("/api/chat/files", content=iter([b"--x\r\n"]), headers={"X-CSRF-Token": token(c), "Content-Type": "multipart/form-data; boundary=x"})
    assert r.status_code == 411
    # no CSRF token
    r = c.post("/api/chat/files", files={"file": ("a.txt", b"a", "text/plain")})
    assert r.status_code == 403
    # an empty file, a picture with another format
    assert upload(c, "vide.txt", b"", "text/plain").status_code == 422
    assert upload(c, "photo.webp", b"RIFF\x00\x00\x00\x00WEBPVP8 ", "image/webp").status_code == 422


def test_files_are_private_and_names_are_never_paths(ai):
    c, m, core = ai.client, ai.member, ai.core
    f = upload(c, "../../secret/..\\notes.txt", b"secret", "text/plain").json()
    assert f["name"] == "notes.txt"
    with core.db.tx() as conn:
        row = files_mod.get(conn, ai.admin["id"], f["id"])
    assert re.fullmatch(r"\d+/[0-9a-f]{32}", row["path"])
    assert (files_mod.root(core) / row["path"]).read_bytes() == b"secret"
    assert m.get(f"/api/chat/files/{f['id']}").status_code == 404
    assert post_json(m, f"/api/chat/files/{f['id']}", method="DELETE").status_code == 404
    r = post_json(m, "/api/chat/send", {"text": "à moi", "files": [f["id"]]})
    assert r.status_code == 422
    assert post_json(c, f"/api/chat/files/{f['id']}", method="DELETE").status_code == 200
    assert not (files_mod.root(core) / row["path"]).exists()


def test_pictures_go_only_to_a_model_that_reads_them(ai):
    c, core = ai.client, ai.core
    pic = upload(c, "photo.png", png(), "image/png").json()
    assert pic["kind"] == "image"
    r = post_json(c, "/api/chat/send", {"text": "Que vois-tu ?", "files": [pic["id"]]})
    assert r.status_code == 422 and "ne lit pas les images" in r.json()["error"]
    page = c.get("/chat").text
    assert 'data-model-vision=""' in page
    # The administrator ticks "Images" for the model in "Choose models"
    pid = providers.all_providers(core)[0]["id"]
    models = [m["id"] for m in providers.all_providers(core)[0]["catalogue"]]
    tok = token(c)
    c.post(f"/admin/providers/{pid}", data={"_csrf": tok, "action": "models", "models": models, "vision": ["gemma-4-26b-a4b"]})
    gemma = ref(core, "gemma-4-26b-a4b")
    with core.db.tx() as conn:
        assert providers.vision_overrides(conn) == {gemma: True}
    assert 'data-model-vision="1"' in c.get("/chat").text
    res, evs = send(c, "Que vois-tu ?", files=[pic["id"]])
    assert "Images vues : 1" in last(evs, "done")["html"]
    body = next(r for r in reversed(ai.fake.raw) if "image_url" in json.dumps(r["body"]))["body"]
    part = [p for p in body["messages"][-1]["content"] if p.get("type") == "image_url"][0]
    assert part["image_url"]["url"].startswith("data:image/png;base64,")
    got = c.get(f"/api/chat/files/{pic['id']}")
    assert got.headers["content-type"] == "image/png"
    # Another model of the conversation, without pictures: the picture is named, not sent
    post_json(c, f"/api/chat/{res['conversation_id']}/model", {"model": ref(core, "qwen3.8-27b")})
    _, evs = send(c, "Et maintenant ?", conversation_id=res["conversation_id"])
    sent = json.dumps(next(r for r in reversed(ai.fake.requests) if r.get("model") == "qwen3.8-27b" and "Et maintenant" in json.dumps(r)))
    assert "Picture attached: photo.png" in sent


def test_vision_declared_by_providers():
    assert providers._declared_vision({"id": "x", "architecture": {"input_modalities": ["text", "image"]}}) is True
    assert providers._declared_vision({"id": "x", "architecture": {"input_modalities": ["text"]}}) is False
    assert providers._declared_vision({"id": "x", "capabilities": ["completion", "vision"]}) is True
    assert providers._declared_vision({"id": "x", "architecture": {"modality": "text+image->text"}}) is True
    assert providers._declared_vision({"id": "x"}) is None


def test_deleting_a_chat_deletes_its_files(ai):
    c, core = ai.client, ai.core
    f = upload(c, "a.txt", b"bonjour", "text/plain").json()
    res, _ = send(c, "Voici", files=[f["id"]])
    with core.db.tx() as conn:
        path = files_mod.root(core) / files_mod.get(conn, ai.admin["id"], f["id"])["path"]
    assert path.exists()
    assert post_json(c, f"/api/chat/{res['conversation_id']}", method="DELETE").status_code == 200
    assert not path.exists()
    # A temporary chat: its files go when it is left
    g = upload(c, "b.txt", b"temporaire", "text/plain").json()
    res, _ = send(c, "Temporaire", files=[g["id"]], temporary=True)
    with core.db.tx() as conn:
        path = files_mod.root(core) / files_mod.get(conn, ai.admin["id"], g["id"])["path"]
    r = c.post(f"/api/chat/{res['conversation_id']}/leave", data={"_csrf": token(c)})
    assert r.status_code == 200 and not path.exists()
    # The sweep: files never sent (a day old) and files no row knows
    h = upload(c, "c.txt", b"oubli", "text/plain").json()
    with core.db.tx() as conn:
        row = files_mod.get(conn, ai.admin["id"], h["id"])
        conn.execute("UPDATE chat_files SET created_at = ? WHERE id = ?", (time.time() - 2 * 86400, h["id"]))
    stray = files_mod.root(core) / str(ai.admin["id"]) / ("0" * 32)
    stray.write_bytes(b"x")
    import os
    os.utime(stray, (time.time() - 3600, time.time() - 3600))
    core.ai.tick()
    assert not (files_mod.root(core) / row["path"]).exists() and not stray.exists()


# --- Web search -------------------------------------------------------------------------------------------------------

def test_web_search_auto_uses_the_tool_and_keeps_sources(ai, svc):
    c, core = ai.client, ai.core
    # Search off in the settings: no tool, whatever the conversation asks
    res, evs = send(c, "Cherche sur le web la météo", web="auto")
    names = {t["function"]["name"] for t in ai.fake.requests[0].get("tools") or []}
    assert "web_search" not in names and "read_web_page" not in names
    switch_on(core, svc, docling=False, whisper=False)
    res, evs = send(c, "Cherche sur le web la météo à Rodez")
    tools = [d for k, d in evs if k == "tool"]
    assert tools[-1]["name"] == "web_search" and tools[-1]["status"] == "done" and tools[-1]["label"] == "Recherche web"
    html = last(evs, "done")["html"]
    assert "Selon le premier résultat [1]" in html and 'class="o-sources"' in html
    assert 'href="https://example.org/1"' in html and "example.org" in html and "javascript:" not in html
    assert 'href="https://example.org/2"' not in html                        # only the cited source is kept
    with core.db.tx() as conn:
        msg = store.messages(conn, res["conversation_id"])[-1]
    assert msg["sources"] == [{"n": 1, "url": "https://example.org/1", "title": "Résultat 1 pour la météo à Rodez",
                               "host": "example.org"}]
    assert "result" not in msg["tools"][0]
    tool_msg = next(m for r in ai.fake.requests for m in r["messages"] if m.get("role") == "tool")
    assert '"n": 1' in tool_msg["content"] and "javascript" not in tool_msg["content"]
    q = [p for p, _, _ in svc.requests if p.startswith("/search")][-1]
    assert "language=fr" in q and "format=json" in q


def test_web_search_always_and_off(ai, svc):
    c, core = ai.client, ai.core
    switch_on(core, svc, docling=False, whisper=False)
    res, evs = send(c, "Quel temps fait-il ?", web="always")
    tools = [d for k, d in evs if k == "tool"]
    assert tools[0]["name"] == "web_search" and tools[-1]["status"] == "done"
    system = next(m["content"] for m in ai.fake.requests[0]["messages"] if m["role"] == "system")
    assert 'Web search results for "Quel temps fait-il ?"' in system and "[1] Résultat 1" in system
    assert "javascript" not in system
    names = {t["function"]["name"] for t in ai.fake.requests[0].get("tools") or []}
    assert "web_search" not in names
    html = last(evs, "done")["html"]
    assert html.count('class="o-source-n"') == 2
    conv = res["conversation_id"]
    assert c.get(f"/api/chat/{conv}").json()["web_mode"] == "always"
    assert post_json(c, f"/api/chat/{conv}/web", {"mode": "nope"}).status_code == 422
    assert post_json(ai.member, f"/api/chat/{conv}/web", {"mode": "off"}).status_code == 404
    assert post_json(c, f"/api/chat/{conv}/web", {"mode": "off"}).json() == {"mode": "off"}
    n = len(ai.fake.requests)
    _, evs = send(c, "Cherche sur le web autre chose", conversation_id=conv)
    later = ai.fake.requests[n]
    assert "web_search" not in {t["function"]["name"] for t in later.get("tools") or []}
    assert "Web search results" not in json.dumps(later)
    page = c.get(f"/chat/{conv}").text
    assert "Recherche web : Désactivée" in page and 'data-web-mode="off"' in page
    # SearXNG without JSON: the answer still comes, the search shows its error
    svc.json_off = True
    post_json(c, f"/api/chat/{conv}/web", {"mode": "always"})
    _, evs = send(c, "Encore ?", conversation_id=conv)
    tools = [d for k, d in evs if k == "tool"]
    assert tools[-1]["status"] == "error" and last(evs, "done")["status"] == "done"


def test_sources_keep_numbers_and_only_web_links():
    s = websearch.Sources()
    assert s.add("https://a.org/x", "A") == 1 and s.add("https://b.org", "B") == 2 and s.add("https://a.org/x") == 1
    s.add("javascript:alert(1)", "bad")
    assert [x["n"] for x in s.used("voir [2]")] == [2]
    assert [x["n"] for x in s.used("voir [1, 2]")] == [1, 2] and [x["n"] for x in s.used("[2; 1]")] == [1, 2]
    assert [x["n"] for x in s.used("sans citation")] == [1, 2]
    assert websearch.mode_of({"web_mode": ""}, True) == "auto" and websearch.mode_of({"web_mode": "always"}, False) == "off"


# --- Reading a web page: never the local network ----------------------------------------------------------------------

def test_page_reader_refuses_local_addresses(monkeypatch):
    monkeypatch.setattr(webfetch, "RESOLVE", lambda host: {"public.example": ["93.184.216.34"], "inside.example": ["10.0.0.5"]}.get(host, []))

    def handler(request):
        if request.url.path == "/redirect":
            return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data"})
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"},
                              text="<html><head><title>Page &amp; titre</title><script>evil()</script></head>"
                                   "<body><nav>menu</nav><p>Premier paragraphe.</p><p>Second.</p></body></html>")
    monkeypatch.setattr(webfetch, "TRANSPORT", httpx.MockTransport(handler))
    page = webfetch.read_page("https://public.example/article")
    assert page["title"] == "Page & titre" and page["text"] == "Premier paragraphe.\nSecond." and not page["truncated"]
    for url, code in (("http://127.0.0.1/", "private"), ("http://localhost:8080/", "private"), ("http://[::1]/", "private"),
                      ("http://inside.example/", "private"), ("http://box.lan/", "private"), ("file:///etc/passwd", "bad_address"),
                      ("http://user:pw@public.example/", "bad_address"), ("https://public.example/redirect", "private"),
                      ("http://[::ffff:192.168.1.1]/", "private")):
        with pytest.raises(webfetch.FetchError) as exc:
            webfetch.read_page(url)
        assert exc.value.code == code, url


def test_read_web_page_tool_adds_its_source(monkeypatch):
    monkeypatch.setattr(webfetch, "RESOLVE", lambda host: ["93.184.216.34"])
    monkeypatch.setattr(webfetch, "TRANSPORT", httpx.MockTransport(
        lambda r: httpx.Response(200, headers={"content-type": "text/plain"}, text="Texte brut.")))
    s = websearch.Sources()
    s.add("https://first.example/", "First")
    tool = [t for t in websearch.tools(None, "fr", s) if t["name"] == "read_web_page"][0]
    got = tool["run"]({"url": "https://page.example/a"})
    assert got["n"] == 2 and got["text"] == "Texte brut."
    with pytest.raises(ValueError):
        tool["run"]({"url": "http://192.168.1.1/admin"})


# --- Dictation --------------------------------------------------------------------------------------------------------

def test_dictation_forwards_to_whisper_in_the_persons_language(ai, svc):
    c, core = ai.client, ai.core
    audio = b"\x1aE\xdf\xa3" + b"\x00" * 3000
    r = c.post("/api/transcribe", files={"audio": ("d.webm", audio, "audio/webm")}, headers={"X-CSRF-Token": token(c)})
    assert r.status_code == 404                                   # off
    switch_on(core, svc, search=False, docling=False)
    core.settings.save("whisper", {"api_key": "wk"})
    svc.key = "wk"
    r = c.post("/api/transcribe", files={"audio": ("d.webm", audio, "audio/webm;codecs=opus")}, headers={"X-CSRF-Token": token(c)})
    assert r.status_code == 200 and r.json() == {"text": f"Bonjour, ceci est une dictée ({WHISPER_MODEL})"}
    path, headers, raw = [x for x in svc.requests if x[0] == "/v1/audio/transcriptions"][-1]
    assert headers["Authorization"] == "Bearer wk" and b'name="language"\r\n\r\nfr' in raw
    # English account → English
    with core.db.tx() as conn:
        conn.execute("UPDATE users SET lang = 'en' WHERE id = ?", (ai.claire["id"],))
    r = ai.member.post("/api/transcribe", files={"audio": ("d.webm", audio, "audio/webm")}, headers={"X-CSRF-Token": token(ai.member)})
    assert r.json()["text"].startswith("Hello, this is a dictation")
    # CSRF, size, format, service down
    assert c.post("/api/transcribe", files={"audio": ("d.webm", audio, "audio/webm")}).status_code == 403
    big = b"\x00" * (10 * 1024 * 1024 + 10)
    r = c.post("/api/transcribe", files={"audio": ("d.webm", big, "audio/webm")}, headers={"X-CSRF-Token": token(c)})
    assert r.status_code == 413
    r = c.post("/api/transcribe", files={"audio": ("d.txt", b"abc", "text/plain")}, headers={"X-CSRF-Token": token(c)})
    assert r.status_code == 422
    svc.key = "other"
    r = c.post("/api/transcribe", files={"audio": ("d.webm", audio, "audio/webm")}, headers={"X-CSRF-Token": token(c)})
    assert r.status_code == 502 and "refuse la clé" in r.json()["error"]


def test_version():
    assert config.VERSION in ("0.6.1", "0.6.2")
