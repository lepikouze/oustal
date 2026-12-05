"""Pure text helpers: addresses normalised for de-duplication, HTML to text, HTML sanitised on the server (an allow
list rebuilt from scratch: never the page's own markup), words of a title for grouping."""
from __future__ import annotations

import html
import re
import unicodedata
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

TRACKING = re.compile(r"^(utm_|xtor$|at_|fbclid$|gclid$|mc_|ref$|ref_src$|cmpid$|ocid$|guccounter$|_ga$|igshid$|mkt_tok$)", re.I)


def norm_url(url: str) -> str:
    """The household's key of an address: no scheme difference (http = https), host in lower case without "www.",
    no tracking parameters, no fragment, no trailing slash, parameters sorted."""
    url = (url or "").strip()
    if not url:
        return ""
    try:
        u = urlsplit(url)
    except ValueError:
        return url.lower()
    host = (u.hostname or "").lower().removeprefix("www.")
    if u.port and u.port not in (80, 443):
        host += f":{u.port}"
    query = urlencode(sorted((k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if not TRACKING.match(k)))
    path = re.sub(r"/{2,}", "/", u.path or "").rstrip("/")
    return urlunsplit(("https", host, path, query, ""))


def safe_http(url: str, base: str = "") -> str:
    """An absolute http(s) address, or "" (javascript:, data:, mailto: and the like are dropped)."""
    url = (url or "").strip()
    if base:
        try:
            url = urljoin(base, url)
        except ValueError:
            return ""
    if re.match(r"^https?://[^\s/]+", url, re.I) and not re.search(r"[\s<>\"']", url):
        return url
    return ""


def fold(text: str) -> str:
    """Lower case without accents (searches, keyword matches)."""
    return "".join(ch for ch in unicodedata.normalize("NFD", (text or "").lower()) if unicodedata.category(ch) != "Mn")


def squash(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def clip(text: str, n: int) -> str:
    text = squash(text)
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


STOP = set("""le la les un une des du de d l et ou en au aux a à pour par sur dans avec sans ce cet cette ces son sa ses
leur leurs qui que quoi dont est sont ete etre avoir ont plus moins pas ne se s y il elle ils elles on nous vous je tu
apres avant comme mais the an of to in on for with and or is are be by at from as it its this that these those new how
why what your you we our has have was were will after over into about than not but via says said""".split())


def tokens(title: str) -> set[str]:
    words = re.findall(r"[a-z0-9][a-z0-9.+#-]{2,}", fold(title))
    return {w.strip(".-") for w in words if w.strip(".-") not in STOP and len(w.strip(".-")) > 2}


# --- HTML -> text ------------------------------------------------------------------------------------------------------

DROP = {"script", "style", "noscript", "template", "iframe", "object", "embed", "svg", "math", "form", "button", "select",
        "textarea", "canvas", "audio", "video", "picture", "head", "title", "meta", "link", "input", "nav", "dialog"}
BLOCK = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "tr", "table",
         "section", "article", "header", "footer", "figure", "figcaption", "hr", "dd", "dt", "dl"}


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in DROP:
            self.skip += 1
        elif tag in BLOCK and not self.skip:
            self.out.append("\n")

    def handle_startendtag(self, tag, attrs):
        if tag in BLOCK and not self.skip:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in DROP:
            self.skip = max(0, self.skip - 1)
        elif tag in BLOCK and not self.skip:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_to_text(markup: str) -> str:
    """Text of an HTML fragment: tags and scripts dropped, entities decoded, paragraphs kept as line breaks."""
    if not markup:
        return ""
    if "<" not in markup:
        return squash(html.unescape(markup))
    p = _Text()
    try:
        p.feed(markup)
        p.close()
    except Exception:                                   # html.parser is lenient; a broken fragment still gives text
        pass
    text = "".join(p.out)
    lines = [squash(line) for line in text.split("\n")]
    return "\n".join(line for line in lines if line)


# --- Sanitiser -----------------------------------------------------------------------------------------------------------

ALLOWED = {"p", "br", "h2", "h3", "h4", "ul", "ol", "li", "blockquote", "pre", "code", "strong", "b", "em", "i", "a",
           "sub", "sup", "hr", "dl", "dt", "dd", "figcaption"}
RENAME = {"h1": "h2", "h5": "h4", "h6": "h4", "b": "strong", "i": "em"}
VOID = {"br", "hr"}
SKIP = DROP | {"img", "aside", "footer", "header"}
SELF_CLOSING = {"img", "input", "meta", "link"}


class _Clean(HTMLParser):
    def __init__(self, base):
        super().__init__(convert_charrefs=True)
        self.base, self.out, self.skip, self.stack = base, [], 0, []

    def handle_starttag(self, tag, attrs):
        if self.skip or tag in SKIP:
            if tag in SKIP and tag not in SELF_CLOSING:
                self.skip += 1
            return
        tag = RENAME.get(tag, tag)
        if tag not in ALLOWED:
            if tag in BLOCK:
                self._close_p()
            return
        if tag in VOID:
            self.out.append(f"<{tag}>")
            return
        if tag == "a":
            href = safe_http(dict(attrs).get("href") or "", self.base)
            if not href:
                self.stack.append("a!")                        # an <a> without a usable address: its text only
                return
            self.out.append(f'<a href="{html.escape(href, quote=True)}" rel="noopener noreferrer nofollow" target="_blank">')
        else:
            if tag in ("p", "h2", "h3", "h4", "ul", "ol", "blockquote", "pre", "li", "dt", "dd"):
                self._close_p()
            if tag in ("li", "dt", "dd") and self.stack and self.stack[-1] in ("li", "dt", "dd"):
                self.out.append(f"</{self.stack.pop()}>")
            self.out.append(f"<{tag}>")
        self.stack.append(tag)

    def _close_p(self):
        if self.stack and self.stack[-1] == "p":
            self.stack.pop()
            self.out.append("</p>")

    def handle_startendtag(self, tag, attrs):
        if not self.skip and RENAME.get(tag, tag) in VOID:
            self.out.append(f"<{RENAME.get(tag, tag)}>")

    def handle_endtag(self, tag):
        if self.skip:
            if tag in SKIP and tag not in SELF_CLOSING:
                self.skip -= 1
            return
        tag = RENAME.get(tag, tag)
        if tag not in self.stack and not (tag == "a" and "a!" in self.stack):
            return
        while self.stack:
            top = self.stack.pop()
            if top != "a!":
                self.out.append(f"</{top}>")
            if top == tag or (tag == "a" and top == "a!"):
                break

    def handle_data(self, data):
        if not self.skip:
            self.out.append(html.escape(data, quote=False))


def sanitize(markup: str, base: str = "", limit: int = 60000) -> str:
    """HTML rebuilt from an allow list: paragraphs, headings, lists, quotes, code, emphasis and http(s) links (opened in
    a new tab, no referrer). Scripts, styles, frames, forms, images, event handlers and every other attribute are
    dropped. The result is safe to insert in a page."""
    if not markup:
        return ""
    p = _Clean(base)
    try:
        p.feed(markup[: limit * 2])
        p.close()
    except Exception:
        pass
    while p.stack:
        top = p.stack.pop()
        if top != "a!":
            p.out.append(f"</{top}>")
    out = "".join(p.out)
    out = re.sub(r"<p>\s*</p>", "", out)
    out = re.sub(r"(<br>\s*){3,}", "<br><br>", out)
    return out[:limit].strip() if len(out) <= limit else _cut(out, limit)


def _cut(markup: str, limit: int) -> str:
    """Cut long HTML at a paragraph end so the tags stay balanced (sanitize again to close what is left)."""
    at = markup.rfind("</p>", 0, limit)
    piece = markup[: at + 4] if at > 0 else markup[:limit]
    return sanitize(piece, limit=len(piece) + 4000)        # parsed again: whatever was left open is closed
