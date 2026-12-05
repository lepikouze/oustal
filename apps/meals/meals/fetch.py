"""Reading one web page (and its photo) when the person imports a recipe, the same way Daily reads articles: an honest
User-Agent that names the app, bounded answers (size, redirects, total time), no cookies, no login, no browser disguise.

The server never reads an address on this machine or the local network (loopback, private, link-local — the cloud
metadata address —, reserved, multicast) unless the household allowed it in the settings (a self-hosted recipe site at
home): every address is checked, the first one and each redirect, after resolving its name.

Tests replace ``TRANSPORT`` (an ``httpx.MockTransport``), ``RESOLVE`` (name → addresses) and ``CLOCK`` on this module."""
from __future__ import annotations

import ipaddress
import re
import socket
import time
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

import httpx

UA = "Oustal-Meals/1.0 (self-hosted household recipe box; reads one page when asked)"
PAGE_MAX = 5_000_000          # bytes of a page
IMAGE_MAX = 10_000_000        # bytes of a photo
TOTAL_SECONDS = 20.0          # the whole read, redirects included
MAX_REDIRECTS = 4
TRANSPORT = None              # tests: httpx.MockTransport
CLOCK = time.monotonic


def RESOLVE(host):            # noqa: N802 — replaced by tests
    return [i[4][0] for i in socket.getaddrinfo(host, None)]


class FetchError(Exception):
    """``code`` names the reason for the person's message: bad_address, private, too_large, timeout, http, network."""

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


def check_address(url: str, allow_private: bool = False) -> None:
    """Raises FetchError("bad_address") for anything but http(s), FetchError("private") for an address of this machine
    or the local network (unless allowed)."""
    try:
        parts = urlsplit(url or "")
    except ValueError:
        raise FetchError("bad_address")
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise FetchError("bad_address")
    if parts.username or parts.password:
        raise FetchError("bad_address", "credentials in the address")
    if allow_private:
        return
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


def get(url: str, allow_private: bool = False, accept: str = "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
        max_bytes: int = PAGE_MAX, total: float = TOTAL_SECONDS) -> Answer:
    """GET one address, following at most MAX_REDIRECTS redirects (each checked like the first), within ``total``
    seconds and ``max_bytes`` bytes. Raises FetchError."""
    deadline = CLOCK() + total
    headers = {"User-Agent": UA, "Accept": accept, "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.7"}
    current = (url or "").strip()
    for _ in range(MAX_REDIRECTS + 1):
        check_address(current, allow_private)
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
