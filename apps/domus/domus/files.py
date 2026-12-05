"""Files of Domus (papers, photos, plans), kept in the app's own folder (``ctx.files_dir()``, core API 1.12) under a random
name; the database keeps the original name and type. A file is recognised by its first bytes (PDF, JPEG, PNG, WebP,
HEIC), never by its name; a HEIC photo is turned into a JPEG when the image has the library to read it. 25 MB at most.
Files are written once and never changed; one whose row is gone is removed by the ``files`` job after two days (an
undo, a rollback may bring the row back).

For the AI: a picture reduced to 1600 px (JPEG, no metadata), and for a PDF its text (a light reader of the text
operators, enough for invoices made by software) and its first embedded JPEG (a scanned page)."""
from __future__ import annotations

import io
import os
import re
import secrets
import time
import zlib

MAX_BYTES = 25 * 1024 * 1024
MAX_PIXELS = 80_000_000
AI_SIDE = 1600
THUMB_SIDE = 480
KEEP_ORPHANS = 2 * 86400          # seconds a file without a row stays (undo, rollback)
PENDING_HOURS = 24
STORED = re.compile(r"^[a-f0-9]{32}\.(pdf|jpg|png|webp)$")
MIME = {"pdf": "application/pdf", "jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}


class BadFile(ValueError):
    """Not a file Domus keeps: ``str(exc)`` is "size", "type", "heic" or "image"."""


def sniff(data: bytes) -> str:
    """The type from the first bytes: "pdf", "jpg", "png", "webp", "heic" or ""."""
    if data[:5] == b"%PDF-":
        return "pdf"
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[4:8] == b"ftyp" and data[8:12] in (b"heic", b"heix", b"heim", b"heis", b"mif1", b"msf1", b"hevc"):
        return "heic"
    return ""


def _heic_to_jpeg(data: bytes) -> bytes:
    try:
        import pillow_heif                                   # not in every core image: then HEIC is refused
    except ImportError:
        raise BadFile("heic")
    pillow_heif.register_heif_opener()
    from PIL import Image, ImageOps
    try:
        with Image.open(io.BytesIO(data)) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            out = io.BytesIO()
            Image.frombytes("RGB", im.size, im.tobytes()).save(out, "JPEG", quality=88)
            return out.getvalue()
    except Exception:
        raise BadFile("image")


def save(folder, data: bytes, orig_name="") -> dict:
    """Write an uploaded file. Returns {stored, mime, size, orig_name, ext}. Raises BadFile."""
    if not data or len(data) > MAX_BYTES:
        raise BadFile("size")
    kind = sniff(data)
    if kind == "heic":
        data = _heic_to_jpeg(data)
        kind = "jpg"
        orig_name = re.sub(r"\.hei[cf]$", ".jpg", str(orig_name or ""), flags=re.I)
    if kind not in MIME:
        raise BadFile("type")
    name = f"{secrets.token_hex(16)}.{kind}"
    path = os.path.join(str(folder), name)
    tmp = path + ".part"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)
    return {"stored": name, "mime": MIME[kind], "size": len(data), "orig_name": str(orig_name or "")[:200], "ext": kind}


def path_of(folder, stored: str):
    if not STORED.match(stored or ""):
        raise FileNotFoundError(stored)
    path = os.path.join(str(folder), stored)
    if not os.path.isfile(path):
        raise FileNotFoundError(stored)
    return path


def read(folder, stored: str) -> bytes:
    with open(path_of(folder, stored), "rb") as fh:
        return fh.read()


# --- Pictures --------------------------------------------------------------------------------------------------------------

def reduce(data: bytes, side=AI_SIDE, quality=84) -> tuple[bytes, int, int]:
    """A JPEG of at most ``side`` pixels, upright, without metadata; (bytes, width, height) of the ORIGINAL picture. Raises
    BadFile."""
    kind = sniff(data)
    if kind not in ("jpg", "png", "webp"):
        raise BadFile("type")
    from PIL import Image, ImageOps
    try:
        with Image.open(io.BytesIO(data), formats=[{"jpg": "JPEG", "png": "PNG", "webp": "WEBP"}[kind]]) as im:
            w, h = im.size
            if w * h > MAX_PIXELS or w < 1 or h < 1:
                raise BadFile("image")
            if kind == "jpg":
                im.draft("RGB", (side, side))
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA", "P", "PA"):
                im = im.convert("RGBA")
                flat = Image.new("RGB", im.size, (255, 255, 255))
                flat.paste(im, mask=im.getchannel("A"))
                im = flat
            elif im.mode != "RGB":
                im = im.convert("RGB")
            im.thumbnail((side, side), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            Image.frombytes("RGB", im.size, im.tobytes()).save(out, "JPEG", quality=quality, optimize=True)
            ow, oh = (h, w) if _rotated(data, kind) else (w, h)
            return out.getvalue(), ow, oh
    except BadFile:
        raise
    except Exception:
        raise BadFile("image")


def _rotated(data, kind) -> bool:
    if kind != "jpg":
        return False
    from PIL import Image
    try:
        with Image.open(io.BytesIO(data)) as im:
            return im.getexif().get(0x0112, 1) in (5, 6, 7, 8)
    except Exception:
        return False


def size_of(data: bytes) -> tuple[int, int]:
    """(width, height) of a picture as shown (upright)."""
    _small, w, h = reduce(data, side=64)
    return w, h


# --- PDF ---------------------------------------------------------------------------------------------------------------------

_STREAM = re.compile(rb"<<(.{0,2000}?)>>\s*stream\r?\n", re.S)


def _streams(data: bytes):
    """(dictionary, raw bytes) of each stream of a PDF (no object streams decoded beyond Flate)."""
    for m in _STREAM.finditer(data):
        start = m.end()
        end = data.find(b"endstream", start)
        if end < 0:
            break
        yield m.group(1), data[start:end].rstrip(b"\r\n")


def _unescape(s: bytes) -> str:
    out, i = bytearray(), 0
    while i < len(s):
        c = s[i]
        if c == 0x5C and i + 1 < len(s):                         # backslash
            n = s[i + 1]
            table = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12, ord("("): 40, ord(")"): 41, 0x5C: 0x5C}
            if n in table:
                out.append(table[n])
                i += 2
                continue
            m = re.match(rb"[0-7]{1,3}", s[i + 1:i + 4])
            if m:
                out.append(int(m.group(0), 8) & 0xFF)
                i += 1 + len(m.group(0))
                continue
            i += 2
            continue
        out.append(c)
        i += 1
    raw = bytes(out)
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", "ignore")
    return raw.decode("cp1252", "ignore")


_TEXT_OPS = re.compile(rb"\((?:\\.|[^\\)])*\)\s*(?:Tj|'|\")|\[(?:\((?:\\.|[^\\)])*\)|[^\]])*\]\s*TJ|T\*|Td|TD|ET|Tm", re.S)
_STR = re.compile(rb"\(((?:\\.|[^\\)])*)\)", re.S)


def pdf_text(data: bytes, limit=12000) -> str:
    """The text of a PDF made by software (invoices, receipts), read from its text operators; "" for a scanned one."""
    if sniff(data) != "pdf":
        return ""
    parts: list[str] = []
    for head, raw in _streams(data):
        if re.search(rb"/Subtype\s*/Image", head) or b"/Length1" in head:      # pictures, embedded fonts
            continue
        if b"/FlateDecode" in head:
            try:
                raw = zlib.decompress(raw)
            except zlib.error:
                try:
                    raw = zlib.decompressobj().decompress(raw)
                except zlib.error:
                    continue
        elif b"/Filter" in head:
            continue
        if b"BT" not in raw:
            continue
        line: list[str] = []
        for op in _TEXT_OPS.finditer(raw):
            tok = op.group(0)
            if tok in (b"T*", b"Td", b"TD", b"ET", b"Tm") or tok.endswith((b"Td", b"TD")):
                if line:
                    parts.append("".join(line))
                    line = []
                continue
            for s in _STR.finditer(tok):
                line.append(_unescape(s.group(1)))
            if tok.rstrip().endswith(b"TJ"):
                line.append("")
        if line:
            parts.append("".join(line))
        if sum(len(p) for p in parts) > limit:
            break
    text = "\n".join(" ".join(p.split()) for p in parts if p.strip())
    return text[:limit]


def pdf_image(data: bytes) -> bytes:
    """The largest JPEG embedded in a PDF (a scanned page, a plan exported as a picture), or b""."""
    if sniff(data) != "pdf":
        return b""
    best = b""
    for head, raw in _streams(data):
        if b"/DCTDecode" in head and b"/Image" in head and raw[:3] == b"\xff\xd8\xff" and len(raw) > len(best):
            best = raw
    return best


def for_ai(data: bytes) -> tuple[str, bytes]:
    """What the model gets of a file: (text, picture). A picture: reduced. A PDF: its text and, when it has little text
    (scanned), its first embedded picture."""
    kind = sniff(data)
    if kind in ("jpg", "png", "webp"):
        return "", reduce(data)[0]
    if kind == "pdf":
        text = pdf_text(data)
        pic = b""
        if len(text) < 80:
            raw = pdf_image(data)
            if raw:
                try:
                    pic = reduce(raw)[0]
                except BadFile:
                    pic = b""
        return text, pic
    raise BadFile("type")


# --- Upkeep of the folder ------------------------------------------------------------------------------------------------------

def cleanup(folder, conn, now=None) -> dict:
    """Remove pending papers older than a day (rows), then files no row refers to that are older than two days, and
    leftover partial writes. Returns counts."""
    now = now or time.time()
    with conn:
        gone = conn.execute("DELETE FROM papers WHERE pending = 1 AND created_at < ?", (now - PENDING_HOURS * 3600,)).rowcount
    used = {r[0] for r in conn.execute("SELECT stored FROM papers")}
    # A file referenced by an undo record (a deleted paper) stays while the undo can still bring it back.
    for (payload,) in conn.execute("SELECT payload FROM undo"):
        used.update(re.findall(r'"stored": "([a-f0-9]{32}\.[a-z]{3,4})"', payload))
    removed = 0
    for entry in os.scandir(str(folder)):
        if not entry.is_file():
            continue
        age = now - entry.stat().st_mtime
        if entry.name.endswith(".part") and age > 3600:
            os.remove(entry.path)
            continue
        if STORED.match(entry.name) and entry.name not in used and age > KEEP_ORPHANS:
            os.remove(entry.path)
            removed += 1
    return {"pending": gone, "removed": removed}
