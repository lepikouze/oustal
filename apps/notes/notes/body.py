"""The text of a note: a deliberately small rich-text schema, cleaned on the server.

A note body keeps paragraphs, two heading levels, bold, italic, underline and links — nothing else (like the
reference app). Whatever the browser sends (typed in the editor, pasted from another page, posted by hand) goes
through :func:`clean` before it is stored, which rebuilds the HTML from scratch: every other tag is dropped (its text
kept, except for script-like elements whose content goes too), every attribute is dropped except a checked ``href``
(http, https, mailto or a path of this site), and text is escaped again. Pure module: no Oustal import.
"""
from __future__ import annotations

import html
import re
from html.parser import HTMLParser

MAX_TEXT = 20000

BLOCKS = {"p": "p", "div": "p", "h1": "h1", "h2": "h2", "h3": "h2", "h4": "h2", "h5": "h2", "h6": "h2", "li": "p",
          "blockquote": "p", "pre": "p", "section": "p", "article": "p", "header": "p", "footer": "p", "tr": "p",
          "dt": "p", "dd": "p", "figcaption": "p", "address": "p"}
INLINE = {"b": "strong", "strong": "strong", "i": "em", "em": "em", "u": "u", "ins": "u"}
DROP = {"script", "style", "iframe", "object", "embed", "svg", "math", "template", "textarea", "select", "noscript",
        "head", "title", "button", "canvas", "audio", "video", "picture", "map", "frame", "frameset", "applet"}
CONTROL = re.compile(r"[\x00-\x20\x7f]+")


class TooLong(ValueError):
    """The text of the note is over MAX_TEXT characters."""


def safe_href(href) -> str:
    """The link if it is http(s), mailto or a path of this site; else ""."""
    href = (href or "").strip()
    if not href or len(href) > 2000:
        return ""
    compact = CONTROL.sub("", href).lower()
    if compact.startswith(("http://", "https://", "mailto:")):
        return href
    # A path of this site, never "//host" (browsers also read "/\host" and "/<tab>/host" that way).
    if compact.startswith("/") and not compact.startswith(("//", "/\\")):
        return href
    return ""


class _Cleaner(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []            # [(tag, inner_html, text)]
        self.tag = None             # current block tag, None when outside a block
        self.parts = []             # inner HTML of the current block
        self.text = []              # plain text of the current block
        self.open = []              # inline tags open in the current block
        self.drop = 0               # depth inside a dropped element

    # Blocks -----------------------------------------------------------------------------------------------------
    def _start_block(self, tag):
        self._end_block()
        self.tag = tag

    def _end_block(self, keep_empty=False):
        if self.tag is None and not self.parts:
            if keep_empty:
                self.blocks.append(("p", "", ""))
            return
        for name in reversed(self.open):
            self.parts.append(f"</{name}>")
        inner = "".join(self.parts)
        text = "".join(self.text)
        if text.strip() or keep_empty:
            self.blocks.append((self.tag or "p", inner if text.strip() else "", text))
        self.tag, self.parts, self.text, self.open = None, [], [], []

    # Parser events ----------------------------------------------------------------------------------------------
    def handle_starttag(self, tag, attrs):
        if self.drop:
            if tag in DROP:
                self.drop += 1
            return
        if tag in DROP:
            self.drop = 1
            return
        if tag in BLOCKS:
            self._start_block(BLOCKS[tag])
        elif tag == "br":
            # A line break ends the line; on an empty line it is the blank line itself ("<p><br></p>").
            self._end_block(keep_empty=True)
        elif tag in INLINE:
            if self.tag is None:
                self.tag = "p"
            name = INLINE[tag]
            if name not in self.open:
                self.open.append(name)
                self.parts.append(f"<{name}>")
        elif tag == "a":
            if self.tag is None:
                self.tag = "p"
            href = safe_href(dict(attrs).get("href"))
            if href and "a" not in self.open:
                self.open.append("a")
                self.parts.append(f'<a href="{html.escape(href, quote=True)}" target="_blank" rel="noopener noreferrer">')

    def handle_startendtag(self, tag, attrs):
        if tag == "br" or tag in BLOCKS:
            self.handle_starttag("br" if tag == "br" else tag, attrs)

    def handle_endtag(self, tag):
        if self.drop:
            if tag in DROP:
                self.drop -= 1
            return
        if tag in BLOCKS:
            self._end_block()
        elif tag in INLINE or tag == "a":
            name = INLINE.get(tag, "a")
            if name in self.open:
                # Close it and every inline tag opened after it, then reopen those (well-formed output).
                at = self.open.index(name)
                later = self.open[at + 1:]
                for n in reversed(self.open[at:]):
                    self.parts.append(f"</{n}>")
                self.open = self.open[:at]
                for n in later:
                    if n == "a":
                        continue            # a link is not reopened without its href
                    self.open.append(n)
                    self.parts.append(f"<{n}>")

    def handle_data(self, data):
        if self.drop or not data:
            return
        data = data.replace("\r", "").replace("\n", " ").replace("\xa0", " ")
        if self.tag is None:
            if not data.strip():
                return
            self.tag = "p"
        self.parts.append(html.escape(data, quote=False))
        self.text.append(data)

    def close(self):
        super().close()
        self._end_block(keep_empty=False)


def clean(raw) -> tuple[str, str]:
    """(clean HTML, plain text with one line per block). Empty blocks at both ends are dropped; an empty paragraph in
    the middle stays (a blank line). Raises TooLong."""
    parser = _Cleaner()
    parser.feed(str(raw or "")[:400000])
    parser.close()
    blocks = parser.blocks
    while blocks and not blocks[0][2].strip():
        blocks.pop(0)
    while blocks and not blocks[-1][2].strip():
        blocks.pop()
    out, lines = [], []
    for tag, inner, text in blocks:
        out.append(f"<{tag}>{inner or '<br>'}</{tag}>")
        lead = min(len(text) - len(text.lstrip(" ")), 8)          # a sub-item turned into text keeps its indent
        lines.append(" " * lead + " ".join(text.split()) if text.strip() else "")
    text = "\n".join(lines)
    if len(text) > MAX_TEXT:
        raise TooLong("this note is too long")
    return "".join(out), text


def from_text(text) -> tuple[str, str]:
    """A body from plain text: one paragraph per line."""
    lines = str(text or "").replace("\r", "").split("\n")
    return clean("".join(f"<p>{html.escape(line, quote=False) if line.strip() else '<br>'}</p>" for line in lines))


def lines(body_text) -> list[str]:
    """The non-empty lines of a body (for "Show checkboxes" and "Turn into tasks")."""
    return [line.strip() for line in (body_text or "").split("\n") if line.strip()]
