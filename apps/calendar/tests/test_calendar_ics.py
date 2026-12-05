"""Read-only ICS subscriptions (a club, a school…): added from the settings, read every hour (conditional GET with the
ETag), replaced as published, never editable here; a broken address shows its error."""
from __future__ import annotations

import httpx

from cal_kit import APP, cal  # noqa: F401

FEED = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Club//EN\r\n"
        "BEGIN:VEVENT\r\nUID:match-1\r\nDTSTAMP:20261128T000000Z\r\nDTSTART;TZID=Europe/Paris:20261205T150000\r\n"
        "DTEND;TZID=Europe/Paris:20261205T170000\r\nSUMMARY:{title}\r\nLOCATION:Stade\r\nEND:VEVENT\r\n"
        "BEGIN:VEVENT\r\nUID:training\r\nDTSTAMP:20261128T000000Z\r\nDTSTART;VALUE=DATE:20261201\r\nDTEND;VALUE=DATE:20261202\r\n"
        "RRULE:FREQ=WEEKLY;COUNT=3\r\nSUMMARY:Entraînement\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")


def test_subscription_is_read_and_read_only(cal):
    state = {"title": "Match à domicile", "etag": '"v1"', "hits": [], "status": 200}

    def handler(request):
        state["hits"].append(request.headers.get("if-none-match"))
        if state["status"] != 200:
            return httpx.Response(state["status"])
        if request.headers.get("if-none-match") == state["etag"]:
            return httpx.Response(304)
        return httpx.Response(200, content=FEED.format(title=state["title"]).encode(), headers={"ETag": state["etag"]})
    sync = cal.mod("sync")
    sync.ICS_TRANSPORT = httpx.MockTransport(handler)
    try:
        h = cal.headers()
        r = cal.client.post(APP + "/subscriptions", data={"name": "Club de foot", "url": "webcal://club.example.org/cal.ics"}, headers=h)
        assert r.status_code == 200, r.text
        cid = r.json()["id"]
        page = cal.client.get(APP + "/?view=month&d=2026-12-01").text
        assert "Match à domicile" in page and page.count("Entraînement") >= 3 and "Club de foot" in page
        with cal.ctx() as ctx:
            eid = ctx.db.execute("SELECT id FROM events WHERE calendar_id = ? AND uid = 'match-1'", (cid,)).fetchone()["id"]
        assert cal.client.post(APP + f"/e/{eid}", data={"title": "x", "start_date": "2026-12-05"}, headers=h).status_code == 403
        assert cal.client.post(APP + "/events", data={"title": "x", "start_date": "2026-12-05", "calendar_id": str(cid)}, headers=h).status_code == 403
        assert 'value="' + str(cid) + '"' not in cal.client.get(APP + "/new").text.split('name="calendar_id"')[1].split("</select>")[0]
        # Unchanged: 304 with the ETag; changed: replaced.
        cal.client.post(APP + f"/subscriptions/{cid}/sync", headers=h)
        assert state["hits"][-1] == '"v1"'
        state.update(title="Match reporté", etag='"v2"')
        cal.client.post(APP + f"/subscriptions/{cid}/sync", headers=h)
        page = cal.client.get(APP + "/?view=month&d=2026-12-01").text
        assert "Match reporté" in page and "Match à domicile" not in page
        # A broken address: the error shows, nothing is lost.
        state["status"] = 500
        r = cal.client.post(APP + f"/subscriptions/{cid}/sync", headers=h)
        assert r.status_code == 400
        assert "500" in cal.client.get(APP + "/settings").text
        assert "Match reporté" in cal.client.get(APP + "/?view=month&d=2026-12-01").text
        # Bad scheme refused.
        assert cal.client.post(APP + "/subscriptions", data={"name": "x", "url": "file:///etc/passwd"}, headers=h).status_code == 400
    finally:
        sync.ICS_TRANSPORT = None
