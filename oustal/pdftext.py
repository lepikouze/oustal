"""The text of a PDF made by software (invoices, receipts, warranty cards), without a PDF library in the image.

The core's copy of Domus's reader (``apps/domus/domus/pdftext.py``; apps stay independent of the core's code), grown in
core 0.6.2: it reads the PDF files attached to a chat message (``oustal.ai.files``), alone or to check docling-serve.

A light reader, not a PDF renderer: it finds the pages, their fonts and their content streams (Flate, LZW, ASCII85,
ASCIIHex, run length and chains of them, with their predictors; object streams included), and decodes the strings of
the text operators with each font's own table: its ``/ToUnicode`` map when there is one (also for two-byte fonts), else
its ``/Encoding`` (WinAnsi, MacRoman, Standard, with ``/Differences`` read through glyph names), and follows the Form
XObjects a page draws (``Do``, with their own resources and matrix, nested up to 5 deep). It keeps the graphics state
and the fonts' widths, so that each piece of text has its place on the page; the lines are then rebuilt top to bottom
and left to right (a table keeps its rows, cells joined by a tab; a word cut for kerning is whole again). Ligatures
become plain letters ("ﬁ" → "fi") so that "office" can be found. Safety net: when that structured read gives clearly
fewer letters than reading every stream flat (as Domus 1.0 did), the flat read wins. A scanned PDF has no text: ""
then."""
from __future__ import annotations

import base64
import math
import re
import unicodedata
import zlib

# --- Objects -----------------------------------------------------------------------------------------------------------------


class Ref(tuple):
    """An indirect reference "12 0 R"."""


class Name(str):
    """A PDF name, without its slash."""


_DELIM = b"()<>[]{}/%"
_WS = b" \t\r\n\f\x00"


def _parse(data: bytes, pos: int = 0, depth: int = 0):
    """(value, next position) of the PDF object at ``pos``: dict (str keys), list, Name, Ref, number, bytes (a string),
    None, bool, or an operator as ``("op", b"Tj")``. Raises ValueError at the end."""
    n = len(data)
    while pos < n:
        c = data[pos]
        if c in _WS:
            pos += 1
        elif c == 0x25:                                      # % comment
            end = data.find(b"\n", pos)
            pos = n if end < 0 else end + 1
        else:
            break
    if pos >= n or depth > 40:
        raise ValueError("end")
    c = data[pos:pos + 1]
    if data.startswith(b"<<", pos):
        out, pos = {}, pos + 2
        while True:
            while pos < n and data[pos] in _WS:
                pos += 1
            if data.startswith(b">>", pos):
                return out, pos + 2
            key, pos = _parse(data, pos, depth + 1)
            if not isinstance(key, Name):
                if key == ("op", b"") or pos >= n:
                    raise ValueError("dict")
                continue
            value, pos = _parse(data, pos, depth + 1)
            out[str(key)] = value
    if c == b"[":
        out, pos = [], pos + 1
        while True:
            while pos < n and data[pos] in _WS:
                pos += 1
            if pos >= n:
                raise ValueError("array")
            if data[pos:pos + 1] == b"]":
                return out, pos + 1
            value, pos = _parse(data, pos, depth + 1)
            out.append(value)
    if c == b"/":
        end = pos + 1
        while end < n and data[end] not in _WS and data[end] not in _DELIM:
            end += 1
        raw = re.sub(rb"#([0-9A-Fa-f]{2})", lambda m: bytes([int(m.group(1), 16)]), data[pos + 1:end])
        return Name(raw.decode("latin-1")), end
    if c == b"(":
        return _literal(data, pos)
    if c == b"<":
        end = data.find(b">", pos)
        if end < 0:
            raise ValueError("hex")
        hexa = re.sub(rb"[^0-9A-Fa-f]", b"", data[pos + 1:end])
        if len(hexa) % 2:
            hexa += b"0"
        return bytes.fromhex(hexa.decode()), end + 1
    m = re.compile(rb"[-+]?(?:\d+\.?\d*|\.\d+)").match(data, pos)
    if m:
        ref = re.compile(rb"(\d+)\s+(\d+)\s+R(?![A-Za-z])").match(data, pos)
        if ref:
            return Ref((int(ref.group(1)), int(ref.group(2)))), ref.end()
        txt = m.group(0)
        return (float(txt) if b"." in txt else int(txt)), m.end()
    end = pos
    while end < n and data[end] not in _WS and data[end] not in _DELIM:
        end += 1
    if end == pos:                                           # a stray delimiter: skip it
        return ("op", b""), pos + 1
    word = data[pos:end]
    if word == b"true" or word == b"false":
        return word == b"true", end
    if word == b"null":
        return None, end
    return ("op", word), end


_ESC = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12, ord("("): 40, ord(")"): 41, 0x5C: 0x5C}


def _literal(data: bytes, pos: int):
    """A (string) with nested parentheses and escapes; (bytes, next position)."""
    out, depth, i, n = bytearray(), 0, pos + 1, len(data)
    while i < n:
        c = data[i]
        if c == 0x5C and i + 1 < n:
            nxt = data[i + 1]
            if nxt in _ESC:
                out.append(_ESC[nxt])
                i += 2
                continue
            m = re.compile(rb"[0-7]{1,3}").match(data, i + 1)
            if m:
                out.append(int(m.group(0), 8) & 0xFF)
                i = m.end()
                continue
            if nxt in (10, 13):                              # a line continued
                i += 2 + (1 if nxt == 13 and data[i + 2:i + 3] == b"\n" else 0)
                continue
            out.append(nxt)                                  # any other escaped character stands for itself
            i += 2
            continue
        if c == 0x28:
            depth += 1
        elif c == 0x29:
            if depth == 0:
                return bytes(out), i + 1
            depth -= 1
        out.append(c)
        i += 1
    return bytes(out), n


_OBJ = re.compile(rb"(?<![0-9])(\d{1,7})\s+(\d{1,5})\s+obj\b")


def _stream_bytes(data: bytes, start: int) -> bytes | None:
    """The raw bytes of the stream whose keyword ends at ``start``."""
    if data.startswith(b"\r\n", start):
        start += 2
    elif data[start:start + 1] in (b"\n", b"\r"):
        start += 1
    end = data.find(b"endstream", start)
    if end < 0:
        return None
    return data[start:end].rstrip(b"\r\n")


def _inflate(raw: bytes) -> bytes | None:
    try:
        return zlib.decompress(raw)
    except zlib.error:
        try:
            return zlib.decompressobj().decompress(raw)          # a stream cut short: what could be read
        except zlib.error:
            return None


def _ascii_hex(raw: bytes) -> bytes:
    hexa = re.sub(rb"[^0-9A-Fa-f]", b"", raw.split(b">", 1)[0])
    return bytes.fromhex((hexa + b"0" * (len(hexa) % 2)).decode())


def _ascii85(raw: bytes) -> bytes:
    raw = re.sub(rb"\s", b"", raw)
    if raw.startswith(b"<~"):
        raw = raw[2:]
    raw = raw.split(b"~>", 1)[0]
    return base64.a85decode(raw)


def _lzw(raw: bytes, early: int = 1) -> bytes:
    out, table, prev = bytearray(), [bytes([i]) for i in range(256)] + [b"", b""], b""
    bits, buf, nbits = 9, 0, 0
    for byte in raw:
        buf, nbits = (buf << 8) | byte, nbits + 8
        while nbits >= bits:
            nbits -= bits
            code = (buf >> nbits) & ((1 << bits) - 1)
            if code == 256:                                      # clear table
                table, prev, bits = table[:258], b"", 9
                continue
            if code == 257:                                      # end of data
                return bytes(out)
            if code < len(table):
                entry = table[code]
                if prev:
                    table.append(prev + entry[:1])
            elif prev:
                entry = prev + prev[:1]
                table.append(entry)
            else:
                return bytes(out)
            out += entry
            prev = entry
            if len(table) + early >= (1 << bits) and bits < 12:
                bits += 1
    return bytes(out)


def _run_length(raw: bytes) -> bytes:
    out, i, n = bytearray(), 0, len(raw)
    while i < n:
        c = raw[i]
        if c == 128:
            break
        if c < 128:
            out += raw[i + 1:i + 2 + c]
            i += 2 + c
        else:
            out += raw[i + 1:i + 2] * (257 - c)
            i += 2
    return bytes(out)


def _unpredict(data: bytes, parms: dict) -> bytes:
    """Undo a PNG (10-15) or TIFF (2) predictor of Flate / LZW data."""
    pred = int(parms.get("Predictor") or 1) if isinstance(parms, dict) else 1
    if pred < 2:
        return data
    colors, bpc = int(parms.get("Colors") or 1), int(parms.get("BitsPerComponent") or 8)
    cols = int(parms.get("Columns") or 1)
    bpp, row = max(1, colors * bpc // 8), (colors * bpc * cols + 7) // 8
    if pred == 2:
        if bpc != 8:
            return data
        out = bytearray(data)
        for start in range(0, len(out), row):
            for i in range(start + bpp, min(start + row, len(out))):
                out[i] = (out[i] + out[i - bpp]) & 0xFF
        return bytes(out)
    out, prior, i = bytearray(), bytearray(row), 0
    while i < len(data):
        kind, line = data[i], bytearray(data[i + 1:i + 1 + row])
        i += 1 + row
        line += bytes(row - len(line))
        for j in range(row):
            left = line[j - bpp] if j >= bpp else 0
            up, ul = prior[j], (prior[j - bpp] if j >= bpp else 0)
            if kind == 1:
                line[j] = (line[j] + left) & 0xFF
            elif kind == 2:
                line[j] = (line[j] + up) & 0xFF
            elif kind == 3:
                line[j] = (line[j] + (left + up) // 2) & 0xFF
            elif kind == 4:
                pa, pb, pc = abs(up - ul), abs(left - ul), abs(left + up - 2 * ul)
                line[j] = (line[j] + (left if pa <= pb and pa <= pc else up if pb <= pc else ul)) & 0xFF
        out += line
        prior = line
    return bytes(out)


_FILTERS = {"FlateDecode": "flate", "Fl": "flate", "ASCIIHexDecode": "hex", "AHx": "hex", "ASCII85Decode": "a85",
            "A85": "a85", "LZWDecode": "lzw", "LZW": "lzw", "RunLengthDecode": "rl", "RL": "rl"}


def _decode(head: dict, raw: bytes) -> bytes | None:
    """A stream's bytes once its filters are undone (Flate, LZW, ASCII hex and 85, run length, chained, with their
    predictors); None for anything else (pictures: DCT, JPX, CCITT, JBIG2; encryption is not handled)."""
    flts = head.get("Filter")
    flts = flts if isinstance(flts, list) else [] if flts is None else [flts]
    parms = head.get("DecodeParms", head.get("DP"))
    parms = parms if isinstance(parms, list) else [parms] * len(flts)
    data = raw
    for k, flt in enumerate(flts):
        kind = _FILTERS.get(str(flt))
        parm = parms[k] if k < len(parms) and isinstance(parms[k], dict) else {}
        try:
            if kind == "flate":
                data = _inflate(data)
            elif kind == "lzw":
                data = _lzw(data, int(parm.get("EarlyChange", 1)))
            elif kind == "hex":
                data = _ascii_hex(data)
            elif kind == "a85":
                data = _ascii85(data)
            elif kind == "rl":
                data = _run_length(data)
            else:
                return None
        except (ValueError, TypeError):
            return None
        if data is None:
            return None
        if kind in ("flate", "lzw") and parm:
            data = _unpredict(data, parm)
    return data


class Doc:
    """The objects of a PDF: {number: (value, stream bytes or None)}, object streams unpacked."""

    def __init__(self, data: bytes):
        self.objs: dict[int, tuple] = {}
        skip = 0
        for m in _OBJ.finditer(data):
            if m.start() < skip:                             # "12 0 obj" inside the bytes of a stream
                continue
            num = int(m.group(1))
            try:
                value, pos = _parse(data, m.end())
            except (ValueError, RecursionError):
                continue
            stream = None
            if isinstance(value, dict):
                k = re.compile(rb"\s*stream").match(data, pos)
                if k:
                    raw = _stream_bytes(data, k.end())
                    stream = _decode(value, raw) if raw is not None else None
                    skip = k.end() + (len(raw) if raw is not None else 0)
            self.objs[num] = (value, stream)                 # a later copy (an update) wins
        for num, (value, stream) in list(self.objs.items()):
            if isinstance(value, dict) and value.get("Type") == "ObjStm" and stream:
                self._unpack(value, stream)

    def _unpack(self, head, stream):
        try:
            count, first = int(head.get("N") or 0), int(head.get("First") or 0)
            nums = [int(x) for x in stream[:first].split()]
        except (TypeError, ValueError):
            return
        for i in range(min(count, len(nums) // 2)):
            num, off = nums[2 * i], nums[2 * i + 1]
            if num in self.objs:
                continue
            try:
                self.objs[num] = (_parse(stream, first + off)[0], None)
            except (ValueError, RecursionError):
                continue

    def get(self, v, depth=0):
        """A value with its references followed."""
        while isinstance(v, Ref) and depth < 20:
            v = self.objs.get(v[0], (None, None))[0]
            depth += 1
        return v

    def stream(self, v) -> bytes | None:
        if isinstance(v, Ref):
            return self.objs.get(v[0], (None, None))[1]
        return None

    def pages(self):
        """(resources, [content bytes]) of each page, in the order of the file."""
        for num in sorted(self.objs):
            value = self.objs[num][0]
            if not (isinstance(value, dict) and value.get("Type") == "Page"):
                continue
            node, res, hops = value, None, 0
            while isinstance(node, dict) and hops < 20:          # resources may be inherited from the page tree
                res = self.get(node.get("Resources"))
                if isinstance(res, dict):
                    break
                node, hops = self.get(node.get("Parent")), hops + 1
            contents = value.get("Contents")
            refs = contents if isinstance(contents, list) else [contents]
            if isinstance(self.get(contents), list):
                refs = self.get(contents)
            parts = [self.stream(r) for r in refs]
            yield (res if isinstance(res, dict) else {}), [p for p in parts if p]


# --- Encodings ---------------------------------------------------------------------------------------------------------------

LIGATURES = {"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st"}

_STANDARD_HIGH = {
    0xA1: "¡", 0xA2: "¢", 0xA3: "£", 0xA4: "⁄", 0xA5: "¥", 0xA6: "ƒ", 0xA7: "§", 0xA8: "¤", 0xA9: "'", 0xAA: "“", 0xAB: "«",
    0xAC: "‹", 0xAD: "›", 0xAE: "ﬁ", 0xAF: "ﬂ", 0xB1: "–", 0xB2: "†", 0xB3: "‡", 0xB4: "·", 0xB6: "¶", 0xB7: "•",
    0xB8: "‚", 0xB9: "„", 0xBA: "”", 0xBB: "»", 0xBC: "…", 0xBD: "‰", 0xBF: "¿", 0xC1: "`", 0xC2: "´", 0xC3: "ˆ", 0xC4: "˜",
    0xC5: "¯", 0xC6: "˘", 0xC7: "˙", 0xC8: "¨", 0xCA: "˚", 0xCB: "¸", 0xCD: "˝", 0xCE: "˛", 0xCF: "ˇ", 0xD0: "—", 0xE1: "Æ",
    0xE3: "ª", 0xE8: "Ł", 0xE9: "Ø", 0xEA: "Œ", 0xEB: "º", 0xF1: "æ", 0xF5: "ı", 0xF8: "ł", 0xF9: "ø", 0xFA: "œ", 0xFB: "ß",
}


def _table(name: str) -> list[str]:
    """The 256 characters of a base encoding."""
    if name == "MacRomanEncoding":
        return [bytes([i]).decode("mac_roman") for i in range(256)]
    if name == "StandardEncoding":
        out = [chr(i) if 32 <= i < 127 else "" for i in range(256)]
        out[0x27], out[0x60] = "’", "‘"
        for k, v in _STANDARD_HIGH.items():
            out[k] = v
        return out
    return [bytes([i]).decode("cp1252", "ignore") if i >= 32 or i in (9, 10, 13) else "" for i in range(256)]     # WinAnsi


_GLYPHS = {
    "space": " ", "exclam": "!", "quotedbl": '"', "numbersign": "#", "dollar": "$", "percent": "%", "ampersand": "&",
    "quotesingle": "'", "quoteright": "’", "quoteleft": "‘", "parenleft": "(", "parenright": ")", "asterisk": "*", "plus": "+",
    "comma": ",", "hyphen": "-", "minus": "-", "period": ".", "slash": "/", "colon": ":", "semicolon": ";", "less": "<",
    "equal": "=", "greater": ">", "question": "?", "at": "@", "bracketleft": "[", "backslash": "\\", "bracketright": "]",
    "underscore": "_", "braceleft": "{", "bar": "|", "braceright": "}", "asciitilde": "~", "grave": "`",
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "fi": "fi", "fl": "fl", "ff": "ff", "ffi": "ffi", "ffl": "ffl", "f_i": "fi", "f_l": "fl", "f_f": "ff", "f_f_i": "ffi", "f_f_l": "ffl",
    "oe": "œ", "OE": "Œ", "ae": "æ", "AE": "Æ", "germandbls": "ß", "oslash": "ø", "Oslash": "Ø", "eth": "ð", "thorn": "þ",
    "quotedblleft": "“", "quotedblright": "”", "quotesinglbase": "‚", "quotedblbase": "„", "guillemotleft": "«",
    "guillemotright": "»", "guilsinglleft": "‹", "guilsinglright": "›", "endash": "–", "emdash": "—", "bullet": "•",
    "ellipsis": "…", "Euro": "€", "euro": "€", "degree": "°", "section": "§", "paragraph": "¶", "copyright": "©",
    "registered": "®", "trademark": "™", "periodcentered": "·", "multiply": "×", "divide": "÷", "nbspace": "\xa0",
    "nonbreakingspace": "\xa0", "sterling": "£", "yen": "¥", "cent": "¢", "currency": "¤", "ordfeminine": "ª",
    "ordmasculine": "º", "twosuperior": "²", "threesuperior": "³", "onesuperior": "¹", "mu": "µ", "plusminus": "±",
    "onehalf": "½", "onequarter": "¼", "threequarters": "¾", "exclamdown": "¡", "questiondown": "¿", "dotlessi": "ı",
}
_ACCENTS = {"acute": "ACUTE", "grave": "GRAVE", "circumflex": "CIRCUMFLEX", "dieresis": "DIAERESIS", "tilde": "TILDE",
            "cedilla": "CEDILLA", "ring": "RING ABOVE", "caron": "CARON", "macron": "MACRON", "breve": "BREVE", "ogonek": "OGONEK",
            "dotaccent": "DOT ABOVE", "hungarumlaut": "DOUBLE ACUTE"}


def glyph(name: str) -> str:
    """The text of a glyph name of a /Differences array ("eacute" → "é", "uni00E9" → "é", "fi" → "fi"); "" if unknown."""
    name = str(name).split(".")[0]
    if name in _GLYPHS:
        return _GLYPHS[name]
    if len(name) == 1:
        return name
    m = re.fullmatch(r"uni([0-9A-Fa-f]{4})+", name)
    if m:
        return "".join(chr(int(name[i:i + 4], 16)) for i in range(3, len(name), 4))
    m = re.fullmatch(r"u([0-9A-Fa-f]{4,6})", name)
    if m:
        return chr(int(m.group(1), 16))
    m = re.fullmatch(r"([A-Za-z])(" + "|".join(_ACCENTS) + ")", name)
    if m:
        case = "CAPITAL" if m.group(1).isupper() else "SMALL"
        try:
            return unicodedata.lookup(f"LATIN {case} LETTER {m.group(1).upper()} WITH {_ACCENTS[m.group(2)]}")
        except KeyError:
            return ""
    return ""


def _cmap(data: bytes) -> tuple[dict[int, str], int]:
    """A /ToUnicode map: ({code: text}, bytes per code)."""
    out, width = {}, 1

    def text(h: bytes) -> str:
        try:
            return bytes.fromhex(h.decode()).decode("utf-16-be", "ignore")
        except ValueError:
            return ""
    for block in re.findall(rb"beginbfchar(.*?)endbfchar", data, re.S):
        for src, dst in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]*)>", block):
            width = max(width, len(src) // 2)
            out[int(src, 16)] = text(dst)
    for block in re.findall(rb"beginbfrange(.*?)endbfrange", data, re.S):
        for lo, hi, dst in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<[0-9A-Fa-f]*>|\[[^\]]*\])", block):
            width = max(width, len(lo) // 2)
            a, b = int(lo, 16), int(hi, 16)
            if b - a > 0xFFFF or b < a:
                continue
            if dst.startswith(b"["):
                for i, h in enumerate(re.findall(rb"<([0-9A-Fa-f]*)>", dst)):
                    out[a + i] = text(h)
            else:
                h = dst[1:-1]
                base = bytes.fromhex(h.decode()) if len(h) % 2 == 0 else b""
                if len(base) < 2:
                    continue
                head, last = base[:-2], int.from_bytes(base[-2:], "big")
                for i in range(b - a + 1):
                    out[a + i] = (head + (last + i).to_bytes(2, "big")).decode("utf-16-be", "ignore") if last + i <= 0xFFFF else ""
    return out, width


# Widths (thousandths of an em) of Helvetica's printable ASCII characters, for the standard fonts a PDF does not embed
# (no /Widths): enough to tell a gap between words from a gap between letters. Courier is 600 everywhere.
_HELVETICA = [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556,
              556, 556, 556, 556, 278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667,
              556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333, 556,
              556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722,
              500, 500, 500, 334, 260, 334, 584]


def _std_width(ch: str, base: str) -> float:
    if "Courier" in base:
        return 600
    c = unicodedata.normalize("NFD", ch)[:1] if ch else ""
    w = _HELVETICA[ord(c) - 32] if c and 32 <= ord(c) <= 126 else 556
    return w * (0.9 if "Times" in base else 1.0)


class Font:
    """How the strings drawn with a font become text, and how wide each character code is (in text space units for
    a size of 1)."""

    def __init__(self, doc: Doc | None = None, spec=None):
        spec = doc.get(spec) if doc else None
        spec = spec if isinstance(spec, dict) else {}
        self.width = 2 if spec.get("Subtype") == "Type0" else 1
        self.base = str(spec.get("BaseFont") or "")
        self.uni: dict[int, str] = {}
        tu = doc.stream(spec.get("ToUnicode")) if doc else None
        if tu:
            self.uni = _cmap(tu)[0]
        enc = doc.get(spec.get("Encoding")) if doc else None
        base, diffs = "WinAnsiEncoding", []
        if isinstance(enc, Name):
            base = str(enc)
        elif isinstance(enc, dict):
            base = str(enc.get("BaseEncoding") or ("StandardEncoding" if spec.get("Subtype") == "Type1" else "WinAnsiEncoding"))
            diffs = doc.get(enc.get("Differences")) or []
        self.table = _table(base)
        code = 0
        for d in diffs if isinstance(diffs, list) else []:
            if isinstance(d, (int, float)):
                code = int(d)
            elif isinstance(d, Name) and 0 <= code < 256:
                self.table[code] = glyph(d)
                code += 1
        self.widths: dict[int, float] = {}
        self.default_w, self.scale = 0.0, 0.001
        if not doc:
            return
        if self.width == 2:
            kids = doc.get(spec.get("DescendantFonts"))
            cid = doc.get(kids[0]) if isinstance(kids, list) and kids else {}
            cid = cid if isinstance(cid, dict) else {}
            dw = doc.get(cid.get("DW"))
            self.default_w = float(dw) if isinstance(dw, (int, float)) else 1000.0
            w = doc.get(cid.get("W"))
            items, i = (w if isinstance(w, list) else []), 0
            while i + 1 < len(items) and len(self.widths) < 70000:
                first, nxt = doc.get(items[i]), doc.get(items[i + 1])
                if isinstance(first, (int, float)) and isinstance(nxt, list):
                    for k, v in enumerate(nxt):
                        v = doc.get(v)
                        if isinstance(v, (int, float)):
                            self.widths[int(first) + k] = float(v)
                    i += 2
                elif i + 2 < len(items) and all(isinstance(doc.get(x), (int, float)) for x in items[i:i + 3]):
                    lo, hi, v = (doc.get(x) for x in items[i:i + 3])
                    for c in range(int(lo), min(int(hi), int(lo) + 70000) + 1):
                        self.widths[c] = float(v)
                    i += 3
                else:
                    break
            return
        if spec.get("Subtype") == "Type3":
            fm = doc.get(spec.get("FontMatrix"))
            if isinstance(fm, list) and fm and isinstance(fm[0], (int, float)):
                self.scale = float(fm[0])
        widths, first = doc.get(spec.get("Widths")), doc.get(spec.get("FirstChar"))
        if isinstance(widths, list) and isinstance(first, (int, float)):
            for k, v in enumerate(widths):
                v = doc.get(v)
                if isinstance(v, (int, float)):
                    self.widths[int(first) + k] = float(v)
        desc = doc.get(spec.get("FontDescriptor"))
        missing = doc.get(desc.get("MissingWidth")) if isinstance(desc, dict) else None
        self.default_w = float(missing) if isinstance(missing, (int, float)) and missing else 0.0

    def codes(self, raw: bytes):
        """(code, text) of each character code of a string."""
        if self.width == 2:
            return [(c, self.uni.get(c, "")) for c in (int.from_bytes(raw[i:i + 2], "big") for i in range(0, len(raw) - 1, 2))]
        if raw.startswith(b"\xfe\xff") and not self.uni:            # a UTF-16 string (some generators)
            return [(32, raw[2:].decode("utf-16-be", "ignore"))]
        return [(b, self.uni[b] if b in self.uni else self.table[b]) for b in raw]

    def text(self, raw: bytes) -> str:
        return "".join(t for _, t in self.codes(raw))

    def advance(self, code: int, text: str) -> float:
        """The width of a character code, for a font size of 1."""
        w = self.widths.get(code)
        if w is None:
            w = self.default_w or (_std_width(text, self.base) if self.width == 1 else 1000.0)
        return w * self.scale


PLAIN = Font()


# --- Content streams ---------------------------------------------------------------------------------------------------------

_INLINE_IMAGE = re.compile(rb"\bBI\b.*?\bID\b.*?\bEI\b", re.S)
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
MAX_FORM_DEPTH = 5


def _mul(m, n):
    """The matrix product m × n (PDF order: m is applied first)."""
    a, b, c, d, e, f = m
    a2, b2, c2, d2, e2, f2 = n
    return (a * a2 + b * c2, a * b2 + b * d2, c * a2 + d * c2, c * b2 + d * d2, e * a2 + f * c2 + e2, e * b2 + f * d2 + f2)


def _matrix(values):
    if len(values) >= 6 and all(isinstance(v, (int, float)) for v in values[-6:]):
        return tuple(float(v) for v in values[-6:])
    return None


def _nums(stack, n):
    if len(stack) >= n and all(isinstance(v, (int, float)) for v in stack[-n:]):
        return [float(v) for v in stack[-n:]]
    return None


class Reader:
    """Reads content streams into pieces of text placed on the page (where each string starts and ends, the size of its
    letters), following the Form XObjects they draw (``Do``), each with its own resources (else its parent's) and its
    own matrix, up to MAX_FORM_DEPTH deep and never into a form already being read. :meth:`text` puts the pieces of each
    page back into lines, top to bottom and left to right, as the page shows them: a table keeps its rows, words split
    for kerning are whole again, a wide gap between two pieces of a line is a tab."""

    def __init__(self, doc: Doc | None, limit: int):
        self.doc, self.limit = doc, limit
        self.pages: list[list] = [[]]
        self.count = 0
        self.fonts_cache: dict = {}
        self.font_objs: dict = {}

    def full(self) -> bool:
        return self.count > self.limit

    def page(self):
        """The pieces that follow belong to another page."""
        if self.pages[-1]:
            self.pages.append([])

    def fonts(self, res) -> dict:
        if not isinstance(res, dict) or self.doc is None:
            return {}
        key = id(res)
        if key not in self.fonts_cache:
            spec = self.doc.get(res.get("Font"))
            out = {}
            for name, ref in (spec.items() if isinstance(spec, dict) else []):
                k = ref[0] if isinstance(ref, Ref) else id(ref)
                if k not in self.font_objs:
                    self.font_objs[k] = Font(self.doc, ref)
                out[name] = self.font_objs[k]
            self.fonts_cache[key] = out
        return self.fonts_cache[key]

    def form(self, name, res, depth, chain, ctm):
        """A ``/Name Do``: the form's own content, read in place."""
        if self.doc is None or depth >= MAX_FORM_DEPTH or not isinstance(res, dict):
            return
        xobjs = self.doc.get(res.get("XObject"))
        ref = xobjs.get(str(name)) if isinstance(xobjs, dict) else None
        if not isinstance(ref, Ref) or ref[0] in chain:
            return
        head, stream = self.doc.objs.get(ref[0], (None, None))
        if not (isinstance(head, dict) and head.get("Subtype") == "Form" and stream):
            return
        own = self.doc.get(head.get("Resources"))
        m = self.doc.get(head.get("Matrix"))
        m = _matrix([self.doc.get(v) for v in m]) if isinstance(m, list) else None
        self.scan(stream, own if isinstance(own, dict) else res, depth + 1, chain | {ref[0]}, ctm=_mul(m, ctm) if m else ctm)

    def scan(self, content: bytes, res=None, depth=0, chain=frozenset(), fonts=None, ctm=IDENTITY):
        """Add the pieces of text of a content stream (with its resources) to the current page."""
        content = _INLINE_IMAGE.sub(b" ", content)
        fonts = self.fonts(res) if fonts is None else fonts
        font, size, stack, pos, n = PLAIN, 1.0, [], 0, len(content)
        tc = tw = 0.0
        th, leading = 1.0, 0.0
        tm = tlm = IDENTITY
        saved = []
        pieces = self.pages[-1]

        def show(raw):
            nonlocal tm
            trm = _mul(tm, ctm)
            x0, y0 = trm[4], trm[5]
            chars = []
            for code, txt in font.codes(raw):
                chars.append(txt)
                adv = (font.advance(code, txt) * size + tc + (tw if code == 32 and font.width == 1 else 0)) * th
                tm = _mul((1, 0, 0, 1, adv, 0), tm)
            text = "".join(chars)
            if text.strip():
                end = _mul(tm, ctm)
                height = math.hypot(trm[2], trm[3]) * abs(size) or 1.0
                pieces.append((x0, y0, end[4], end[5], height, text, trm[0], trm[1]))
                self.count += len(text)

        def newline(tx, ty):
            nonlocal tm, tlm
            tlm = _mul((1, 0, 0, 1, tx, ty), tlm)
            tm = tlm
        while pos < n:
            try:
                value, pos = _parse(content, pos)
            except (ValueError, RecursionError):
                break
            if not (isinstance(value, tuple) and len(value) == 2 and value[0] == "op"):
                stack.append(value)
                if len(stack) > 64:
                    del stack[:32]
                continue
            op = value[1]
            if op == b"q":
                saved.append(ctm)
            elif op == b"Q":
                ctm = saved.pop() if saved else ctm
            elif op == b"cm":
                m = _matrix(stack)
                if m:
                    ctm = _mul(m, ctm)
            elif op == b"BT":
                tm = tlm = IDENTITY
            elif op == b"Tf" and len(stack) >= 2 and isinstance(stack[-2], Name):
                font = fonts.get(str(stack[-2]), PLAIN)
                size = float(stack[-1]) if isinstance(stack[-1], (int, float)) else size
            elif op in (b"Tc", b"Tw", b"Tz", b"TL") and _nums(stack, 1):
                v = _nums(stack, 1)[0]
                if op == b"Tc":
                    tc = v
                elif op == b"Tw":
                    tw = v
                elif op == b"Tz":
                    th = v / 100.0
                else:
                    leading = v
            elif op in (b"Td", b"TD") and _nums(stack, 2):
                tx, ty = _nums(stack, 2)
                if op == b"TD":
                    leading = -ty
                newline(tx, ty)
            elif op == b"Tm":
                m = _matrix(stack)
                if m:
                    tm = tlm = m
            elif op == b"T*":
                newline(0, -leading)
            elif op in (b"'", b'"') and stack and isinstance(stack[-1], bytes):
                if op == b'"' and _nums(stack[:-1], 2):
                    tw, tc = _nums(stack[:-1], 2)
                newline(0, -leading)
                show(stack[-1])
            elif op == b"Tj" and stack and isinstance(stack[-1], bytes):
                show(stack[-1])
            elif op == b"TJ" and stack and isinstance(stack[-1], list):
                for part in stack[-1]:
                    if isinstance(part, bytes):
                        show(part)
                    elif isinstance(part, (int, float)):
                        tm = _mul((1, 0, 0, 1, -float(part) / 1000.0 * size * th, 0), tm)
            elif op == b"Do" and stack and isinstance(stack[-1], Name):
                self.form(stack[-1], res, depth, chain, ctm)
            stack.clear()
            if self.full():
                break

    def text(self) -> str:
        out = [_lines(p) for p in self.pages if p]
        return _clean("\n\n".join(t for t in out if t))[:self.limit]


def _direction(piece) -> int:
    """The direction a piece is written in, in quarter turns (0: left to right)."""
    return round(math.degrees(math.atan2(piece[7], piece[6])) / 90) % 4


def _lines(pieces) -> str:
    """The pieces of one page as lines of text: grouped by direction (the page's main one first), then by baseline,
    each line left to right with a space where the gap between two pieces is a space, a tab where it is wide."""
    groups: dict[int, list] = {}
    for p in pieces:
        groups.setdefault(_direction(p), []).append(p)
    out = []
    for turn, group in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        cos, sin = [(1, 0), (0, -1), (-1, 0), (0, 1)][turn]          # rotate the group back to left to right

        def turned(x, y):
            return x * cos - y * sin, x * sin + y * cos
        rows = []
        for seq, (x0, y0, x1, y1, h, text, _a, _b) in enumerate(group):
            ax, ay = turned(x0, y0)
            bx, _ = turned(x1, y1)
            rows.append((ay, ax, max(ax, bx), h, text, seq))
        rows.sort(key=lambda r: (-r[0], r[1]))
        lines, current, base = [], [], None
        for r in rows:
            if current and abs(r[0] - base) > 0.45 * max(min(r[3], current[0][3]), 1e-6):
                lines.append(current)
                current = []
            if not current:
                base = r[0]
            current.append(r)
        if current:
            lines.append(current)
        for line in lines:
            line.sort(key=lambda r: (r[1], r[5]))
            parts, last = [], None
            for y, x0, x1, h, text, _seq in line:
                if last is not None:
                    gap = x0 - last[1]
                    if text == last[2] and abs(x0 - last[0]) < 0.3 * h:        # the same text drawn twice (fake bold)
                        continue
                    if gap > 1.5 * h:
                        parts.append("\t")
                    elif gap > 0.15 * h and not parts[-1].endswith(" ") and not text.startswith(" "):
                        parts.append(" ")
                parts.append(text)
                last = (x0, max(x1, last[1]) if last and gap <= 1.5 * h else x1, text)
            joined = "\t".join(" ".join(cell.split()) for cell in "".join(parts).split("\t"))
            joined = joined.strip("\t ")
            if joined:
                out.append(joined)
    return "\n".join(out)


def _clean(text: str) -> str:
    # A ligature glyph is sometimes followed by a stray space inside a word ("ofﬁ ce"): drop it there, then spell it out.
    text = re.sub(r"(?<=[^\W\d_])([ﬀ-ﬆ]) (?=[a-zà-ÿ])", r"\1", text)
    for k, v in LIGATURES.items():
        text = text.replace(k, v)
    return text


def _structured(doc: Doc, limit: int) -> str:
    """Page by page, each page's fonts, the forms it draws followed."""
    r = Reader(doc, limit)
    for res, contents in doc.pages():
        r.page()
        for content in contents:
            r.scan(content, res)
        if r.full():
            break
    return r.text()


def _every_stream(doc: Doc, limit: int) -> str:
    """Every stream with text operators, in the order of the file, each font name decoded with the first font of that
    name found in the file's resources (WinAnsi for a name never declared)."""
    fonts: dict = {}
    r = Reader(doc, limit)
    for value, _stream in doc.objs.values():
        res = value.get("Resources") if isinstance(value, dict) else None
        res = doc.get(res) if res is not None else (value if isinstance(value, dict) and "Font" in value else None)
        for name, font in r.fonts(res).items():
            fonts.setdefault(name, font)
    for value, stream in doc.objs.values():
        if stream and isinstance(value, dict) and value.get("Subtype") != "Image" and "Length1" not in value and b"BT" in stream:
            r.page()
            r.scan(stream, None, fonts=fonts)
            if r.full():
                break
    return r.text()


def _letters(text: str) -> int:
    """How much readable text there is: letters and digits (a two-byte font read as WinAnsi gives mostly symbols)."""
    return sum(ch.isalnum() for ch in text)


def text_of(data: bytes, limit=12000) -> str:
    """The text of a PDF, one line per line of the page, the pieces of a line in the order the page shows them; ""
    when there is none. Read page by page with each font's encoding; when that gives clearly less than reading every
    stream flat (a structure this reader does not follow), the flat read wins, with the fonts' encodings when they
    give as much text, else as the 1.0 reader did (WinAnsi)."""
    try:
        doc = Doc(data)
    except RecursionError:
        doc = None
    text = _structured(doc, limit) if doc is not None else ""
    old = flat_text(data, limit)
    if _letters(text) >= 0.6 * _letters(old):
        return text
    decoded = _every_stream(doc, limit) if doc is not None else ""
    return decoded if _letters(decoded) >= _letters(old) else _clean(old)


# --- The 1.0 reader (every Flate stream, WinAnsi), kept as a safety net -------------------------------------------------------

_STREAM = re.compile(rb"<<(.{0,2000}?)>>\s*stream\r?\n", re.S)
_TEXT_OPS = re.compile(rb"\((?:\\.|[^\\)])*\)\s*(?:Tj|'|\")|\[(?:\((?:\\.|[^\\)])*\)|[^\]])*\]\s*TJ|T\*|Td|TD|ET|Tm", re.S)
_STR = re.compile(rb"\(((?:\\.|[^\\)])*)\)", re.S)


def _flat_string(s: bytes) -> str:
    out, i = bytearray(), 0
    while i < len(s):
        c = s[i]
        if c == 0x5C and i + 1 < len(s):                         # backslash
            if s[i + 1] in _ESC:
                out.append(_ESC[s[i + 1]])
                i += 2
                continue
            m = re.match(rb"[0-7]{1,3}", s[i + 1:i + 4])
            if m:
                out.append(int(m.group(0), 8) & 0xFF)
                i += 1 + len(m.group(0))
                continue
            if s[i + 1] not in (10, 13):
                out.append(s[i + 1])
            i += 2
            continue
        out.append(c)
        i += 1
    raw = bytes(out)
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", "ignore")
    return raw.decode("cp1252", "ignore")


def flat_text(data: bytes, limit=12000) -> str:
    """Every text operator of every stream, in the order of the file, as WinAnsi (no fonts, no pages)."""
    parts: list[str] = []
    for m in _STREAM.finditer(data):
        head = m.group(1)
        end = data.find(b"endstream", m.end())
        if end < 0:
            break
        raw = data[m.end():end].rstrip(b"\r\n")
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
            for st in _STR.finditer(tok):
                line.append(_flat_string(st.group(1)))
        if line:
            parts.append("".join(line))
        if sum(len(p) for p in parts) > limit:
            break
    return "\n".join(" ".join(p.split()) for p in parts if p.strip())[:limit]
