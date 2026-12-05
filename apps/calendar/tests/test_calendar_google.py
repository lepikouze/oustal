"""Google Calendar against a faked Google (OAuth token endpoint + Calendar API v3 in memory, through an httpx
transport): the administrator's client settings, "Connect Google" (state checked), initial sync with pages, a series
with an edited and a cancelled occurrence, incremental sync with syncToken, 410 Gone → full resync, access token
refresh, local changes sent (insert, update with If-Match, one occurrence, delete), a conflict, a revoked token."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from oustal import notify

from cal_kit import APP, Cal

UTC = timezone.utc
PRIMARY = "louis@example.com"


class FakeGoogle:
    def __init__(self):
        self.seq = 0
        self.events = {}                 # id -> item
        self.changed = {}                # id -> seq of the last change
        self.valid = {"at-1"}
        self.refreshes = 0
        self.revoked = False
        self.expired_tokens = set()
        self.calls = []
        self.page_size = 2

    def touch(self, item):
        self.seq += 1
        item["etag"] = f'"e{self.seq}"'
        item["updated"] = (datetime.now(UTC) + timedelta(seconds=self.seq)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        self.events[item["id"]] = item
        self.changed[item["id"]] = self.seq
        return item

    def add(self, **item):
        item.setdefault("id", f"g{len(self.events) + 1}")
        item.setdefault("status", "confirmed")
        return self.touch(item)

    def handler(self, request: httpx.Request):
        url = request.url
        self.calls.append((request.method, url.path, dict(url.params)))
        if url.host == "oauth2.googleapis.com":
            form = parse_qs(request.content.decode())
            if form.get("grant_type") == ["authorization_code"]:
                if form.get("code") != ["good-code"]:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                return httpx.Response(200, json={"access_token": "at-1", "refresh_token": "rt-1", "expires_in": 3600})
            if self.revoked:
                return httpx.Response(400, json={"error": "invalid_grant"})
            self.refreshes += 1
            token = f"at-r{self.refreshes}"
            self.valid.add(token)
            return httpx.Response(200, json={"access_token": token, "expires_in": 3600})
        auth = request.headers.get("authorization", "")
        if auth.removeprefix("Bearer ") not in self.valid:
            return httpx.Response(401, json={"error": {"code": 401}})
        path = url.path.removeprefix("/calendar/v3")
        if path == "/users/me/calendarList":
            return httpx.Response(200, json={"items": [
                {"id": PRIMARY, "summary": PRIMARY, "primary": True, "accessRole": "owner", "backgroundColor": "#16a765"},
                {"id": "fr.french#holiday@group.v.calendar.google.com", "summary": "Jours fériés", "accessRole": "reader"}]})
        m = re.fullmatch(r"/calendars/([^/]+)/events(?:/([^/]+))?", path)
        if not m:
            return httpx.Response(404)
        eid = m.group(2) and httpx.URL("http://x/" + m.group(2)).path[1:]
        if request.method == "GET" and not eid:
            token = url.params.get("syncToken")
            if token and token in self.expired_tokens:
                return httpx.Response(410, json={"error": {"code": 410}})
            since = int(token) if token else 0
            ids = sorted(i for i, s in self.changed.items() if s > since)        # showDeleted=true: cancelled ones too
            start = int(url.params.get("pageToken") or 0)
            page = ids[start:start + self.page_size]
            body = {"items": [self.events[i] for i in page]}
            if start + self.page_size < len(ids):
                body["nextPageToken"] = str(start + self.page_size)
            else:
                body["nextSyncToken"] = str(self.seq)
            return httpx.Response(200, json=body)
        if request.method == "GET":
            return httpx.Response(200, json=self.events[eid]) if eid in self.events else httpx.Response(404)
        if request.method == "POST":
            body = json.loads(request.content)
            return httpx.Response(200, json=self.add(**body))
        if request.method == "PUT":
            body = json.loads(request.content)
            cur = self.events.get(eid)
            if cur is not None and request.headers.get("if-match") and request.headers["if-match"] != cur["etag"]:
                return httpx.Response(412, json={"error": {"code": 412}})
            if cur is None and "recurringEventId" not in body:
                return httpx.Response(404)
            item = {**(cur or {}), **body, "id": eid, "status": "confirmed"}
            return httpx.Response(200, json=self.touch(item))
        if request.method == "DELETE":
            cur = self.events.get(eid)
            if cur is None:
                return httpx.Response(404)
            self.touch({**cur, "status": "cancelled"})
            return httpx.Response(204)
        return httpx.Response(405)


@pytest.fixture
def g(tmp_path):
    c = Cal(tmp_path)
    fake = FakeGoogle()
    c.mod("google").TRANSPORT = httpx.MockTransport(fake.handler)
    c.fake = fake
    with c.core.db.tx() as conn:
        from oustal.db import set_setting
        set_setting(conn, "public_url", "https://home.example.org")
    yield c
    c.mod("google").TRANSPORT = None
    c.core.close()


def configure(g):
    r = g.client.post(APP + "/settings/google", data={"client_id": "cid.apps.googleusercontent.com", "client_secret": "s3cret"}, headers=g.headers())
    assert r.status_code == 200


def connect(g):
    configure(g)
    r = g.client.get(APP + "/google/connect", follow_redirects=False)
    assert r.status_code == 303
    target = urlparse(r.headers["location"])
    q = parse_qs(target.query)
    assert target.netloc == "accounts.google.com" and q["client_id"] == ["cid.apps.googleusercontent.com"]
    assert q["redirect_uri"] == ["https://home.example.org/apps/calendar/google/callback"] and q["access_type"] == ["offline"]
    r = g.client.get(APP + "/google/callback", params={"code": "good-code", "state": q["state"][0]}, follow_redirects=False)
    assert r.status_code == 303 and "notice=" in r.headers["location"], r.headers["location"]
    with g.ctx() as ctx:
        acc = ctx.db.execute("SELECT * FROM accounts").fetchone()
        cid = ctx.db.execute("SELECT id FROM calendars WHERE account_id = ?", (acc["id"],)).fetchone()["id"]
    return acc["id"], cid


def seed(fake):
    fake.add(id="single", summary="Dentiste", start={"dateTime": "2026-12-03T10:00:00+01:00", "timeZone": "Europe/Paris"},
             end={"dateTime": "2026-12-03T11:00:00+01:00", "timeZone": "Europe/Paris"}, location="Cabinet",
             reminders={"useDefault": False, "overrides": [{"method": "popup", "minutes": 30}]})
    fake.add(id="series", summary="Yoga", start={"dateTime": "2026-12-01T18:30:00+01:00", "timeZone": "Europe/Paris"},
             end={"dateTime": "2026-12-01T19:30:00+01:00", "timeZone": "Europe/Paris"}, recurrence=["RRULE:FREQ=WEEKLY;BYDAY=TU"])
    fake.add(id="series_20261208T173000Z", recurringEventId="series", summary="Yoga salle B",
             originalStartTime={"dateTime": "2026-12-08T18:30:00+01:00", "timeZone": "Europe/Paris"},
             start={"dateTime": "2026-12-08T19:00:00+01:00", "timeZone": "Europe/Paris"}, end={"dateTime": "2026-12-08T20:00:00+01:00", "timeZone": "Europe/Paris"})
    fake.add(id="series_20261215T173000Z", recurringEventId="series", status="cancelled",
             originalStartTime={"dateTime": "2026-12-15T18:30:00+01:00", "timeZone": "Europe/Paris"},
             start={"dateTime": "2026-12-15T18:30:00+01:00"}, end={"dateTime": "2026-12-15T19:30:00+01:00"})
    fake.add(id="allday", summary="Vacances", start={"date": "2026-12-21"}, end={"date": "2026-12-28"})


def occs(g, cid, a=(2026, 12, 1), b=(2027, 1, 1)):
    model = g.mod("model")
    with g.ctx() as ctx:
        tz = ctx.now().tzinfo
        return [(o["title"], o["start"].isoformat() if o["all_day"] else o["start"].astimezone(tz).strftime("%m-%d %H:%M"))
                for o in model.occurrences(ctx, g.local(*a), g.local(*b), calendar_ids={cid})]


def test_admin_settings_and_secret_sealed(g, tmp_path):
    lea, lc = g.add_user("lea")
    assert lc.post(APP + "/settings/google", data={"client_id": "x", "client_secret": "y"}, headers=g.headers(lc)).status_code == 403
    page = lc.get(APP + "/settings").text
    assert "Un administrateur doit" in page and "Code secret du client" not in page
    configure(g)
    page = g.client.get(APP + "/settings").text
    assert "https://home.example.org/apps/calendar/google/callback" in page and "cid.apps.googleusercontent.com" in page
    assert "s3cret" not in page
    raw = (g.core.config.data / "core.sqlite").read_bytes()
    assert b"s3cret" not in raw and b"cid.apps.googleusercontent.com" in raw
    assert 'href="/apps/calendar/google/connect"' in lc.get(APP + "/settings").text       # now everyone can connect


def test_connect_initial_sync_with_pages_and_a_series(g):
    seed(g.fake)
    aid, cid = connect(g)
    assert occs(g, cid) == [("Yoga", "12-01 18:30"), ("Dentiste", "12-03 10:00"), ("Yoga salle B", "12-08 19:00"),
                            ("Vacances", "2026-12-21"), ("Yoga", "12-22 18:30"), ("Yoga", "12-29 18:30")]
    lists = [c for c in g.fake.calls if c[0] == "GET" and c[1].endswith("/events")]
    assert len(lists) == 3 and all("syncToken" not in c[2] for c in lists)              # 5 items, pages of 2
    with g.ctx() as ctx:
        row = ctx.db.execute("SELECT sync_token FROM calendars WHERE id = ?", (cid,)).fetchone()
        rem = ctx.db.execute("SELECT reminders FROM events WHERE remote_href = 'single'").fetchone()
    assert row["sync_token"] == str(g.fake.seq) and json.loads(rem["reminders"]) == [30]
    # A wrong state never connects anything.
    r = g.client.get(APP + "/google/callback", params={"code": "good-code", "state": "forged"}, follow_redirects=False)
    assert "error=" in r.headers["location"]


def test_incremental_sync_and_410_gone(g):
    seed(g.fake)
    aid, cid = connect(g)
    g.fake.calls.clear()
    item = g.fake.events["single"]
    g.fake.touch({**item, "summary": "Dentiste (déplacé)", "start": {"dateTime": "2026-12-04T09:00:00+01:00", "timeZone": "Europe/Paris"},
                  "end": {"dateTime": "2026-12-04T10:00:00+01:00", "timeZone": "Europe/Paris"}})
    g.fake.touch({**g.fake.events["allday"], "status": "cancelled"})
    r = g.client.post(APP + f"/accounts/{aid}/sync", headers=g.headers()).json()
    assert r["sync"]["pulled"] == 1 and r["sync"]["deleted"] == 1
    lists = [c for c in g.fake.calls if c[1].endswith("/events")]
    assert lists and all("syncToken" in c[2] for c in lists)
    got = occs(g, cid)
    assert ("Dentiste (déplacé)", "12-04 09:00") in got and not any(t == "Vacances" for t, _ in got)
    # The sync token expired (410 Gone): everything is read again and what is no longer on Google goes.
    with g.ctx() as ctx:
        token = ctx.db.execute("SELECT sync_token FROM calendars WHERE id = ?", (cid,)).fetchone()["sync_token"]
    g.fake.expired_tokens.add(token)
    del g.fake.events["series"], g.fake.changed["series"]                          # gone without a trace
    g.fake.calls.clear()
    r = g.client.post(APP + f"/accounts/{aid}/sync", headers=g.headers()).json()
    assert not r["sync"]["error"]
    assert any("syncToken" not in c[2] for c in g.fake.calls if c[1].endswith("/events"))
    assert [t for t, _ in occs(g, cid)] == ["Dentiste (déplacé)"]


def test_access_token_refresh_and_revoked_token(g):
    seed(g.fake)
    aid, cid = connect(g)
    g.fake.valid = set()                                                        # the access token expired
    g.fake.touch({**g.fake.events["single"], "summary": "Après rafraîchissement"})
    r = g.client.post(APP + f"/accounts/{aid}/sync", headers=g.headers()).json()
    assert not r["sync"]["error"] and g.fake.refreshes == 1
    assert ("Après rafraîchissement", "12-03 10:00") in occs(g, cid)
    with g.ctx() as ctx:
        sealed = ctx.db.execute("SELECT secret FROM accounts WHERE id = ?", (aid,)).fetchone()["secret"]
        tokens = json.loads(ctx.unseal(sealed))
    assert tokens["access_token"] == "at-r1" and tokens["refresh_token"] == "rt-1" and "rt-1" not in sealed
    # The person revoked Oustal at Google: the account says so, nothing is deleted.
    g.fake.valid = set()
    g.fake.revoked = True
    r = g.client.post(APP + f"/accounts/{aid}/sync", headers=g.headers()).json()
    assert r["sync"].get("auth")
    with g.ctx() as ctx:
        assert ctx.db.execute("SELECT status FROM accounts WHERE id = ?", (aid,)).fetchone()["status"] == "auth"
    assert occs(g, cid)
    items, _ = notify.inbox(g.core, g.user["id"], limit=20)
    assert any(i["title"] == "La synchronisation de l'agenda échoue" for i in items)


def test_local_changes_are_sent_to_google(g):
    seed(g.fake)
    aid, cid = connect(g)
    h = g.headers()
    eid = g.create(title="Créé dans Oustal", calendar_id=str(cid), start_date="2026-12-05", start_time="15:00", end_date="2026-12-05",
                   end_time="16:00", location="Maison", **{"reminders[]": ["10"]})
    g.client.post(APP + f"/accounts/{aid}/sync", headers=h)
    mine = next(e for e in g.fake.events.values() if e.get("summary") == "Créé dans Oustal")
    assert mine["start"] == {"dateTime": "2026-12-05T15:00:00+01:00", "timeZone": "Europe/Paris"} and mine["location"] == "Maison"
    assert mine["reminders"] == {"useDefault": False, "overrides": [{"method": "popup", "minutes": 10}]}
    # Changed here: PUT with If-Match.
    g.fake.calls.clear()
    g.client.post(APP + f"/e/{eid}", data={"title": "Modifié dans Oustal", "start_date": "2026-12-05", "start_time": "17:00", "end_date": "2026-12-05",
                                           "end_time": "18:00"}, headers=h)
    g.client.post(APP + f"/accounts/{aid}/sync", headers=h)
    assert g.fake.events[mine["id"]]["summary"] == "Modifié dans Oustal"
    assert any(c[0] == "PUT" and c[1].endswith("/" + mine["id"]) for c in g.fake.calls)
    # One occurrence of the Google series moved here, another deleted.
    with g.ctx() as ctx:
        series = ctx.db.execute("SELECT id FROM events WHERE remote_href = 'series'").fetchone()["id"]
    g.client.post(APP + f"/e/{series}", data={"title": "Yoga en plein air", "start_date": "2026-12-22", "start_time": "10:00", "end_date": "2026-12-22",
                                              "end_time": "11:00", "scope": "this", "occ": "20261222T173000Z", "repeat": "keep"}, headers=h)
    g.client.post(APP + f"/e/{series}/delete", data={"scope": "this", "occ": "20261229T173000Z"}, headers=h)
    g.client.post(APP + f"/accounts/{aid}/sync", headers=h)
    inst = g.fake.events["series_20261222T173000Z"]
    assert inst["summary"] == "Yoga en plein air" and inst["recurringEventId"] == "series"
    assert inst["originalStartTime"]["dateTime"].startswith("2026-12-22T18:30:00")
    assert "EXDATE;TZID=Europe/Paris:20261229T183000" in g.fake.events["series"]["recurrence"]
    # Deleted here: deleted on Google.
    g.client.post(APP + f"/e/{eid}/delete", headers=h)
    g.client.post(APP + f"/accounts/{aid}/sync", headers=h)
    assert g.fake.events[mine["id"]]["status"] == "cancelled"
    # After all this, Google and Oustal agree.
    got = occs(g, cid)
    assert ("Yoga en plein air", "12-22 10:00") in got and not any(d == "12-29 18:30" for _t, d in got)


def test_conflict_with_google_most_recent_wins(g):
    g.hold_push()                                     # both sides change between two syncs
    seed(g.fake)
    aid, cid = connect(g)
    h = g.headers()
    with g.ctx() as ctx:
        eid = ctx.db.execute("SELECT id FROM events WHERE remote_href = 'single'").fetchone()["id"]
    g.client.post(APP + f"/e/{eid}", data={"title": "Changé ici", "start_date": "2026-12-03", "start_time": "10:00", "end_date": "2026-12-03",
                                           "end_time": "11:00"}, headers=h)
    item = g.fake.events["single"]
    g.fake.touch({**item, "summary": "Changé chez Google, plus tard"})
    g.fake.events["single"]["updated"] = (datetime.now(UTC) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    r = g.client.post(APP + f"/accounts/{aid}/sync", headers=h).json()
    assert r["sync"]["conflicts"] >= 1
    assert ("Changé chez Google, plus tard", "12-03 10:00") in occs(g, cid)
    assert g.fake.events["single"]["summary"] == "Changé chez Google, plus tard"
