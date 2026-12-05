"""Calendar 1.3.0: a change made here reaches the server at once (the ``sync`` job started in the background through
core API 1.7 ``ctx.run_job``), against the fake Google and against a real CalDAV server (Radicale); a failed immediate
push is retried by the next regular sync, not every minute; nothing is ever sent twice (a run in progress, "Sync now"
at the same time, a change made while it is being sent); changes made elsewhere are read every 5 minutes (Google) and
10 minutes (CalDAV, iCloud), subscriptions every hour (a fake clock); "last synced" is the last sync that worked."""
from __future__ import annotations

import sqlite3
import threading
import time

import httpx
import pytest

from cal_kit import APP, Cal, cal, radicale  # noqa: F401  (fixtures)
from test_calendar_caldav import connect as dav_connect
from test_calendar_caldav import server_items
from test_calendar_google import FakeGoogle, connect as google_connect


class GatedGoogle(FakeGoogle):
    """The fake Google, able to answer 500 to the next writes, or to hold a write until the test lets it go."""

    def __init__(self):
        super().__init__()
        self.fail_writes = 0
        self.gate = None                 # threading.Event: writes wait for it
        self.entered = threading.Event()

    def writes(self, method=None):
        return [c for c in self.calls if c[0] in ((method,) if method else ("POST", "PUT", "DELETE"))]

    def handler(self, request):
        if request.method in ("POST", "PUT", "DELETE") and request.url.host != "oauth2.googleapis.com":
            if self.fail_writes:
                self.fail_writes -= 1
                self.calls.append((request.method, request.url.path, {}))
                return httpx.Response(500, json={"error": {"code": 500}})
            if self.gate is not None:
                self.entered.set()
                assert self.gate.wait(20)
        return super().handler(request)


@pytest.fixture
def g(tmp_path):
    c = Cal(tmp_path)
    fake = GatedGoogle()
    c.mod("google").TRANSPORT = httpx.MockTransport(fake.handler)
    c.fake = fake
    with c.core.db.tx() as conn:
        from oustal.db import set_setting
        set_setting(conn, "public_url", "https://home.example.org")
    yield c
    c.mod("google").TRANSPORT = None
    c.core.close()


def mine(fake, title):
    return [e for e in fake.events.values() if e.get("summary") == title]


def dirty(c):
    with c.ctx() as ctx:
        return ctx.db.execute("SELECT COUNT(*) FROM events WHERE dirty = 1").fetchone()[0]


def account(c, aid):
    with c.ctx() as ctx:
        return dict(ctx.db.execute("SELECT * FROM accounts WHERE id = ?", (aid,)).fetchone())


def wait_job_idle(c, timeout=20):
    """The background ``sync`` job has finished (a condition, not a fixed delay)."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        state = c.core.host.job_state.get(("calendar", "sync"))
        if state is not None and not state["running"]:
            return
        time.sleep(0.02)
    raise AssertionError("the sync job is still running")


def test_google_changes_are_sent_at_once_without_a_sync(g):
    aid, cid = google_connect(g)
    h = g.headers()
    g.fake.calls.clear()
    # Created here: on Google straight away, with one insert.
    eid = g.create(title="Créé dans Oustal", calendar_id=str(cid), start_date="2026-12-05", start_time="15:00",
                   end_date="2026-12-05", end_time="16:00")
    got = mine(g.fake, "Créé dans Oustal")
    assert len(got) == 1 and len(g.fake.writes("POST")) == 1 and dirty(g) == 0
    gid = got[0]["id"]
    # Edited: a PUT at once.
    g.client.post(APP + f"/e/{eid}", data={"title": "Modifié", "start_date": "2026-12-05", "start_time": "15:00",
                                           "end_date": "2026-12-05", "end_time": "16:00"}, headers=h)
    assert g.fake.events[gid]["summary"] == "Modifié"
    # Moved (drag and drop): at once.
    r = g.client.post(APP + f"/e/{eid}/move", data={"start": "2026-12-06T09:00", "end": "2026-12-06T10:00"}, headers=h)
    assert r.status_code == 200, r.text
    assert g.fake.events[gid]["start"]["dateTime"].startswith("2026-12-06T09:00")
    # Deleted: at once.
    g.client.post(APP + f"/e/{eid}/delete", headers=h)
    assert g.fake.events[gid]["status"] == "cancelled" and dirty(g) == 0
    # One insert in all (no double push), and "Sync now" has nothing left to send.
    assert len(g.fake.writes("POST")) == 1
    r = g.client.post(APP + f"/accounts/{aid}/sync", headers=h).json()
    assert r["sync"]["pushed"] == 0 and len(g.fake.writes("POST")) == 1
    # An event of a local calendar does not start the sync.
    g.fake.calls.clear()
    g.create(title="Local seulement", start_date="2026-12-07")
    assert g.fake.calls == []


def test_caldav_changes_are_sent_at_once_without_a_sync(cal, radicale):
    aid, cid, url = dav_connect(cal, radicale)
    h = cal.headers()
    eid = cal.create(title="Créé dans Oustal", calendar_id=str(cid), start_date="2026-12-04", start_time="14:00",
                     end_date="2026-12-04", end_time="15:00")
    assert list(server_items(radicale, url)) == ["Créé dans Oustal"] and dirty(cal) == 0
    cal.client.post(APP + f"/e/{eid}", data={"title": "Modifié dans Oustal", "start_date": "2026-12-04", "start_time": "14:00",
                                             "end_date": "2026-12-04", "end_time": "15:00"}, headers=h)
    assert list(server_items(radicale, url)) == ["Modifié dans Oustal"]
    r = cal.client.post(APP + f"/e/{eid}/move", data={"start": "2026-12-04T16:00", "end": "2026-12-04T17:00"}, headers=h)
    assert r.status_code == 200
    srv = server_items(radicale, url)["Modifié dans Oustal"]["entry"]["master"]
    assert srv["start"].strftime("%H:%M") == "15:00"                                   # 16:00 in Paris, in UTC
    cal.client.post(APP + f"/e/{eid}/delete", headers=h)
    assert server_items(radicale, url) == {}
    with cal.ctx() as ctx:
        assert ctx.db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0        # the tombstone is gone too


def test_a_failed_immediate_push_is_retried_by_the_next_sync_not_every_minute(g, monkeypatch):
    aid, cid = google_connect(g)
    model, sync = g.mod("model"), g.mod("sync")
    clock = [time.time()]
    monkeypatch.setattr(model, "now_ts", lambda: clock[0])
    g.fake.fail_writes = 1
    g.create(title="Panne passagère", calendar_id=str(cid), start_date="2026-12-08", start_time="09:00",
             end_date="2026-12-08", end_time="10:00")
    assert mine(g.fake, "Panne passagère") == [] and dirty(g) == 1
    acc = account(g, aid)
    assert acc["status"] == "error" and "500" in acc["last_error"]
    ok_before = acc["last_sync"]
    page = g.client.get(APP + "/settings").text
    assert "La dernière synchronisation a échoué" in page and "data-last-ok" in page
    # One minute later the job runs again: the failed change waits for the regular sync (Google is not hammered).
    clock[0] += 60
    g.fake.calls.clear()
    with g.bg() as ctx:
        sync.run_due(ctx)
    assert g.fake.calls == [] and dirty(g) == 1
    # Five minutes after the attempt: the regular sync sends it.
    clock[0] += 4 * 60
    with g.bg() as ctx:
        sync.run_due(ctx)
    assert len(mine(g.fake, "Panne passagère")) == 1 and dirty(g) == 0
    acc = account(g, aid)
    assert acc["status"] == "ok" and acc["last_sync"] == clock[0] and acc["last_sync"] != ok_before


def test_nothing_is_sent_twice_while_a_push_is_in_flight(g):
    """In the background for real (the core's worker pool): the request returns while the push waits on Google; an
    edit meanwhile and "Sync now" meanwhile still give one insert, then the edit, and nothing left marked."""
    aid, cid = google_connect(g)
    h = g.headers()
    g.core.sync_notifications = False
    g.fake.gate = threading.Event()
    g.fake.calls.clear()
    started = time.monotonic()
    eid = g.create(title="Course", calendar_id=str(cid), start_date="2026-12-09", start_time="09:00",
                   end_date="2026-12-09", end_time="10:00")
    assert g.fake.entered.wait(10)                          # the push is waiting on Google…
    assert time.monotonic() - started < 10 and mine(g.fake, "Course") == []        # …and the request did not wait
    g.client.post(APP + f"/e/{eid}", data={"title": "Course à pied", "start_date": "2026-12-09", "start_time": "09:00",
                                           "end_date": "2026-12-09", "end_time": "10:00"}, headers=h)
    answers = []
    button = threading.Thread(target=lambda: answers.append(g.client.post(APP + f"/accounts/{aid}/sync", headers=h).json()))
    button.start()
    g.fake.gate.set()
    button.join(20)
    wait_job_idle(g)
    assert answers and not answers[0]["sync"]["error"]
    assert len(g.fake.writes("POST")) == 1                  # one insert, never two
    assert len(g.fake.writes("PUT")) == 1                   # then the edit made while it was being sent, once
    got = mine(g.fake, "Course à pied")
    assert len(got) == 1 and mine(g.fake, "Course") == [] and dirty(g) == 0


def test_pull_intervals_with_a_fake_clock(cal, monkeypatch):
    model, sync = cal.mod("model"), cal.mod("sync")
    assert (sync.JOB_EVERY_MINUTES, sync.GOOGLE_EVERY_MINUTES, sync.CALDAV_EVERY_MINUTES, sync.ICS_EVERY_MINUTES) == (1, 5, 10, 60)
    spec = cal.core.host.loaded["calendar"].spec
    assert [(j.name, j.every) for j in spec.jobs] == [("sync", 1)]
    clock = [1_800_000_000.0]
    monkeypatch.setattr(model, "now_ts", lambda: clock[0])
    db = sqlite3.connect(cal.core.host.db_path("calendar"))
    uid = cal.user["id"]
    for kind in ("google", "caldav", "icloud"):
        db.execute("INSERT INTO accounts(owner_id, kind, name, status, created_at) VALUES (?,?,?,?,?)", (uid, kind, kind, "ok", clock[0]))
    db.execute("INSERT INTO calendars(owner_id, name, color, kind, remote_url, read_only, position, created_at) VALUES (?,?,?,?,?,?,?,?)",
               (uid, "Fériés", "#3B7DD8", "ics", "https://example.org/f.ics", 1, 9, clock[0]))
    db.commit()
    names = {r[0]: r[1] for r in db.execute("SELECT id, kind FROM accounts")}
    ran = []

    def fake_account(ctx, aid):
        ran.append(names[aid])
        sync._set_status(ctx, sync.get_account(ctx, aid), "ok", "", model.now_ts())

    def fake_ics(ctx, row):
        ran.append("ics")
        with ctx.db:
            ctx.db.execute("UPDATE calendars SET last_sync = ? WHERE id = ?", (model.now_ts(), row["id"]))
    monkeypatch.setattr(sync, "sync_account", fake_account)
    monkeypatch.setattr(sync, "sync_ics", fake_ics)

    def tick(minutes):
        clock[0] += minutes * 60
        ran.clear()
        with cal.bg() as ctx:
            sync.run_due(ctx)
        return sorted(ran)
    assert tick(0) == ["caldav", "google", "icloud", "ics"]          # never synced: everything at once
    assert tick(1) == [] and tick(3) == []                            # 4 minutes
    assert tick(1) == ["google"]                                      # 5 minutes: Google
    assert tick(4) == []                                              # 9
    assert tick(1) == ["caldav", "google", "icloud"]                  # 10: Google again, CalDAV and iCloud
    for _ in range(9):
        tick(5)                                                       # 55 minutes
    assert tick(5) == ["caldav", "google", "icloud", "ics"]           # 60: the subscription too
    # A refused password waits 6 hours, even with a change to send.
    db.execute("UPDATE accounts SET status = 'auth' WHERE kind = 'caldav'")
    db.commit()
    assert "caldav" not in tick(10) and "caldav" not in tick(60 * 5)
    assert "caldav" in tick(60)


def test_a_change_since_the_last_attempt_is_due_at_once(cal, monkeypatch):
    model, sync = cal.mod("model"), cal.mod("sync")
    clock = [1_800_000_000.0]
    monkeypatch.setattr(model, "now_ts", lambda: clock[0])
    db = sqlite3.connect(cal.core.host.db_path("calendar"))
    db.execute("INSERT INTO accounts(owner_id, kind, name, status, last_attempt, created_at) VALUES (?,?,?,?,?,?)",
               (cal.user["id"], "caldav", "dav", "ok", clock[0], clock[0]))
    aid = db.execute("SELECT id FROM accounts").fetchone()[0]
    db.commit()
    with cal.ctx() as ctx:
        c = model.create_calendar(ctx, "Synchro", kind="caldav", account_id=aid, remote_url="https://dav.example.org/c/")
    sent = []
    monkeypatch.setattr(sync, "sync_account", lambda ctx, a: sent.append(a))
    clock[0] += 60
    with cal.ctx() as ctx:
        model.create_event(ctx, c["id"], {"title": "Nouveau", "start": cal.local(2026, 12, 10, 9), "end": cal.local(2026, 12, 10, 10)})
    assert sent == [aid]                                              # started by the change itself (ctx.run_job)
    with cal.bg() as ctx:
        row = ctx.db.execute("SELECT * FROM accounts WHERE id = ?", (aid,)).fetchone()
        assert sync.pending_push(ctx, row) and sync.account_due(ctx, row, clock[0])
        ctx.db.execute("UPDATE accounts SET last_attempt = ?", (clock[0] + 1,))
        ctx.db.commit()
        row = ctx.db.execute("SELECT * FROM accounts WHERE id = ?", (aid,)).fetchone()
        assert not sync.pending_push(ctx, row) and not sync.account_due(ctx, row, clock[0] + 2)


def test_the_settings_say_when_it_syncs(cal):
    page = cal.client.get(APP + "/settings").text
    assert "part aussitôt sur le serveur" in page and "toutes les 5 minutes (Google)" in page
    assert "toutes les 10 minutes (iCloud, CalDAV)" in page and "30 minutes" not in page
    assert "Synchroniser" in page


def test_the_side_panel_sync_button_syncs_that_calendar_for_its_owner_only(cal, radicale):
    aid, cid, url = dav_connect(cal, radicale)
    h = cal.headers()
    page = cal.client.get(APP + "/?view=week&d=2026-12-03").text
    assert f'action="/apps/calendar/c/{cid}/sync"' in page and "cliquer pour synchroniser" in page
    assert "Synchronisé (CalDAV) · il y a" in page or "Synchronisé (CalDAV) · à l&#39;instant" in page
    # Made on the server: the button brings it (with JavaScript: JSON and a message; without: back to the view).
    from test_calendar_caldav import ics
    with radicale.client() as c:
        c.put(url + "btn-1.ics", ics("btn-1", "Venu par le bouton", "20261203T090000Z", "20261203T100000Z"), create=True)
    r = cal.client.post(APP + f"/c/{cid}/sync", headers=h)
    assert r.status_code == 200 and r.json() == {"ok": True, "message": "Synchronisé"}
    assert "Venu par le bouton" in cal.client.get(APP + "/?view=week&d=2026-12-03").text
    token = h["X-CSRF-Token"]
    r = cal.client.post(APP + f"/c/{cid}/sync", data={"_csrf": token, "next": "/?view=week&d=2026-12-03"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == APP + "/?view=week&d=2026-12-03"
    assert cal.client.post(APP + f"/c/{cid}/sync", data={"next": "/"}, follow_redirects=False).status_code == 403   # no CSRF token
    # A failure says why.
    radicale.stop()
    r = cal.client.post(APP + f"/c/{cid}/sync", headers=h)
    assert r.status_code == 400 and r.json()["error"].startswith("La synchronisation a échoué")
    # Someone the calendar is shared with sees the badge, not the button, and cannot sync it.
    claire, cc = cal.add_user("claire")
    cal.client.post(APP + f"/c/{cid}/share", data={"share[]": [str(claire["id"])], f"role_{claire['id']}": "read"}, headers=h)
    other = cc.get(APP + "/?view=week&d=2026-12-03").text
    assert "Synchronisé (CalDAV)" in other and f"/c/{cid}/sync" not in other
    assert cc.post(APP + f"/c/{cid}/sync", headers=cal.headers(cc)).status_code in (403, 404)
    # A local calendar has no button.
    with cal.ctx() as ctx:
        local = cal.mod("model").default_calendar(ctx)["id"]
    assert cal.client.post(APP + f"/c/{local}/sync", headers=h).status_code == 403


def test_a_subscription_can_be_refreshed_from_the_side_panel(cal):
    sync = cal.mod("sync")
    body = [b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:a\r\nDTSTAMP:20261128T000000Z\r\nDTSTART;VALUE=DATE:20261225\r\n"
            b"SUMMARY:Noel\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"]
    sync.ICS_TRANSPORT = httpx.MockTransport(lambda request: httpx.Response(200, content=body[0]))
    try:
        r = cal.client.post(APP + "/subscriptions", data={"name": "Club", "url": "https://example.org/club.ics"}, headers=cal.headers())
        assert r.status_code == 200, r.text
        with cal.ctx() as ctx:
            cid = ctx.db.execute("SELECT id FROM calendars WHERE kind = 'ics'").fetchone()["id"]
        assert f"/c/{cid}/sync" in cal.client.get(APP + "/").text
        body[0] = body[0].replace(b"SUMMARY:Noel", b"SUMMARY:Noel au club")
        assert cal.client.post(APP + f"/c/{cid}/sync", headers=cal.headers()).json()["ok"] is True
        assert "Noel au club" in cal.client.get(APP + "/?view=month&d=2026-12-25").text
    finally:
        sync.ICS_TRANSPORT = None
