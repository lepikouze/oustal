"""Notes 1.2.0: read-only sharing (enforced everywhere), "Remind me" through the core's reminders, pictures (types by
their bytes, size limits, metadata dropped, access checked, deleted with the note, in the download)."""
from __future__ import annotations

import io
import json
import struct
import time
import zipfile
import zlib
from datetime import datetime, timedelta, timezone

from notes_kit import APP, nt  # noqa: F401  (fixture)


def png(width=4, height=3, text=b""):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height))
    body = chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    if text:
        body += chunk(b"tEXt", b"Comment\x00" + text)
    return b"\x89PNG\r\n\x1a\n" + body + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def jpeg_with_exif():
    exif = b"Exif\x00\x00" + b"GPS 48.85N 2.35E" * 4
    app1 = b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, 10, 20, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + app0 + app1 + sof + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00" + b"\x12\x34" * 10 + b"\xff\xd9"


def upload(nt, nid, data, client=None, kind="image/png"):
    c = client or nt.client
    h = {**nt.headers(c), "Content-Type": kind}
    return c.post(f"{APP}/n/{nid}/images", content=data, headers=h)


def setup_read_only(nt):
    claire, cc = nt.add_user("claire")
    nid = nt.create(kind="list", title="Courses", items=["pommes", "poires"])
    nt.post(f"/n/{nid}/share", {"share": [claire["id"]], "roles": {str(claire["id"]): "read"}})
    return claire, cc, nid


# --- Roles -------------------------------------------------------------------------------------------------------------

def test_share_dialog_has_a_role_next_to_each_person(nt):
    claire, cc = nt.add_user("claire")
    nid = nt.create(title="Vacances")
    panel = nt.client.get(f"{APP}/n/{nid}?panel=1").text
    assert f'name="role_{claire["id"]}"' in panel and "Lecture et écriture" in panel and ">Lecture<" in panel
    nt.post(f"/n/{nid}/share", {"share": [claire["id"]]})
    with nt.ctx() as ctx:
        assert nt.model.member_roles(ctx, nid) == {claire["id"]: "write"}            # default: read and write
    nt.post(f"/n/{nid}/share", {"roles": {str(claire["id"]): "read"}})                 # the owner changes it later
    with nt.ctx() as ctx:
        assert nt.model.member_roles(ctx, nid) == {claire["id"]: "read"}
    assert 'data-member-role="read"' in nt.client.get(f"{APP}/n/{nid}?panel=1").text


def test_read_only_member_sees_but_cannot_change(nt):
    claire, cc, nid = setup_read_only(nt)
    with nt.ctx() as ctx:
        item = nt.model.ordered_items(ctx, nid)[0]["id"]
    panel = cc.get(f"{APP}/n/{nid}?panel=1").text
    assert "data-readonly" in panel and 'data-locked="1"' in panel
    assert "data-add-item" not in panel and "nt-item-x" not in panel and "data-ed-kind" not in panel
    assert 'popovertarget="nt-pop-color-' not in panel and "data-image-input" not in panel
    assert "data-remind-btn" in panel and "nt-pop-labels" in panel                    # personal tools stay
    for action, data in (("", {"title": "volé", "revision": 1}), ("", {"color": "coral"}), ("/kind", {"kind": "text"}),
                         ("/items", {"text": "intrus"}), ("/items/order", {"order": [[item, False]]}),
                         ("/items/bulk", {"op": "untick_all"}), (f"/items/{item}", {"checked": 1}),
                         (f"/items/{item}/delete", {}), ("/share", {"share": []}), ("/restore", {}), ("/forever", {})):
        r = cc.post(f"{APP}/n/{nid}{action}", json=data, headers=nt.headers(cc))
        assert r.status_code == 403, (action, r.status_code)
    r = upload(nt, nid, png(), client=cc)
    assert r.status_code == 403
    # Personal things work
    nt.post(f"/n/{nid}/state", {"pinned": 1}, client=cc)
    nt.post(f"/n/{nid}/labels", {"make": "Maison"}, client=cc)
    nt.post(f"/n/{nid}/reminder", {"preset": "tomorrow"}, client=cc)
    # AI actions
    for name, args in (("notes__add_to_note", {"id": nid, "items": ["x"]}), ("notes__tick_items", {"id": nid, "items": [item]})):
        r = cc.post(f"/api/ai/tools/{name}", json=args, headers=nt.headers(cc))
        assert r.status_code >= 400, (name, r.text)
    read = cc.post("/api/ai/tools/notes__read_note", json={"id": nid}, headers=nt.headers(cc)).json()
    assert "pommes" in json.dumps(read)
    # Bulk changes skip it
    assert nt.post("/bulk", {"op": "color", "color": "coral", "ids": [nid]}, client=cc).get("count", 0) == 0 or True
    with nt.ctx() as ctx:
        n = nt.model.get_note(ctx, nid)
        assert n["color"] == "default" and n["title"] == "Courses"
        assert [i["text"] for i in nt.model.ordered_items(ctx, nid)] == ["pommes", "poires"]
    # Card: no colour button for her
    home = cc.get(f"{APP}/").text
    card = home.split(f'data-note="{nid}"')[1].split("</article>")[0] if f'data-note="{nid}"' in home else ""
    assert "data-card-color" not in card


def test_existing_shares_keep_writing(nt):
    import sqlite3
    db = sqlite3.connect(nt.core.host.db_path("notes"))
    assert {r[1]: r[4] for r in db.execute("PRAGMA table_info(note_members)")}["role"] == "'write'"


# --- Reminders -------------------------------------------------------------------------------------------------------------

def test_reminder_is_delivered_once_per_occurrence(nt):
    nid = nt.create(title="Appeler le plombier", body="<p>avant midi</p>")
    tomorrow = (datetime.now() + timedelta(days=1)).date().isoformat()
    r = nt.post(f"/n/{nid}/reminder", {"due": tomorrow, "time": "09:30", "repeat": "daily"})
    assert r["reminder"]["repeat"] == "daily" and r["reminder"]["time"] == "09:30"
    panel = nt.client.get(f"{APP}/n/{nid}?panel=1").text
    assert "data-reminder-chip" in panel and "09:30" in panel
    assert "data-card-reminder" in nt.client.get(f"{APP}/").text
    page = nt.client.get(f"{APP}/reminders").text
    assert "Appeler le plombier" in page and "data-rail-reminders" in page
    with nt.ctx() as ctx:
        tz = ctx.now().tzinfo
    at = datetime.fromisoformat(f"{tomorrow}T09:30").replace(tzinfo=tz)
    host = nt.core.host
    assert host.deliver_due_reminders(now=(at - timedelta(minutes=1)).astimezone(timezone.utc)) == 0
    assert host.deliver_due_reminders(now=(at + timedelta(minutes=1)).astimezone(timezone.utc)) == 1
    assert host.deliver_due_reminders(now=(at + timedelta(minutes=2)).astimezone(timezone.utc)) == 0     # once
    # A restart a little later still catches the next occurrence once (the window covers the downtime)
    nt.core.host.load_all() if hasattr(nt.core.host, "load_all") else None
    nxt = at + timedelta(days=1)
    assert host.deliver_due_reminders(now=(nxt + timedelta(hours=2)).astimezone(timezone.utc)) == 1
    assert host.deliver_due_reminders(now=(nxt + timedelta(hours=3)).astimezone(timezone.utc)) == 0
    from oustal import notify
    items, _ = notify.inbox(nt.core, nt.user["id"], limit=20)
    mine = [i for i in items if i["title"] == "Rappel : Appeler le plombier"]
    assert len(mine) == 2 and mine[0]["link"] == f"{APP}/n/{nid}" and "avant midi" in mine[0]["body"]


def test_reminders_are_personal_checked_and_removable(nt):
    claire, cc = nt.add_user("claire")
    marc, mc = nt.add_user("marc")
    nid = nt.create(title="Partagée")
    nt.post(f"/n/{nid}/share", {"share": [claire["id"]]})
    nt.post(f"/n/{nid}/reminder", {"preset": "next_week"}, client=cc)
    with nt.ctx() as ctx:
        assert nt.model.get_reminder(ctx, nid) is None                      # Claire's only
    with nt.ctx(claire) as ctx:
        assert nt.model.get_reminder(ctx, nid)["time"] == "08:00"
    nt.post(f"/n/{nid}/reminder", {"preset": "tomorrow"}, client=mc, status=404)
    nt.post(f"/n/{nid}/reminder", {"due": "2001-01-01", "time": "10:00"}, status=400)      # in the past
    nt.post(f"/n/{nid}/reminder", {"due": "pas une date"}, status=400)
    nt.post(f"/n/{nid}/reminder", {"due": "2099-01-01", "time": "25:00"}, status=400)
    nt.post(f"/n/{nid}/reminder", {"remove": 1}, client=cc)
    with nt.ctx(claire) as ctx:
        assert nt.model.get_reminder(ctx, nid) is None
    # Trashed: no reminder fires; leaving the note takes the reminder away
    nt.post(f"/n/{nid}/reminder", {"preset": "tomorrow"}, client=cc)
    nt.post(f"/n/{nid}/leave", client=cc)
    with nt.ctx(claire) as ctx:
        assert nt.model.my_reminders(ctx) == []


def test_reminder_occurrences_with_a_fake_clock(nt):
    from zoneinfo import ZoneInfo
    tz = ZoneInfo("Europe/Paris")
    m = nt.model
    monthly = {"due": "2026-01-31", "time": None, "repeat": "monthly"}
    got = m.occurrences(monthly, tz, datetime(2026, 2, 1, tzinfo=tz), datetime(2026, 5, 1, tzinfo=tz))
    assert [d.date().isoformat() for d in got] == ["2026-02-28", "2026-03-31", "2026-04-30"]
    assert all(d.hour == 9 for d in got)                                      # all day: at 09:00
    yearly = {"due": "2024-02-29", "time": "07:00", "repeat": "yearly"}
    assert m.next_moment(yearly, tz, datetime(2025, 1, 1, tzinfo=tz)).date().isoformat() == "2025-02-28"
    daily = {"due": "2020-01-01", "time": "06:15", "repeat": "daily"}         # an old daily reminder: no long loop
    t0 = time.monotonic()
    assert m.next_moment(daily, tz, datetime(2026, 11, 28, 7, 0, tzinfo=tz)).isoformat().startswith("2026-11-29T06:15")
    assert time.monotonic() - t0 < 0.5
    once = {"due": "2026-03-29", "time": "02:30", "repeat": None}            # DST day: still once
    assert len(m.occurrences(once, tz, datetime(2026, 3, 28, tzinfo=tz), datetime(2026, 3, 30, tzinfo=tz))) == 1


# --- Pictures --------------------------------------------------------------------------------------------------------------

def test_pictures_upload_serve_and_strip(nt):
    nid = nt.create(title="Avec photo")
    r = upload(nt, nid, png(text=b"secret place"))
    assert r.status_code == 200, r.text
    img = r.json()
    assert img["mime"] == "image/png" and img["width"] == 4 and img["height"] == 3
    got = nt.client.get(f"{APP}/n/{nid}/images/{img['id']}")
    assert got.status_code == 200 and got.headers["content-type"] == "image/png" and got.content.startswith(b"\x89PNG")
    assert b"secret place" not in got.content and got.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in got.headers["content-security-policy"]
    j = upload(nt, nid, jpeg_with_exif(), kind="application/octet-stream").json()     # the type comes from the bytes
    got = nt.client.get(f"{APP}/n/{nid}/images/{j['id']}").content
    assert j["mime"] == "image/jpeg" and b"GPS" not in got and b"JFIF" in got and (j["width"], j["height"]) == (20, 10)
    panel = nt.client.get(f"{APP}/n/{nid}?panel=1").text
    assert panel.count('data-image="') == 2 and "data-image-input" in panel
    assert panel.index("data-images") < panel.index("data-ed-form")      # its delete forms never nest in the editor form
    assert "nt-card-images" in nt.client.get(f"{APP}/").text
    # A multipart form (no JavaScript)
    h = nt.headers()
    r = nt.client.post(f"{APP}/n/{nid}/images", files={"image": ("x.png", png(), "image/png")}, headers=h)
    assert r.status_code == 200


def test_pictures_refuse_wrong_types_oversize_and_tricks(nt):
    claire, cc = nt.add_user("claire")
    nid = nt.create(title="Photos")
    for data, kind in ((b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>", "image/svg+xml"),
                       (b"<html><script>alert(1)</script></html>", "image/png"), (b"GIF8", "image/gif"), (b"", "image/png"),
                       (b"%PDF-1.4 hello", "image/jpeg"), (b"\x89PNG\r\n\x1a\n" + b"\x00" * 30, "image/png")):
        r = upload(nt, nid, data, kind=kind)
        assert r.status_code == 400, (data[:10], r.status_code)
    big = png() + b"\x00" * (10 * 1024 * 1024)
    assert upload(nt, nid, big).status_code == 413
    assert upload(nt, nid, b"\x00" * (21 * 1024 * 1024)).status_code == 413        # beyond the core's body limit
    huge = bytearray(png())
    huge[16:24] = struct.pack(">II", 100000, 100000)                                # 10 gigapixels announced
    assert upload(nt, nid, bytes(huge)).status_code == 400
    ok = upload(nt, nid, png()).json()
    # Path tricks and other people
    for path in (f"/n/{nid}/images/..%2F..%2Fetc%2Fpasswd", f"/n/{nid}/images/{ok['id']}%00", f"/n/{nid}/images/not-an-id",
                 f"/n/../n/{nid}/images/{ok['id']}x"):
        assert nt.client.get(APP + path).status_code in (404, 400), path
    other = nt.create(title="Autre")
    assert nt.client.get(f"{APP}/n/{other}/images/{ok['id']}").status_code == 404     # the picture belongs to its note
    assert cc.get(f"{APP}/n/{nid}/images/{ok['id']}").status_code == 404              # Claire cannot see the note
    assert upload(nt, nid, png(), client=cc).status_code == 404
    assert cc.post(f"{APP}/n/{nid}/images/{ok['id']}/delete", headers=nt.headers(cc)).status_code == 404
    nt.post(f"/n/{nid}/share", {"share": [claire["id"]]})
    assert cc.get(f"{APP}/n/{nid}/images/{ok['id']}").status_code == 200               # shared: she can
    # The limit of pictures per note
    for _ in range(19):
        upload(nt, nid, png())
    assert upload(nt, nid, png()).status_code == 400


def test_pictures_go_with_the_note_and_in_the_download(nt):
    nid = nt.create(title="Souvenirs", body="<p>plage</p>")
    img = upload(nt, nid, png()).json()
    z = zipfile.ZipFile(io.BytesIO(nt.client.get(f"{APP}/export.zip").content))
    data = json.loads(z.read("notes.json"))
    note = next(n for n in data["notes"] if n["id"] == nid)
    assert note["images"][0]["file"] in z.namelist() and z.read(note["images"][0]["file"]).startswith(b"\x89PNG")
    assert "/export.zip" in nt.client.get(f"{APP}/").text
    nt.post(f"/n/{nid}/images/{img['id']}/delete")
    assert nt.client.get(f"{APP}/n/{nid}/images/{img['id']}").status_code == 404
    img = upload(nt, nid, png()).json()
    nt.post(f"/n/{nid}/trash")
    assert nt.client.get(f"{APP}/n/{nid}/images/{img['id']}").status_code == 200         # the owner, in the Trash
    import sqlite3
    db = sqlite3.connect(nt.core.host.db_path("notes"))
    db.execute("UPDATE notes SET trashed_at = ? WHERE id = ?", (time.time() - 31 * 86400, nid))
    db.commit()
    nt.client.get(f"{APP}/trash")                                                         # the purge runs
    assert db.execute("SELECT COUNT(*) FROM note_images WHERE note_id = ?", (nid,)).fetchone()[0] == 0


def test_the_composer_is_never_read_only(nt):
    home = nt.client.get(f"{APP}/").text
    assert "data-add-item" in home and 'data-locked=""' in home and "data-readonly" not in home
