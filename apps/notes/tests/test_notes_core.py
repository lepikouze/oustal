"""Notes on the server: create (browser ids, replays), edit with autosave and the conflict check, the cleaned body,
list items (add after, indent, tick, delete, order, bulk), checkboxes on/off, pin / archive rules, order, labels (core
tags), trash / restore / delete forever / purge, copy, search, layout preference, export, schema."""
from __future__ import annotations

import time
import uuid

from notes_kit import APP, nt  # noqa: F401  (fixture)


def test_create_text_and_list(nt):
    nid = str(uuid.uuid4())
    r = nt.post("/notes", {"id": nid, "title": "Idée", "body": "<p>Un <b>truc</b></p><script>x()</script>", "color": "sand", "pinned": True})
    assert r["id"] == nid and r["body"] == "<p>Un <strong>truc</strong></p>" and r["color"] == "sand" and r["pinned"]
    # A replayed creation (same browser id) returns the same note, never a copy.
    assert nt.post("/notes", {"id": nid, "title": "autre"})["title"] == "Idée"
    lid = nt.create(kind="list", title="Courses", items=["lait", {"text": "bio", "indent": True}, "", {"text": "pain", "checked": True}])
    with nt.ctx() as ctx:
        rows = nt.model.ordered_items(ctx, lid)
    assert [(r["text"], bool(r["parent_id"]), bool(r["checked"])) for r in rows] == [("lait", False, False), ("bio", True, False), ("pain", False, True)]
    page = nt.client.get(APP + "/").text
    assert "Idée" in page and "Courses" in page and "x()" not in page
    # The form without JavaScript (title + plain text), and a bad colour.
    r = nt.client.post(APP + "/notes", data={"_csrf": nt.h.csrf(), "title": "Sans JS", "text": "ligne 1\nligne 2"}, follow_redirects=False)
    assert r.status_code == 303
    assert "ligne 2" in nt.client.get(APP + "/").text
    nt.post("/notes", {"title": "x", "color": "fluo"}, status=400)
    nt.post("/notes", {"id": "../../etc", "title": "x"}, status=400)


def test_autosave_and_conflict(nt):
    nid = nt.create(title="Plan", body="<p>v1</p>")
    r = nt.post(f"/n/{nid}", {"title": "Plan B", "revision": 1})
    assert r["revision"] == 2 and r["title"] == "Plan B"
    r = nt.post(f"/n/{nid}", {"body": "<p>v2 <a href='javascript:alert(1)'>x</a></p>", "revision": 2})
    assert r["revision"] == 3 and "javascript" not in r["body"]
    # Someone (another tab, another member) saved meanwhile: an edit from revision 2 is refused with the current note.
    stale = nt.client.post(f"{APP}/n/{nid}", json={"body": "<p>mine</p>", "revision": 2}, headers=nt.headers())
    assert stale.status_code == 409 and stale.json()["error"] == "stale" and stale.json()["body"] == "<p>v2 x</p>"
    assert stale.json()["revision"] == 3
    # Keeping my version: send again from the current revision.
    assert nt.post(f"/n/{nid}", {"body": "<p>mine</p>", "revision": 3})["body"] == "<p>mine</p>"
    # Colour changes never conflict and do not move the revision.
    rev = nt.post(f"/n/{nid}", {"color": "mint", "revision": 1})["revision"]
    assert rev == 4
    # Same text again: no new revision.
    assert nt.post(f"/n/{nid}", {"body": "<p>mine</p>", "revision": 4})["revision"] == 4
    # Too long.
    nt.post(f"/n/{nid}", {"body": "<p>" + "x" * 20001 + "</p>", "revision": 4}, status=413)
    # A list has no text.
    lid = nt.create(kind="list", items=["a"])
    nt.post(f"/n/{lid}", {"body": "<p>x</p>"}, status=400)


def test_items(nt):
    lid = nt.create(kind="list", title="L", items=["a", "c"])
    with nt.ctx() as ctx:
        a, c = nt.model.ordered_items(ctx, lid)
    b = str(uuid.uuid4())
    nt.post(f"/n/{lid}/items", {"id": b, "text": "b", "after": a["id"]})
    nt.post(f"/n/{lid}/items", {"id": b, "text": "b again"})                    # a replayed add
    sub = nt.post(f"/n/{lid}/items", {"text": "b1", "after": b, "parent_id": b})["id"]
    with nt.ctx() as ctx:
        assert [r["text"] for r in nt.model.ordered_items(ctx, lid)] == ["a", "b", "b1", "c"]
    # Indent c under b (after b1), then out again; one level only.
    nt.post(f"/n/{lid}/items/{c['id']}", {"indent": 1})
    nt.post(f"/n/{lid}/items/{b}", {"indent": 1}, status=400)                  # b has sub-items
    with nt.ctx() as ctx:
        rows = nt.model.ordered_items(ctx, lid)
    assert [(r["text"], r["parent_id"] == b) for r in rows] == [("a", False), ("b", False), ("b1", True), ("c", True)]
    nt.post(f"/n/{lid}/items/{c['id']}", {"indent": 0})
    # Tick, untick, text.
    assert nt.post(f"/n/{lid}/items/{a['id']}", {"checked": 1})["checked"] is True
    assert nt.post(f"/n/{lid}/items/{a['id']}", {"toggle": 1})["checked"] is False
    nt.post(f"/n/{lid}/items/{a['id']}", {"text": "a!"})
    # Delete a parent: its sub-items move up.
    nt.post(f"/n/{lid}/items/{b}/delete")
    with nt.ctx() as ctx:
        rows = nt.model.ordered_items(ctx, lid)
    assert [(r["text"], r["parent_id"]) for r in rows] == [("a!", None), ("b1", None), ("c", None)]
    # Order from drag and drop: [id, is_sub].
    ids = {r["text"]: r["id"] for r in rows}
    nt.post(f"/n/{lid}/items/order", {"order": [[ids["c"], False], [ids["a!"], True], [ids["b1"], False]]})
    with nt.ctx() as ctx:
        rows = nt.model.ordered_items(ctx, lid)
    assert [(r["text"], r["parent_id"] == ids["c"]) for r in rows] == [("c", False), ("a!", True), ("b1", False)]
    # Bulk: sort A–Z (sub-items stay under their parent), untick all, delete ticked.
    nt.post(f"/n/{lid}/items/bulk", {"op": "sort"})
    with nt.ctx() as ctx:
        assert [r["text"] for r in nt.model.ordered_items(ctx, lid)] == ["b1", "c", "a!"]
    for i in (ids["c"], ids["b1"]):
        nt.post(f"/n/{lid}/items/{i}", {"checked": 1})
    assert nt.post(f"/n/{lid}/items/bulk", {"op": "untick_all"})["count"] == 2
    nt.post(f"/n/{lid}/items/{ids['b1']}", {"checked": 1})
    assert nt.post(f"/n/{lid}/items/bulk", {"op": "delete_ticked"})["count"] == 1
    nt.post(f"/n/{lid}/items/bulk", {"op": "nope"}, status=400)
    # The items fragment and the editor show the ticked section.
    nt.post(f"/n/{lid}/items/{ids['c']}", {"checked": 1})
    frag = nt.client.get(f"{APP}/n/{lid}/items").text
    assert "2 éléments cochés" in frag
    # An item id of another note is not found here.
    other = nt.create(kind="list", items=["z"])
    with nt.ctx() as ctx:
        z = nt.model.ordered_items(ctx, other)[0]["id"]
    nt.post(f"/n/{lid}/items/{z}", {"text": "volé"}, status=404)
    nt.post(f"/n/{lid}/items", {"id": z, "text": "x"}, status=400)
    # Items on a text note are refused.
    tid = nt.create(title="t")
    nt.post(f"/n/{tid}/items", {"text": "x"}, status=400)


def test_checkboxes_on_and_off(nt):
    nid = nt.create(title="T", body="<p>lait</p><p><br></p><p>pain</p>")
    nt.post(f"/n/{nid}/kind", {"kind": "list"})
    with nt.ctx() as ctx:
        n = nt.model.get_note(ctx, nid)
        rows = nt.model.ordered_items(ctx, nid)
    assert n["kind"] == "list" and n["body_text"] == "" and [r["text"] for r in rows] == ["lait", "pain"]
    nt.post(f"/n/{nid}/items", {"text": "œufs", "parent_id": rows[1]["id"]})
    nt.post(f"/n/{nid}/items/{rows[0]['id']}", {"checked": 1})
    nt.post(f"/n/{nid}/kind", {"kind": "text"})
    with nt.ctx() as ctx:
        n = nt.model.get_note(ctx, nid)
    assert n["kind"] == "text" and n["body_text"] == "lait\npain\n  œufs"          # nothing lost, ticked included


def test_pin_archive_rules_and_order(nt):
    a, b, c = (nt.create(title=x) for x in ("A", "B", "C"))
    nt.post(f"/n/{a}/state", {"pinned": 1})
    r = nt.post(f"/n/{a}/state", {"archived": 1})
    assert r["before"] == {"pinned": True, "archived": False}
    with nt.ctx() as ctx:
        n = nt.model.get_note(ctx, a)
    assert n["archived"] and not n["pinned"]                                     # archiving unpins
    nt.post(f"/n/{a}/state", {"pinned": 1})
    with nt.ctx() as ctx:
        n = nt.model.get_note(ctx, a)
    assert n["pinned"] and not n["archived"]                                     # pinning brings it back
    # Undo of an archive puts the pin back.
    nt.post(f"/n/{a}/state", {"archived": 1})
    nt.post(f"/n/{a}/state", {"archived": 0, "pinned": 1})
    with nt.ctx() as ctx:
        home = [x["title"] for x in nt.model.notes(ctx, "home")]
    assert home == ["A", "C", "B"]                                               # pinned first, then newest first
    nt.post("/order", {"ids": [b, c]})
    with nt.ctx() as ctx:
        assert [x["title"] for x in nt.model.notes(ctx, "home")] == ["A", "B", "C"]
    page = nt.client.get(APP + "/").text
    assert "Épinglées" in page and "Autres" in page
    nt.post(f"/n/{b}/state", {"archived": 1})
    assert ">B<" in nt.client.get(APP + "/archive").text and ">B<" not in nt.client.get(APP + "/").text.split('id="nt-board"')[1]


def test_labels_are_core_tags(nt):
    nid = nt.create(title="Note")
    r = nt.post(f"/n/{nid}/labels", {"make": "#Maison"})
    assert r["made"]["name"] == "Maison" and [x["name"] for x in r["labels"]] == ["Maison"]
    with nt.ctx() as ctx:
        tags = ctx.tags()
    assert [t.name for t in tags] == ["Maison"]
    tag = tags[0].id
    page = nt.client.get(APP + "/").text
    assert f'/label/{tag}"' in page and "Maison" in page
    assert ">Note<" in nt.client.get(f"{APP}/label/{tag}").text
    assert nt.client.get(f"{APP}/label/999999").status_code == 404
    # The same name is the same tag (case-insensitive); rename and recolour show everywhere.
    assert nt.post("/labels", {"name": "maison"})["id"] == tag
    assert nt.post(f"/labels/{tag}", {"name": "Foyer", "color": "5"})["tone"] == 5
    assert "Foyer" in nt.client.get(APP + "/").text
    other = nt.post("/labels", {"name": "Travail"})["id"]
    r = nt.client.post(f"{APP}/labels/{other}", json={"name": "foyer"}, headers=nt.headers())
    assert r.status_code == 400 and "déjà ce nom" in r.json()["message"]
    # Unknown or foreign tag ids are ignored on a note.
    assert nt.post(f"/n/{nid}/labels", {"labels": [tag, other, 424242]})["labels"][1]["name"] == "Travail"
    assert len(nt.post(f"/n/{nid}/labels", {"labels": [424242]})["labels"]) == 0
    nt.post(f"/n/{nid}/labels", {"labels": [tag]})
    # Search finds a note by its label name; deleting the label removes it from the notes.
    with nt.ctx() as ctx:
        assert [n["id"] for n in nt.model.search(ctx, "foyer")] == [nid]
    nt.post(f"/labels/{tag}/delete")
    with nt.ctx() as ctx:
        assert nt.model.my_label_ids(ctx, nid) == [] and [t.name for t in ctx.tags()] == ["Travail"]
    # A new note made on a label page carries the label.
    lab = nt.post("/labels", {"name": "Jardin"})["id"]
    n2 = nt.create(title="Tomates", label=lab)
    with nt.ctx() as ctx:
        assert nt.model.my_label_ids(ctx, n2) == [lab]


def test_trash_restore_forever_and_purge(nt):
    nid = nt.create(title="Vieux")
    assert nt.post(f"/n/{nid}/trash")["message"] == "Note mise à la corbeille"
    assert ">Vieux<" in nt.client.get(APP + "/trash").text and ">Vieux<" not in nt.client.get(APP + "/").text
    # Read-only in the Trash.
    nt.post(f"/n/{nid}", {"title": "x"}, status=403)
    nt.post(f"/n/{nid}/state", {"pinned": 1}, status=403)
    assert "Cette note est dans la corbeille." in nt.client.get(f"{APP}/n/{nid}?panel=1").text
    nt.post(f"/n/{nid}/restore")
    with nt.ctx() as ctx:
        assert [n["title"] for n in nt.model.notes(ctx, "home")][0] == "Vieux"   # back at the top
    nt.post(f"/n/{nid}/forever", status=403)                                     # only from the trash
    nt.post(f"/n/{nid}/trash")
    nt.post(f"/n/{nid}/forever")
    assert nt.client.get(f"{APP}/n/{nid}").status_code == 404
    # Empty trash, and the 30-day purge done before each list.
    a, b = nt.create(title="a"), nt.create(title="b")
    nt.post(f"/n/{a}/trash"); nt.post(f"/n/{b}/trash")
    with nt.ctx() as ctx:
        with ctx.db:
            ctx.db.execute("UPDATE notes SET trashed_at = ? WHERE id = ?", (time.time() - 31 * 86400, a))
    nt.client.get(APP + "/trash")
    with nt.ctx() as ctx:
        assert [n["id"] for n in nt.model.notes(ctx, "trash")] == [b]
    assert nt.post("/trash/empty")["count"] == 1
    assert "Aucune note dans la corbeille" in nt.client.get(APP + "/trash").text


def test_copy_bulk_search_view_export(nt):
    lid = nt.create(kind="list", title="Courses", color="mint", items=["lait", {"text": "entier", "indent": True}])
    nt.post(f"/n/{lid}/labels", {"make": "Maison"})
    cid = nt.post(f"/n/{lid}/copy")["id"]
    with nt.ctx() as ctx:
        c = nt.model.get_note(ctx, cid)
        assert c["title"] == "Courses" and c["color"] == "mint" and len(nt.model.my_label_ids(ctx, cid)) == 1
        assert [(r["text"], bool(r["parent_id"])) for r in nt.model.ordered_items(ctx, cid)] == [("lait", False), ("entier", True)]
    t = nt.create(title="Wifi", body="<p>Le code du routeur est 1234</p>")
    # Keyword search: every word, accents ignored, in titles, text and items.
    with nt.ctx() as ctx:
        assert [n["id"] for n in nt.model.search(ctx, "routeur CODE")] == [t]
        assert {n["id"] for n in nt.model.search(ctx, "LAIT")} == {lid, cid}
        assert nt.model.search(ctx, "routeur lait") == []
    page = nt.client.get(APP + "/?q=routeur").text
    assert "Recherche" in page and ">Wifi<" in page and ">Courses<" not in page
    assert "Rien ne correspond à « zzz »" in nt.client.get(APP + "/?q=zzz").text
    assert ">Courses<" in nt.client.get(APP + "/?kind=list").text and ">Wifi<" not in nt.client.get(APP + "/?kind=list").text
    assert ">Courses<" in nt.client.get(APP + "/?color=mint").text
    # Selection bar actions.
    assert nt.post("/bulk", {"op": "archive", "ids": [lid, cid, "nope"]})["count"] == 2
    assert nt.post("/bulk", {"op": "color", "color": "fog", "ids": [t]})["count"] == 1
    assert nt.post("/bulk", {"op": "trash", "ids": [t]})["count"] == 1
    assert nt.post("/bulk", {"op": "restore", "ids": [t]})["count"] == 1
    # Grid / list, per person.
    nt.post("/view", {"view": "list"})
    assert 'class="nt-board is-list"' in nt.client.get(APP + "/").text
    nt.post("/view", {"view": "tiles"}, status=400)
    data = nt.client.get(APP + "/export.json").json()
    assert {n["title"] for n in data["notes"]} == {"Courses", "Wifi"} and len(data["notes"]) == 3


def test_note_page_dialog_and_card(nt):
    nid = nt.create(title="Page", body="<p>texte</p>")
    page = nt.client.get(f"{APP}/n/{nid}").text
    assert "data-open-on-load" in page and "<dialog id=\"nt-note\"" in page and "texte" in page
    assert 'data-editor data-mode="note"' in nt.client.get(f"{APP}/n/{nid}?panel=1").text
    assert "nt-card" in nt.client.get(f"{APP}/n/{nid}/card").text
    assert nt.client.get(f"{APP}/n/{uuid.uuid4()}").status_code == 404
    assert nt.client.get(f"{APP}/n/not-an-id").status_code == 404
    # Without JavaScript: the editor form posts plain text.
    r = nt.client.post(f"{APP}/n/{nid}", data={"_csrf": nt.h.csrf(), "title": "Page 2", "text": "a\nb", "revision": "1"}, follow_redirects=False)
    assert r.status_code == 303
    with nt.ctx() as ctx:
        assert nt.model.get_note(ctx, nid)["body_text"] == "a\nb"


def test_schema(nt):
    import sqlite3
    db = sqlite3.connect(nt.core.host.db_path("notes"))
    assert db.execute("PRAGMA user_version").fetchone()[0] == 2
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"notes", "note_items", "note_members", "note_user_state", "note_labels", "prefs"} <= tables
