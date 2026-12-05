"""0.5.4, core API 1.9 (additive): Pillow in the image (Meals re-encodes recipe photos), "…" in a palette trigger for
the text in the middle ("ajoute … aux courses"), Meals shipped in the image, and the palette's Date filter counted in
the person's time zone (the test that failed every evening between 23:00 and 00:00 UTC)."""
from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import oustal_sdk
from conftest import ROOT
from oustal.config import VERSION
from oustal.palette import match_trigger, period


def test_versions_and_pillow():
    from packaging.version import Version
    assert Version(oustal_sdk.API_VERSION) >= Version("1.9.0") and Version(VERSION) >= Version("0.5.4")   # 1.10 since 0.5.6
    import PIL
    assert PIL.__version__ == "12.0.0"
    assert "pillow==12.0.0" in (ROOT / "requirements.txt").read_text()
    assert "Pillow" in (ROOT / "THIRD_PARTY_NOTICES.md").read_text()
    from oustal.appsys import manifest
    for app in ("hello", "tasks", "notes", "calendar", "daily", "meals"):
        assert manifest.load(ROOT / "apps" / app).compatible(), app
    meals = manifest.load(ROOT / "apps" / "meals")
    assert meals.libraries == ["PIL"] and not meals.compatible("1.8.0")
    assert Version(manifest.load(ROOT / "apps" / "calendar").version) >= Version("1.4.0")      # 1.5.0 since 0.5.6


def test_middle_triggers():
    trig = {"fr": ["courses", "ajoute … aux courses", "ajoute … à la liste de courses"], "en": ["add … to shopping list", "shopping"]}
    assert match_trigger("ajoute du lait aux courses", trig, "fr") == "du lait"
    assert match_trigger("Ajoute 6 œufs et du pain à la liste de courses", trig, "fr") == "6 œufs et du pain"
    assert match_trigger("AJOUTE du lait AUX COURSES.", trig, "fr") == "du lait"
    assert match_trigger("add 2 lemons to shopping list", trig, "fr") == "2 lemons"           # both languages
    assert match_trigger("courses pain", trig, "fr") == "pain"
    assert match_trigger("ajoute du lait", trig, "fr") is None                                 # no end words: not this one
    assert match_trigger("ajoute aux courses", trig, "fr") is None                             # nothing in the middle
    assert match_trigger("ajoute...", {"fr": ["ajoute..."]}, "fr") is None                     # an empty side is ignored
    # The longest trigger wins: both parts count.
    assert match_trigger("ajoute une note aux courses", {"fr": ["ajoute une note", "ajoute … aux courses"]}, "fr") == "une note"


def test_the_date_filter_uses_the_persons_day():
    paris = ZoneInfo("Europe/Paris")
    late = datetime(2026, 11, 30, 23, 30, tzinfo=timezone.utc)          # already 1 December in Paris
    since, until = period("custom", "2026-12-01", "2026-12-01", paris, now=late.astimezone(paris))
    assert since <= late.timestamp() < until
    since, until = period("today", "", "", paris, now=late.astimezone(paris))
    assert since == datetime(2026, 12, 1, tzinfo=paris).timestamp()


def test_meals_is_bundled_in_the_image():
    docker = (ROOT / "Dockerfile").read_text()
    assert "for app in tasks notes calendar daily meals trips domus;" in docker
    conftest = (ROOT / "e2e" / "conftest.py").read_text()
    assert 'APPS = ("hello", "tasks", "notes", "calendar", "daily", "meals")' in conftest      # published for the browser tests
