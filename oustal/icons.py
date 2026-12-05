"""Lucide icons (ISC licence, see LICENSE-lucide.txt) inlined as SVG by the Jinja macro ``icon(name, size)``.

The whole Lucide set (v0.446) ships in ``lucide.json`` so that an app can use any icon name in its manifest or tabs
without a core update. Inline SVG keeps ``currentColor`` and needs no request.
"""
from __future__ import annotations

import json
from functools import lru_cache
from html import escape
from pathlib import Path

from markupsafe import Markup

_NODES = None
FALLBACK = "layout-grid"


def _nodes():
    global _NODES
    if _NODES is None:
        _NODES = json.loads((Path(__file__).parent / "lucide.json").read_text(encoding="utf-8"))
    return _NODES


def exists(name: str) -> bool:
    return name in _nodes()


@lru_cache(maxsize=2048)
def svg(name: str, size: int = 16, cls: str = "", fill: bool = False) -> str:
    nodes = _nodes().get(name) or _nodes()[FALLBACK]
    inner = "".join(
        "<{tag} {attrs}/>".format(tag=tag, attrs=" ".join(f'{k}="{escape(str(v))}"' for k, v in attrs.items()))
        for tag, attrs in nodes)
    classes = ("o-i " + cls).strip()
    return (f'<svg class="{escape(classes)}" xmlns="http://www.w3.org/2000/svg" width="{int(size)}" height="{int(size)}" '
            f'viewBox="0 0 24 24" fill="{"currentColor" if fill else "none"}" stroke="currentColor" stroke-width="2" '
            f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">{inner}</svg>')


def icon(name: str, size: int = 16, cls: str = "", fill: bool = False) -> Markup:
    return Markup(svg(name or FALLBACK, size, cls, fill))
