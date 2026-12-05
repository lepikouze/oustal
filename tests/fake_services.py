"""Fake optional services of the assistant (0.6.1) on a local port, for the tests and the browser journey: a SearXNG
(``GET /search?format=json``), a docling-serve (``GET /health``, ``POST /v1/convert/file``) and a Whisper server with
the OpenAI API (``GET /v1/models``, ``POST /v1/audio/transcriptions``). No network beyond 127.0.0.1.

``FakeServices.json_off`` makes SearXNG refuse JSON (HTTP 403, as an instance without ``json`` in ``search.formats``);
``key`` is the API key docling and Whisper expect (empty: none); ``requests`` keeps (path, headers, body) of each call.
"""
from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

WHISPER_MODEL = "test/whisper-small"


class FakeServices:
    def __init__(self, key=""):
        self.key = key
        self.json_off = False
        self.requests: list[tuple[str, dict, bytes]] = []
        self.server = None
        self.url = ""

    def start(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _json(self, code, data):
                body = json.dumps(data).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _keyed(self):
                if not fake.key:
                    return True
                return self.headers.get("X-Api-Key") == fake.key or self.headers.get("Authorization") == f"Bearer {fake.key}"

            def do_GET(self):
                parts = urlsplit(self.path)
                fake.requests.append((self.path, dict(self.headers), b""))
                if parts.path == "/search":
                    q = parse_qs(parts.query)
                    if fake.json_off or q.get("format") != ["json"]:
                        return self._json(403, {"error": "forbidden"})
                    query = (q.get("q") or [""])[0]
                    results = [{"title": f"Résultat {i} pour {query}", "url": f"https://example.org/{i}",
                                "content": f"Extrait {i} sur {query}."} for i in range(1, 9)]
                    results.insert(2, {"title": "Script", "url": "javascript:alert(1)", "content": "no"})
                    return self._json(200, {"query": query, "results": results})
                if parts.path == "/health":
                    return self._json(200, {"status": "ok"}) if self._keyed() else self._json(401, {"error": "key"})
                if parts.path == "/v1/models":
                    if not self._keyed():
                        return self._json(401, {"error": "key"})
                    return self._json(200, {"data": [{"id": WHISPER_MODEL, "object": "model"}]})
                self._json(404, {"error": "not found"})

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length)
                fake.requests.append((self.path, dict(self.headers), raw))
                path = urlsplit(self.path).path
                if not self._keyed():
                    return self._json(401, {"error": "key"})
                if path == "/v1/convert/file":
                    m = re.search(rb'filename="([^"]*)"', raw)
                    name = m.group(1).decode("utf-8", "replace") if m else "?"
                    return self._json(200, {"document": {"filename": name, "md_content": f"# Lu par docling\n\nLe texte de {name}."},
                                            "status": "success"})
                if path == "/v1/audio/transcriptions":
                    lang = re.search(rb'name="language"\r\n\r\n(\w+)', raw)
                    model = re.search(rb'name="model"\r\n\r\n([^\r]+)', raw)
                    if not re.search(rb'name="file"', raw):
                        return self._json(400, {"error": "no file"})
                    said = {"fr": "Bonjour, ceci est une dictée", "en": "Hello, this is a dictation"}.get(
                        lang.group(1).decode() if lang else "", "?")
                    return self._json(200, {"text": f" {said} ({model.group(1).decode() if model else ''})"})
                self._json(404, {"error": "not found"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        return self

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
