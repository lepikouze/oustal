"""Notes 1.4.0: ``set_items``, the public action through which another app keeps one checklist up to date (Meals'
shopping list): items replaced in order, ticks kept on the words that stay, refused to a read-only member."""
from __future__ import annotations

import pytest

from notes_kit import nt  # noqa: F401  (fixture)


def run(nt, name, args, user=None):
    return nt.core.host.run_ai_action(user or nt.user, "notes__" + name, args)


def test_set_items_replaces_and_keeps_ticks(nt):
    nid = nt.create(kind="list", title="Courses", items=["2 poireaux", "pain", "6 œufs"])
    run(nt, "tick_items", {"id": nid, "items": ["2 poireaux"]})
    with nt.ctx() as ctx:
        ids = {i["text"]: i["id"] for i in nt.model.ordered_items(ctx, nid)}
    got = run(nt, "set_items", {"id": nid, "items": ["1 citron", "2 Poireaux", "6 œufs", "400 g de farine"],
                                "title": "Courses du mardi"})
    assert got == {"id": nid, "kept": 2, "added": 2, "removed": 1}
    note = run(nt, "read_note", {"id": nid})
    assert note["title"] == "Courses du mardi"
    assert [(i["text"], i["ticked"]) for i in note["items"]] == [("1 citron", False), ("2 Poireaux", True), ("6 œufs", False),
                                                                ("400 g de farine", False)]
    with nt.ctx() as ctx:
        after = {i["text"]: i["id"] for i in nt.model.ordered_items(ctx, nid)}
    assert after["6 œufs"] == ids["6 œufs"] and after["2 Poireaux"] == ids["2 poireaux"]        # same items, same ids


def test_set_items_refusals(nt):
    text = nt.create(title="Pas une liste", text="bonjour")
    with pytest.raises(ValueError):
        run(nt, "set_items", {"id": text, "items": ["a"]})
    with pytest.raises(ValueError):
        run(nt, "set_items", {"id": "0" * 32, "items": ["a"]})
    claire, _ = nt.add_user("claire")
    nid = nt.create(kind="list", title="Courses", items=["pommes"])
    nt.post(f"/n/{nid}/share", {"share": [claire["id"]], "roles": {str(claire["id"]): "read"}})
    with pytest.raises(ValueError, match="read-only"):
        run(nt, "set_items", {"id": nid, "items": ["intrus"]}, user=claire)
    assert [i["text"] for i in run(nt, "read_note", {"id": nid})["items"]] == ["pommes"]
    spec = next(a for a in nt.core.host.loaded["notes"].spec.ai_actions if a.name == "set_items")
    assert spec.destructive and spec.writes                    # the chat asks before replacing a list
