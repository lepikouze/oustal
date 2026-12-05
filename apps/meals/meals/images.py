"""Recipe photos: recognised by their first bytes (JPEG, PNG, GIF, WebP — never SVG, which can carry script), opened with
Pillow within a pixel budget (no decompression bomb), turned upright from their EXIF orientation, reduced to 1600 px
and **re-encoded** as a fresh JPEG: nothing of the original file survives (EXIF with the place it was taken, XMP,
comments, embedded profiles, trailing data). Kept in the app's database and served only to the household."""
from __future__ import annotations

import io

MAX_BYTES = 10_000_000
MAX_PIXELS = 40_000_000
MAX_SIDE = 1600
QUALITY = 84


class BadImage(ValueError):
    """Not a photo this app keeps (wrong type, damaged, too big)."""


def sniff(data: bytes) -> str:
    """The image type from its first bytes: "jpeg", "png", "gif", "webp", or ""."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return ""


def reencode(data: bytes) -> tuple[bytes, int, int]:
    """(JPEG bytes, width, height) of a photo, re-encoded without any metadata. Raises BadImage."""
    if not data or len(data) > MAX_BYTES:
        raise BadImage("size")
    kind = sniff(data)
    if not kind:
        raise BadImage("type")
    from PIL import Image, ImageOps
    try:
        with Image.open(io.BytesIO(data), formats=[kind.upper()]) as im:
            w, h = im.size
            if w * h > MAX_PIXELS or w < 1 or h < 1:
                raise BadImage("pixels")
            if kind == "jpeg":
                im.draft("RGB", (MAX_SIDE, MAX_SIDE))                       # decode a JPEG at a reduced size directly
            im.seek(0)
            im = ImageOps.exif_transpose(im)
            if im.mode in ("RGBA", "LA", "P", "PA"):
                im = im.convert("RGBA")
                flat = Image.new("RGB", im.size, (255, 255, 255))
                flat.paste(im, mask=im.getchannel("A"))
                im = flat
            elif im.mode != "RGB":
                im = im.convert("RGB")
            im.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
            clean = Image.frombytes("RGB", im.size, im.tobytes())        # only the pixels: no info, no profile, no comment
            out = io.BytesIO()
            clean.save(out, "JPEG", quality=QUALITY, optimize=True, progressive=True)
            return out.getvalue(), clean.size[0], clean.size[1]
    except BadImage:
        raise
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise BadImage(type(exc).__name__)
