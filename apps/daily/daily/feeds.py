"""Feed parsing without third-party libraries: RSS 2.0, RSS 1.0 (RDF), Atom, and a lenient fallback for malformed
feeds (an unescaped "&", a broken tag) that still finds the items. A document type declaration is removed before
parsing (no entity tricks); the standard parser never loads external entities."""
from __future__ import annotations

import html
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from . import text as text_mod

MAX_ENTRIES = 40


class FeedError(ValueError):
    pass


@dataclass
class Entry:
    title: str
    link: str
    published: float | None = None
    summary: str = ""            # HTML or text, as the feed gives it
    content: str = ""
    author: str = ""
    guid: str = ""


@dataclass
class Feed:
    title: str = ""
    link: str = ""
    kind: str = "rss"            # rss | atom | rdf | loose
    entries: list[Entry] = field(default_factory=list)


def parse_date(value: str) -> float | None:
    """RFC 822 (RSS), ISO 8601 (Atom, Dublin Core) or a bare date; None when unreadable."""
    value = (value or "").strip()
    if not value:
        return None
    try:
        d = parsedate_to_datetime(value)
        if d is not None:
            return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()
    except (TypeError, ValueError, IndexError):
        pass
    v = value.replace("Z", "+00:00").replace(" ", "T", 1) if re.match(r"^\d{4}-\d\d-\d\d", value) else value
    try:
        d = datetime.fromisoformat(v)
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()
    except ValueError:
        pass
    m = re.match(r"^(\d{4})-(\d\d)-(\d\d)", value)
    if m:
        try:
            return datetime(int(m[1]), int(m[2]), int(m[3]), tzinfo=timezone.utc).timestamp()
        except ValueError:
            return None
    return None


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _kids(el, name):
    return [c for c in el if _local(c.tag) == name]


def _first(el, *names):
    for name in names:
        for c in el:
            if _local(c.tag) == name:
                return c
    return None


def _text(el) -> str:
    if el is None:
        return ""
    if len(el) and (el.get("type") or "").lower() in ("xhtml", "html", ""):
        # Atom xhtml content (or HTML put as elements): serialise the children without namespaces.
        inner = (el.text or "") + "".join(_strip_ns(ET.tostring(c, encoding="unicode")) for c in el)
        return inner.strip()
    return (el.text or "").strip()


def _strip_ns(markup: str) -> str:
    markup = re.sub(r"\sxmlns(:\w+)?=\"[^\"]*\"", "", markup)
    return re.sub(r"<(/?)\w+:", r"<\1", markup)


def _clean_doc(raw: bytes | str) -> bytes | str:
    if isinstance(raw, bytes):
        raw = raw.lstrip(b"\xef\xbb\xbf \t\r\n")
        return re.sub(rb"<!DOCTYPE[^>\[]*(\[[^\]]*\])?\s*>", b"", raw, count=1, flags=re.I)
    raw = raw.lstrip("﻿ \t\r\n")
    return re.sub(r"<!DOCTYPE[^>\[]*(\[[^\]]*\])?\s*>", "", raw, count=1, flags=re.I)


def parse(raw: bytes | str, base: str = "") -> Feed:
    """A feed from the bytes received. Raises FeedError when it is not a feed (an HTML page, an error message)."""
    if not raw:
        raise FeedError("empty")
    doc = _clean_doc(raw)
    head = (doc[:600].decode("utf-8", "replace") if isinstance(doc, bytes) else doc[:600]).lower()
    if "<html" in head and "<rss" not in head and "<feed" not in head and "<rdf" not in head:
        raise FeedError("an HTML page, not a feed")
    try:
        root = ET.fromstring(doc)
    except ET.ParseError:
        return _loose(doc if isinstance(doc, str) else doc.decode("utf-8", "replace"), base)
    name = _local(root.tag)
    if name == "feed":
        feed = _atom(root, base)
    elif name == "rss":
        channel = _first(root, "channel")
        if channel is None:
            raise FeedError("RSS without a channel")
        feed = _rss(channel, _kids(channel, "item"), base, "rss")
    elif name == "rdf":
        channel = _first(root, "channel")
        feed = _rss(channel if channel is not None else root, _kids(root, "item"), base, "rdf")
    else:
        raise FeedError(f"not a feed ({name or '?'})")
    return feed


def _rss(channel, items, base, kind) -> Feed:
    feed = Feed(title=text_mod.html_to_text(_text(_first(channel, "title"))), link=_text(_first(channel, "link")), kind=kind)
    for it in items[:MAX_ENTRIES]:
        link = _text(_first(it, "link"))
        guid_el = _first(it, "guid")
        guid = _text(guid_el)
        if not link and guid and (guid_el.get("isPermaLink", "true").lower() != "false"):
            link = guid
        link = text_mod.safe_http(link, base or feed.link)
        title = text_mod.html_to_text(_text(_first(it, "title")))
        if not title and not link:
            continue
        content = _text(_first(it, "encoded"))
        summary = _text(_first(it, "description", "summary"))
        feed.entries.append(Entry(title=title or text_mod.clip(text_mod.html_to_text(summary), 120), link=link,
                                  published=parse_date(_text(_first(it, "pubdate", "date", "published", "updated"))),
                                  summary=summary, content=content, guid=guid,
                                  author=text_mod.html_to_text(_text(_first(it, "creator", "author")))[:120]))
    return feed


def _atom_link(el, base) -> str:
    best = ""
    for ln in _kids(el, "link"):
        rel = (ln.get("rel") or "alternate").lower()
        href = text_mod.safe_http(ln.get("href") or "", base)
        if rel == "alternate" and href and (ln.get("type") or "text/html").startswith("text/html"):
            return href
        if rel == "alternate" and href and not best:
            best = href
    return best


def _atom(root, base) -> Feed:
    feed = Feed(title=text_mod.html_to_text(_text(_first(root, "title"))), kind="atom")
    feed.link = _atom_link(root, base)
    for e in _kids(root, "entry")[:MAX_ENTRIES]:
        link = _atom_link(e, base or feed.link)
        title = text_mod.html_to_text(_text(_first(e, "title")))
        if not title and not link:
            continue
        author = _first(e, "author")
        feed.entries.append(Entry(title=title, link=link,
                                  published=parse_date(_text(_first(e, "published", "updated", "issued", "modified"))),
                                  summary=_text(_first(e, "summary")), content=_text(_first(e, "content")),
                                  author=text_mod.html_to_text(_text(_first(author, "name")) if author is not None else "")[:120],
                                  guid=_text(_first(e, "id"))))
    return feed


# --- Lenient fallback ------------------------------------------------------------------------------------------------------

_BLOCK = re.compile(r"<(item|entry)\b[^>]*>(.*?)</\1\s*>", re.S | re.I)


def _tag(block: str, *names: str) -> str:
    for name in names:
        m = re.search(rf"<(?:\w+:)?{name}\b[^>]*?(?:/>|>(.*?)</(?:\w+:)?{name}\s*>)", block, re.S | re.I)
        if m and m.group(1) is not None:
            v = m.group(1).strip()
            c = re.fullmatch(r"<!\[CDATA\[(.*?)\]\]>", v, re.S)
            return c.group(1).strip() if c else html.unescape(v) if "<" not in v else v
    return ""


def _loose_link(block: str) -> str:
    for m in re.finditer(r"<link\b([^>]*)/?>", block, re.I):
        attrs = m.group(1)
        href = re.search(r"href=[\"']([^\"']+)[\"']", attrs)
        if href and "alternate" in (re.search(r"rel=[\"']([^\"']+)", attrs) or [None, "alternate"])[1]:
            return html.unescape(href.group(1))
    return _tag(block, "link") or _tag(block, "guid")


def _loose(doc: str, base: str) -> Feed:
    blocks = _BLOCK.findall(doc)
    if not blocks:
        raise FeedError("not a feed (unreadable XML)")
    head = doc[: doc.find(blocks[0][1])] if blocks else doc
    feed = Feed(title=text_mod.html_to_text(_tag(head, "title")), kind="loose")
    for kind, block in blocks[:MAX_ENTRIES]:
        title = text_mod.html_to_text(_tag(block, "title"))
        link = text_mod.safe_http(_loose_link(block), base)
        if not title and not link:
            continue
        feed.entries.append(Entry(title=title, link=link,
                                  published=parse_date(_tag(block, "pubDate", "published", "updated", "date")),
                                  summary=_tag(block, "description", "summary"), content=_tag(block, "encoded", "content"),
                                  author=text_mod.html_to_text(_tag(block, "creator", "name", "author"))[:120]))
    return feed


def entry_time(e: Entry, now: float | None = None) -> float:
    """When an entry was published, never in the future (a feed with a wrong clock), the time seen when missing."""
    now = now if now is not None else time.time()
    return min(e.published, now) if e.published else now
