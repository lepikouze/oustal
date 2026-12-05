"""Reading an article in full (only for the stories retained): a small readability-style extraction. The page is
parsed into a light tree, the noise is dropped (scripts, menus, headers, footers, share and comment blocks), each
paragraph gives points to its container, and the best container's paragraphs become the reader's text, rebuilt by the
sanitiser of ``text`` (no script, no attribute but http(s) links)."""
from __future__ import annotations

import json
import re
from html.parser import HTMLParser

from . import text as text_mod

FULL_CHARS = 600
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
NOISE_TAGS = {"script", "style", "noscript", "template", "iframe", "svg", "form", "nav", "header", "footer", "aside",
              "button", "select", "textarea", "object", "embed", "canvas", "video", "audio", "picture", "figure", "dialog",
              "head", "math"}
NEG = re.compile(r"comment|share|social|related|promo|advert|\bad[s-]|sponsor|sidebar|footer|\bnav|menu|cookie|consent|"
                 r"newsletter|subscribe|popup|modal|breadcrumb|banner|outbrain|taboola|signup|paywall|byline|toolbar|"
                 r"author-bio|tags|recommend", re.I)
POS = re.compile(r"article|content|post|entry|story|body|main|text|prose|chapo|blog", re.I)
PARA = {"p", "pre", "blockquote", "h2", "h3", "h4", "li"}
CLOSES_P = {"p", "div", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "blockquote", "table", "section",
            "article", "header", "footer", "figure", "hr"}


class Node:
    __slots__ = ("tag", "attrs", "children", "parent", "score")

    def __init__(self, tag, attrs=None, parent=None):
        self.tag, self.attrs, self.children, self.parent, self.score = tag, attrs or {}, [], parent, 0.0

    def text(self) -> str:
        out = []
        for c in self.children:
            out.append(c if isinstance(c, str) else c.text())
        return "".join(out)

    def link_text(self) -> int:
        n = 0
        for c in self.children:
            if isinstance(c, Node):
                n += len(c.text()) if c.tag == "a" else c.link_text()
        return n


class _Tree(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("root")
        self.cur = self.root
        self.title = ""
        self._in_title = False
        self.ld = []
        self._in_ld = False

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag == "title":
            self._in_title = True
        if tag == "script" and "ld+json" in a.get("type", ""):
            self._in_ld = True
            self.ld.append("")
        if tag in CLOSES_P and self.cur.tag == "p":
            self.cur = self.cur.parent
        if tag == "li" and self.cur.tag == "li":
            self.cur = self.cur.parent
        node = Node(tag, a, self.cur)
        self.cur.children.append(node)
        if tag not in VOID:
            self.cur = node

    def handle_startendtag(self, tag, attrs):
        self.cur.children.append(Node(tag, {k: (v or "") for k, v in attrs}, self.cur))

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag == "script":
            self._in_ld = False
        n = self.cur
        while n is not None and n.tag != tag:
            n = n.parent
        if n is not None and n.parent is not None:
            self.cur = n.parent

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self._in_ld:
            self.ld[-1] += data
        self.cur.children.append(data)


def _noise(node: Node) -> bool:
    if node.tag in NOISE_TAGS:
        return True
    if node.attrs.get("hidden") is not None and "hidden" in node.attrs:
        return True
    if (node.attrs.get("aria-hidden") or "") == "true":
        return True
    role = node.attrs.get("role", "")
    if role in ("navigation", "banner", "contentinfo", "complementary", "dialog"):
        return True
    tag_attrs = node.attrs.get("class", "") + " " + node.attrs.get("id", "")
    if not NEG.search(tag_attrs) or POS.search(tag_attrs) or node.tag in ("article", "main", "body"):
        return False
    size = len(node.text())                # a big text block named "…WithSidebar" is still the page's body
    return size < 2000 or node.link_text() > 0.5 * size


def _prune(node: Node):
    node.children = [c for c in node.children if isinstance(c, str) or not _noise(c)]
    for c in node.children:
        if isinstance(c, Node):
            _prune(c)


def _walk(node):
    for c in node.children:
        if isinstance(c, Node):
            yield c
            yield from _walk(c)


def _score(root: Node):
    for n in _walk(root):
        if n.tag not in PARA:
            continue
        t = text_mod.squash(n.text())
        if len(t) < 25:
            continue
        pts = 1 + t.count(",") + min(len(t) / 100, 3)
        anc, level = n.parent, 0
        while anc is not None and level < 5:          # like readability: parent, grandparent / 2, then level × 3
            anc.score += pts / (1 if level == 0 else 2 if level == 1 else level * 3)
            anc, level = anc.parent, level + 1


def _best(root: Node) -> Node | None:
    best, top = None, 0.0
    for n in _walk(root):
        if n.tag in PARA or n.score <= 0:
            continue
        txt = len(n.text()) or 1
        s = n.score * (1 - min(0.9, n.link_text() / txt))
        attrs = n.attrs.get("class", "") + " " + n.attrs.get("id", "")
        if POS.search(attrs) or n.tag in ("article", "main"):
            s *= 1.25
        if s > top:
            best, top = n, s
    return best


def _html_of(node: Node) -> str:
    """Back to HTML (the sanitiser rebuilds it from its allow list afterwards)."""
    from html import escape
    out = []
    for c in node.children:
        if isinstance(c, str):
            out.append(escape(c, quote=False))
            continue
        if c.tag in VOID:
            out.append("<br>" if c.tag == "br" else "")
            continue
        attrs = f' href="{escape(c.attrs.get("href", ""), quote=True)}"' if c.tag == "a" else ""
        inner = _html_of(c)
        if c.tag in PARA:
            t = text_mod.squash(c.text())
            if len(t) < 2 or (c.tag in ("p", "li") and len(t) < 80 and c.link_text() > 0.6 * len(t)):
                continue                     # a lone link list ("Read also…") inside the article
        out.append(f"<{c.tag}{attrs}>{inner}</{c.tag}>")
    return "".join(out)


def _ld_body(chunks) -> str:
    """The articleBody of a JSON-LD NewsArticle, when the page has one (more reliable than guessing)."""
    for raw in chunks:
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        stack = [data]
        while stack:
            d = stack.pop()
            if isinstance(d, list):
                stack.extend(d)
            elif isinstance(d, dict):
                body = d.get("articleBody")
                if isinstance(body, str) and len(body) > FULL_CHARS:
                    return body
                stack.extend(v for v in d.values() if isinstance(v, (dict, list)))
    return ""


def extract(page: str, url: str = "") -> tuple[str, str]:
    """(sanitised HTML, text) of the article in an HTML page; ("", "") when nothing readable was found."""
    if not page:
        return "", ""
    p = _Tree()
    try:
        p.feed(page[:2_500_000])
        p.close()
    except Exception:
        pass
    _prune(p.root)
    _score(p.root)
    best = _best(p.root)
    markup = text_mod.sanitize(_html_of(best), base=url) if best is not None else ""
    plain = text_mod.html_to_text(markup)
    ld = _ld_body(p.ld)
    if len(ld) > len(plain) * 1.3:
        paras = [x.strip() for x in re.split(r"\n\s*\n|\n", ld) if x.strip()]
        from html import escape
        markup = "".join(f"<p>{escape(x, quote=False)}</p>" for x in paras)
        plain = "\n".join(paras)
    return markup, plain


def is_full(plain: str) -> bool:
    return len(plain or "") >= FULL_CHARS
