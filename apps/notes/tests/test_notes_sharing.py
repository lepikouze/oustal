"""Sharing a note with other accounts (decision 12) and access checked on the server everywhere: pages, actions,
search (in the app and the palette), Today, recents, palette commands, AI actions. A note someone cannot see answers
404, exactly like a missing one."""
from __future__ import annotations

import uuid

from notes_kit import APP, nt  # noqa: F401  (fixture)


def setup_three(nt):
    claire, cc = nt.add_user("claire")
    marc, mc = nt.add_user("marc")
    shared = nt.create(kind="list", title="Courses communes", items=["pommes", "poires"], pinned=True)
    nt.post(f"/n/{shared}/share", {"share": [claire["id"]]})
    private = nt.create(title="Secret cadeau", body="<p>un vélo</p>", pinned=True)
    return claire, cc, marc, mc, shared, private


def test_share_offers_the_other_accounts_and_notifies(nt):
    claire, cc = nt.add_user("claire")
    nt.add_user("marc")
    nid = nt.create(title="Vacances")
    panel = nt.client.get(f"{APP}/n/{nid}?panel=1").text
    assert "@claire" in panel and "@marc" in panel and "@tester" not in panel
    r = nt.post(f"/n/{nid}/share", {"share": [claire["id"], 999, "x"]})
    assert r["added"] == [claire["id"]] and r["message"] == "Partagée avec Claire"
    items, _ = __import__("oustal.notify", fromlist=["inbox"]).inbox(nt.core, claire["id"], limit=10)
    assert items and items[0]["title"] == "tester a partagé « Vacances » avec vous" and items[0]["link"] == f"{APP}/n/{nid}"
    # A second share does not notify twice; the owner sees "Shared with Claire".
    assert nt.post(f"/n/{nid}/share", {"share": [claire["id"]]})["added"] == []
    assert "Partagée avec Claire" in __import__("html").unescape(nt.client.get(f"{APP}/n/{nid}?panel=1").text)


def test_nobody_else_yet(nt):
    nid = nt.create(title="Seul")
    assert "Personne d'autre n'utilise cet Oustal pour l'instant." in __import__("html").unescape(nt.client.get(f"{APP}/n/{nid}?panel=1").text)


def test_member_sees_and_edits(nt):
    claire, cc, marc, mc, shared, private = setup_three(nt)
    page = cc.get(APP + "/").text
    assert "Courses communes" in page and "Secret cadeau" not in page
    panel = cc.get(f"{APP}/n/{shared}?panel=1").text
    assert "Note de tester" in panel and "Personnes sur cette note" in panel
    # Everyone on it edits: title, colour, items (no conflict between people on items).
    nt.post(f"/n/{shared}", {"title": "Courses de la semaine", "revision": 1}, client=cc)
    nt.post(f"/n/{shared}", {"color": "mint"}, client=cc)
    added = nt.post(f"/n/{shared}/items", {"text": "kiwis"}, client=cc)["id"]
    with nt.ctx() as ctx:
        n = nt.model.get_note(ctx, shared)
        rows = nt.model.ordered_items(ctx, shared)
    assert n["title"] == "Courses de la semaine" and n["color"] == "mint" and "kiwis" in [r["text"] for r in rows]
    nt.post(f"/n/{shared}/items/{rows[0]['id']}", {"checked": 1}, client=cc)
    # The owner's card shows that Claire made changes; opening the note clears it.
    assert "Claire a fait des changements" in nt.client.get(APP + "/").text
    nt.client.get(f"{APP}/n/{shared}?panel=1")
    assert "Claire a fait des changements" not in nt.client.get(APP + "/").text
    # A conflict between two people on the text: Claire saved from revision 2, the owner's tab is still on 1.
    stale = nt.client.post(f"{APP}/n/{shared}", json={"title": "Autre", "revision": 1}, headers=nt.headers())
    assert stale.status_code == 409 and "Claire a modifié cette note" in stale.json()["message"]
    # Pin, archive and labels are personal.
    nt.post(f"/n/{shared}/state", {"archived": 1}, client=cc)
    nt.post(f"/n/{shared}/labels", {"make": "Maison"}, client=cc)
    with nt.ctx() as ctx:
        n = nt.model.get_note(ctx, shared)
        assert n["pinned"] and not n["archived"] and nt.model.my_label_ids(ctx, shared) == []
    # Owner-only actions.
    nt.post(f"/n/{shared}/share", {"share": [marc["id"]]}, client=cc, status=403)
    nt.post(f"/n/{shared}/members/{claire['id']}/delete", client=cc, status=403)
    nt.post(f"/n/{shared}/restore", client=cc, status=403)
    nt.post(f"/n/{shared}/forever", client=cc, status=403)
    nt.post(f"/n/{shared}/leave", client=nt.client, status=403)              # the owner deletes instead
    # A member's copy is their own note.
    copy = nt.post(f"/n/{shared}/copy", client=cc)["id"]
    with nt.ctx(claire) as ctx:
        assert nt.model.get_note(ctx, copy)["is_owner"]
    # "Delete" by a member = leave; the owner keeps it.
    r = nt.post(f"/n/{shared}/trash", client=cc)
    assert r["left"] and r["message"] == "Retirée de vos notes"
    assert cc.get(f"{APP}/n/{shared}").status_code == 404
    assert nt.client.get(f"{APP}/n/{shared}").status_code == 200
    with nt.ctx(claire) as ctx:
        assert nt.model.my_label_ids(ctx, shared) == []


def test_owner_removes_or_trashes(nt):
    claire, cc, marc, mc, shared, private = setup_three(nt)
    cc.get(f"{APP}/n/{shared}?panel=1")
    assert any(r["title"] == "Courses communes" for r in cc.get("/api/today").json()["recents"])
    nt.post(f"/n/{shared}/members/{claire['id']}/delete")
    assert cc.get(f"{APP}/n/{shared}").status_code == 404
    assert all(r["title"] != "Courses communes" for r in cc.get("/api/today").json()["recents"])     # rechecked
    nt.post(f"/n/{shared}/share", {"share": [claire["id"]]})
    nt.post(f"/n/{shared}/trash")
    assert cc.get(f"{APP}/n/{shared}").status_code == 404                     # members lose it at once
    assert "Courses communes" not in cc.get(APP + "/trash").text.split('id="nt-board"')[1]


def test_unshared_account_is_denied_everywhere(nt):
    claire, cc, marc, mc, shared, private = setup_three(nt)
    with nt.ctx() as ctx:
        item = nt.model.ordered_items(ctx, shared)[0]["id"]
    nt.post(f"/n/{private}/trash")
    trashed = nt.create(title="Poubelle privée")
    nt.post(f"/n/{trashed}/trash")
    for nid in (shared, private, trashed, str(uuid.uuid4())):
        for path in ("", "?panel=1", "/card", "/items", "/to-tasks"):
            assert mc.get(f"{APP}/n/{nid}{path}").status_code == 404, (nid, path)
        for action, data in (("", {"title": "volé", "revision": 1}), ("", {"color": "coral"}), ("/kind", {"kind": "text"}),
                             ("/items", {"text": "intrus"}), ("/items/order", {"order": [[item, False]]}),
                             ("/items/bulk", {"op": "untick_all"}), (f"/items/{item}", {"checked": 1}),
                             (f"/items/{item}/delete", {}), ("/state", {"pinned": 1}), ("/labels", {"make": "x"}),
                             ("/share", {"share": [marc["id"]]}), (f"/members/{claire['id']}/delete", {}), ("/leave", {}),
                             ("/trash", {}), ("/restore", {}), ("/forever", {}), ("/copy", {}), ("/to-tasks", {"lines": ["x"]})):
            r = mc.post(f"{APP}/n/{nid}{action}", json=data, headers=nt.headers(mc))
            assert r.status_code == 404, (nid, action, r.status_code)
    # Bulk and order skip what Marc cannot see.
    assert nt.post("/bulk", {"op": "trash", "ids": [shared]}, client=mc)["count"] == 0
    assert nt.post("/bulk", {"op": "color", "color": "coral", "ids": [shared]}, client=mc)["count"] == 0
    nt.post("/order", {"ids": [shared, private]}, client=mc)
    with nt.ctx() as ctx:
        n = nt.model.get_note(ctx, shared)
        assert n["color"] == "default" and not n["trashed"]
    # Pages, search, filters, export never show the others' notes.
    for path in ("/", "/archive", "/trash", "/?q=pommes", "/?q=secret", "/?kind=list", "/?shared=1", "/export.json"):
        body = mc.get(APP + path).text.split('id="nt-board"')[-1]          # the search box echoes the query
        assert '"notes": []' in body if path.endswith(".json") else 'data-note="' not in body, path
        for word in ("Courses communes", "Secret cadeau", "poires", "vélo", "Poubelle privée"):
            assert word not in body, (path, word)
    # Someone else's label id is not a page.
    tag = nt.post(f"/n/{shared}/labels", {"make": "Maison"})["made"]["id"]
    assert mc.get(f"{APP}/label/{tag}").status_code == 404
    nt.post(f"/labels/{tag}", {"name": "pris"}, client=mc, status=404)
    nt.post(f"/labels/{tag}/delete", client=mc, status=404)
    # The palette, Today and recents.
    for q in ("pommes", "Courses", "secret", "vélo"):
        found = mc.get("/api/palette", params={"q": q}).json()
        assert all("Courses" not in str(r.get("title")) and "Secret" not in str(r.get("title"))
                   for s in found["sections"] for r in s["rows"]), q
    today = mc.get("/api/today").json()
    assert "Courses" not in str(today) and "Secret" not in str(today)
    # Claire sees the shared note in the palette and on Today, not the private one.
    found = cc.get("/api/palette", params={"q": "pommes"}).json()
    assert any(r.get("title") == "Courses communes" for s in found["sections"] for r in s["rows"])
    assert "Courses communes" not in str(cc.get("/api/today").json())          # pinning is personal
    nt.post(f"/n/{shared}/state", {"pinned": 1}, client=cc)
    ctoday = cc.get("/api/today").json()
    assert "Courses communes" in str(ctoday) and "Secret" not in str(ctoday)
    assert "Secret cadeau" not in str(cc.get("/api/palette", params={"q": "secret"}).json())


def test_ai_actions_respect_access(nt):
    claire, cc, marc, mc, shared, private = setup_three(nt)
    mh = nt.headers(mc)
    for name, args in (("notes__read_note", {"id": private}), ("notes__read_note", {"id": shared}),
                       ("notes__add_to_note", {"id": shared, "items": ["x"]}), ("notes__tick_items", {"id": shared, "items": ["pommes"]})):
        r = mc.post(f"/api/ai/tools/{name}", json=args, headers=mh)
        assert r.status_code >= 400, (name, r.text)
    found = mc.post("/api/ai/tools/notes__find_notes", json={"query": "pommes"}, headers=mh).json()
    assert "Courses" not in str(found)
    # Claire may read and change the shared one.
    ch = nt.headers(cc)
    r = cc.post("/api/ai/tools/notes__tick_items", json={"id": shared, "items": ["Pommes"]}, headers=ch)
    assert r.status_code == 200, r.text
    read = cc.post("/api/ai/tools/notes__read_note", json={"id": shared}, headers=ch).json()
    result = read.get("result", read)
    assert [i["ticked"] for i in result["items"]] == [True, False]
