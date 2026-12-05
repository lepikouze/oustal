"""Calendar 1.3.0: unticking a label in the side panel hides the dated tasks carrying it too (day, week, month and
schedule views), not only the events; the tags of a task are the person's own (decision 13). The assistant's
``list_events`` filters by label (``tag``, any case or accents) and gives each event its label; the app's search and
the palette find an event by its label's name."""
from __future__ import annotations

from datetime import timedelta

import pytest

from cal_kit import APP, ROOT, Cal


@pytest.fixture
def ct(tmp_path):
    c = Cal(tmp_path, extra_apps=[ROOT / "apps" / "tasks"])
    with c.core.db.tx() as conn:
        conn.execute("INSERT OR IGNORE INTO user_apps(user_id, app_id, position) VALUES (?, 'tasks', 1)", (c.user["id"],))
    yield c
    c.core.close()


def seed(c):
    """An event and two dated tasks labelled "Anniversaire" on one day, an event and a task without it the next day
    (a month cell shows three entries)."""
    with c.ctx() as ctx:
        day = ctx.now().date() + timedelta(days=2)
        tag = ctx.tag_create("Anniversaire")
        ctx.call_action("tasks__add_tasks", tasks=[
            {"title": "Acheter le cadeau de Léa", "due": day.isoformat(), "tags": ["anniversaire"]},
            {"title": "Gâteau", "due": day.isoformat(), "time": "17:00", "tags": ["Anniversaire", "cuisine"]},
            {"title": "Sortir les poubelles", "due": (day + timedelta(days=1)).isoformat()}])
    h = c.headers()
    c.create(title="Fête de Léa", start_date=day.isoformat(), start_time="18:00", end_date=day.isoformat(), end_time="20:00",
             label=str(tag.id))
    nxt = (day + timedelta(days=1)).isoformat()
    c.create(title="Dentiste", start_date=nxt, start_time="09:00", end_date=nxt, end_time="10:00")
    return day, tag, h


def test_tasks_between_gives_the_persons_tags(ct):
    day, tag, _h = seed(ct)
    with ct.ctx() as ctx:
        got = ctx.call_action("tasks__tasks_between", start=day.isoformat(), end=(day + timedelta(days=2)).isoformat())["tasks"]
    by = {t["title"]: t for t in got}
    assert by["Acheter le cadeau de Léa"]["tag_ids"] == [tag.id] and by["Acheter le cadeau de Léa"]["tags"] == ["Anniversaire"]
    assert tag.id in by["Gâteau"]["tag_ids"] and by["Sortir les poubelles"]["tag_ids"] == []
    # Another person's tags of the same name are theirs: Claire sees none on these tasks (a list not shared with her).
    claire, cc = ct.add_user("claire", apps=("calendar", "tasks"))
    with ct.ctx(claire) as ctx:
        ctx.tag_create("Anniversaire")
        assert ctx.call_action("tasks__tasks_between", start=day.isoformat(), end=(day + timedelta(days=1)).isoformat())["tasks"] == []


@pytest.mark.parametrize("view", ["day", "week", "month", "schedule"])
def test_unticking_a_label_hides_its_events_and_its_dated_tasks(ct, view):
    day, tag, h = seed(ct)
    nxt = day + timedelta(days=1)
    other_page = {"day": True, "week": nxt.weekday() == 0, "month": nxt.month != day.month, "schedule": False}[view]
    days = [day, nxt] if other_page else [day]

    def get():
        return "".join(ct.client.get(APP + f"/?view={view}&d={d.isoformat()}").text for d in days)
    page = get()
    for title in ("Fête de Léa", "Dentiste", "Acheter le cadeau de Léa", "Gâteau", "Sortir les poubelles"):
        assert title in page, (view, title)
    assert ct.client.post(APP + f"/labels/{tag.id}/toggle", headers=h).json()["hidden"] is True
    page = get()
    assert "Fête de Léa" not in page and "Acheter le cadeau de Léa" not in page and "Gâteau" not in page
    assert "Dentiste" in page and "Sortir les poubelles" in page
    # Ticked again: everything is back.
    assert ct.client.post(APP + f"/labels/{tag.id}/toggle", headers=h).json()["hidden"] is False
    assert "Gâteau" in get()


def test_a_hidden_label_stays_out_of_todays_cards(ct):
    with ct.ctx() as ctx:
        today = ctx.now().date()
        tag = ctx.tag_create("Perso")
    h = ct.headers()
    ct.create(title="Massage", start_date=today.isoformat(), start_time="23:00", end_date=today.isoformat(), end_time="23:30", label=str(tag.id))
    ct.create(title="Week-end", start_date=(today + timedelta(days=2)).isoformat(), start_time="10:00",
              end_date=(today + timedelta(days=2)).isoformat(), end_time="11:00", label=str(tag.id))
    page = ct.client.get("/today").text
    assert "Massage" in page and "Week-end" in page
    ct.client.post(APP + f"/labels/{tag.id}/toggle", headers=h)
    page = ct.client.get("/today").text
    assert "Massage" not in page and "Week-end" not in page


def test_list_events_filters_by_label_and_gives_it(ct):
    day, tag, _h = seed(ct)
    a, b = day.isoformat(), (day + timedelta(days=1)).isoformat()
    b = (day + timedelta(days=2)).isoformat()
    with ct.ctx() as ctx:
        run = lambda **kw: ctx.call_action("calendar__list_events", start=a, end=b, **kw)
        everything = run()["events"]
        assert {e["title"]: e["label"] for e in everything} == {"Fête de Léa": "Anniversaire", "Dentiste": ""}
        for name in ("anniversaire", "ANNIVERSAIRE", "Anniversaires", "#anniversaire", "änniversaire"):
            assert [e["title"] for e in run(tag=name)["events"]] == ["Fête de Léa"], name
        missing = run(tag="vacances")
        assert missing["events"] == [] and missing["unknown_tag"] == "vacances" and "Anniversaire" in missing["labels"]
        assert [e["title"] for e in run(query="anniversaire")["events"]] == ["Fête de Léa"]          # words match the label
        assert run(query="dentiste", tag="anniversaire")["events"] == []


def test_search_and_palette_find_an_event_by_its_label(ct):
    seed(ct)
    page = ct.client.get(APP + "/search?q=anniversaire").text
    assert "Fête de Léa" in page and "Dentiste" not in page
    assert "Fête de Léa" in ct.client.get(APP + "/search?q=%23Anniversaire").text
    got = ct.client.get("/api/palette", params={"q": "anniversaire"}).json()
    rows = {r["title"]: r for sec in got["sections"] for r in sec["rows"]}
    assert "#Anniversaire" in rows["Fête de Léa"]["detail"]                 # the event, its label in the detail
    assert "#Anniversaire" in rows["Acheter le cadeau de Léa"]["detail"]    # and the tasks with that tag
    assert "Dentiste" not in rows and "Sortir les poubelles" not in rows
    # Accents and case do not matter in the words either.
    assert "Fête de Léa" in ct.client.get(APP + "/search?q=FETE").text
