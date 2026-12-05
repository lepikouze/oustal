"""Repeat rules: next occurrence after a completion, first occurrence of a new repeat, descriptions."""
from datetime import date

import tasks_kit  # noqa: F401  (puts the app folder on the path)
from tasks.recur import clean, describe, first_due, next_due



def test_from_schedule_never_on_or_before_the_day_done():
    daily = {"freq": "daily", "interval": 1}
    assert next_due(daily, "2026-11-25", "2026-11-28") == "2026-11-29"      # done 3 days late: back tomorrow
    assert next_due(daily, "2026-11-28", "2026-11-28") == "2026-11-29"
    assert next_due({"freq": "daily", "interval": 3}, "2026-11-28", "2026-11-27") == "2026-12-01"   # done early


def test_from_completion():
    rep = {"freq": "daily", "interval": 3, "from_completion": True}
    assert next_due(rep, "2026-11-20", "2026-11-28") == "2026-12-01"


def test_weekly_days_and_interval():
    rep = {"freq": "weekly", "interval": 1, "weekdays": [0, 3]}             # Mon, Thu
    assert next_due(rep, "2026-11-30", "2026-11-30") == "2026-12-03"
    assert next_due(rep, "2026-12-03", "2026-12-03") == "2026-12-07"
    two = {"freq": "weekly", "interval": 2, "weekdays": [5]}
    assert next_due(two, "2026-11-28", "2026-11-28") == "2026-12-12"
    assert next_due({"freq": "weekly", "interval": 1}, "2026-11-28", "2026-11-28") == "2026-12-05"


def test_monthly_keeps_the_day_and_yearly_the_date():
    rep = {"freq": "monthly", "interval": 1, "month_day": 31}
    assert next_due(rep, "2027-01-31", "2027-01-31") == "2027-02-28"
    assert next_due(rep, "2027-02-28", "2027-02-28") == "2027-03-31"
    assert next_due({"freq": "yearly", "interval": 1}, "2028-02-29", "2028-02-29") == "2029-02-28"


def test_until_ends_the_repeat():
    rep = {"freq": "daily", "interval": 1, "until": "2026-11-29"}
    assert next_due(rep, "2026-11-28", "2026-11-28") == "2026-11-29"
    assert next_due(rep, "2026-11-29", "2026-11-29") is None


def test_first_due():
    sat = date(2026, 11, 28)
    assert first_due({"freq": "weekly", "weekdays": [1]}, sat) == date(2026, 12, 1)
    assert first_due({"freq": "weekly", "weekdays": [5]}, sat) == sat
    assert first_due({"freq": "monthly", "month_day": 30}, sat) == date(2026, 11, 30)
    assert first_due({"freq": "monthly", "month_day": 1}, sat) == date(2026, 12, 1)
    assert first_due({"freq": "daily"}, sat) == sat


def test_clean_rejects_nonsense():
    assert clean({"freq": "hourly"}) is None and clean("daily") is None
    got = clean({"freq": "weekly", "interval": "999", "weekdays": ["1", 9, "x"], "month_day": 40, "until": "nope"})
    assert got == {"freq": "weekly", "interval": 365, "weekdays": [1], "month_day": None, "from_completion": False, "until": None}


def test_describe_in_both_languages():
    import json
    from pathlib import Path
    cats = {lang: json.loads((Path(__file__).parent.parent / "locales" / f"{lang}.json").read_text()) for lang in ("fr", "en")}

    def tr(lang):
        def t(key, **kw):
            v = cats[lang][key]
            if isinstance(v, dict):
                v = v["one"] if kw.get("n") == 1 else v["other"]
            return v.format(**kw) if isinstance(v, str) else v
        return t
    rep = {"freq": "weekly", "interval": 2, "weekdays": [0, 3]}
    assert describe(rep, tr("en"), "en") == "every 2 weeks on Mon, Thu"
    assert describe(rep, tr("fr"), "fr") == "toutes les 2 semaines le lun., jeu."
    assert describe({"freq": "monthly", "interval": 1, "month_day": 1}, tr("fr"), "fr") == "chaque mois le 1er"
    assert describe({"freq": "monthly", "interval": 1, "month_day": 22}, tr("en"), "en") == "every month on the 22nd"
    assert describe({"freq": "weekly", "interval": 1, "weekdays": [0, 1, 2, 3, 4]}, tr("en"), "en") == "every weekday"
    assert describe({"freq": "daily", "interval": 3, "from_completion": True}, tr("en"), "en") == "every 3 days after done"
