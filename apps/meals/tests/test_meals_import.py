"""Meals: import from a web page — the safe fetch (no address of this machine or the local network, at each redirect;
size and time limits; honest User-Agent), the importer end to end on fake pages, and the photos (re-encoded, metadata
dropped, bombs and non-images refused)."""
from __future__ import annotations

import io

import httpx
import pytest

from meals_kit import APP, fixture, jpeg, ml, pure  # noqa: F401

F = pure("fetch")
IMG = pure("images")


# --- Safe fetch ----------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("url", ["http://127.0.0.1/admin", "http://localhost:8080/", "http://10.0.0.5/", "http://192.168.1.1/",
                                 "http://172.16.0.9/", "http://169.254.169.254/latest/meta-data/", "http://[::1]/",
                                 "http://[::ffff:127.0.0.1]/", "http://0.0.0.0/", "http://nas.local/", "http://router.lan/",
                                 "http://printer.home.arpa/", "http://224.0.0.1/"])
def test_private_addresses_refused(url):
    with pytest.raises(F.FetchError) as exc:
        F.check_address(url)
    assert exc.value.code == "private"
    F.check_address(url, allow_private=True)                         # allowed by an administrator


@pytest.mark.parametrize("url", ["ftp://example.org/x", "file:///etc/passwd", "javascript:alert(1)", "gopher://x", "", "http://",
                                 "https://user:pass@example.org/"])
def test_bad_addresses_refused(url):
    with pytest.raises(F.FetchError) as exc:
        F.check_address(url, allow_private=True)
    assert exc.value.code == "bad_address"


def test_names_are_resolved_before_reading(ml):
    ml.names["evil.example"] = "10.1.2.3"
    with pytest.raises(ml.mod("fetch").FetchError) as exc:
        ml.mod("fetch").get("https://evil.example/recette")
    assert exc.value.code == "private" and ml.web.requests == []      # never asked
    ml.names["v6.example"] = "fd00::1"
    with pytest.raises(ml.mod("fetch").FetchError):
        ml.mod("fetch").get("https://v6.example/")


def test_a_redirect_to_the_local_network_is_refused(ml):
    ml.web.add("https://good.example/r", b"", status=302, headers={"location": "http://127.0.0.1:9000/secret"})
    ml.web.add("https://good.example/r2", b"", status=301, headers={"location": "https://inside.example/x"})
    ml.names["inside.example"] = "192.168.0.10"
    for url in ("https://good.example/r", "https://good.example/r2"):
        with pytest.raises(ml.mod("fetch").FetchError) as exc:
            ml.mod("fetch").get(url)
        assert exc.value.code == "private"
    assert not ml.web.asked("127.0.0.1") and not ml.web.asked("inside.example")


def test_redirects_followed_within_the_limit(ml):
    f = ml.mod("fetch")
    for n in range(6):
        ml.web.add(f"https://hop.example/{n}", b"", status=302, headers={"location": f"/{n + 1}"})
    ml.web.add("https://hop.example/6", b"<html>ok</html>")
    assert f.get("https://hop.example/2").content == b"<html>ok</html>"        # 4 redirects: fine
    with pytest.raises(f.FetchError) as exc:
        f.get("https://hop.example/0")                                          # 6: too many
    assert exc.value.code == "http"


def test_size_limit(ml):
    f = ml.mod("fetch")
    ml.web.add("https://big.example/page", b"x" * (f.PAGE_MAX + 10))
    with pytest.raises(f.FetchError) as exc:
        f.get("https://big.example/page")
    assert exc.value.code == "too_large"
    ml.web.add("https://big.example/declared", lambda req: httpx.Response(200, headers={"content-length": str(10 ** 9)}, content=b"small"))
    with pytest.raises(f.FetchError) as exc:
        f.get("https://big.example/declared")
    assert exc.value.code == "too_large"
    ml.web.add("https://big.example/streamed", lambda req: httpx.Response(200, content=iter([b"a" * 1_000_000] * 8)))
    with pytest.raises(f.FetchError) as exc:
        f.get("https://big.example/streamed")
    assert exc.value.code == "too_large"


def test_time_limit_over_the_whole_read(ml):
    f = ml.mod("fetch")
    clock = {"t": 0.0}
    f.CLOCK = lambda: clock["t"]

    def slow(req):
        def body():
            for _ in range(100):
                clock["t"] += 1.0                  # one second per chunk: past 20 s in all
                yield b"<p>" * 10
        return httpx.Response(200, content=body())
    ml.web.add("https://slow.example/page", slow)
    try:
        with pytest.raises(f.FetchError) as exc:
            f.get("https://slow.example/page")
        assert exc.value.code == "timeout"

        def stall(req):
            raise httpx.ReadTimeout("stalled", request=req)
        ml.web.add("https://slow.example/stall", stall)
        with pytest.raises(f.FetchError) as exc:
            f.get("https://slow.example/stall")
        assert exc.value.code == "timeout"
    finally:
        import time
        f.CLOCK = time.monotonic


def test_honest_user_agent_and_http_errors(ml):
    f = ml.mod("fetch")
    ml.web.add("https://site.example/ok", b"<html></html>")
    ml.web.add("https://site.example/gone", b"", status=410)
    f.get("https://site.example/ok")
    assert ml.web.requests[-1][1].startswith("Oustal-Meals/1.0")
    with pytest.raises(f.FetchError) as exc:
        f.get("https://site.example/gone")
    assert exc.value.code == "http"
    with pytest.raises(f.FetchError) as exc:
        f.get("https://site.example/missing")
    assert exc.value.code == "http"

    def down(req):
        raise httpx.ConnectError("refused", request=req)
    ml.web.add("https://down.example/", down)
    with pytest.raises(f.FetchError) as exc:
        f.get("https://down.example/")
    assert exc.value.code == "network"


# --- Photos ------------------------------------------------------------------------------------------------------------------

def test_photo_reencoded_without_metadata():
    from PIL import Image
    src = jpeg(800, 600)
    assert b"SecretCam" in src and b"secret comment" in src
    out, w, h = IMG.reencode(src)
    assert (w, h) == (800, 600) and out[:3] == b"\xff\xd8\xff"
    assert b"SecretCam" not in out and b"secret comment" not in out and b"Exif" not in out
    with Image.open(io.BytesIO(out)) as im:
        assert not im.getexif() and "comment" not in im.info


def test_photo_reduced_and_turned_upright():
    out, w, h = IMG.reencode(jpeg(4000, 3000, exif=False))
    assert (w, h) == (1600, 1200)
    out, w, h = IMG.reencode(jpeg(600, 400, orientation=6))           # "rotate 90°": portrait once upright
    assert (w, h) == (400, 600)


def test_png_with_transparency_and_webp_and_gif():
    from PIL import Image
    for fmt, mode in (("PNG", "RGBA"), ("WEBP", "RGB"), ("GIF", "P")):
        b = io.BytesIO()
        Image.new(mode, (300, 200)).save(b, fmt)
        out, w, h = IMG.reencode(b.getvalue())
        assert (w, h) == (300, 200) and out[:3] == b"\xff\xd8\xff", fmt


@pytest.mark.parametrize("data,why", [
    (b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>", "type"),
    (b"GIF89a" + b"\x00" * 10, None), (b"\xff\xd8\xff\xe0garbage", None), (b"", "size"), (b"%PDF-1.4", "type"),
])
def test_not_photos_refused(data, why):
    with pytest.raises(IMG.BadImage) as exc:
        IMG.reencode(data)
    if why:
        assert str(exc.value) == why


def test_decompression_bomb_refused():
    import struct
    import zlib
    # A tiny PNG claiming 30000 × 30000 pixels: refused from its header, before decoding.
    ihdr = struct.pack(">IIBBBBB", 30000, 30000, 8, 2, 0, 0, 0)
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"\x00" * 100)) + chunk(b"IEND", b"")
    with pytest.raises(IMG.BadImage):
        IMG.reencode(png)
    with pytest.raises(IMG.BadImage):
        IMG.reencode(b"\xff\xd8\xff" + b"\x00" * (IMG.MAX_BYTES + 1))


# --- Import, end to end --------------------------------------------------------------------------------------------------------

def test_import_a_page_with_its_photo(ml):
    ml.web.add("https://www.marmiton.example/recettes/gratin.aspx", fixture("marmiton.html"))
    ml.web.add("https://assets.marmiton.example/recipes/gratin-800.jpg", jpeg(1200, 800), ctype="image/jpeg")
    r = ml.post("/import", {"url": "https://www.marmiton.example/recettes/gratin.aspx"})
    assert r.status_code == 200 and r.json()["ok"], r.text
    rid = r.json()["id"]
    assert r.json()["redirect"] == f"{APP}/r/{rid}" and r.json()["undo"].startswith(f"{APP}/undo/")
    page = ml.client.get(f"{APP}/r/{rid}").text
    assert "Gratin dauphinois &amp; crème" in page and "Le vrai gratin" in page
    assert "1,5 kg" in page and "pommes de terre" in page and "Préchauffer le four" in page and "1 h 20" in page
    photo = ml.client.get(f"{APP}/r/{rid}/photo")
    assert photo.status_code == 200 and photo.headers["content-type"] == "image/jpeg" and b"SecretCam" not in photo.content
    db = ml.conn().execute("SELECT origin, servings, source_url, keywords FROM recipes WHERE id = ?", (rid,)).fetchone()
    assert tuple(db) == ("import", 6, "https://www.marmiton.example/recettes/gratin.aspx", "Plat principal, Française, gratin, pommes de terre, facile")
    assert len(ml.web.asked("marmiton.example/recettes")) == 1                         # read once
    ing = ml.conn().execute("SELECT qty, unit, food FROM ingredients WHERE recipe_id = ? ORDER BY position", (rid,)).fetchall()
    assert tuple(ing[0]) == (1.5, "kg", "pommes de terre") and tuple(ing[3]) == (2, "clove", "ail")
    # Undo takes the imported recipe back.
    u = ml.client.post(r.json()["undo"], headers=ml.headers())
    assert u.json()["ok"] and ml.client.get(f"{APP}/r/{rid}").status_code == 404


def test_import_without_photo_or_with_a_broken_one_keeps_the_recipe(ml):
    ml.web.add("https://cooking.example.com/recipes/banana-bread/", fixture("english.html"))
    ml.web.add("https://cooking.example.com/photos/banana-bread.webp", b"<html>not an image</html>", ctype="image/webp")
    r = ml.post("/import", {"url": "https://cooking.example.com/recipes/banana-bread/"})
    rid = r.json()["id"]
    assert ml.conn().execute("SELECT photo IS NULL FROM recipes WHERE id = ?", (rid,)).fetchone()[0] == 1
    page = ml.client.get(f"{APP}/r/{rid}").text
    assert "Classic Banana Bread" in page and "⅓ cup" in page and "Preheat the oven" in page


def test_import_of_a_page_without_recipe_gives_the_form_with_its_title(ml):
    ml.web.add("https://blog.example/ratatouille", fixture("norecipe.html"))
    r = ml.post("/import", {"url": "https://blog.example/ratatouille"})
    d = r.json()
    assert d["ok"] is False and d["message"] == "Cette page ne contient pas de recette lisible."
    assert d["redirect"].startswith(f"{APP}/new?") and "Ratatouille" in d["redirect"]
    page = ml.client.get(d["redirect"]).text
    assert 'value="Ratatouille de ma grand-mère"' in page and "pas de recette lisible" in page
    assert 'value="https://blog.example/ratatouille"' in page
    # Without JavaScript: a redirect to the same form.
    r = ml.form("/import", {"url": "https://blog.example/ratatouille"})
    assert r.status_code == 303 and "/new?" in r.headers["location"] and "import_error=none" in r.headers["location"]
    assert ml.conn().execute("SELECT COUNT(*) FROM recipes").fetchone()[0] == 0


def test_import_errors_are_explained_and_private_addresses_need_the_setting(ml):
    r = ml.post("/import", {"url": "http://192.168.1.20/recette"})
    assert r.status_code == 400 and "réseau local" in r.json()["message"]
    r = ml.post("/import", {"url": "ftp://x.example/"})
    assert r.status_code == 400 and "adresse web" in r.json()["message"]
    r = ml.form("/import", {"url": "http://127.0.0.1/"})
    assert r.status_code == 303 and "import_error=private" in r.headers["location"]
    assert "réseau local" in ml.client.get(r.headers["location"]).text
    # An administrator allows the local network (a recipe site at home): the same address is read.
    ml.web.add("http://192.168.1.20/recette", fixture("g750.html"))
    assert ml.post("/settings/network", {"allow_private": "1"}).status_code == 200
    r = ml.post("/import", {"url": "http://192.168.1.20/recette"})
    assert r.json()["ok"] and "Tarte aux pommes" in r.json()["message"]
    steps = ml.client.get(f"{APP}/r/{r.json()['id']}").text
    assert "La compote" in steps and "La tarte" in steps
