"""Two-way CalDAV sync against a real CalDAV server (Radicale started in a temporary folder): discovery, choosing
calendars, creating / changing / deleting on both sides, repeating events with an edited occurrence, the conflict policy
(most recent change wins, a change beats a delete, ETag mismatch on write), a calendar deleted on the server, a refused
password, servers without sync tokens (ctag + ETags), an expired sync token, iCloud through the same code, and the
periodic job."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx

from oustal import notify

from cal_kit import APP, cal, pure, radicale  # noqa: F401
from oustal_sdk.testing import password_for

UTC = timezone.utc


def ics(uid, summary, start, end, extra="", last_modified=None, rrule=""):
    lm = f"LAST-MODIFIED:{last_modified.strftime('%Y%m%dT%H%M%SZ')}\r\n" if last_modified else ""
    rr = f"RRULE:{rrule}\r\n" if rrule else ""
    return (f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Test//EN\r\nBEGIN:VEVENT\r\nUID:{uid}\r\nDTSTAMP:20261128T000000Z\r\n"
            f"DTSTART:{start}\r\nDTEND:{end}\r\nSUMMARY:{summary}\r\n{lm}{rr}{extra}END:VEVENT\r\nEND:VCALENDAR\r\n").encode()


def connect(cal, radicale, name="Perso"):
    url = radicale.make_calendar(name)
    h = cal.headers()
    r = cal.client.post(APP + "/accounts/caldav", data={"kind": "caldav", "url": radicale.url, "username": "alice", "password": password_for("alice")}, headers=h)
    assert r.status_code == 200, r.text
    aid = r.json()["id"]
    assert name in [c["name"] for c in r.json()["calendars"]]
    r = cal.client.post(APP + f"/accounts/{aid}/calendars", data={"url[]": [url]}, headers=h)
    assert r.status_code == 200, r.text
    with cal.ctx() as ctx:
        cid = ctx.db.execute("SELECT id FROM calendars WHERE remote_url = ?", (url,)).fetchone()["id"]
    return aid, cid, url


def sync(cal, aid):
    r = cal.client.post(APP + f"/accounts/{aid}/sync", headers=cal.headers())
    return r.json()


def titles(cal, cid):
    with cal.ctx() as ctx:
        return sorted(r["title"] for r in ctx.db.execute("SELECT title FROM events WHERE calendar_id = ? AND deleted = 0 AND parent_id IS NULL", (cid,)))


def server_items(radicale, url):
    with radicale.client() as c:
        tags = c.etags(url)
        got = c.multiget(url, list(tags)) if tags else {}
    ical = pure("ical")
    out = {}
    for href, (etag, text) in got.items():
        for e in ical.parse(text):
            out[(e["master"] or {}).get("title")] = {"href": href, "etag": etag, "entry": e}
    return out


def test_two_way_create_edit_delete(cal, radicale):
    aid, cid, url = connect(cal, radicale)
    # Created on the server → appears here.
    with radicale.client() as c:
        c.put(url + "srv-1.ics", ics("srv-1", "Créé sur le serveur", "20261203T090000Z", "20261203T100000Z"), create=True)
    s = sync(cal, aid)
    assert s["sync"]["pulled"] == 1 and titles(cal, cid) == ["Créé sur le serveur"]
    page = cal.client.get(APP + "/?view=week&d=2026-12-03").text
    assert "Créé sur le serveur" in page
    # Created here → on the server at once (0.5.2: no sync needed), and a sync then has nothing left to send.
    eid = cal.create(title="Créé dans Oustal", calendar_id=str(cid), start_date="2026-12-04", start_time="14:00", end_date="2026-12-04",
                     end_time="15:00", location="Bureau", **{"reminders[]": ["10"]})
    items = server_items(radicale, url)
    assert "Créé dans Oustal" in items
    s = sync(cal, aid)
    assert s["sync"]["pushed"] == 0
    mine = items["Créé dans Oustal"]["entry"]["master"]
    assert mine["location"] == "Bureau" and mine["reminders"] == [10] and mine["start"] == datetime(2026, 12, 4, 13, 0, tzinfo=UTC)
    # Changed here → changed there.
    h = cal.headers()
    cal.client.post(APP + f"/e/{eid}", data={"title": "Modifié dans Oustal", "start_date": "2026-12-04", "start_time": "16:00", "end_date": "2026-12-04",
                                             "end_time": "17:00"}, headers=h)
    sync(cal, aid)
    items = server_items(radicale, url)
    assert "Modifié dans Oustal" in items and "Créé dans Oustal" not in items
    # Changed there → changed here.
    srv = items["Créé sur le serveur"]
    with radicale.client() as c:
        c.put(srv["href"], ics("srv-1", "Modifié sur le serveur", "20261203T100000Z", "20261203T110000Z"), srv["etag"])
    sync(cal, aid)
    assert titles(cal, cid) == ["Modifié dans Oustal", "Modifié sur le serveur"]
    # Deleted there → deleted here; deleted here → deleted there.
    with radicale.client() as c:
        c.delete(server_items(radicale, url)["Modifié sur le serveur"]["href"])
    sync(cal, aid)
    assert titles(cal, cid) == ["Modifié dans Oustal"]
    cal.client.post(APP + f"/e/{eid}/delete", headers=h)
    assert titles(cal, cid) == []                                          # hidden at once (a tombstone waits for the server)
    sync(cal, aid)
    assert server_items(radicale, url) == {}
    with cal.ctx() as ctx:
        assert ctx.db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0
    # The account page shows the last sync, no error.
    page = cal.client.get(APP + "/settings").text
    assert "Synchronisé" in page and "alice" in page


def test_repeating_event_with_an_edited_occurrence_both_ways(cal, radicale):
    aid, cid, url = connect(cal, radicale)
    h = cal.headers()
    eid = cal.create(title="Yoga", calendar_id=str(cid), start_date="2026-12-01", start_time="18:30", end_date="2026-12-01",
                     end_time="19:30", repeat="weekly")
    with cal.ctx() as ctx:
        stamp = cal.mod("recur").stamp_of(cal.local(2026, 12, 8, 18, 30), False)
        third = cal.mod("recur").stamp_of(cal.local(2026, 12, 15, 18, 30), False)
    cal.client.post(APP + f"/e/{eid}", data={"title": "Yoga salle B", "start_date": "2026-12-08", "start_time": "19:00", "end_date": "2026-12-08",
                                             "end_time": "20:00", "scope": "this", "occ": stamp, "repeat": "keep"}, headers=h)
    cal.client.post(APP + f"/e/{eid}/delete", data={"scope": "this", "occ": third}, headers=h)
    sync(cal, aid)
    entry = server_items(radicale, url)["Yoga"]["entry"]
    assert entry["master"]["rrule"] == "FREQ=WEEKLY;BYDAY=TU" and entry["master"]["exdates"] == [third]
    assert [(o["recurrence_id"], o["title"]) for o in entry["overrides"]] == [(stamp, "Yoga salle B")]
    # A server-side client moves another occurrence: it comes back as an override here.
    href = server_items(radicale, url)["Yoga"]["href"]
    with radicale.client() as c:
        etag, text = c.get(href)
        text = text.replace("END:VCALENDAR", "BEGIN:VEVENT\r\nUID:" + entry["uid"] + "\r\nDTSTAMP:20261128T000000Z\r\n"
                            "RECURRENCE-ID;TZID=Europe/Paris:20261222T183000\r\nDTSTART;TZID=Europe/Paris:20261222T200000\r\n"
                            "DTEND;TZID=Europe/Paris:20261222T210000\r\nSUMMARY:Yoga de Noël\r\nEND:VEVENT\r\nEND:VCALENDAR")
        c.put(href, text.encode(), etag)
    sync(cal, aid)
    model = cal.mod("model")
    with cal.ctx() as ctx:
        tz = ctx.now().tzinfo
        occs = model.occurrences(ctx, cal.local(2026, 12, 1), cal.local(2027, 1, 1), calendar_ids={cid})
    assert [(o["title"], o["start"].astimezone(tz).strftime("%d %H:%M")) for o in occs] == [
        ("Yoga", "01 18:30"), ("Yoga salle B", "08 19:00"), ("Yoga de Noël", "22 20:00"), ("Yoga", "29 18:30")]


def test_conflicts_most_recent_change_wins_and_a_change_beats_a_delete(cal, radicale):
    cal.hold_push()                                   # both sides change between two syncs
    aid, cid, url = connect(cal, radicale)
    h = cal.headers()
    eid = cal.create(title="Original", calendar_id=str(cid), start_date="2026-12-05")
    sync(cal, aid)
    srv = server_items(radicale, url)["Original"]
    # Both sides change: the server's change is more recent (LAST-MODIFIED in the future) → it wins.
    cal.client.post(APP + f"/e/{eid}", data={"title": "Ici (plus ancien)", "start_date": "2026-12-05", "start_time": "10:00"}, headers=h)
    future = datetime.now(UTC) + timedelta(hours=1)
    with cal.ctx() as ctx:
        uid = ctx.db.execute("SELECT uid FROM events WHERE id = ?", (eid,)).fetchone()["uid"]
    with radicale.client() as c:
        c.put(srv["href"], ics(uid, "Serveur (plus récent)", "20261205T080000Z", "20261205T090000Z", last_modified=future), srv["etag"])
    s = sync(cal, aid)
    assert s["sync"]["conflicts"] >= 1
    assert titles(cal, cid) == ["Serveur (plus récent)"] and list(server_items(radicale, url)) == ["Serveur (plus récent)"]
    # Both sides change: the local change is more recent (server LAST-MODIFIED an hour ago) → it wins, the server gets it.
    srv = server_items(radicale, url)["Serveur (plus récent)"]
    past = datetime.now(UTC) - timedelta(hours=1)
    with radicale.client() as c:
        c.put(srv["href"], ics(uid, "Serveur (plus ancien)", "20261205T080000Z", "20261205T090000Z", last_modified=past), srv["etag"])
    cal.client.post(APP + f"/e/{eid}", data={"title": "Ici (plus récent)", "start_date": "2026-12-05", "start_time": "11:00"}, headers=h)
    sync(cal, aid)
    assert titles(cal, cid) == ["Ici (plus récent)"] and list(server_items(radicale, url)) == ["Ici (plus récent)"]
    # Deleted on the server, changed here → the change wins: the event is sent again.
    with radicale.client() as c:
        c.delete(server_items(radicale, url)["Ici (plus récent)"]["href"])
    cal.client.post(APP + f"/e/{eid}", data={"title": "Gardé", "start_date": "2026-12-05", "start_time": "11:00"}, headers=h)
    sync(cal, aid)
    assert titles(cal, cid) == ["Gardé"] and list(server_items(radicale, url)) == ["Gardé"]
    # Deleted here, changed on the server → the change wins: the event comes back here.
    srv = server_items(radicale, url)["Gardé"]
    cal.client.post(APP + f"/e/{eid}/delete", headers=h)
    with radicale.client() as c:
        c.put(srv["href"], ics(uid, "Revenu", "20261205T100000Z", "20261205T110000Z"), srv["etag"])
    sync(cal, aid)
    assert titles(cal, cid) == ["Revenu"] and list(server_items(radicale, url)) == ["Revenu"]


def test_etag_mismatch_on_write_is_never_a_blind_overwrite(cal, radicale):
    cal.hold_push()
    aid, cid, url = connect(cal, radicale)
    h = cal.headers()
    eid = cal.create(title="Base", calendar_id=str(cid), start_date="2026-12-06")
    sync(cal, aid)
    srv = server_items(radicale, url)["Base"]
    with cal.ctx() as ctx:
        uid = ctx.db.execute("SELECT uid FROM events WHERE id = ?", (eid,)).fetchone()["uid"]
    # The server changes between our read and our write (a newer change there): the PUT gets 412 and the server wins.
    with radicale.client() as c:
        c.put(srv["href"], ics(uid, "Concurrent", "20261206T080000Z", "20261206T090000Z", last_modified=datetime.now(UTC) + timedelta(hours=1)), srv["etag"])
    cal.client.post(APP + f"/e/{eid}", data={"title": "Écrit ici", "start_date": "2026-12-06"}, headers=h)
    sync_mod = cal.mod("sync")
    app_client = lambda: cal.mod("caldav").Client(radicale.url, "alice", password_for("alice"))    # the app's own module (its errors)
    with cal.ctx() as ctx, app_client() as client:
        cal_row = dict(ctx.db.execute("SELECT * FROM calendars WHERE id = ?", (cid,)).fetchone())
        stats = {"conflicts": 0}
        sync_mod._push_caldav(ctx, client, cal_row, stats)          # push without pulling first: the race
    assert stats["conflicts"] == 1
    assert titles(cal, cid) == ["Concurrent"] and list(server_items(radicale, url)) == ["Concurrent"]
    # Same race, local change newer than the server's: written with the server's new ETag, nothing lost.
    srv = server_items(radicale, url)["Concurrent"]
    with radicale.client() as c:
        c.put(srv["href"], ics(uid, "Concurrent ancien", "20261206T080000Z", "20261206T090000Z", last_modified=datetime.now(UTC) - timedelta(hours=1)), srv["etag"])
    cal.client.post(APP + f"/e/{eid}", data={"title": "Écrit ici, plus récent", "start_date": "2026-12-06"}, headers=h)
    with cal.ctx() as ctx, app_client() as client:
        cal_row = dict(ctx.db.execute("SELECT * FROM calendars WHERE id = ?", (cid,)).fetchone())
        stats = {"conflicts": 0}
        sync_mod._push_caldav(ctx, client, cal_row, stats)
    assert stats["conflicts"] == 1 and list(server_items(radicale, url)) == ["Écrit ici, plus récent"]


def test_calendar_deleted_on_the_server_keeps_the_events_here(cal, radicale):
    aid, cid, url = connect(cal, radicale)
    cal.create(title="À garder", calendar_id=str(cid), start_date="2026-12-07")
    sync(cal, aid)
    httpx.request("DELETE", url, auth=("alice", password_for("alice")))
    sync(cal, aid)
    with cal.ctx() as ctx:
        row = ctx.db.execute("SELECT * FROM calendars WHERE id = ?", (cid,)).fetchone()
    assert row["kind"] == "local" and row["account_id"] is None and row["last_error"] == "gone"
    assert titles(cal, cid) == ["À garder"]
    items, _ = notify.inbox(cal.core, cal.user["id"], limit=20)
    assert any(i["title"] == "Agenda supprimé sur le serveur" for i in items)
    # Still usable as a local calendar.
    cal.create(title="Nouveau", calendar_id=str(cid), start_date="2026-12-08")
    assert titles(cal, cid) == ["Nouveau", "À garder"]


def test_refused_password_stops_the_account_and_says_so(cal, radicale):
    radicale.make_calendar("Perso")
    h = cal.headers()
    r = cal.client.post(APP + "/accounts/caldav", data={"kind": "caldav", "url": radicale.url, "username": "alice", "password": "wrong"}, headers=h)
    assert r.status_code == 400 and r.json()["error"] == "auth"
    with cal.ctx() as ctx:
        assert ctx.db.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0
    aid, cid, url = connect(cal, radicale, "Pro")
    cal.create(title="Avant", calendar_id=str(cid), start_date="2026-12-09")
    sync(cal, aid)
    r = cal.client.post(APP + f"/accounts/{aid}/password", data={"password": password_for("changed-elsewhere")}, headers=h)
    assert r.json()["sync"]["auth"]
    with cal.ctx() as ctx:
        acc = ctx.db.execute("SELECT status, last_error FROM accounts WHERE id = ?", (aid,)).fetchone()
    assert acc["status"] == "auth" and "refused" in acc["last_error"]
    assert titles(cal, cid) == ["Avant"]                                    # nothing deleted
    assert "Connexion refusée" in cal.client.get(APP + "/settings").text
    items, _ = notify.inbox(cal.core, cal.user["id"], limit=20)
    assert any(i["title"] == "La synchronisation de l'agenda échoue" for i in items)
    # Fixed → syncs again.
    r = cal.client.post(APP + f"/accounts/{aid}/password", data={"password": password_for("alice")}, headers=h)
    assert not r.json()["sync"].get("error")


def test_server_without_sync_tokens_uses_ctag_and_etags_and_an_expired_token_resyncs(cal, radicale, monkeypatch):
    aid, cid, url = connect(cal, radicale)
    dav = cal.mod("caldav")
    real = dav.Client.calendar_state
    monkeypatch.setattr(dav.Client, "calendar_state", lambda self, u: {**real(self, u), "sync_token": ""})
    with radicale.client() as c:
        c.put(url + "a.ics", ics("a", "Par ctag", "20261210T090000Z", "20261210T100000Z"), create=True)
    sync(cal, aid)
    assert titles(cal, cid) == ["Par ctag"]
    with cal.ctx() as ctx:
        ctag = ctx.db.execute("SELECT ctag FROM calendars WHERE id = ?", (cid,)).fetchone()["ctag"]
    assert ctag
    with radicale.client() as c:
        c.delete(url + "a.ics")
    sync(cal, aid)
    assert titles(cal, cid) == []
    monkeypatch.setattr(dav.Client, "calendar_state", real)
    with radicale.client() as c:
        c.put(url + "b.ics", ics("b", "Après jeton expiré", "20261211T090000Z", "20261211T100000Z"), create=True)
    with cal.ctx() as ctx, ctx.db:
        ctx.db.execute("UPDATE calendars SET sync_token = 'http://radicale.org/ns/sync/0000' WHERE id = ?", (cid,))
    sync(cal, aid)
    assert titles(cal, cid) == ["Après jeton expiré"]


def test_icloud_goes_through_the_same_caldav_code(cal, radicale, monkeypatch):
    radicale.make_calendar("Domicile")
    monkeypatch.setattr(cal.mod("sync"), "ICLOUD_URL", radicale.url)
    r = cal.client.post(APP + "/accounts/caldav", data={"kind": "icloud", "username": "alice", "password": password_for("alice")}, headers=cal.headers())
    assert r.status_code == 200, r.text
    with cal.ctx() as ctx:
        acc = ctx.db.execute("SELECT kind, name, url FROM accounts").fetchone()
    assert acc["kind"] == "icloud" and acc["name"].startswith("iCloud") and acc["url"] == radicale.url
    assert "iCloud" in cal.client.get(APP + "/settings").text


def test_the_periodic_job_syncs_every_account(cal, radicale):
    aid, cid, url = connect(cal, radicale)
    with radicale.client() as c:
        c.put(url + "j.ics", ics("j", "Par la tâche de fond", "20261212T090000Z", "20261212T100000Z"), create=True)
    with cal.bg() as ctx:
        cal.mod("sync").run_due(ctx, force=True)
    assert titles(cal, cid) == ["Par la tâche de fond"]
