"""Plain-language quick add in French and English (decision 1): dates, times, parts of the day, repeats, priority,
lists and tags, and what is left as the title."""
from datetime import date

import pytest

import tasks_kit  # noqa: F401  (puts the app folder on the path)
from tasks.quick import clean_title, parse_quick


SAT = date(2026, 11, 28)          # a Saturday
LISTS = [(1, "Boîte de réception"), (2, "Courses"), (3, "Maison"), (4, "Work")]


def p(text, **kw):
    return parse_quick(text, SAT, LISTS, **kw)


@pytest.mark.parametrize("text,title,due,time", [
    ("acheter du pain demain 18h", "acheter du pain", date(2026, 11, 29), "18:00"),
    ("call mum tomorrow 6pm", "call mum", date(2026, 11, 29), "18:00"),
    ("dentiste jeudi 10h", "dentiste", date(2026, 12, 3), "10:00"),
    ("Dentist Thu 10am", "Dentist", date(2026, 12, 3), "10:00"),
    ("réunion demain matin", "réunion", date(2026, 11, 29), "09:00"),
    ("appeler Paul ce soir 8h", "appeler Paul", SAT, "20:00"),
    ("film this evening at 8", "film", SAT, "20:00"),
    ("tea at 5", "tea", SAT, "17:00"),                       # a time alone means today; "at 5" is the afternoon
    ("pizza tonight", "pizza", SAT, "19:00"),
    ("courses cet après-midi", "courses", SAT, "15:00"),
    ("bricoler ce week-end", "bricoler", SAT, None),         # on a Saturday, "this weekend" is today
    ("garage semaine prochaine", "garage", date(2026, 11, 30), None),
    ("garage next week", "garage", date(2026, 11, 30), None),
    ("vaccin dans 2 mois", "vaccin", date(2027, 1, 28), None),
    ("review in 3 months", "review", date(2027, 2, 28), None),
    ("payer le 15", "payer", date(2026, 12, 15), None),
    ("pay on the 15th", "pay", date(2026, 12, 15), None),
    ("impôts en mars", "impôts", date(2027, 3, 1), None),
    ("taxes in March", "taxes", date(2027, 3, 1), None),
    ("loyer next month", "loyer", date(2026, 12, 1), None),
    ("anniversaire le 2 décembre", "anniversaire", date(2026, 12, 2), None),
    ("party 12/03", "party", date(2027, 3, 12), None),      # day first; past this year means next year
    ("appeler mon frère", "appeler mon frère", None, None),  # "mon" is not Monday
    ("sun cream", "sun cream", None, None),                  # a bare "sun" is a word, not Sunday
    ("remind me to call the bank tomorrow", "call the bank", date(2026, 11, 29), None),
    ("rappelle-moi d'appeler la banque lundi", "appeler la banque", date(2026, 11, 30), None),
])
def test_dates_and_times(text, title, due, time):
    got = p(text)
    assert (got.title, got.due, got.time) == (title, due, time)


def test_week_start_changes_next_week():
    assert p("x next week", week_start=6).due == date(2026, 11, 29)       # weeks starting on Sunday
    assert p("x semaine prochaine").due == date(2026, 11, 30)


@pytest.mark.parametrize("text,title,rep,due", [
    ("Bins out every Tuesday 7pm", "Bins out", {"freq": "weekly", "weekdays": [1]}, date(2026, 12, 1)),
    ("sortir les poubelles tous les mardis 19h", "sortir les poubelles", {"freq": "weekly", "weekdays": [1]}, date(2026, 12, 1)),
    ("sport tous les lundis et jeudis", "sport", {"freq": "weekly", "weekdays": [0, 3]}, date(2026, 11, 30)),
    ("gym every Mon and Thu", "gym", {"freq": "weekly", "weekdays": [0, 3]}, date(2026, 11, 30)),
    ("standup every weekday", "standup", {"freq": "weekly", "weekdays": [0, 1, 2, 3, 4]}, date(2026, 11, 30)),
    ("réunion en semaine", "réunion", {"freq": "weekly", "weekdays": [0, 1, 2, 3, 4]}, date(2026, 11, 30)),
    ("piscine un samedi sur deux", "piscine", {"freq": "weekly", "interval": 2, "weekdays": [5]}, SAT),
    ("Pay rent every month on the 1st", "Pay rent", {"freq": "monthly", "month_day": 1}, date(2026, 12, 1)),
    ("payer le loyer le 1er de chaque mois", "payer le loyer", {"freq": "monthly", "month_day": 1}, date(2026, 12, 1)),
    ("vitamines tous les jours", "vitamines", {"freq": "daily"}, SAT),
    ("pills daily", "pills", {"freq": "daily"}, SAT),
    ("ménage toutes les 2 semaines", "ménage", {"freq": "weekly", "interval": 2}, SAT),
    ("clean every other week", "clean", {"freq": "weekly", "interval": 2}, SAT),
    ("water plants every 3 days after done", "water plants", {"freq": "daily", "interval": 3, "from_completion": True}, SAT),
    ("arroser tous les 3 jours après l'avoir fait", "arroser", {"freq": "daily", "interval": 3, "from_completion": True}, SAT),
    ("anniversaire Léa tous les 12 mars", "anniversaire Léa", {"freq": "yearly"}, date(2027, 3, 12)),
    ("Léa's birthday every 12 March", "Léa's birthday", {"freq": "yearly"}, date(2027, 3, 12)),
    ("bilan chaque année", "bilan", {"freq": "yearly"}, SAT),
])
def test_repeats(text, title, rep, due):
    got = p(text)
    assert got.title == title and got.due == due
    for key, value in rep.items():
        assert got.repeat[key] == value, (key, got.repeat)
    assert got.repeat.get("interval", 1) == rep.get("interval", 1)


def test_priority_lists_and_tags():
    got = p("Lait #courses demain !!!")
    assert (got.title, got.list_id, got.list_name, got.priority) == ("Lait", 2, "Courses", 3)
    got = p("rapport #WORK p1 @appels #urgent")
    assert got.list_id == 4 and got.priority == 3 and got.tags == ["urgent", "appels"]
    got = p("pain !2 #maison #courses")                   # the first list wins, the other # is a tag
    assert got.list_id == 3 and got.priority == 2 and got.tags == ["courses"]
    assert p("rego in March !").priority == 1
    assert p("hello! world").priority is None and p("hello! world").title == "hello! world"
    assert p("#inconnu truc").tags == ["inconnu"] and p("#inconnu truc").list_id is None


def test_title_cleaning():
    assert clean_title("  pay rent   on ") == "pay rent"
    assert clean_title("appeler le") == "appeler"
    assert clean_title("Remind me to buy milk") == "buy milk"
    assert clean_title("Vitamine A") == "Vitamine A"
    assert p("").title == "" and p("demain").title == ""
