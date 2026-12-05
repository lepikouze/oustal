"""OPML import and export of one person's sources (topics become folders)."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from xml.sax.saxutils import quoteattr

from . import clock, model

MAX_IMPORT = 500


def parse(raw: bytes | str) -> list[tuple[str, str, str]]:
    """[(feed address, name, folder)] of an OPML file. Raises ValueError when it is not one."""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    raw = re.sub(r"<!DOCTYPE[^>\[]*(\[[^\]]*\])?\s*>", "", raw.lstrip("﻿ \r\n\t"), count=1, flags=re.I)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError("not OPML") from exc
    if root.tag.lower() != "opml":
        raise ValueError("not OPML")
    body = root.find("body")
    out = []

    def walk(node, folder):
        for o in node.findall("outline"):
            url = o.get("xmlUrl") or o.get("xmlurl") or ""
            name = (o.get("title") or o.get("text") or "").strip()
            if url:
                out.append((url.strip(), name, folder))
            else:
                walk(o, name or folder)
    if body is not None:
        walk(body, "")
    return out[:MAX_IMPORT]


def import_into(conn, uid, raw) -> tuple[int, int]:
    """(added, skipped). Folders become topics (created when missing)."""
    added = skipped = 0
    topics = {t["name"].lower(): t["id"] for t in model.topics(conn, uid)}
    for url, name, folder in parse(raw):
        tid = None
        if folder:
            tid = topics.get(folder.lower())
            if tid is None:
                tid = topics[folder.lower()] = model.add_topic(conn, uid, folder)
        try:
            _, created = model.add_source(conn, uid, url, name, tid)
        except ValueError:
            skipped += 1
            continue
        added += int(created)
        skipped += int(not created)
    return added, skipped


def export(conn, uid, title="Daily") -> str:
    srcs = model.sources(conn, uid)
    topics = model.topics(conn, uid)
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<opml version="2.0">',
             f"  <head><title>{_esc(title)}</title><dateCreated>{_rfc822(clock.ts())}</dateCreated></head>", "  <body>"]

    def outline(s, indent):
        kind = "rss"
        return (f'{indent}<outline type="{kind}" text={quoteattr(s["display"])} title={quoteattr(s["display"])} '
                f'xmlUrl={quoteattr(s["url"])}/>')
    for t in topics:
        mine = [s for s in srcs if s["topic_id"] == t["id"]]
        if not mine:
            continue
        lines.append(f'    <outline text={quoteattr(t["name"])} title={quoteattr(t["name"])}>')
        lines += [outline(s, "      ") for s in mine]
        lines.append("    </outline>")
    lines += [outline(s, "    ") for s in srcs if s["topic_id"] is None]
    lines += ["  </body>", "</opml>", ""]
    return "\n".join(lines)


def _esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _rfc822(ts):
    from email.utils import formatdate
    return formatdate(ts, usegmt=True)
