"""The recipe a web page describes in the standard format of cooking sites: schema.org ``Recipe`` in JSON-LD (inside
``@graph`` or not, a list or not), with its instructions as text, ``HowToStep`` or ``HowToSection`` (and ``ItemList``),
durations in ISO 8601 (``PT1H30M``), ``recipeYield`` as a number, a text or a list, and images as a URL, a list or an
``ImageObject``. No AI, no guess from the page's prose: when there is no recipe data, the page's title is all we keep."""
from __future__ import annotations

import html
import json
import re
from urllib.parse import urljoin

from . import ingredients as ing_mod

_SCRIPT = re.compile(r"<script\b[^>]*\btype\s*=\s*[\"']?application/ld\+json[^>]*>(.*?)</script\s*>", re.I | re.S)


def _clean(text) -> str:
    """Plain text: entities decoded (twice when a site encoded them twice), tags dropped, spaces squashed."""
    if text is None:
        return ""
    if isinstance(text, (int, float)):
        return str(text)
    if isinstance(text, list):
        text = " ".join(_clean(t) for t in text)
    if isinstance(text, dict):
        text = text.get("text") or text.get("name") or text.get("@value") or ""
    text = str(text)
    for _ in range(2):
        text = html.unescape(text)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("\xa0", " ")
    return re.sub(r"[ \t\r\f\v]+", " ", text).strip()


def _blocks(page: str):
    for raw in _SCRIPT.findall(page or ""):
        raw = raw.strip()
        raw = re.sub(r"^\s*(?:<!--|//\s*<!\[CDATA\[|<!\[CDATA\[)", "", raw)
        raw = re.sub(r"(?:-->|//\s*\]\]>|\]\]>)\s*$", "", raw).strip()
        for attempt in (raw, re.sub(r",\s*([}\]])", r"\1", raw)):           # a trailing comma is a common mistake
            try:
                yield json.loads(attempt, strict=False)
                break
            except ValueError:
                continue


def _is_recipe(node) -> bool:
    t = node.get("@type") if isinstance(node, dict) else None
    types = t if isinstance(t, list) else [t]
    return any(isinstance(x, str) and x.split("/")[-1].lower() == "recipe" for x in types)


def _walk(node, depth=0):
    """Every dict of a JSON-LD document, breadth enough to reach a Recipe in @graph, a list, or mainEntity."""
    if depth > 6:
        return
    if isinstance(node, list):
        for x in node:
            yield from _walk(x, depth + 1)
    elif isinstance(node, dict):
        yield node
        for key in ("@graph", "mainEntity", "mainEntityOfPage", "itemListElement", "item", "hasPart"):
            if key in node:
                yield from _walk(node[key], depth + 1)


def find_recipe(page: str):
    """The first schema.org Recipe object of the page, or None."""
    for block in _blocks(page):
        for node in _walk(block):
            if _is_recipe(node):
                return node
    return None


def duration(value) -> int | None:
    """Minutes of an ISO 8601 duration ("PT1H30M", "P0DT0H15M", "PT90M", "PT0.5H"), or of "1 h 30" / "20 min"."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value) if value > 0 else None
    text = str(value).strip()
    m = re.fullmatch(r"P(?:(\d+(?:[.,]\d+)?)D)?(?:T(?:(\d+(?:[.,]\d+)?)H)?(?:(\d+(?:[.,]\d+)?)M)?(?:(\d+(?:[.,]\d+)?)S)?)?", text, re.I)
    if m and any(m.groups()):
        d, h, mi, s = (float((g or "0").replace(",", ".")) for g in m.groups())
        total = round(d * 1440 + h * 60 + mi + s / 60)
        return total or None
    m = re.search(r"(\d+)\s*(?:h|heures?|hours?)\s*(\d+)?", text, re.I)
    if m:
        return int(m.group(1)) * 60 + int(m.group(2) or 0) or None
    m = re.search(r"(\d+)\s*(?:min|minutes?|mn)", text, re.I)
    if m:
        return int(m.group(1)) or None
    return None


def servings(value) -> tuple[int | None, str]:
    """(servings, the yield as written) of ``recipeYield``: 4, "4", "4 personnes", ["4", "4 servings"], "6-8"."""
    items = value if isinstance(value, list) else [value]
    texts = [_clean(v) for v in items if v not in (None, "")]
    for t in texts:
        m = re.search(r"\d+", t)
        if m:
            n = int(m.group(0))
            if 0 < n <= 200:
                longest = max(texts, key=len)
                return n, longest if not re.fullmatch(r"\d+", longest) else ""
    return None, (texts[0] if texts else "")


def _image(value, base: str) -> str:
    if isinstance(value, list):
        for v in value:
            got = _image(v, base)
            if got:
                return got
        return ""
    if isinstance(value, dict):
        return _image(value.get("url") or value.get("contentUrl") or value.get("@id"), base)
    if isinstance(value, str) and value.strip():
        url = urljoin(base, value.strip()) if base else value.strip()
        return url if re.match(r"^https?://", url, re.I) else ""
    return ""


def _steps(value) -> list[dict]:
    """[{"section", "text"}] from a text, a list of texts, HowToStep / HowToSection / ItemList."""
    out: list[dict] = []

    def add(text, section=""):
        for part in re.split(r"\n\s*\n|\n(?=\s*\d+[.)]\s)|\n", text) if "\n" in text else [text]:
            part = re.sub(r"^\s*(?:\d+[.)]|étape\s*\d+\s*[:.-]?|step\s*\d+\s*[:.-]?)\s*", "", part.strip(), flags=re.I)
            if part:
                out.append({"section": section, "text": part})

    def walk(node, section=""):
        if node is None:
            return
        if isinstance(node, str):
            add(_clean(node), section)
        elif isinstance(node, list):
            for x in node:
                walk(x, section)
        elif isinstance(node, dict):
            kind = node.get("@type")
            kinds = [k.lower() for k in (kind if isinstance(kind, list) else [kind]) if isinstance(k, str)]
            if "howtosection" in kinds or ("itemlistelement" in {k.lower() for k in node} and "text" not in node):
                walk(node.get("itemListElement"), _clean(node.get("name")) or section)
            else:
                text = _clean(node.get("text") or node.get("description") or node.get("name"))
                if text:
                    add(text, section)
    walk(value)
    return out


def _keywords(node) -> str:
    words = []
    for key in ("recipeCategory", "recipeCuisine", "keywords"):
        v = node.get(key)
        vals = v if isinstance(v, list) else re.split(r"\s*,\s*", _clean(v)) if v else []
        for x in vals:
            x = _clean(x)
            if x and x.lower() not in {w.lower() for w in words} and len(x) <= 40:
                words.append(x)
    return ", ".join(words[:12])


def page_title(page: str) -> str:
    m = re.search(r"<meta[^>]+property\s*=\s*[\"']og:title[\"'][^>]*content\s*=\s*[\"']([^\"']+)", page or "", re.I) or \
        re.search(r"<meta[^>]+content\s*=\s*[\"']([^\"']+)[\"'][^>]*property\s*=\s*[\"']og:title", page or "", re.I) or \
        re.search(r"<title[^>]*>(.*?)</title>", page or "", re.I | re.S)
    return _clean(m.group(1))[:200] if m else ""


def extract(page: str, url: str = "") -> dict | None:
    """The recipe of a page as plain data, or None when the page has none::

        {"title", "description", "servings", "yield_text", "prep_min", "cook_min", "total_min",
         "ingredients": [lines], "steps": [{"section", "text"}], "image": url, "keywords", "source_url"}
    """
    node = find_recipe(page)
    if node is None:
        return None
    ingredients = node.get("recipeIngredient") or node.get("ingredients") or []
    if isinstance(ingredients, str):
        ingredients = [x for x in re.split(r"\n|<br\s*/?>", ingredients) if x.strip()]
    n, yield_text = servings(node.get("recipeYield") or node.get("yield"))
    prep, cook, total = duration(node.get("prepTime")), duration(node.get("cookTime")), duration(node.get("totalTime"))
    if total is None and (prep or cook):
        total = (prep or 0) + (cook or 0)
    source = node.get("url") if isinstance(node.get("url"), str) and re.match(r"^https?://", node.get("url"), re.I) else ""
    return {
        "title": _clean(node.get("name"))[:200] or page_title(page),
        "description": _clean(node.get("description"))[:2000],
        "servings": n,
        "yield_text": yield_text[:80],
        "prep_min": prep, "cook_min": cook, "total_min": total,
        "ingredients": [ing_mod.site_line(_clean(x))[:300] for x in ingredients if _clean(x)][:150],
        "steps": [s for s in _steps(node.get("recipeInstructions"))][:100],
        "image": _image(node.get("image") or node.get("thumbnailUrl"), url),
        "keywords": _keywords(node),
        "source_url": url or source,
    }
