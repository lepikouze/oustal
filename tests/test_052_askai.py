"""0.5.2: while the "Ask AI" panel is open, its header button is hidden. The page says which place it is about on
<html> (``data-ask-scope``, the same as the panel's) and loads a small non-deferred script (no inline script under the
CSP) that hides the button before the first paint when the panel was left open on that place; assistant.js keeps the
class in step, gives the focus to the panel when it opens and back to the button when it closes."""
from __future__ import annotations

import re

from conftest import ROOT


def test_pages_name_their_place_and_load_the_early_script(client):
    for path, scope in (("/today", "page:today"), ("/account", None)):
        html = client.get(path).text
        got = re.search(r'<html[^>]* data-ask-scope="([^"]+)"', html).group(1)
        panel = re.search(r'<aside id="o-askai"[^>]* data-scope="([^"]+)"', html).group(1)
        assert got == panel and (scope is None or got == scope), (path, got, panel)
        assert re.search(r'<script src="/static/early\.js\?v=[^"]+"></script>', html)        # not deferred: before paint
        assert html.index("early.js") < html.index("<body>")
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html)                       # still no inline script
    assert client.get("/static/early.js").status_code == 200


def test_the_signed_out_pages_have_neither(make_app):
    from fastapi.testclient import TestClient
    html = TestClient(make_app()).get("/auth/login").text
    assert "data-ask-scope" not in html and "early.js" not in html


def test_the_button_hides_while_the_panel_is_open():
    css = (ROOT / "oustal" / "static" / "oustal.css").read_text()
    assert ".askai-open .o-askai { display: none; }" in css
    early = (ROOT / "oustal" / "static" / "early.js").read_text()
    assert 'sessionStorage.getItem("oustal.askai")' in early and 'classList.add("askai-open")' in early   # any place since 0.5.6
    js = (ROOT / "oustal" / "static" / "assistant.js").read_text()
    assert 'classList.toggle("askai-open", on)' in js and "back.focus()" in js and "askConv.input.focus()" in js
