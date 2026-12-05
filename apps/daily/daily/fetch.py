"""HTTP for the collection: an honest User-Agent that names the app, bounded answers (3 MB, 3 redirects, 20 s),
conditional requests (ETag / Last-Modified), one more try after a pause when a site answers 429 (too many requests),
and at least ``HOST_GAP`` seconds between two requests to the same host. No browser disguise, no login.

Tests replace ``TRANSPORT`` (an ``httpx.MockTransport``), ``SLEEP`` and ``CLOCK`` on this module."""
from __future__ import annotations

import ipaddress
import re
import socket
import threading
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx

UA = "Oustal-Daily/1.0 (self-hosted household news reader; personal use, low rate)"
MAX_BYTES = 3_000_000
TIMEOUT = 20.0
HOST_GAP = 1.0                # seconds between two requests to the same host (feeds and articles)
PAUSE_429 = 30.0
TRANSPORT = None              # tests: httpx.MockTransport
SLEEP = time.sleep
CLOCK = time.monotonic

_host_lock = threading.Lock()
_host_last: dict = {}


class FetchError(Exception):
    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


@dataclass
class Answer:
    status: int
    content: bytes = b""
    url: str = ""
    headers: dict = field(default_factory=dict)

    @property
    def not_modified(self):
        return self.status == 304

    def text(self) -> str:
        ctype = self.headers.get("content-type", "")
        m = re.search(r"charset=([\w.-]+)", ctype, re.I)
        enc = m.group(1) if m else None
        if not enc:
            meta = re.search(rb"<meta[^>]+charset=[\"']?([\w.-]+)", self.content[:4000], re.I)
            enc = meta.group(1).decode("ascii", "ignore") if meta else "utf-8"
        try:
            return self.content.decode(enc, errors="replace")
        except LookupError:
            return self.content.decode("utf-8", errors="replace")


def host_wait(url: str):
    """Polite pacing: at least HOST_GAP seconds between two requests of this process to the same host."""
    host = (urlsplit(url).hostname or "").lower()
    with _host_lock:
        wait = _host_last.get(host, float("-inf")) + HOST_GAP - CLOCK()
        if wait > 0:
            SLEEP(wait)
        _host_last[host] = CLOCK()


def private_host(url: str) -> bool:
    """True when the address points to this machine or the local network (checked before reading an article whose
    address came from a feed, so a feed cannot make the server read an internal page)."""
    host = urlsplit(url).hostname or ""
    try:
        infos = {ipaddress.ip_address(host)}
    except ValueError:
        try:
            infos = {ipaddress.ip_address(i[4][0]) for i in socket.getaddrinfo(host, None)}
        except (OSError, ValueError):
            return False
    return any(ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved for ip in infos)


def get(url: str, accept: str = "*/*", etag: str = "", modified: str = "", timeout: float = TIMEOUT,
        lang: str = "fr-FR,fr;q=0.9,en;q=0.7") -> Answer:
    """GET with the app's User-Agent. Raises FetchError (status, short reason) on a network error, an HTTP error or an
    answer too large; requests to one host are spaced, and a 429 is tried again once after a pause."""
    if not re.match(r"^https?://", url or "", re.I):
        raise FetchError("not an http(s) address")
    headers = {"User-Agent": UA, "Accept": accept, "Accept-Language": lang}
    if etag:
        headers["If-None-Match"] = etag
    if modified:
        headers["If-Modified-Since"] = modified
    for attempt in (1, 2):
        host_wait(url)
        answer = _once(url, headers, timeout)
        if answer.status == 429 and attempt == 1:
            SLEEP(PAUSE_429)
            continue
        break
    if answer.status >= 400:
        raise FetchError(f"HTTP {answer.status}", answer.status)
    return answer


def _once(url, headers, timeout) -> Answer:
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True, max_redirects=3, headers=headers,
                          transport=TRANSPORT) as client:
            with client.stream("GET", url) as r:
                if r.status_code >= 400 or r.status_code == 304:
                    return Answer(r.status_code, b"", str(r.url), {k.lower(): v for k, v in r.headers.items()})
                buf = bytearray()
                for chunk in r.iter_bytes():
                    buf += chunk
                    if len(buf) > MAX_BYTES:
                        raise FetchError("answer too large")
                return Answer(r.status_code, bytes(buf), str(r.url), {k.lower(): v for k, v in r.headers.items()})
    except FetchError:
        raise
    except httpx.TooManyRedirects:
        raise FetchError("too many redirects")
    except httpx.TimeoutException:
        raise FetchError("timed out")
    except httpx.HTTPError as exc:
        raise FetchError(type(exc).__name__)
