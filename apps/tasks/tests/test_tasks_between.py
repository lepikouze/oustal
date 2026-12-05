"""Tasks 1.1: the public action ``tasks_between`` (read by the Calendar app through ``ctx.call_action``)."""
from __future__ import annotations

from datetime import timedelta

from tasks_kit import tk  # noqa: F401  (fixture)


def test_tasks_between_lists_due_tasks_of_the_range_only(tk):
    tk.add("dentiste demain 10h")
    tk.add("pain aujourd'hui")
    tk.add("plus tard dans 20 jours")
    tk.add("sans date")
    with tk.ctx() as ctx:
        today = ctx.now().date()
        got = ctx.call_action("tasks__tasks_between", start=today.isoformat(), end=(today + timedelta(days=7)).isoformat())
    titles = [t["title"] for t in got["tasks"]]
    assert titles == ["pain", "dentiste"]
    dentist = got["tasks"][1]
    assert dentist["time"] == "10:00" and dentist["inbox"] and dentist["link"].startswith("/?task=")


def test_tasks_between_respects_access_and_arguments(tk):
    claire, cc = tk.add_user("claire")
    tk.add("secret demain")
    with tk.ctx(claire) as ctx:
        today = ctx.now().date()
        got = ctx.call_action("tasks__tasks_between", start=today.isoformat(), end=(today + timedelta(days=7)).isoformat())
        assert got["tasks"] == []
        import pytest
        with pytest.raises(ValueError):
            ctx.call_action("tasks__tasks_between", start="nope", end="2026-01-01")
