"""Repeats (RRULE), exceptions, clock changes in Europe/Paris (last Sunday of March / October), all-day vs timed."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from cal_kit import pure

recur = pure("recur")
PARIS = ZoneInfo("Europe/Paris")
UTC = timezone.utc


def paris(*a):
    return datetime(*a, tzinfo=PARIS)


def occ(start, end, rule, a, b, ex=(), all_day=False, tz="Europe/Paris", skip=()):
    return recur.occurrences(start, end, all_day, tz, rule, ex, a, b, skip)


def test_daily_keeps_wall_clock_across_october_change():
    start = paris(2026, 10, 23, 9).astimezone(UTC)
    got = occ(start, start + timedelta(hours=1), "FREQ=DAILY;COUNT=5", paris(2026, 10, 20), paris(2026, 11, 1))
    local = [s.astimezone(PARIS).strftime("%d %H:%M %z") for _st, s, _e in got]
    assert local == ["23 09:00 +0200", "24 09:00 +0200", "25 09:00 +0100", "26 09:00 +0100", "27 09:00 +0100"]
    # In UTC the series moves by an hour on the day of the change (last Sunday of October: the 25th in 2026).
    assert [s.hour for _st, s, _e in got] == [7, 7, 8, 8, 8]


def test_weekly_across_march_change_and_a_time_in_the_gap():
    start = paris(2027, 3, 21, 10).astimezone(UTC)               # Sunday 21 March 2027, the change is on the 28th
    got = occ(start, start + timedelta(hours=2), "FREQ=WEEKLY;COUNT=3", paris(2027, 3, 1), paris(2027, 4, 30))
    assert [s.astimezone(PARIS).strftime("%d %H:%M") for _st, s, _e in got] == ["21 10:00", "28 10:00", "04 10:00"]
    assert [(e - s) for _st, s, e in got] == [timedelta(hours=2)] * 3
    # 02:30 does not exist on 28 March 2027: RFC 5545 reads it with the offset before the gap (03:30 summer time).
    gap = paris(2027, 3, 27, 2, 30).astimezone(UTC)
    got = occ(gap, gap + timedelta(minutes=30), "FREQ=DAILY;COUNT=3", paris(2027, 3, 26), paris(2027, 3, 31))
    assert [s.astimezone(PARIS).strftime("%d %H:%M") for _st, s, _e in got] == ["27 02:30", "28 03:30", "29 02:30"]


def test_day_bounds_of_the_change_days_are_23_and_25_hours():
    a, b = recur.day_bounds(date(2026, 10, 25), PARIS)
    assert b - a == timedelta(hours=25)
    a, b = recur.day_bounds(date(2027, 3, 28), PARIS)
    assert b - a == timedelta(hours=23)


def test_weekly_by_day_interval_until_and_exceptions():
    start = paris(2026, 12, 1, 18, 30).astimezone(UTC)           # a Tuesday
    rule = recur.clean_rule("FREQ=WEEKLY;INTERVAL=2;BYDAY=TU,TH;UNTIL=20261231", False, "Europe/Paris")
    assert rule == "FREQ=WEEKLY;INTERVAL=2;BYDAY=TU,TH;UNTIL=20261231T225959Z"
    got = occ(start, start + timedelta(hours=1), rule, paris(2026, 11, 1), paris(2027, 2, 1))
    assert [s.astimezone(PARIS).day for _st, s, _e in got] == [1, 3, 15, 17, 29, 31]
    stamps = [st for st, _s, _e in got]
    assert stamps[0] == "20261201T173000Z"
    ex = occ(start, start + timedelta(hours=1), rule, paris(2026, 11, 1), paris(2027, 2, 1), ex=[stamps[1]], skip=[stamps[2]])
    assert [s.astimezone(PARIS).day for _st, s, _e in ex] == [1, 17, 29, 31]


def test_monthly_by_day_and_nth_weekday_and_the_31st():
    start = paris(2026, 11, 28, 10).astimezone(UTC)              # 4th Saturday of November
    nth = recur.build_rule("monthly", 1, (), "nth", date(2026, 11, 28), count=4)
    assert nth == "FREQ=MONTHLY;BYDAY=4SA;COUNT=4"
    got = occ(start, start + timedelta(hours=1), nth, paris(2026, 11, 1), paris(2027, 6, 1))
    assert [s.astimezone(PARIS).date().isoformat() for _st, s, _e in got] == ["2026-11-28", "2026-12-26", "2027-01-23", "2027-02-27"]
    last = recur.build_rule("monthly", 1, (), "nth", date(2026, 10, 31))          # a 5th Saturday is "the last"
    assert "BYDAY=-1SA" in last
    by_day = occ(start, start + timedelta(hours=1), "FREQ=MONTHLY;COUNT=3", paris(2026, 11, 1), paris(2027, 6, 1))
    assert [s.astimezone(PARIS).day for _st, s, _e in by_day] == [28, 28, 28]


def test_yearly_and_all_day_series_are_dates():
    got = occ(date(2024, 2, 29), date(2024, 3, 1), "FREQ=YEARLY;COUNT=5", paris(2024, 1, 1), paris(2030, 1, 1), all_day=True)
    assert [s.isoformat() for _st, s, _e in got] == ["2024-02-29", "2028-02-29"]          # RFC: no 29 February otherwise
    got = occ(date(2026, 12, 21), date(2026, 12, 23), "FREQ=WEEKLY;UNTIL=20270110", paris(2026, 12, 1), paris(2027, 2, 1), all_day=True)
    assert [(s.isoformat(), e.isoformat()) for _st, s, e in got] == [("2026-12-21", "2026-12-23"), ("2026-12-28", "2026-12-30"),
                                                                       ("2027-01-04", "2027-01-06")]
    assert got[0][0] == "20261221"
    # An all-day event shows on its dates whatever the instant of the range in UTC.
    single = occ(date(2026, 12, 25), date(2026, 12, 26), "", paris(2026, 12, 25), paris(2026, 12, 26), all_day=True)
    assert len(single) == 1
    assert occ(date(2026, 12, 25), date(2026, 12, 26), "", paris(2026, 12, 26), paris(2026, 12, 27), all_day=True) == []


def test_timed_vs_all_day_until_formats_and_bad_rules():
    assert recur.clean_rule("FREQ=DAILY;UNTIL=20270105T080000Z", True) == "FREQ=DAILY;UNTIL=20270105"
    assert recur.clean_rule("RRULE:FREQ=DAILY;UNTIL=20270105", False, "Europe/Paris") == "FREQ=DAILY;UNTIL=20270105T225959Z"
    assert recur.clean_rule("FREQ=SECONDLY", False) == ""
    assert recur.clean_rule("FREQ=DAILY;COUNT=3;UNTIL=20270101", True) == "FREQ=DAILY;UNTIL=20270101"   # UNTIL wins
    assert recur.clean_rule("FREQ=WEEKLY;INTERVAL=1;BYDAY=MO", False) == "FREQ=WEEKLY;BYDAY=MO"


def test_cutting_a_series_for_this_and_following():
    start = paris(2026, 12, 1, 9).astimezone(UTC)
    rule = "FREQ=DAILY;COUNT=10"
    stamp = recur.stamp_of(paris(2026, 12, 4, 9), False)
    head = recur.truncate_before(rule, start, False, "Europe/Paris", stamp)
    tail = recur.remaining_rule(rule, start, False, "Europe/Paris", stamp)
    assert head == "FREQ=DAILY;UNTIL=20261204T075959Z" and tail == "FREQ=DAILY;COUNT=7"
    got = occ(start, start + timedelta(hours=1), head, paris(2026, 11, 1), paris(2027, 1, 1))
    assert len(got) == 3
    assert recur.count_before(start, False, "Europe/Paris", rule, stamp) == 3
    assert recur.last_end(start, start + timedelta(hours=1), False, "Europe/Paris", rule) == paris(2026, 12, 10, 10).astimezone(UTC)
    assert recur.last_end(start, start + timedelta(hours=1), False, "Europe/Paris", "FREQ=DAILY") is None
    assert recur.is_occurrence(start, False, "Europe/Paris", rule, stamp)
    assert not recur.is_occurrence(start, False, "Europe/Paris", rule, "20261204T090000Z")


def test_words_for_repeats():
    d = date(2026, 11, 28)
    assert recur.describe("FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,TH;UNTIL=20270301T225959Z", d, "fr") == \
        "Toutes les 2 semaines le lun., jeu., jusqu'au 1 mars 2027"
    assert recur.describe("FREQ=WEEKLY;BYDAY=MO,TH;COUNT=4", d, "en") == "Every week on Mon, Thu, 4 times"
    assert recur.describe("FREQ=MONTHLY;BYDAY=4SA", d, "fr") == "Tous les mois le 4e samedi"
    assert recur.describe("FREQ=YEARLY", d, "en") == "Every year on November 28"
    assert recur.describe("FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", d, "fr").startswith("Tous les jours de la semaine")
    assert recur.rule_choice("FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR")["freq"] == "weekdays"
