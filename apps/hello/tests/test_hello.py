"""Tests of the demo app with the SDK harness (a throw-away core with only this app installed)."""
from pathlib import Path

from oustal_sdk.testing import AppHarness

APP_DIR = Path(__file__).resolve().parent.parent


def test_installs_and_migrates(tmp_path):
    h = AppHarness(APP_DIR, tmp_path)
    assert h.install["version"] == "1.2.0" and h.install["schema"]["to"] == 3
    with h.context() as ctx:
        columns = [r[1] for r in ctx.db.execute("PRAGMA table_info(greetings)")]
    assert columns == ["id", "owner_id", "text", "created_at", "mood", "due_on", "due_time", "done_at"]


def test_page_form_card_search_and_badge(tmp_path):
    h = AppHarness(APP_DIR, tmp_path)
    spec = h.core.host.loaded["hello"].spec
    assert h.client.get("/apps/hello/").status_code == 200
    h.client.post("/apps/hello/add", data={"_csrf": h.csrf(), "text": "Salut", "mood": "coffee"})
    h.client.post("/apps/hello/add", data={"_csrf": h.csrf(), "text": "   "})          # ignored
    with h.context() as ctx:
        card = spec.today(ctx)
        assert card.count is None and card.lines[0].text == "Salut" and card.lines[0].detail == "Café"
        assert [r.title for r in spec.search(ctx, "alu")] == ["Salut"]
        assert spec.search(ctx, "zzz") == []
        assert spec.badge(ctx) == 1
        assert spec.to_text(ctx) == "Salut"


def test_ai_actions(tmp_path):
    h = AppHarness(APP_DIR, tmp_path)
    spec = h.core.host.loaded["hello"].spec
    actions = {a.name: a for a in spec.ai_actions}
    with h.context() as ctx:
        assert actions["add_greeting"].run(ctx, text="Par l'IA", mood="sun") == {"id": 1, "count": 1}
        assert actions["list_greetings"].run(ctx, limit=5) == {"greetings": [{"text": "Par l'IA", "mood": "sun"}]}


def test_notify_uses_the_core_inbox(tmp_path):
    h = AppHarness(APP_DIR, tmp_path)
    assert h.client.post("/apps/hello/api/notify", headers={"X-CSRF-Token": h.csrf()}).json() == {"ok": True}
    assert h.notifications()[0]["link"] == "/apps/hello/"


def _plan(h, text):
    r = h.client.post("/api/palette/run", json={"command": "hello:new_greeting", "text": text}, headers={"X-CSRF-Token": h.csrf()})
    return int(r.json()["link"].rsplit("/", 1)[1])


def test_planned_greetings_feed_today(tmp_path):
    h = AppHarness(APP_DIR, tmp_path)
    spec = h.core.host.loaded["hello"].spec
    late = _plan(h, "appeler mamie hier")
    _plan(h, "dire merci aujourd'hui 00:00")
    done = _plan(h, "arroser aujourd'hui")
    h.client.post(f"/apps/hello/api/done/{done}", headers={"X-CSRF-Token": h.csrf()})
    with h.context() as ctx:
        card = spec.today(ctx)
        assert card.count == 2 and [line.text for line in card.lines] == ["appeler mamie", "dire merci"]
        assert card.lines[0].level == "danger" and card.lines[0].check == f"/api/done/{late}"
        day = spec.day(ctx)
        assert day.summary == ["2 mots à dire"] and (day.done, day.total) == (1, 3)
        assert [a.title for a in day.agenda] == ["dire merci"] and day.agenda[0].due is True
        assert day.tiles[0].value == "2" and day.tiles[0].over is True
        titles = [a.title for a in spec.attention(ctx)]
        assert titles == ["1 mot en retard", "À dire maintenant : dire merci"]
        now = ctx.now()
        from datetime import timedelta
        reminders = spec.reminders(ctx, now - timedelta(days=1), now)
        assert [r.title for r in reminders] == ["dire merci"]


def test_recent_open_and_access_check(tmp_path):
    h = AppHarness(APP_DIR, tmp_path)
    spec = h.core.host.loaded["hello"].spec
    gid = _plan(h, "à relire")
    assert h.client.get(f"/apps/hello/g/{gid}").status_code == 200
    assert h.client.get("/apps/hello/g/999").status_code == 404
    with h.context() as ctx:
        item = spec.recent(ctx, "greeting", str(gid))
        assert item.title == "à relire" and item.link == f"/g/{gid}"
        assert spec.recent(ctx, "greeting", "999") is None and spec.recent(ctx, "other", str(gid)) is None
    items = h.client.get("/api/today/recents").json()["items"]
    assert items[0]["title"] == "à relire" and items[0]["link"] == f"/apps/hello/g/{gid}"


def test_command_guess_and_preview(tmp_path):
    h = AppHarness(APP_DIR, tmp_path)
    command = h.core.host.loaded["hello"].spec.commands[0]
    with h.context() as ctx:
        assert command.guess(ctx, "appeler papa demain") is True
        assert command.guess(ctx, "appeler papa") is False and command.guess(ctx, "demain") is False
        assert command.preview(ctx, "appeler papa demain 9h") == ("Ajouter le mot « appeler papa »", "Pour demain 09:00")
        assert command.preview(ctx, "salut") == ("Ajouter le mot « salut »", "")
