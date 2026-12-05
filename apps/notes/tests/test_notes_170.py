"""Notes 1.7.0: ``create_note`` takes ``tags`` (label names): each is the person's own core tag of that name (any
case, a leading "#" dropped, cut to 40 characters, made when missing) and is put on the new note. Trips uses it for
the note of a trip, labelled with the trip's name."""
from __future__ import annotations

from notes_kit import nt  # noqa: F401  (fixture)


def run(nt, name, args, user=None):
    return nt.core.host.run_ai_action(user or nt.user, "notes__" + name, args)


def tags_of(nt, user=None):
    with nt.ctx(user) as ctx:
        return {t.name: t.id for t in ctx.tags()}


def test_create_note_with_new_and_existing_labels(nt):
    with nt.ctx() as ctx:
        rec = ctx.tag_create("Recettes")
    got = run(nt, "create_note", {"title": "Tarte", "text": "pommes", "tags": ["recettes", "#Été", "Été", " ", "x" * 60]})
    assert got["tags"] == sorted(["Recettes", "Été", "x" * 40], key=str.lower)
    mine = tags_of(nt)
    assert mine["Recettes"] == rec.id and len(mine) == 3                          # "recettes" reused, no copy
    with nt.ctx() as ctx:
        assert sorted(nt.model.my_label_ids(ctx, got["id"])) == sorted(mine.values())
    # a checklist too, and without tags nothing changes
    lst = run(nt, "create_note", {"title": "Courses", "items": ["pain"], "tags": ["Recettes"]})
    assert lst["kind"] == "list" and lst["tags"] == ["Recettes"]
    assert run(nt, "create_note", {"title": "Sans"})["tags"] == []
    assert len(tags_of(nt)) == 3


def test_labels_are_the_callers_own(nt):
    claire, _ = nt.add_user("claire")
    with nt.ctx() as ctx:
        ctx.tag_create("Lisbonne")
    got = run(nt, "create_note", {"title": "Voyage", "tags": ["Lisbonne"]}, user=claire)
    assert got["mine"] and got["tags"] == ["Lisbonne"]
    assert tags_of(nt, claire)["Lisbonne"] != tags_of(nt)["Lisbonne"]           # her own tag, made for her
    assert len(tags_of(nt)) == 1
