"""Calendar 1.4.0: the meals planned in Meals, shown through Meals' public action ``meals__meals_between`` with the
"Repas" switch of "Also show" (read only: no event is created, nothing reaches a synced server)."""
from __future__ import annotations

from datetime import timedelta

from cal_kit import APP, ROOT, Cal, cal  # noqa: F401


def test_meals_show_through_the_meals_action_with_a_switch(tmp_path):
    c = Cal(tmp_path, extra_apps=[ROOT / "apps" / "meals"])
    try:
        with c.core.db.tx() as conn:
            conn.execute("INSERT OR IGNORE INTO user_apps(user_id, app_id, position) VALUES (?, 'meals', 1)", (c.user["id"],))
        with c.ctx() as ctx:
            today = ctx.now().date()
        h = c.headers()
        r = c.client.post("/apps/meals/new", data={"title": "Gratin dauphinois", "ingredients": "1 kg de pommes de terre", "servings": "4"}, headers=h)
        rid = r.json()["id"]
        c.client.post("/apps/meals/plan/set", data={"day": today.isoformat(), "slot": "dinner", "recipe_id": str(rid), "servings": "2"}, headers=h)
        c.client.post("/apps/meals/plan/set", data={"day": today.isoformat(), "slot": "lunch", "title": "Restes"}, headers=h)
        home = c.client.get(APP + "/").text
        assert 'name="show_meals"' in home and "Repas" in home
        for view in ("week", "day", "month", "schedule"):
            page = c.client.get(APP + f"/?view={view}&d={today.isoformat()}").text
            assert "Gratin dauphinois" in page and "Restes" in page and "data-meal" in page, view
            assert f'href="/apps/meals/r/{rid}?s=2"' in page, view
        week = c.client.get(APP + f"/?view=week&d={today.isoformat()}").text
        assert week.index("Restes") < week.index("Gratin dauphinois")                       # lunch before dinner
        assert '<span class="cal-meal-slot">Soir</span>' in week
        # No event was made: the calendar's own data is untouched.
        with c.ctx() as ctx:
            assert ctx.db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0
        # The switch hides them (per person), and shows them again.
        c.client.post(APP + "/prefs", data={"show_meals_sent": "1"}, headers=h)
        assert "Gratin dauphinois" not in c.client.get(APP + f"/?view=week&d={today.isoformat()}").text
        c.client.post(APP + "/prefs", data={"show_meals_sent": "1", "show_meals": "1"}, headers=h)
        assert "Gratin dauphinois" in c.client.get(APP + f"/?view=week&d={today.isoformat()}").text
        # Next week's meals are not in this week.
        c.client.post("/apps/meals/plan/set", data={"day": (today + timedelta(days=14)).isoformat(), "slot": "dinner", "title": "Plus tard"}, headers=h)
        assert "Plus tard" not in c.client.get(APP + f"/?view=week&d={today.isoformat()}").text
    finally:
        c.core.close()


def test_without_meals_there_is_no_meals_switch(cal):
    assert 'name="show_meals"' not in cal.client.get(APP + "/").text
