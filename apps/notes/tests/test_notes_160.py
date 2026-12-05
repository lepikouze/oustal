"""Notes 1.6.0: ``share_note``, the public action through which another app shares a note the person owns (Meals'
household shopping note): by account id or user name, to read and write or read only, owner only."""
from __future__ import annotations

import pytest

from notes_kit import nt  # noqa: F401  (fixture)


def run(nt, name, args, user=None):
    return nt.core.host.run_ai_action(user or nt.user, "notes__" + name, args)


def test_share_note_by_id_or_name(nt):
    claire, _ = nt.add_user("claire")
    paul, _ = nt.add_user("paul")
    nid = nt.create(kind="list", title="Courses", items=["pain"])
    got = run(nt, "share_note", {"id": nid, "people": [str(claire["id"]), "PAUL", "nobody", str(nt.user["id"])]})
    assert got["id"] == nid and sorted(got["added"]) == sorted([claire["id"], paul["id"]])
    assert run(nt, "read_note", {"id": nid}, user=claire)["can_edit"]
    # Again, read only for Paul: nobody is added, his role changes.
    got = run(nt, "share_note", {"id": nid, "people": ["paul"], "role": "read"})
    assert got["added"] == [] and sorted(got["members"]) == sorted([claire["id"], paul["id"]])
    assert not run(nt, "read_note", {"id": nid}, user=paul)["can_edit"]
    with nt.core.db.tx() as conn:
        titles = [r[0] for r in conn.execute("SELECT title FROM notifications WHERE user_id = ?", (claire["id"],))]
    assert any("Courses" in t for t in titles)                                     # told in her inbox


def test_share_note_owner_only(nt):
    claire, _ = nt.add_user("claire")
    paul, _ = nt.add_user("paul")
    nid = nt.create(kind="list", title="Courses", items=["pain"])
    run(nt, "share_note", {"id": nid, "people": ["claire"]})
    with pytest.raises(ValueError, match="owner"):
        run(nt, "share_note", {"id": nid, "people": ["paul"]}, user=claire)
    with pytest.raises(ValueError):
        run(nt, "share_note", {"id": "0" * 32, "people": ["paul"]})
