"""Sharing calendars with other accounts (decision 12): free/busy, details, changes; a shared calendar for the family;
access checked on the server everywhere — pages, actions, search (app and palette), Today, recents, commands, AI
actions, the subscribe link — with an account it is not shared with (route sweep, like tasks and notes)."""
from __future__ import annotations

import re
from datetime import timedelta

from cal_kit import APP, cal  # noqa: F401


def setup_three(cal):
    lea, lc = cal.add_user("lea")
    theo, tc = cal.add_user("theo")
    h = cal.headers()
    with cal.ctx() as ctx:
        mine = cal.mod("model").ensure_default(ctx)
        today = ctx.now().date()
    d = (today + timedelta(days=1)).isoformat()
    private = cal.create(title="Secret cadeau", start_date=d, start_time="10:00", end_date=d, end_time="11:00", location="Boutique")
    work = cal.client.post(APP + "/c/new", data={"name": "Travail"}, headers=h).json()["id"]
    shared = cal.create(title="Revue budget", calendar_id=str(work), start_date=d, start_time="14:00", end_date=d, end_time="15:00",
                        repeat="daily")
    return lea, lc, theo, tc, mine, work, private, shared, d


def test_share_dialog_offers_the_other_accounts_and_notifies(cal):
    lea, lc, theo, tc, mine, work, private, shared, d = setup_three(cal)
    page = cal.client.get(APP + "/").text
    assert "@lea" in page and "@theo" in page and f'name="role_{lea["id"]}"' in page
    r = cal.client.post(APP + f"/c/{work}/share", data={f"role_{lea['id']}": "edit"}, headers=cal.headers())
    assert r.status_code == 200 and r.json()["members"][0]["role"] == "edit"
    from oustal import notify
    items, _ = notify.inbox(cal.core, lea["id"], limit=20)
    assert any("a partagé un agenda" in i["title"] for i in items)
    # Only the owner shares; someone else cannot share or change roles.
    assert lc.post(APP + f"/c/{work}/share", data={f"role_{theo['id']}": "edit"}, headers=cal.headers(lc)).status_code == 403
    # A share to an unknown account id is ignored.
    cal.client.post(APP + f"/c/{work}/share", data={f"role_{lea['id']}": "edit", "role_999": "edit"}, headers=cal.headers())
    with cal.ctx() as ctx:
        assert [m["id"] for m in cal.mod("model").members(ctx, work)] == [lea["id"]]


def test_roles_free_busy_details_changes(cal):
    lea, lc, theo, tc, mine, work, private, shared, d = setup_three(cal)
    h = cal.headers()
    cal.client.post(APP + f"/c/{mine}/share", data={f"role_{lea['id']}": "busy"}, headers=h)
    cal.client.post(APP + f"/c/{work}/share", data={f"role_{lea['id']}": "read"}, headers=h)
    week = lc.get(APP + f"/?view=week&d={d}").text
    assert "Secret cadeau" not in week and "Boutique" not in week and "Occupé" in week     # free/busy only: when, never what
    assert "Revue budget" in week and "agenda de tester" in week.lower()
    assert lc.get(APP + f"/e/{private}").status_code == 200 and "Secret" not in lc.get(APP + f"/e/{private}").text
    assert lc.get(APP + f"/e/{private}/edit").status_code == 403
    assert "Secret" not in lc.get(APP + "/search?q=secret").text
    # Details but no changes.
    lh = cal.headers(lc)
    assert lc.post(APP + f"/e/{shared}", data={"title": "x", "start_date": d, "start_time": "14:00"}, headers=lh).status_code == 403
    assert lc.post(APP + f"/e/{shared}/delete", headers=lh).status_code == 403
    assert lc.post(APP + "/events", data={"title": "intrus", "start_date": d, "calendar_id": str(work)}, headers=lh).status_code == 403
    # Make changes: she edits and adds; the owner sees who added it.
    cal.client.post(APP + f"/c/{work}/share", data={f"role_{lea['id']}": "edit"}, headers=h)
    assert lc.post(APP + f"/e/{shared}", data={"title": "Revue budget 2027", "start_date": d, "start_time": "14:00", "end_date": d,
                                              "end_time": "15:00", "scope": "all", "repeat": "keep"}, headers=lh).status_code == 200
    added = cal.create(client=lc, title="Ajouté par Léa", calendar_id=str(work), start_date=d)
    assert "Ajouté par Lea" in cal.client.get(APP + f"/e/{added}").text
    assert "Revue budget 2027" in cal.client.get(APP + f"/?view=week&d={d}").text
    # She cannot share, rename or delete it; she can leave it.
    assert lc.post(APP + f"/c/{work}", data={"name": "à moi"}, headers=lh).status_code == 403
    assert lc.post(APP + f"/c/{work}/leave", headers=lh).status_code == 200
    assert lc.get(APP + f"/e/{shared}").status_code == 404


def test_unshared_account_is_denied_everywhere(cal):
    lea, lc, theo, tc, mine, work, private, shared, d = setup_three(cal)
    cal.client.post(APP + f"/c/{work}/share", data={f"role_{lea['id']}": "edit"}, headers=cal.headers())
    th = cal.headers(tc)
    stamp = "x"
    for eid in (private, shared):
        for path in (f"/e/{eid}", f"/e/{eid}?panel=1", f"/e/{eid}/edit", f"/e/{eid}/edit?panel=1"):
            assert tc.get(APP + path).status_code == 404, path
        for action, data in (("", {"title": "volé", "start_date": d}), ("/delete", {}), ("/duplicate", {}),
                             ("/move", {"start_day": d})):
            r = tc.post(APP + f"/e/{eid}{action}", data=data, headers=th) if action != "/move" else \
                tc.post(APP + f"/e/{eid}{action}", json=data, headers=th)
            assert r.status_code == 404, (eid, action, r.status_code)
    for cid in (mine, work):
        for action, data in (("", {"name": "x"}), ("/share", {"role_1": "edit"}), ("/hidden", {"hidden": "1"}), ("/delete", {}), ("/leave", {})):
            assert tc.post(APP + f"/c/{cid}{action}", data=data, headers=th).status_code in (403, 404), (cid, action)
        assert tc.post(APP + "/events", data={"title": "intrus", "start_date": d, "calendar_id": str(cid)}, headers=th).status_code == 404
        assert tc.post(APP + "/quick", data={"text": "intrus demain 10h", "calendar_id": str(cid)}, headers=th).status_code == 404
    # Pages, search and the palette never show the others' events.
    for path in ("/", f"/?view=day&d={d}", f"/?view=week&d={d}", f"/?view=month&d={d}", f"/?view=schedule&d={d}", "/search?q=secret",
                 "/search?q=revue", "/settings"):
        body = tc.get(APP + path).text
        for word in ("Secret cadeau", "Revue budget", "Boutique", "Travail"):
            assert word not in body, (path, word)
    for q in ("secret", "revue"):
        found = tc.get("/api/palette", params={"q": q}).json()
        assert all(r.get("title") not in ("Secret cadeau", "Revue budget") for s in found["sections"] for r in s["rows"])
    today = tc.get("/api/today").json()
    assert "Secret" not in str(today) and "Revue" not in str(today)
    # AI actions answer as if nothing was there.
    for name, args in (("calendar__delete_event", {"id": private}), ("calendar__move_event", {"id": shared, "start": d}),
                       ("calendar__update_event", {"id": private, "title": "x"})):
        r = tc.post(f"/api/ai/tools/{name}", json=args, headers=th)
        assert r.status_code >= 400, (name, r.text)
    found = tc.post("/api/ai/tools/calendar__list_events", json={"start": d, "end": d}, headers=th).json()
    assert "Secret" not in str(found) and "Revue" not in str(found)
    # Léa (shared with) finds the shared event, never the private one.
    found = lc_search = lc.get("/api/palette", params={"q": "revue"}).json()
    assert any(r.get("title") == "Revue budget" for s in found["sections"] for r in s["rows"])
    assert lc.get(APP + f"/e/{private}").status_code == 404


def test_recents_are_rechecked_and_the_feed_only_has_what_one_may_read(cal):
    lea, lc, theo, tc, mine, work, private, shared, d = setup_three(cal)
    cal.client.post(APP + f"/c/{work}/share", data={f"role_{lea['id']}": "read"}, headers=cal.headers())
    lc.get(APP + f"/e/{shared}")
    assert any(r["title"] == "Revue budget" for r in lc.get("/api/today").json()["recents"])
    cal.client.post(APP + f"/c/{work}/share", data={}, headers=cal.headers())               # unshared
    assert all(r["title"] != "Revue budget" for r in lc.get("/api/today").json()["recents"])
    url = lc.post(APP + "/feed", headers=cal.headers(lc)).json()["url"]
    from fastapi.testclient import TestClient
    body = TestClient(cal.app).get(url[url.index("/apps/"):]).text
    assert "Secret" not in body and "Revue" not in body
