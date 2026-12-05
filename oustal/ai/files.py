"""Files attached to a chat message (the composer's "+" → Attach files, drag and drop, pasted pictures).

A file is uploaded first (``POST /api/chat/files``: kept *pending*, owned by the person), then tied to their message
when it is sent. It lives under ``<data>/chat-files/<user id>/`` with a random name (the name the person gave is only
shown, never used as a path) and goes away with its chat: the row is deleted with the conversation or the message
(foreign keys), then the file itself (:func:`unlink` right away, :func:`sweep` every minute for anything left over,
pending files never sent included).

What the model gets:

- a **picture** (JPEG or PNG, recognised by its first bytes) is sent as an image when the chosen model reads images
  (:func:`oustal.ai.providers.vision_of`), made smaller first when it is large;
- a **document**: its text, read once at upload (PDF by docling-serve when it is set up, unless it reads clearly less
  than the core's ``oustal.pdftext``, which is used then and when docling-serve is off or fails; plain text files as
  they are; Word, PowerPoint, HTML… by docling-serve only), added to the question with the file's name, cut at
  :data:`TEXT_LIMIT` characters with a note saying so.
"""
from __future__ import annotations

import io
import logging
import re
import secrets
import time
import unicodedata
from pathlib import Path

from .. import integrations, pdftext
from ..db import all_, one

log = logging.getLogger("oustal.ai")
MAX_FILE_BYTES = 20 * 1024 * 1024        # one file
MAX_FILES = 5                            # files of one message
MAX_PENDING = 20                         # files uploaded and not sent yet, per person
TEXT_LIMIT = 30000                       # characters of a document given to the model
PENDING_TTL = 24 * 3600
IMAGE_SIDE = 2048                        # longest side of a picture sent to a model
IMAGE_SEND_BYTES = 4 * 1024 * 1024       # pictures above this are re-encoded smaller

TEXT_EXT = {"txt", "md", "markdown", "csv", "tsv", "json", "xml", "yaml", "yml", "toml", "ini", "log", "py", "js", "ts",
            "css", "sql", "sh", "rst", "tex", "srt", "vtt", "ics", "vcf", "conf", "cfg", "env", "java", "c", "h", "cpp",
            "go", "rs", "rb", "php", "html", "htm"}
DOCLING_EXT = {"pdf", "docx", "pptx", "xlsx", "html", "htm", "odt", "odp", "ods", "rtf", "epub", "adoc", "asciidoc"}


class FileError(Exception):
    """Carries an i18n key (and its values)."""

    def __init__(self, key, **kw):
        super().__init__(key)
        self.key, self.kw = key, kw


def root(core) -> Path:
    return core.config.data / "chat-files"


def clean_name(name: str) -> str:
    """The name shown: no folders, no control characters, 120 characters at most."""
    name = str(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if unicodedata.category(ch)[0] != "C").strip().strip(".") or "file"
    return name[:120]


def ext_of(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def sniff_image(data: bytes) -> str:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    return ""


def _decode_text(data: bytes) -> str | None:
    if b"\x00" in data[:8192]:
        return None
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


def read_text(core, name: str, data: bytes, mime: str) -> str:
    """The text of a document. Raises FileError."""
    ext = ext_of(name)
    docling = integrations.conf(core, "docling") is not None
    if data[:5] == b"%PDF-":
        return _pdf(core, name, data, docling)
    if docling and ext in DOCLING_EXT:
        return _docling(core, name, data, mime)
    if ext in TEXT_EXT or (mime or "").startswith("text/") or (not ext and mime in ("", "application/octet-stream")):
        text = _decode_text(data)
        if text is not None:
            if ext in ("html", "htm") or (mime or "").startswith("text/html"):
                from ..webfetch import html_text
                title, body = html_text(text)
                return (title + "\n\n" + body).strip()
            return text
    raise FileError("chat.files.err.unsupported_docling" if not docling else "chat.files.err.unsupported", name=name)


def _pdf(core, name, data, docling):
    """A PDF's text: docling-serve's when it is on (layout, tables, OCR of scanned pages), unless it gives clearly less
    text than the core's own reader (docling skips text it takes for a picture, or fails): then the core's, so that a
    document never reaches the model with most of its text missing."""
    try:
        local = pdftext.text_of(data, limit=TEXT_LIMIT + 1000)
    except Exception:                            # a damaged PDF: no text rather than a failure
        log.info("PDF reader failed on an attachment")
        local = ""
    if not docling:
        return local
    try:
        text = integrations.convert(core, name, data, "application/pdf")
    except integrations.IntegrationError as exc:
        if _letters(local) >= 20:
            log.info("docling-serve failed on a PDF (%s): the core's reader is used", exc.args[0])
            return local
        raise FileError("chat.files.err.docling", why=exc.args[0])
    if _letters(re.sub(r"<!--.*?-->", "", text)) < 0.6 * _letters(local):
        log.info("docling-serve read less text than the core's reader from a PDF: the core's reader is used")
        return local
    return text


def _letters(text: str) -> int:
    return sum(ch.isalnum() for ch in text or "")


def _docling(core, name, data, mime):
    try:
        return integrations.convert(core, name, data, mime)
    except integrations.IntegrationError as exc:
        raise FileError("chat.files.err.docling", why=exc.args[0])


def save_upload(core, user, name: str, data: bytes, mime: str = "") -> dict:
    """Keep an uploaded file for the person (pending until sent). Returns its public description. Raises FileError."""
    name = clean_name(name)
    if not data:
        raise FileError("chat.files.err.empty", name=name)
    if len(data) > MAX_FILE_BYTES:
        raise FileError("chat.files.err.too_big", name=name, mb=MAX_FILE_BYTES // (1024 * 1024))
    with core.db.tx() as conn:
        pending = one(conn, "SELECT COUNT(*) AS n FROM chat_files WHERE user_id = ? AND message_id IS NULL", user["id"])["n"]
    if pending >= MAX_PENDING:
        raise FileError("chat.files.err.too_many", n=MAX_FILES)
    image = sniff_image(data)
    text, truncated = "", False
    if image:
        kind, mime = "image", image
        _check_picture(data, name)
    else:
        if ext_of(name) in ("png", "jpg", "jpeg", "gif", "webp", "heic", "heif", "bmp", "tif", "tiff", "avif"):
            raise FileError("chat.files.err.image_format", name=name)
        kind = "text"
        text = read_text(core, name, data, mime).replace("\x00", "")
        text = re.sub(r"\n{4,}", "\n\n\n", text).strip()
        truncated = len(text) > TEXT_LIMIT
        text = text[:TEXT_LIMIT]
        mime = (mime or "application/octet-stream")[:100]
    folder = root(core) / str(int(user["id"]))
    folder.mkdir(parents=True, exist_ok=True)
    stored = secrets.token_hex(16)
    (folder / stored).write_bytes(data)
    rel = f"{int(user['id'])}/{stored}"
    with core.db.tx() as conn:
        cur = conn.execute("INSERT INTO chat_files(user_id, name, mime, kind, size, path, text, truncated, created_at) "
                           "VALUES (?,?,?,?,?,?,?,?,?)",
                           (user["id"], name, mime, kind, len(data), rel, text, int(truncated), time.time()))
        fid = cur.lastrowid
    return public({"id": fid, "name": name, "kind": kind, "size": len(data), "truncated": truncated, "mime": mime,
                   "empty": kind == "text" and not text})


def _check_picture(data, name):
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            im.verify()
    except Exception:
        raise FileError("chat.files.err.image_broken", name=name)


def public(row) -> dict:
    return {"id": row["id"], "name": row["name"], "kind": row["kind"], "size": row["size"],
            "truncated": bool(row.get("truncated")), "empty": bool(row.get("empty", row["kind"] == "text" and not row.get("text")))}


def get(conn, user_id, file_id):
    return one(conn, "SELECT * FROM chat_files WHERE id = ? AND user_id = ?", file_id, user_id)


def pending(conn, user_id, ids) -> list[dict]:
    """The person's files among ``ids`` that are not tied to a message yet (in the order given)."""
    out = []
    for fid in ids:
        row = one(conn, "SELECT * FROM chat_files WHERE id = ? AND user_id = ? AND message_id IS NULL", fid, user_id)
        if row and row["id"] not in [r["id"] for r in out]:
            out.append(row)
    return out


def attach(conn, ids, conv_id, message_id):
    for fid in ids:
        conn.execute("UPDATE chat_files SET conversation_id = ?, message_id = ? WHERE id = ?", (conv_id, message_id, fid))


def of_messages(conn, message_ids) -> dict[int, list[dict]]:
    """``{message id: [file rows]}``."""
    out: dict[int, list[dict]] = {}
    ids = [int(i) for i in message_ids]
    for start in range(0, len(ids), 500):
        part = ids[start:start + 500]
        if not part:
            continue
        marks = ",".join("?" * len(part))
        for r in all_(conn, f"SELECT id, message_id, name, mime, kind, size, path, text, truncated FROM chat_files "
                            f"WHERE message_id IN ({marks}) ORDER BY id", *part):
            out.setdefault(r["message_id"], []).append(r)
    return out


def paths_of_conversation(conn, conv_id) -> list[str]:
    return [r["path"] for r in all_(conn, "SELECT path FROM chat_files WHERE conversation_id = ?", conv_id)]


def unlink(core, paths):
    """Remove stored files (paths relative to :func:`root`, as kept in the rows)."""
    base = root(core).resolve()
    for rel in paths or []:
        try:
            p = (base / rel).resolve()
            if base in p.parents:
                p.unlink(missing_ok=True)
        except OSError:
            log.warning("could not remove an attached file")


def remove_pending(core, user, file_id) -> bool:
    with core.db.tx() as conn:
        row = one(conn, "SELECT path FROM chat_files WHERE id = ? AND user_id = ? AND message_id IS NULL", file_id, user["id"])
        if not row:
            return False
        conn.execute("DELETE FROM chat_files WHERE id = ?", (file_id,))
    unlink(core, [row["path"]])
    return True


def sweep(core, now=None):
    """Pending files never sent (a day old) go, then every stored file no row knows any more (its chat was deleted,
    or a temporary chat expired)."""
    now = now or time.time()
    with core.db.tx() as conn:
        old = all_(conn, "SELECT id, path FROM chat_files WHERE message_id IS NULL AND created_at < ?", now - PENDING_TTL)
        for r in old:
            conn.execute("DELETE FROM chat_files WHERE id = ?", (r["id"],))
        known = {r["path"] for r in all_(conn, "SELECT path FROM chat_files")}
    unlink(core, [r["path"] for r in old])
    base = root(core)
    if not base.is_dir():
        return
    for folder in base.iterdir():
        if not folder.is_dir():
            continue
        for f in folder.iterdir():
            rel = f"{folder.name}/{f.name}"
            # a file being written right now has no row yet: leave anything younger than a minute
            try:
                young = now - f.stat().st_mtime < 60
            except OSError:
                continue
            if rel not in known and not young:
                unlink(core, [rel])


def image_for_model(core, row) -> tuple[str, bytes] | None:
    """(media type, bytes) of a stored picture, made smaller when it is large; None when it cannot be read."""
    try:
        data = (root(core) / row["path"]).read_bytes()
    except OSError:
        return None
    mime = sniff_image(data)
    if not mime:
        return None
    try:
        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            big = max(im.size) > IMAGE_SIDE
            if not big and len(data) <= IMAGE_SEND_BYTES:
                return mime, data
            im = im.convert("RGB")
            im.thumbnail((IMAGE_SIDE, IMAGE_SIDE))
            out = io.BytesIO()
            im.save(out, "JPEG", quality=85)
            return "image/jpeg", out.getvalue()
    except Exception:
        return None


def document_block(row, t=None) -> str:
    """A document as the model reads it: its name, then its text (with a note when it was cut)."""
    body = row.get("text") or ""
    note = ""
    if row.get("truncated"):
        note = f"\n[The text of this file was cut after {TEXT_LIMIT} characters: only its beginning is given here.]"
    if not body:
        body = "[No text could be read from this file (a scanned document or an image-only PDF?).]"
    return f'<file name="{row["name"]}">\n{body}{note}\n</file>'
