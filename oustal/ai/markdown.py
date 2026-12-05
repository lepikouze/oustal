"""A small, safe Markdown renderer for the assistant's answers (chat, Ask AI, AI task reports).

Safety comes first: the text is HTML-escaped **before** any Markdown is applied, so nothing the model writes can ever
become a tag or an attribute of its own; links only keep ``http(s)``/``mailto`` addresses and open in a new tab with
``rel="noopener noreferrer nofollow"``. Supported: headings, paragraphs, line breaks, bold, italic, strikethrough,
inline code, fenced code blocks (with a language class), block quotes, ordered and unordered lists (nested by
indentation), task boxes, tables (GitHub style, with alignment), horizontal rules, links and bare URLs.
"""
from __future__ import annotations

import html
import re

_FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})\s*([\w+#.-]*)\s*$")
_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_HR = re.compile(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$")
_ULI = re.compile(r"^(\s*)[-*+]\s+(.*)$")
_OLI = re.compile(r"^(\s*)(\d{1,9})[.)]\s+(.*)$")
_QUOTE = re.compile(r"^\s{0,3}>\s?(.*)$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)*\|?\s*$")
_SAFE_URL = re.compile(r"^(https?://|mailto:)[^\s<>\"']+$", re.I)
_LANG = re.compile(r"^[\w+#.-]{1,20}$")


def _esc(text: str) -> str:
    return html.escape(text, quote=True)


def _link(url: str, label_html: str) -> str:
    raw = html.unescape(url)
    if not _SAFE_URL.match(raw):
        return label_html
    return f'<a href="{_esc(raw)}" target="_blank" rel="noopener noreferrer nofollow">{label_html}</a>'


def inline(text: str) -> str:
    """Inline Markdown of one line or paragraph (the input is raw text; the output is safe HTML)."""
    codes: list[str] = []

    def keep_code(m):
        codes.append(f"<code>{_esc(m.group(2))}</code>")
        return f"\x00{len(codes) - 1}\x00"
    text = re.sub(r"(`+)(.+?)\1", keep_code, text)
    links: list[str] = []

    def keep_link(m):
        label = _inline_marks(_esc(m.group(1)))
        links.append(_link(m.group(2).strip(), label))
        return f"\x01{len(links) - 1}\x01"
    text = re.sub(r"\[([^\]\n]{1,300})\]\(\s*([^)\s]{1,2000})(?:\s+\"[^\"]*\")?\s*\)", keep_link, text)

    def keep_url(m):
        url = m.group(0)
        trail = ""
        while url and url[-1] in ".,;:!?)":
            trail = url[-1] + trail
            url = url[:-1]
        links.append(_link(url, _esc(url)))
        return f"\x01{len(links) - 1}\x01" + trail
    text = re.sub(r"(?<![\w/])https?://[^\s<>\"'\x00\x01]+", keep_url, text)
    out = _inline_marks(_esc(text))
    out = re.sub(r"\x01(\d+)\x01", lambda m: links[int(m.group(1))], out)
    out = re.sub(r"\x00(\d+)\x00", lambda m: codes[int(m.group(1))], out)
    return out


def _inline_marks(s: str) -> str:
    s = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<![\w])__(?=\S)(.+?)(?<=\S)__(?![\w])", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<![*\w])\*(?=\S)(.+?)(?<=\S)\*(?![*\w])", r"<em>\1</em>", s)
    s = re.sub(r"(?<![\w])_(?=\S)(.+?)(?<=\S)_(?![\w])", r"<em>\1</em>", s)
    s = re.sub(r"~~(?=\S)(.+?)(?<=\S)~~", r"<del>\1</del>", s)
    return s


def _cells(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", s)]


def _table(lines: list[str]) -> str:
    head = _cells(lines[0])
    aligns = []
    for c in _cells(lines[1]):
        c = c.strip()
        aligns.append("center" if c.startswith(":") and c.endswith(":") else "right" if c.endswith(":") else
                      "left" if c.startswith(":") else "")
    n = len(head)

    def cell(tag, text, i):
        a = aligns[i] if i < len(aligns) else ""
        cls = f' class="md-{a}"' if a else ""
        return f"<{tag}{cls}>{inline(text)}</{tag}>"
    out = ['<div class="md-table"><table><thead><tr>', "".join(cell("th", h, i) for i, h in enumerate(head)),
           "</tr></thead><tbody>"]
    for line in lines[2:]:
        cells = (_cells(line) + [""] * n)[:n]
        out.append("<tr>" + "".join(cell("td", c, i) for i, c in enumerate(cells)) + "</tr>")
    out.append("</tbody></table></div>")
    return "".join(out)


def _list(lines: list[str]) -> str:
    """Lines of one list (items and their continuation lines), nested by indentation."""
    first = _ULI.match(lines[0]) or _OLI.match(lines[0])
    base = len(first.group(1))
    ordered = bool(_OLI.match(lines[0])) and not _ULI.match(lines[0])
    items: list[list[str]] = []
    for line in lines:
        m = _ULI.match(line) or _OLI.match(line)
        if m and len(m.group(1)) <= base + 1:
            text = m.group(m.lastindex)
            items.append([text])
        elif items:
            items[-1].append(line)
    out = []
    if ordered:
        start = int(_OLI.match(lines[0]).group(2))
        out.append("<ol>" if start == 1 else f'<ol start="{start}">')
    else:
        out.append("<ul>")
    for item in items:
        head, rest = item[0], item[1:]
        box = ""
        m = re.match(r"^\[([ xX])\]\s+(.*)$", head)
        if m:
            box = '<span class="md-box' + (' is-done' if m.group(1) != " " else "") + '" aria-hidden="true"></span>'
            head = m.group(2)
        nested = [r for r in rest if r.strip()]
        body = inline(head)
        if nested:
            indent = min(len(r) - len(r.lstrip()) for r in nested)
            body += render("\n".join(r[indent:] for r in rest))
        out.append(f"<li>{box}{body}</li>")
    out.append("</ol>" if ordered else "</ul>")
    return "".join(out)


def render(text: str) -> str:
    """Markdown to safe HTML."""
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "").replace("\x01", "").split("\n")
    out: list[str] = []
    para: list[str] = []
    i = 0

    def flush():
        if para:
            out.append("<p>" + "<br>".join(inline(p.strip()) for p in para) + "</p>")
            para.clear()
    while i < len(lines):
        line = lines[i]
        fence = _FENCE.match(line)
        if fence:
            flush()
            mark, lang = fence.group(1), fence.group(2)
            body = []
            i += 1
            while i < len(lines) and not (lines[i].strip().startswith(mark[0] * len(mark)) and not lines[i].strip().strip(mark[0])):
                body.append(lines[i])
                i += 1
            i += 1
            cls = f' class="language-{_esc(lang)}"' if lang and _LANG.match(lang) else ""
            label = f'<span class="md-lang">{_esc(lang)}</span>' if lang and _LANG.match(lang) else ""
            out.append(f'<div class="md-code">{label}<pre><code{cls}>{_esc(chr(10).join(body))}</code></pre></div>')
            continue
        if not line.strip():
            flush()
            i += 1
            continue
        h = _HEADING.match(line)
        if h:
            flush()
            level = len(h.group(1))
            out.append(f"<h{level}>{inline(h.group(2))}</h{level}>")
            i += 1
            continue
        if _HR.match(line):
            flush()
            out.append("<hr>")
            i += 1
            continue
        if "|" in line and i + 1 < len(lines) and _TABLE_SEP.match(lines[i + 1]) and "-" in lines[i + 1]:
            flush()
            block = [line, lines[i + 1]]
            i += 2
            while i < len(lines) and lines[i].strip() and "|" in lines[i]:
                block.append(lines[i])
                i += 1
            out.append(_table(block))
            continue
        if _QUOTE.match(line):
            flush()
            block = []
            while i < len(lines) and _QUOTE.match(lines[i]):
                block.append(_QUOTE.match(lines[i]).group(1))
                i += 1
            out.append(f"<blockquote>{render(chr(10).join(block))}</blockquote>")
            continue
        if _ULI.match(line) or _OLI.match(line):
            flush()
            block = [line]
            i += 1
            while i < len(lines):
                nxt = lines[i]
                if not nxt.strip():
                    # a blank line ends the list unless an indented or list line follows
                    if i + 1 < len(lines) and (lines[i + 1].startswith("  ") or _ULI.match(lines[i + 1]) or _OLI.match(lines[i + 1])):
                        block.append(nxt)
                        i += 1
                        continue
                    break
                if _QUOTE.match(nxt) or _HR.match(nxt):
                    break
                top = _ULI.match(nxt) or _OLI.match(nxt)
                if top and not top.group(1) and bool(_ULI.match(nxt)) != bool(_ULI.match(line)):
                    break
                if top or nxt.startswith(("  ", "\t")):
                    block.append(nxt.replace("\t", "    "))
                    i += 1
                    continue
                if _FENCE.match(nxt) or _HEADING.match(nxt):
                    break
                block[-1] += " " + nxt.strip()
                i += 1
            out.append(_list(block))
            continue
        para.append(line)
        i += 1
    flush()
    return "".join(out)


def plain(text: str, limit: int = 160) -> str:
    """A one-line plain preview (search results, notifications)."""
    s = re.sub(r"```.*?```", " ", text or "", flags=re.S)
    s = re.sub(r"[#>*_`~|\[\]]", "", s)
    s = re.sub(r"\(https?://[^)]+\)", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit - 1] + "…" if len(s) > limit else s
