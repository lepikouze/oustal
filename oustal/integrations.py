"""Optional services of the assistant (Settings → Assistant), each off until the administrator switches it on:

- **web search** through a SearXNG instance (its JSON API: ``search.formats`` must include ``json``);
- **document reading** through docling-serve (``POST /v1/convert/file``), for PDF, Word, PowerPoint, HTML… attached to
  a chat message; without it the core reads PDF (``oustal.pdftext``) and plain text files itself;
- **voice dictation** through a Whisper server with the OpenAI API (``POST /v1/audio/transcriptions``).

Their addresses are trusted administrator settings: they may be machines of the local network. API keys are sealed
(``oustal.settings.SECRETS``) and never logged. Every call raises :class:`IntegrationError` with an i18n key.
"""
from __future__ import annotations

import logging
import re
import struct
import threading
import time

import httpx

SEARCH_RESULTS = 6               # results given to the model per search
SNIPPET_MAX = 400
DOCLING_TIMEOUT = 180.0
WHISPER_TIMEOUT = 120.0
log = logging.getLogger("oustal.integrations")


class IntegrationError(Exception):
    """Carries an i18n key."""


def normalise_url(url: str) -> str:
    """``http(s)://host[:port][/path]`` without a trailing slash; raises IntegrationError("integrations.err.url")."""
    url = (url or "").strip().rstrip("/")
    if url and not re.match(r"^https?://[^\s/]+", url):
        raise IntegrationError("integrations.err.url")
    return url


def conf(core, name, conn=None) -> dict | None:
    """The settings of a service when it is switched on and has an address, else None."""
    value = core.settings.get(name, conn)
    return value if value.get("enabled") and value.get("url") else None


def enabled(core, conn=None) -> dict:
    """``{"search", "docling", "whisper"}`` → bool: what the pages offer."""
    if conn is None:
        with core.db.tx() as c:
            return enabled(core, c)
    return {"search": conf(core, "searxng", conn) is not None, "docling": conf(core, "docling", conn) is not None,
            "whisper": conf(core, "whisper", conn) is not None}


def _client(core, timeout):
    return httpx.Client(**core.http_kwargs(timeout=timeout))


def _fail(exc):
    if isinstance(exc, httpx.TimeoutException):
        return IntegrationError("integrations.err.timeout")
    return IntegrationError("integrations.err.unreachable")


def _status(r):
    if r.status_code in (401, 403):
        raise IntegrationError("integrations.err.auth")
    if r.status_code == 429:
        raise IntegrationError("integrations.err.busy")
    if r.status_code >= 400:
        raise IntegrationError("integrations.err.status")


# --- Web search (SearXNG) -------------------------------------------------------------------------------------------

def search(core, query: str, lang: str = "", url: str = "", limit: int = SEARCH_RESULTS) -> list[dict]:
    """``[{"title", "url", "snippet"}]`` for ``query`` (http(s) links only, without duplicates)."""
    base = url or (conf(core, "searxng") or {}).get("url", "")
    if not base:
        raise IntegrationError("integrations.err.off")
    params = {"q": (query or "").strip()[:400], "format": "json", "safesearch": 1}
    if lang:
        params["language"] = lang
    try:
        with _client(core, 20) as client:
            r = client.get(base + "/search", params=params, headers={"Accept": "application/json"})
    except httpx.HTTPError as exc:
        raise _fail(exc)
    if r.status_code == 403:
        raise IntegrationError("integrations.err.search_json")     # JSON is not among the instance's formats
    _status(r)
    try:
        data = r.json()
    except ValueError:
        raise IntegrationError("integrations.err.search_json")
    out, seen = [], set()
    for item in data.get("results") or [] if isinstance(data, dict) else []:
        if not isinstance(item, dict):
            continue
        link = str(item.get("url") or "").strip()
        if not re.match(r"^https?://", link, re.I) or link in seen:
            continue
        seen.add(link)
        snippet = re.sub(r"\s+", " ", str(item.get("content") or "")).strip()
        out.append({"title": re.sub(r"\s+", " ", str(item.get("title") or link)).strip()[:200], "url": link[:1000],
                    "snippet": snippet[:SNIPPET_MAX]})
        if len(out) >= limit:
            break
    return out


def test_search(core, url: str) -> int:
    """Number of results of a test query."""
    return len(search(core, "Oustal", url=url, limit=20))


# --- Document reading (docling-serve) ---------------------------------------------------------------------------------

def _docling_headers(key):
    return {"X-Api-Key": key} if key else {}


def convert(core, name: str, data: bytes, mime: str = "application/octet-stream") -> str:
    """The text (Markdown) of a document read by docling-serve."""
    c = conf(core, "docling")
    if not c:
        raise IntegrationError("integrations.err.off")
    try:
        with _client(core, DOCLING_TIMEOUT) as client:
            r = client.post(c["url"] + "/v1/convert/file", headers=_docling_headers(c.get("api_key", "")),
                            files={"files": (name or "document", data, mime or "application/octet-stream")},
                            data={"to_formats": "md", "image_export_mode": "placeholder"})
    except httpx.HTTPError as exc:
        raise _fail(exc)
    _status(r)
    try:
        body = r.json()
        doc = body.get("document") or {}
        text = doc.get("md_content") or doc.get("text_content") or ""
    except (ValueError, AttributeError):
        raise IntegrationError("integrations.err.json")
    if not isinstance(text, str):
        raise IntegrationError("integrations.err.json")
    return text


def test_docling(core, url: str, key: str = "") -> None:
    try:
        with _client(core, 10) as client:
            r = client.get(url + "/health", headers=_docling_headers(key))
    except httpx.HTTPError as exc:
        raise _fail(exc)
    _status(r)


# --- Voice dictation (Whisper, OpenAI API) ----------------------------------------------------------------------------

def _whisper_base(url):
    """The server's root: an address given with ``/v1`` works too."""
    return re.sub(r"/v1$", "", url or "")


def _whisper_headers(key):
    return {"Authorization": f"Bearer {key}"} if key else {}


def transcribe(core, audio: bytes, mime: str = "audio/webm", lang: str = "") -> str:
    """The text said in ``audio``."""
    c = conf(core, "whisper")
    if not c:
        raise IntegrationError("integrations.err.off")
    ext = {"audio/webm": "webm", "audio/ogg": "ogg", "audio/mp4": "m4a", "audio/mpeg": "mp3", "audio/wav": "wav"}.get(
        (mime or "").split(";")[0].strip().lower(), "webm")
    data = {"model": c.get("model") or "whisper-1", "response_format": "json"}
    if lang:
        data["language"] = lang
    try:
        with _client(core, WHISPER_TIMEOUT) as client:
            r = client.post(_whisper_base(c["url"]) + "/v1/audio/transcriptions", headers=_whisper_headers(c.get("api_key", "")),
                            files={"file": (f"dictation.{ext}", audio, (mime or "audio/webm").split(";")[0])}, data=data)
    except httpx.HTTPError as exc:
        raise _fail(exc)
    _status(r)
    try:
        body = r.json()
    except ValueError:
        raise IntegrationError("integrations.err.json")
    text = body.get("text") if isinstance(body, dict) else None
    if not isinstance(text, str):
        raise IntegrationError("integrations.err.json")
    return text.strip()


def _model_ids(body) -> list[dict]:
    """The entries of an OpenAI ``/v1/models`` answer: ``[{"id", "task"}]`` (task: the server's hint, "" when none)."""
    out, seen = [], set()
    for m in (body.get("data") or [] if isinstance(body, dict) else []):
        if not isinstance(m, dict) or not isinstance(m.get("id"), str) or not m["id"].strip() or m["id"] in seen:
            continue
        seen.add(m["id"])
        task = m.get("task") or m.get("type") or ""
        out.append({"id": m["id"].strip()[:200], "task": task if isinstance(task, str) else ""})
    return out


def whisper_models(core, url: str, key: str = "", current: str = "") -> dict:
    """The models a Whisper server offers, for the administrator's chooser: ``{"models": [ids], "selected": id,
    "filtered": bool}``. A speaches server tells each model's task: only speech recognition models are kept then. A
    server without hints (llama-swap lists its language models too) gives them all, ``selected`` then being the
    current model when listed, else the first whose name says "whisper" (else ""). Raises IntegrationError."""
    base = _whisper_base(normalise_url(url))
    if not base:
        raise IntegrationError("integrations.err.url")
    try:
        with _client(core, 10) as client:
            r = client.get(base + "/v1/models", headers=_whisper_headers(key))
    except httpx.HTTPError as exc:
        raise _fail(exc)
    if r.status_code == 404:
        raise IntegrationError("integrations.err.no_models")
    _status(r)
    try:
        entries = _model_ids(r.json())
    except ValueError:
        raise IntegrationError("integrations.err.json")
    hinted = any(e["task"] for e in entries)
    asr = [e for e in entries if re.search(r"speech-recognition|transcri|asr|stt|speech-to-text", e["task"], re.I)]
    filtered = hinted and bool(asr)
    ids = [e["id"] for e in (asr if filtered else entries)]
    if not ids:
        raise IntegrationError("integrations.err.no_models")
    if not filtered:                                 # the speech models first, the others after
        ids = [i for i in ids if "whisper" in i.lower()] + [i for i in ids if "whisper" not in i.lower()]
    selected = current if current in ids else next((i for i in ids if "whisper" in i.lower()), ids[0] if filtered else "")
    return {"models": ids, "selected": selected, "filtered": filtered}


def test_whisper(core, url: str, key: str = "", model: str = "") -> bool:
    """Reach the server; True when ``model`` is among the models it lists (or it lists none)."""
    try:
        with _client(core, 10) as client:
            r = client.get(_whisper_base(url) + "/v1/models", headers=_whisper_headers(key))
            if r.status_code == 404:
                r = client.get(_whisper_base(url) + "/health", headers=_whisper_headers(key))
                _status(r)
                return True
    except httpx.HTTPError as exc:
        raise _fail(exc)
    _status(r)
    try:
        ids = [str(m.get("id")) for m in (r.json().get("data") or []) if isinstance(m, dict)]
    except (ValueError, AttributeError):
        return True
    return not ids or not model or model in ids


# --- Warm-up: a speech server unloads its model when idle; the microphone button wakes it up while the person speaks.

WARMUP_EVERY = 60.0              # seconds between two warm-ups of one server
WARMUP_TIMEOUT = 90.0
_warm: dict[str, float] = {}
_warm_lock = threading.Lock()


def silent_wav(seconds: float = 0.5, rate: int = 16000) -> bytes:
    """A short silent recording (16-bit mono PCM WAV)."""
    frames = int(seconds * rate)
    data = b"\x00\x00" * frames
    return (b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
            + b"data" + struct.pack("<I", len(data)) + data)


def warm_up(core, lang: str = "", now: float | None = None) -> bool:
    """Send a tiny silent recording to the Whisper server in the background, so that it loads its model while the
    person speaks. At most once per :data:`WARMUP_EVERY` seconds per server and model; never raises, never waits.
    True when a warm-up was started."""
    c = conf(core, "whisper")
    if not c:
        return False
    key = _whisper_base(c["url"]) + "|" + (c.get("model") or "")
    now = time.monotonic() if now is None else now
    with _warm_lock:
        if now - _warm.get(key, -1e9) < WARMUP_EVERY:
            return False
        _warm[key] = now

    def run():
        try:
            data = {"model": c.get("model") or "whisper-1", "response_format": "json"}
            if lang:
                data["language"] = lang
            with _client(core, WARMUP_TIMEOUT) as client:
                client.post(_whisper_base(c["url"]) + "/v1/audio/transcriptions", headers=_whisper_headers(c.get("api_key", "")),
                            files={"file": ("warmup.wav", silent_wav(), "audio/wav")}, data=data)
        except Exception as exc:                     # best effort: the dictation itself reports real errors
            log.debug("Whisper warm-up failed: %s", type(exc).__name__)
    threading.Thread(target=run, daemon=True, name="oustal-whisper-warmup").start()
    return True

