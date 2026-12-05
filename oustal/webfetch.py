"""Reading one public web page for the assistant (the ``read_web_page`` tool of web search): an honest User-Agent,
bounded answers (size, redirects, total time), no cookies, no login.

The server never reads an address on this machine or the local network (loopback, private, link-local — the cloud
metadata address —, reserved, multicast): every address is checked, the first one and each redirect, after resolving
its name. The same guard as the Meals app's recipe import, ported into the core (apps and core share no code).

Tests replace ``TRANSPORT`` (an ``httpx.MockTransport``), ``RESOLVE`` (name → addresses) and ``CLOCK`` on this module."""
from __future__ import annotations

import html as html_mod
import ipaddress
import re
import socket
import time
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

import httpx

UA = "Oustal/1.0 (self-hosted household assistant; reads one page when asked)"
PAGE_MAX = 3_000_000          # bytes of a page
TOTAL_SECONDS = 20.0          # the whole read, redirects included
MAX_REDIRECTS = 4
TEXT_MAX = 12000              # characters of text given to the model
TRANSPORT = None              # tests: httpx.MockTransport
CLOCK = time.monotonic


def RESOLVE(host):            # noqa: N802 — replaced by tests
    return [i[4][0] for i in socket.getaddrinfo(host, None)]


class FetchError(Exception):
    """``code``: bad_address, private, too_large, timeout, http, network, not_text."""

    def __init__(self, code, detail=""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


@dataclass
class Answer:
    status: int
    content: bytes = b""
    url: str = ""
    headers: dict = field(default_factory=dict)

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


def _blocked(ip) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified


def check_address(url: str) -> None:
    """Raises FetchError("bad_address") for anything but http(s), FetchError("private") for an address of this machine
    or the local network."""
    try:
        parts = urlsplit(url or "")
    except ValueError:
        raise FetchError("bad_address")
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise FetchError("bad_address")
    if parts.username or parts.password:
        raise FetchError("bad_address", "credentials in the address")
    host = parts.hostname.strip("[]")
    if host.lower() in ("localhost", "localhost.localdomain") or host.lower().endswith((".localhost", ".local", ".internal", ".lan", ".home.arpa")):
        raise FetchError("private", host)
    try:
        ips = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            ips = [ipaddress.ip_address(a.split("%")[0]) for a in RESOLVE(host)]
        except (OSError, ValueError, UnicodeError):
            raise FetchError("network", "unknown host")
        if not ips:
            raise FetchError("network", "unknown host")
    if any(_blocked(ip) for ip in ips):
        raise FetchError("private", host)


def get(url: str, accept: str = "text/html,application/xhtml+xml;q=0.9,text/plain;q=0.8,*/*;q=0.1",
        max_bytes: int = PAGE_MAX, total: float = TOTAL_SECONDS) -> Answer:
    """GET one address, following at most MAX_REDIRECTS redirects (each checked like the first), within ``total``
    seconds and ``max_bytes`` bytes. Raises FetchError."""
    deadline = CLOCK() + total
    headers = {"User-Agent": UA, "Accept": accept, "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.7"}
    current = (url or "").strip()
    for _ in range(MAX_REDIRECTS + 1):
        check_address(current)
        left = deadline - CLOCK()
        if left <= 0:
            raise FetchError("timeout")
        try:
            with httpx.Client(timeout=httpx.Timeout(min(left, 15.0)), follow_redirects=False, headers=headers,
                              transport=TRANSPORT, trust_env=False) as client:
                with client.stream("GET", current) as r:
                    if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                        current = urljoin(current, r.headers["location"])
                        continue
                    if r.status_code >= 400:
                        raise FetchError("http", f"HTTP {r.status_code}")
                    length = r.headers.get("content-length", "")
                    if length.isdigit() and int(length) > max_bytes:
                        raise FetchError("too_large")
                    buf = bytearray()
                    for chunk in r.iter_bytes():
                        buf += chunk
                        if len(buf) > max_bytes:
                            raise FetchError("too_large")
                        if CLOCK() > deadline:
                            raise FetchError("timeout")
                    return Answer(r.status_code, bytes(buf), current, {k.lower(): v for k, v in r.headers.items()})
        except FetchError:
            raise
        except httpx.TimeoutException:
            raise FetchError("timeout")
        except httpx.HTTPError as exc:
            raise FetchError("network", type(exc).__name__)
    raise FetchError("http", "too many redirects")


_DROP = re.compile(r"<(script|style|noscript|svg|template|iframe|head|nav|footer|form)\b.*?</\1\s*>", re.S | re.I)
_BLOCK = re.compile(r"</?(p|div|br|li|ul|ol|h[1-6]|tr|table|section|article|header|blockquote|pre|dt|dd)\b[^>]*>", re.I)


def html_text(markup: str) -> tuple[str, str]:
    """(title, readable text) of an HTML page: scripts, styles and navigation dropped, blocks as lines."""
    m = re.search(r"<title[^>]*>(.*?)</title>", markup, re.S | re.I)
    title = html_mod.unescape(re.sub(r"\s+", " ", m.group(1))).strip() if m else ""
    body = re.sub(r"<!--.*?-->", " ", markup, flags=re.S)
    body = _DROP.sub(" ", body)
    body = _BLOCK.sub("\n", body)
    body = re.sub(r"<[^>]+>", " ", body)
    body = html_mod.unescape(body)
    lines = [re.sub(r"[ \t\r\f\v]+", " ", ln).strip() for ln in body.split("\n")]
    text = "\n".join(ln for ln in lines if ln)
    return title[:200], text


def read_page(url: str, limit: int = TEXT_MAX) -> dict:
    """``{"url", "title", "text", "truncated"}`` of a public page (HTML or plain text). Raises FetchError."""
    answer = get(url)
    ctype = answer.headers.get("content-type", "").split(";")[0].strip().lower()
    if ctype and not (ctype.startswith("text/") or ctype in ("application/xhtml+xml", "application/xml")):
        raise FetchError("not_text", ctype)
    raw = answer.text()
    if ctype == "text/plain":
        title, text = "", re.sub(r"[ \t]+", " ", raw).strip()
    else:
        title, text = html_text(raw)
    return {"url": answer.url, "title": title, "text": text[:limit], "truncated": len(text) > limit}
