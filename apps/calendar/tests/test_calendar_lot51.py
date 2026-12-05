"""Calendar 1.2.0: the connected accounts on the account page (core API 1.6 ``account`` hook), the roles' wording shared with Tasks and Notes."""
from __future__ import annotations

import sqlite3
import time

from cal_kit import APP, cal  # noqa: F401  (fixture)


def add_rows(cal, owner_id):
    db = sqlite3.connect(cal.core.host.db_path("calendar"))
    now = time.time()
    db.execute("INSERT INTO accounts(owner_id, kind, name, url, status, last_sync, last_error, created_at) VALUES (?,?,?,?,?,?,?,?)",
               (owner_id, "google", "Google · claire@gmail.com", "", "ok", now - 600, "", now))
    db.execute("INSERT INTO accounts(owner_id, kind, name, url, status, last_sync, last_error, created_at) VALUES (?,?,?,?,?,?,?,?)",
               (owner_id, "caldav", "Nextcloud", "https://cloud.example.org/", "auth", now - 7200, "mot de passe refusé", now))
    db.execute("INSERT INTO calendars(owner_id, name, color, kind, remote_url, read_only, position, created_at, last_sync) "
               "VALUES (?,?,?,?,?,?,?,?,?)", (owner_id, "Jours fériés", "#3B7DD8", "ics", "https://example.org/f.ics", 1, 9, now, now - 60))
    db.commit()
    return db


def test_connected_accounts_on_the_account_page(cal):
    add_rows(cal, cal.user["id"])
    page = cal.client.get("/account").text
    assert 'data-connected="calendar"' in page and "Google · claire@gmail.com" in page and "Nextcloud" in page
    assert "Jours fériés" in page and 'data-connected-kind="ics"' in page
    assert 'href="/apps/calendar/settings"' in page
    assert 'data-status="ok"' in page and 'data-status="error"' in page and "mot de passe refusé" in page
    assert "synchronisé il y a" in page
    # Another person sees only their own
    claire, cc = cal.add_user("claire")
    other = cc.get("/account").text
    assert "Nextcloud" not in other and "data-connected-none" in other
    # Without the app on one's page, no entry
    with cal.core.db.tx() as conn:
        conn.execute("DELETE FROM user_apps WHERE user_id = ?", (cal.user["id"],))
    assert "Nextcloud" not in cal.client.get("/account").text


def test_roles_read_the_same_as_tasks_and_notes(cal):
    claire, cc = cal.add_user("claire")
    page = cal.client.get(APP + "/").text
    assert "Lecture et écriture" in page and ">Lecture<" in page and "Disponibilités seulement" in page
    assert f'name="role_{claire["id"]}"' in page
