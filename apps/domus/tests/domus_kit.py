"""Test kit for Domus, imported by each test module (not a conftest.py, which would shadow the core's ``conftest``): a
throw-away core with the app installed from this folder (the same checks as an archive), the signed-in owner, other
apps installed from the repository when a test needs them (Calendar, Tasks), helpers to add accounts with their own
browser session, a fictional house, small files (PNG, JPEG, PDF) made on the fly, and the app's modules as loaded by
the core. Every name, address and brand here is made up."""
from __future__ import annotations

import importlib
import io
import re
import sys
import zlib
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parent.parent
ROOT = APP_DIR.parent.parent
sys.path.insert(0, str(ROOT))
from oustal_sdk.testing import password_for  # noqa: E402
sys.path.insert(0, str(ROOT / "tests"))
APP = "/apps/domus"
VERSION = re.search(r'^version = "([^"]+)"', (APP_DIR / "oustal-app.toml").read_text(), re.M).group(1)


class Domus:
    def __init__(self, tmp_path, apps=()):
        from oustal_sdk.testing import AppHarness
        self.h = AppHarness(APP_DIR, tmp_path / "data")
        self.core = self.h.core
        self.app = self.h.app
        self.client = self.h.client
        self.user = self.h.user
        for app in apps:
            self.core.store.install_from_folder(ROOT / "apps" / app, actor=self.user)
            self.add_app(self.user, app)

    def add_app(self, user, app):
        with self.core.db.tx() as conn:
            conn.execute("INSERT OR IGNORE INTO user_apps(user_id, app_id, position) VALUES (?, ?, 1)", (user["id"], app))

    def mod(self, name):
        return importlib.import_module(self.core.host.loaded["domus"].module_name + "." + name)

    def token(self, client=None):
        page = (client or self.client).get("/account")
        return re.search(r'<meta name="csrf" content="([^"]+)"', page.text).group(1)

    def headers(self, client=None):
        return {"X-CSRF-Token": self.token(client), "X-Requested-With": "fetch"}

    def post(self, path, data=None, client=None, files=None, **kw):
        return (client or self.client).post(APP + path, data=data or {}, files=files, headers=self.headers(client), **kw)

    def post_json(self, path, body, client=None):
        return (client or self.client).post(APP + path, json=body, headers=self.headers(client))

    def form(self, path, data=None, client=None):
        """A plain form post (no JavaScript): the CSRF field, no fetch header; the redirect is not followed."""
        c = client or self.client
        return c.post(APP + path, data={"_csrf": self.token(c), **(data or {})}, follow_redirects=False)

    def add_user(self, username, password=password_for("member"), add_app=True, apps=()):
        from fastapi.testclient import TestClient
        from oustal import accounts
        with self.core.db.tx() as conn:
            uid = accounts.create(conn, username, password, role="member", display_name=username.title(), email=f"{username}@example.org")
            if add_app:
                conn.execute("INSERT OR IGNORE INTO user_apps(user_id, app_id, position) VALUES (?, 'domus', 0)", (uid,))
            for a in apps:
                conn.execute("INSERT OR IGNORE INTO user_apps(user_id, app_id, position) VALUES (?, ?, 1)", (uid, a))
            user = accounts.get(conn, uid)
        c = TestClient(self.app)
        page = c.get("/auth/login")
        token = re.search(r'name="_csrf" value="([^"]+)"', page.text).group(1)
        assert c.post("/auth/login", data={"_csrf": token, "username": username, "password": password}, follow_redirects=False).status_code == 303
        return user, c

    def row(self, user=None):
        from oustal import accounts
        with self.core.db.tx() as conn:
            return accounts.get(conn, (user or self.user)["id"])

    def ctx(self, user=None):
        return self.core.host.context("domus", self.row(user))

    def run(self, _action, user=None, **args):
        return self.core.host.run_ai_action(self.row(user), "domus__" + _action, args)

    def call(self, _action, user=None, **args):
        return self.core.host.run_ai_action(self.row(user), _action, args)

    def conn(self):
        import sqlite3
        c = sqlite3.connect(str(self.core.host.db_path("domus")))
        c.row_factory = sqlite3.Row
        return c

    def files_dir(self):
        with self.ctx() as ctx:
            return ctx.files_dir()

    def today(self):
        """Today as the app sees it (the person's time zone)."""
        with self.ctx() as ctx:
            return ctx.now().date()

    def load(self, pid, user=None):
        m = self.mod("model")
        with self.ctx(user) as ctx:
            return m.load(ctx.db, m.place_for(ctx.db, (user or self.user)["id"], pid))

    def place(self, name="La maison", kind="house", **extra):
        r = self.post("/new", {"name": name, "kind": kind, **extra})
        assert r.status_code == 200, r.text
        return int(re.search(r"/p/(\d+)/", r.json()["redirect"]).group(1))

    def rooms(self, pid, names, level_id=""):
        r = self.post(f"/p/{pid}/rooms", {"names": "\n".join(names), "level_id": level_id})
        assert r.status_code == 200, r.text
        return r.json()["ids"]

    def spot(self, pid, rid, name, bulk=False):
        r = self.post(f"/p/{pid}/r/{rid}/spots", {"name": name, **({"bulk": "1"} if bulk else {})})
        assert r.status_code == 200, r.text
        return int(re.search(r"#s(\d+)", r.json().get("redirect") or "") .group(1)) if r.json().get("redirect") else self._last("spots")

    def item(self, pid, **data):
        r = self.post(f"/p/{pid}/items", {"stay": "1", **data})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    def _last(self, table):
        with self.conn() as c:
            return c.execute(f"SELECT MAX(id) FROM {table}").fetchone()[0]

    def run_job(self, name="calendar"):
        loaded = self.core.host.loaded["domus"]
        job = next(j for j in loaded.spec.jobs if j.name == name)
        with self.core.host.context("domus", None) as ctx:
            return job.run(ctx)


# --- Small files made on the fly ---------------------------------------------------------------------------------------------

def png(w=40, h=30, colour=(200, 120, 60)):
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (w, h), colour).save(out, "PNG")
    return out.getvalue()


def jpeg(w=40, h=30, colour=(90, 140, 200), exif_place=False):
    from PIL import Image
    im = Image.new("RGB", (w, h), colour)
    out = io.BytesIO()
    if exif_place:
        exif = Image.Exif()
        exif[0x8825] = {1: "N", 2: (45.0, 30.0, 0.0)}           # GPS: a made-up position
        exif[0x010F] = "Fictive Camera"
        im.save(out, "JPEG", exif=exif)
    else:
        im.save(out, "JPEG")
    return out.getvalue()


def pdf(lines=("Facture",), image=None):
    """A minimal valid PDF whose page shows ``lines`` (compressed text operators) and optionally a JPEG ``image``."""
    content = "BT /F1 11 Tf 50 780 Td " + " ".join(f"({ln}) Tj 0 -16 Td" for ln in lines) + " ET"
    stream = zlib.compress(content.encode("latin-1"))
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >>"
            + (" /XObject << /Im1 6 0 R >>" if image else "") + " >> >>"]
    body = [o.encode() for o in objs]
    body.append(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(stream) + stream + b"\nendstream")
    body.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    if image:
        body.append(b"<< /Type /XObject /Subtype /Image /Width 40 /Height 30 /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length %d >>\nstream\n"
                    % len(image) + image + b"\nendstream")
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, b in enumerate(body, 1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % i + b + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(body) + 1))
    for o in offsets:
        out.write(b"%010d 00000 n \n" % o)
    out.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(body) + 1, xref))
    return out.getvalue()


def pdf_raw(content: bytes, fonts: dict[str, bytes], extra=(), compress=True, xobjects=None):
    """A one-page PDF from hand-written parts, to test the text reader: ``content`` (the page's operators), ``fonts``
    {resource name: font dictionary}, ``extra`` objects numbered after them (a font may point at them as "N 0 R":
    objects 1–3 are the catalog, the pages and the page, 4 the content, then the fonts in order, then ``extra``);
    ``xobjects`` {resource name: object number} are the page's XObjects (forms among ``extra``)."""
    stream = zlib.compress(content) if compress else content
    names = list(fonts)
    res = " ".join(f"/{n} {5 + i} 0 R" for i, n in enumerate(names))
    xo = (" /XObject << " + " ".join(f"/{n} {num} 0 R" for n, num in xobjects.items()) + " >>") if xobjects else ""
    body = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << " + res.encode() + b" >>" + xo.encode() + b" >> >>",
            b"<< /Length %d%s >>\nstream\n" % (len(stream), b" /Filter /FlateDecode" if compress else b"") + stream + b"\nendstream"]
    body += [fonts[n] for n in names]
    body += list(extra)
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, b in enumerate(body, 1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % i + b + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(body) + 1))
    for o in offsets:
        out.write(b"%010d 00000 n \n" % o)
    out.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(body) + 1, xref))
    return out.getvalue()


@pytest.fixture
def dm(tmp_path):
    t = Domus(tmp_path)
    yield t
    t.core.close()


@pytest.fixture
def dmx(tmp_path):
    """Domus with Calendar and Tasks on the owner's page."""
    t = Domus(tmp_path, apps=("calendar", "tasks"))
    yield t
    t.core.close()


def pure(name):
    """A module of the app imported on its own (pure functions), under a private package name."""
    import types
    pkg = "oustal_domus_pure"
    if pkg not in sys.modules:
        mod = types.ModuleType(pkg)
        mod.__path__ = [str(APP_DIR / "domus")]
        sys.modules[pkg] = mod
    return importlib.import_module(f"{pkg}.{name}")
