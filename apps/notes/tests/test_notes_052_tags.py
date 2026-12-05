"""Notes 1.3.0: the assistant's ``find_notes`` takes a label (``tag``: a label name, any case or accents) and gives
each note its labels; the keyword search already matched label names (checked here), now also with a leading "#"."""
from __future__ import annotations

from notes_kit import nt  # noqa: F401  (fixture)


def seed(nt):
    m = nt.model
    with nt.ctx() as ctx:
        rec = ctx.tag_create("Recettes")
        ete = ctx.tag_create("Été")
        m.create_note(ctx, title="Tarte aux pommes", text="farine, beurre", labels=[rec.id])
        m.create_note(ctx, title="Gaspacho", text="tomates", labels=[rec.id, ete.id])
        m.create_note(ctx, title="Code du portail", text="1234")
        archived = m.create_note(ctx, title="Vieux gâteau", text="oublié", labels=[rec.id], archived=True)
    return rec, ete, archived


def run(nt, user=None, **args):
    with nt.ctx(user) as ctx:
        return ctx.call_action("notes__find_notes", **args)


def test_find_notes_by_label_with_the_labels_in_the_results(nt):
    seed(nt)
    for name in ("recettes", "RECETTE", "#Recettes", "récettes"):
        got = run(nt, tag=name)["notes"]
        assert sorted(n["title"] for n in got) == ["Gaspacho", "Tarte aux pommes", "Vieux gâteau"], name
    assert sorted(n["title"] for n in run(nt, tag="recettes", include_archived=False)["notes"]) == ["Gaspacho", "Tarte aux pommes"]
    got = {n["title"]: n["tags"] for n in run(nt, tag="ete")["notes"]}
    assert got == {"Gaspacho": ["Recettes", "Été"]}
    assert [n["title"] for n in run(nt, tag="recettes", query="tomates")["notes"]] == ["Gaspacho"]
    missing = run(nt, tag="bricolage")
    assert missing["notes"] == [] and missing["unknown_tag"] == "bricolage" and "Recettes" in missing["labels"]
    latest = {n["title"]: n["tags"] for n in run(nt)["notes"]}
    assert latest["Code du portail"] == [] and latest["Tarte aux pommes"] == ["Recettes"]


def test_keyword_search_matches_label_names(nt):
    seed(nt)
    assert sorted(n["title"] for n in run(nt, query="recettes")["notes"]) == ["Gaspacho", "Tarte aux pommes", "Vieux gâteau"]
    assert [n["title"] for n in run(nt, query="#ete")["notes"]] == ["Gaspacho"]
    got = nt.client.get("/api/palette", params={"q": "#recettes"}).json()
    titles = {r["title"] for sec in got["sections"] for r in sec["rows"]}
    assert {"Gaspacho", "Tarte aux pommes"} <= titles and "Code du portail" not in titles


def test_labels_are_personal(nt):
    seed(nt)
    claire, _c = nt.add_user("claire")
    with nt.ctx(claire) as ctx:
        ctx.tag_create("Recettes")
    assert run(nt, claire, tag="recettes")["notes"] == []
