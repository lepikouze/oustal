"""Tasks 1.4.0: the assistant's ``find_tasks`` filters by tag (``tag``: a tag name, any case or accents) and gives each
task its tags; the keyword search (the app's own and the palette's) matches tag names, with or without accents and
a leading "#"; ``tasks_between`` gives each task the person's own tag ids (for the Calendar's label filter)."""
from __future__ import annotations

from tasks_kit import tk  # noqa: F401  (fixture)

APP = "/apps/tasks"


def seed(tk):
    with tk.ctx() as ctx:
        ctx.call_action("tasks__add_tasks", tasks=[
            {"title": "Acheter des bougies", "tags": ["Anniversaire"]},
            {"title": "Réserver le restaurant", "due": "2026-12-12", "tags": ["anniversaire", "Été"]},
            {"title": "Payer la cantine", "tags": ["école"]},
            {"title": "Appeler mamie"}])


def run(tk, user=None, **args):
    with tk.ctx(user) as ctx:
        return ctx.call_action("tasks__find_tasks", **args)


def test_find_tasks_by_tag_with_the_tags_in_the_results(tk):
    seed(tk)
    for name in ("anniversaire", "Anniversaire", "ANNIVERSAIRES", "#anniversaire"):
        got = run(tk, tag=name)["tasks"]
        assert sorted(t["title"] for t in got) == ["Acheter des bougies", "Réserver le restaurant"], name
    got = {t["title"]: t["tags"] for t in run(tk, tag="ete")["tasks"]}                       # accents do not matter
    assert got == {"Réserver le restaurant": ["Anniversaire", "Été"]}          # one tag per name, whatever the case
    assert [t["title"] for t in run(tk, tag="anniversaire", query="restaurant")["tasks"]] == ["Réserver le restaurant"]
    missing = run(tk, tag="vacances")
    assert missing["tasks"] == [] and missing["unknown_tag"] == "vacances" and "Anniversaire" in missing["tags"]
    everything = {t["title"]: t["tags"] for t in run(tk)["tasks"]}
    assert everything["Appeler mamie"] == [] and everything["Payer la cantine"] == ["école"]
    # Done tasks only with include_done.
    with tk.ctx() as ctx:
        tid = next(t["id"] for t in run(tk, tag="anniversaire")["tasks"] if t["title"] == "Acheter des bougies")
        ctx.call_action("tasks__complete_tasks", ids=[tid])
    assert [t["title"] for t in run(tk, tag="anniversaire")["tasks"]] == ["Réserver le restaurant"]
    assert len(run(tk, tag="anniversaire", include_done=True)["tasks"]) == 2


def test_tags_are_personal(tk):
    seed(tk)
    claire, _cc = tk.add_user("claire")
    with tk.ctx(claire) as ctx:
        ctx.tag_create("Anniversaire")
    assert run(tk, claire, tag="anniversaire")["tasks"] == []            # Louis's tasks are not hers


def test_keyword_search_matches_tag_names(tk):
    seed(tk)
    words = lambda q: sorted(t["title"] for t in run(tk, query=q)["tasks"])
    assert words("anniversaire") == ["Acheter des bougies", "Réserver le restaurant"]
    assert words("#ecole") == ["Payer la cantine"] and words("ÉCOLE") == ["Payer la cantine"]
    assert words("reserver") == ["Réserver le restaurant"]                                 # titles without accents too
    page = tk.client.get(APP + "/lists", params={"q": "anniversaire"}).text
    assert "Acheter des bougies" in page and "Appeler mamie" not in page
    got = tk.client.get("/api/palette", params={"q": "#anniversaire"}).json()
    rows = {r["title"]: r for sec in got["sections"] for r in sec["rows"]}
    assert "Réserver le restaurant" in rows and "#Anniversaire" in rows["Acheter des bougies"]["detail"]
    assert "Payer la cantine" not in rows


def test_tasks_between_gives_tag_ids(tk):
    seed(tk)
    with tk.ctx() as ctx:
        got = ctx.call_action("tasks__tasks_between", start="2026-12-01", end="2027-01-01")["tasks"]
        ids = {t.name: t.id for t in ctx.tags()}
    assert len(got) == 1 and sorted(got[0]["tag_ids"]) == sorted([ids["Anniversaire"], ids["Été"]])
    assert sorted(got[0]["tags"]) == ["Anniversaire", "Été"]
