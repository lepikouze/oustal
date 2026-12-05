"""Quick add in French and English (decision 1), through oustal_sdk.when plus ranges, lengths, places, day ranges."""
from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from cal_kit import pure

quick = pure("quick")
PARIS = ZoneInfo("Europe/Paris")
NOW = datetime(2026, 11, 28, 10, 15, tzinfo=PARIS)          # a Saturday


def show(q):
    f = lambda v: v.astimezone(PARIS).strftime("%Y-%m-%d %H:%M") if isinstance(v, datetime) else v.isoformat()
    return q.title, q.all_day, f(q.start), f(q.end), q.rrule, q.location


@pytest.mark.parametrize("text, expected", [
    ("dentiste jeudi 10h", ("dentiste", False, "2026-12-03 10:00", "2026-12-03 11:00", "", "")),
    ("dîner chez Paul samedi 20h-23h", ("dîner chez Paul", False, "2026-12-05 20:00", "2026-12-05 23:00", "", "")),
    ("rdv banque demain de 14h à 15h30", ("rdv banque", False, "2026-11-29 14:00", "2026-11-29 15:30", "", "")),
    ("réunion lundi 9h pendant 2h", ("réunion", False, "2026-11-30 09:00", "2026-11-30 11:00", "", "")),
    ("yoga tous les mardis 18h30", ("yoga", False, "2026-12-01 18:30", "2026-12-01 19:30", "FREQ=WEEKLY;BYDAY=TU", "")),
    ("soirée samedi 22h-2h", ("soirée", False, "2026-12-05 22:00", "2026-12-06 02:00", "", "")),
    ("conférence à Lyon jeudi 14h", ("conférence", False, "2026-12-03 14:00", "2026-12-03 15:00", "", "Lyon")),
    ("anniversaire Léa le 12 mars", ("anniversaire Léa", True, "2027-03-12", "2027-03-13", "", "")),
    ("vacances du 21 au 28 décembre", ("vacances", True, "2026-12-21", "2026-12-29", "", "")),
    ("marché toute la journée dimanche", ("marché", True, "2026-11-29", "2026-11-30", "", "")),
    ("dentist Thursday 10am", ("dentist", False, "2026-12-03 10:00", "2026-12-03 11:00", "", "")),
    ("Dinner Fri 7-9pm at Mum's", ("Dinner", False, "2026-12-04 19:00", "2026-12-04 21:00", "", "Mum's")),
    ("lunch with Sam fri 1pm for 90 min", ("lunch with Sam", False, "2026-12-04 13:00", "2026-12-04 14:30", "", "")),
    ("meeting tomorrow 14:00-15:30 @ Office 3", ("meeting", False, "2026-11-29 14:00", "2026-11-29 15:30", "", "Office 3")),
    ("football every other Wednesday 19h", ("football", False, "2026-12-02 19:00", "2026-12-02 20:00", "FREQ=WEEKLY;INTERVAL=2;BYDAY=WE", "")),
    ("call from 10 to 11:30 tomorrow", ("call", False, "2026-11-29 10:00", "2026-11-29 11:30", "", "")),
    ("trip from 3 to 10 January", ("trip", True, "2027-01-03", "2027-01-11", "", "")),
])
def test_quick_add_fr_en(text, expected):
    assert show(quick.parse_event(text, NOW)) == expected


def test_no_day_means_today_and_a_length_without_time_starts_next_hour():
    q = quick.parse_event("séance de sport pendant 1h", NOW)
    assert show(q)[1:4] == (False, "2026-11-28 11:00", "2026-11-28 12:00")
    q = quick.parse_event("courses", NOW)
    assert q.all_day and q.start == date(2026, 11, 28) and q.title == "courses"


def test_times_are_stored_in_utc():
    q = quick.parse_event("dentiste jeudi 10h", NOW)
    assert q.start.tzinfo.utcoffset(q.start).total_seconds() == 0 and q.start.hour == 9      # 10:00 Paris = 09:00 UTC in winter
