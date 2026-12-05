"""The note body: a small rich-text schema rebuilt on the server, so nothing a browser sends can store a script."""
from __future__ import annotations

import pytest

import notes_kit  # noqa: F401  (puts the app folder on the path)
from notes import body


def test_keeps_the_schema():
    html, text = body.clean("<h1>Titre</h1><p>Un <b>gras</b>, <i>italique</i>, <u>souligné</u> et "
                            '<a href="https://example.org/a?b=1&amp;c=2">un lien</a></p><h2>Sous</h2><p><br></p><p>fin</p>')
    assert html == ('<h1>Titre</h1><p>Un <strong>gras</strong>, <em>italique</em>, <u>souligné</u> et '
                    '<a href="https://example.org/a?b=1&amp;c=2" target="_blank" rel="noopener noreferrer">un lien</a></p>'
                    "<h2>Sous</h2><p><br></p><p>fin</p>")
    assert text == "Titre\nUn gras, italique, souligné et un lien\nSous\n\nfin"


@pytest.mark.parametrize("evil", [
    "<script>alert(1)</script>",
    "<img src=x onerror=alert(1)>",
    "<svg onload=alert(1)><circle/></svg>",
    '<a href="javascript:alert(1)">x</a>',
    '<a href=" JaVaScRiPt:alert(1)">x</a>',
    '<a href="java\tscript:alert(1)">x</a>',
    '<a href="data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==">x</a>',
    '<a href="vbscript:msgbox(1)">x</a>',
    '<a href="//evil.example/x">x</a>',
    '<a href="/\\evil.example">x</a>',
    '<a href="/\t/evil.example">x</a>',
    '<p onclick="alert(1)" style="color:red" class="x">texte</p>',
    "<iframe src=https://evil.example></iframe>",
    "<style>body{display:none}</style>",
    '<p><a href="https://ok.example" onmouseover="alert(1)">ok</a></p>',
    "<math><mi xlink:href=javascript:alert(1)>x</mi></math>",
    "<template><script>alert(1)</script></template>",
    "&lt;script&gt;alert(1)&lt;/script&gt;",
    '<object data="x"></object><embed src="x">',
    "<form action=/x><input name=a><button>go</button></form>",
])
def test_no_script_survives(evil):
    html, _ = body.clean(evil)
    low = html.lower()
    for bad in ("<script", "javascript:", "vbscript:", "data:", "onerror", "onload", "onclick", "onmouseover", "style=",
                "<iframe", "<svg", "<img", "<style", "<object", "<embed", "<form", "<input", "//evil", "class="):
        assert bad not in low, (evil, html)
    import re
    for tag in re.findall(r"</?([a-z0-9]+)", low):
        assert tag in ("p", "h1", "h2", "strong", "em", "u", "a", "br"), (evil, html)


def test_escaped_text_stays_text():
    html, text = body.clean("<p>1 &lt; 2 &amp; &quot;x&quot; <b>&lt;i&gt;</b></p>")
    assert html == "<p>1 &lt; 2 &amp; \"x\" <strong>&lt;i&gt;</strong></p>" and text == '1 < 2 & "x" <i>'


def test_blocks_flatten_and_lines_split():
    html, text = body.clean("<div><p>a</p><ul><li>b</li><li>c</li></ul></div>d<br>e")
    assert html == "<p>a</p><p>b</p><p>c</p><p>d</p><p>e</p>" and text == "a\nb\nc\nd\ne"
    assert body.clean("<p><br></p><p></p>") == ("", "")
    assert body.clean("<h3>x</h3><h6>y</h6>")[0] == "<h2>x</h2><h2>y</h2>"


def test_links_allowed():
    for href in ("https://x.org", "http://x.org", "mailto:a@b.c", "/apps/notes/n/1"):
        assert f'href="{href}"' in body.clean(f'<a href="{href}">l</a>')[0]


def test_unclosed_and_misnested_tags_are_well_formed():
    html, _ = body.clean("<p><b>a<i>b</b>c</i>")
    assert html == "<p><strong>a<em>b</em></strong><em>c</em></p>"
    html, _ = body.clean('<a href="https://x.org">lien <b>gras')
    assert html.count("<a ") == html.count("</a>") == 1 and html.count("<strong>") == html.count("</strong>")


def test_too_long():
    with pytest.raises(body.TooLong):
        body.clean("<p>" + "x" * (body.MAX_TEXT + 1) + "</p>")
    assert body.clean("<p>" + "x" * body.MAX_TEXT + "</p>")[1] == "x" * body.MAX_TEXT


def test_from_text_and_lines():
    html, text = body.from_text("lait\n\n<pain>\n")
    assert html == "<p>lait</p><p><br></p><p>&lt;pain&gt;</p>" and text == "lait\n\n<pain>"
    assert body.lines(" a \n\n b ") == ["a", "b"]
