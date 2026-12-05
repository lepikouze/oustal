"""The text of a PDF made by software (invoices, receipts, warranty cards), without a PDF library in the image.

The core's copy of Domus's reader (``apps/domus/domus/pdftext.py``; apps stay independent of the core's code): it
reads the PDF files attached to a chat message when docling-serve is not set up (``oustal.ai.files``).

A light reader, not a PDF renderer: it finds the pages, their fonts and their content streams (Flate only, object
streams included), and decodes the strings of the text operators with each font's own table: its ``/ToUnicode`` map
when there is one (also for two-byte fonts), else its ``/Encoding`` (WinAnsi, MacRoman, Standard, with
``/Differences`` read through glyph names), and follows the Form XObjects a page draws (``Do``, with their own
resources, nested up to 5 deep). Ligatures become plain letters ("ﬁ" → "fi") so that "office" can be found.
Safety net: when that structured read gives clearly less text than reading every stream flat (as Domus 1.0 did), the
flat read wins. A scanned PDF has no text: "" then."""
from __future__ import annotations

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


def _decode(head: dict, raw: bytes) -> bytes | None:
    """A stream's bytes once its filter is undone (Flate only); None for anything else (pictures, other filters)."""
    flt = head.get("Filter")
    if isinstance(flt, list):
        flt = flt[0] if len(flt) == 1 else "?"
    if flt is None:
        return raw
    if flt != "FlateDecode" or head.get("DecodeParms"):
        return None
    try:
        return zlib.decompress(raw)
    except zlib.error:
        try:
            return zlib.decompressobj().decompress(raw)
        except zlib.error:
            return None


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


class Font:
    """How the strings drawn with a font become text."""

    def __init__(self, doc: Doc | None = None, spec=None):
        spec = doc.get(spec) if doc else None
        spec = spec if isinstance(spec, dict) else {}
        self.width = 2 if spec.get("Subtype") == "Type0" else 1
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

    def text(self, raw: bytes) -> str:
        if self.width == 2:
            return "".join(self.uni.get(int.from_bytes(raw[i:i + 2], "big"), "") for i in range(0, len(raw) - 1, 2))
        if raw.startswith(b"\xfe\xff") and not self.uni:            # a UTF-16 string (some generators)
            return raw[2:].decode("utf-16-be", "ignore")
        return "".join(self.uni[b] if b in self.uni else self.table[b] for b in raw)


PLAIN = Font()


# --- Content streams ---------------------------------------------------------------------------------------------------------

_INLINE_IMAGE = re.compile(rb"\bBI\b.*?\bID\b.*?\bEI\b", re.S)
_BREAKS = {b"T*", b"ET", b"Tm", b"TD", b"'", b'"'}


MAX_FORM_DEPTH = 5


class Reader:
    """Reads content streams into lines of text, following the Form XObjects they draw (``Do``), each with its own
    resources (else its parent's), up to MAX_FORM_DEPTH deep and never into a form already being read."""

    def __init__(self, doc: Doc | None, limit: int):
        self.doc, self.limit, self.lines = doc, limit, []
        self.fonts_cache: dict = {}
        self.font_objs: dict = {}

    def full(self) -> bool:
        return sum(len(x) for x in self.lines) > self.limit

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

    def form(self, name, res, depth, chain, flush):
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
        flush()
        self.scan(stream, own if isinstance(own, dict) else res, depth + 1, chain | {ref[0]})

    def scan(self, content: bytes, res=None, depth=0, chain=frozenset(), fonts=None):
        """Add the text lines of a content stream (with its resources) to ``self.lines``."""
        content = _INLINE_IMAGE.sub(b" ", content)
        fonts = self.fonts(res) if fonts is None else fonts
        font, stack, cur, pos, n = PLAIN, [], [], 0, len(content)
        lines = self.lines

        def flush():
            if cur:
                lines.append("".join(cur))
                cur.clear()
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
            if op == b"Tf" and len(stack) >= 2 and isinstance(stack[-2], Name):
                font = fonts.get(str(stack[-2]), PLAIN)
            elif op in _BREAKS or op == b"Td":
                moves_down = op != b"Td" or (len(stack) >= 2 and isinstance(stack[-1], (int, float)) and abs(stack[-1]) > 0.01)
                if moves_down:
                    flush()
                elif cur and not cur[-1].endswith(" "):
                    cur.append(" ")
                if op in (b"'", b'"') and stack and isinstance(stack[-1], bytes):
                    cur.append(font.text(stack[-1]))
            elif op == b"Tj" and stack and isinstance(stack[-1], bytes):
                cur.append(font.text(stack[-1]))
            elif op == b"TJ" and stack and isinstance(stack[-1], list):
                for part in stack[-1]:
                    if isinstance(part, bytes):
                        cur.append(font.text(part))
                    elif isinstance(part, (int, float)) and part <= -250 and cur and not cur[-1].endswith(" "):
                        cur.append(" ")                               # a wide gap is a space between words
            elif op == b"Do" and stack and isinstance(stack[-1], Name):
                self.form(stack[-1], res, depth, chain, flush)
            stack.clear()
            if self.full():
                break
        flush()

    def text(self) -> str:
        return _clean("\n".join(" ".join(x.split()) for x in self.lines if x.strip()))[:self.limit]


def _scan(content: bytes, fonts: dict, lines: list[str], limit: int):
    """Add the text lines of a content stream drawn with ``fonts`` to ``lines`` (no forms followed)."""
    r = Reader(None, limit)
    r.lines = lines
    r.scan(content, None, fonts=fonts)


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
            r.scan(stream, None, fonts=fonts)
            if r.full():
                break
    return r.text()


def text_of(data: bytes, limit=12000) -> str:
    """The text of a PDF, one line per line of the page as far as the operators say; "" when there is none. Read page
    by page with each font's encoding; when that gives clearly less than reading every stream flat (a structure this
    reader does not follow), the flat read wins, with the fonts' encodings when they give as much text, else as the
    1.0 reader did (WinAnsi)."""
    try:
        doc = Doc(data)
    except RecursionError:
        doc = None
    text = _structured(doc, limit) if doc is not None else ""
    old = flat_text(data, limit)
    if len(text) >= 0.6 * len(old):
        return text
    decoded = _every_stream(doc, limit) if doc is not None else ""
    return decoded if len(decoded) >= len(old) else _clean(old)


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
