"""0.5.7: room for the page with the sidebar and the Ask AI panel both open (the page area is a size container, the
panel's breakpoints, the automatic fold, the drawer), the panel inside a dialog opened after it, and the "Nouveau" dot of
"À propos" after a core update (core API 1.11.0)."""
import re
from html import unescape

from fastapi.testclient import TestClient

import oustal_sdk
from conftest import ADMIN, ROOT, admin_user, login, make_member
from oustal import config, whatsnew
from oustal.db import get_setting, set_setting
from oustal_sdk.testing import password_for

STATIC = ROOT / "oustal" / "static"


# --- The "Nouveau" dot of "À propos" ------------------------------------------------------------------------------------

def core_dot(html):
    return "data-core-news-dot" in html


def test_fresh_install_shows_no_core_dot(client, core):
    with core.db.tx() as conn:
        rec = get_setting(conn, whatsnew.CORE_KEY)
    assert rec == {"version": config.VERSION, "updated_at": 0}                # a fresh install is not an update
    assert not core_dot(client.get("/today").text)


def test_core_update_shows_the_dot_until_about_is_opened(make_app, tmp_path):
    app = make_app()
    core = app.state.core
    with core.db.tx() as conn:                                               # the database of an older core
        set_setting(conn, whatsnew.CORE_KEY, {"version": "0.5.6", "updated_at": 0})
    core.close()
    app = make_app()                                                         # restarted on this version: an update
    core = app.state.core
    with core.db.tx() as conn:
        rec = get_setting(conn, whatsnew.CORE_KEY)
    assert rec["version"] == config.VERSION and rec["updated_at"] > 0
    c = TestClient(app)
    assert login(c, *ADMIN).status_code == 303
    page = unescape(c.get("/today").text)
    assert core_dot(page)
    assert re.search(r'class="o-user-av">.*?data-core-news-dot', page, re.S)          # on the account button
    assert re.search(r'href="/about" data-about-link>.*?<span class="o-newchip" data-core-news-dot>Nouveau</span>', page)
    assert 'aria-label="Menu du compte · Nouveau"' in page
    claire = make_member(core)                                               # an account made after the update: none
    other = TestClient(app)
    assert login(other, "claire", password_for("member")).status_code == 303
    assert not core_dot(other.get("/today").text)
    # Opening "À propos" clears it, for Louis only, until the next version.
    assert c.get("/about").status_code == 200
    assert not core_dot(c.get("/today").text)
    louis = admin_user(core)
    with core.db.tx() as conn:
        conn.execute("UPDATE news_seen SET version = '0.5.6' WHERE app_id = ?", (whatsnew.CORE_ID,))
        assert whatsnew.core_unseen(conn, louis)
        assert not whatsnew.core_unseen(conn, claire)


def test_a_database_without_record_with_accounts_is_an_update(make_app):
    """The first start of 0.5.7 on a 0.5.6 database (accounts, no record): the dot shows once."""
    app = make_app()
    core = app.state.core
    with core.db.tx() as conn:
        conn.execute("DELETE FROM settings WHERE key = ?", (whatsnew.CORE_KEY,))
    core.close()
    app = make_app()
    c = TestClient(app)
    assert login(c, *ADMIN).status_code == 303
    assert core_dot(c.get("/today").text)


def test_core_api_version():
    assert oustal_sdk.API_VERSION in ("1.11.0", "1.12.0") and config.VERSION in ("0.5.7", "0.5.8", "0.5.9", "0.5.10", "0.5.11", "0.6.0", "0.6.1", "0.6.2")


# --- Room for the page ---------------------------------------------------------------------------------------------------

def test_the_page_area_is_a_size_container():
    css = (STATIC / "oustal.css").read_text()
    assert ".o-main { container: main / inline-size; }" in css
    assert "--page-left: var(--sidebar-w); --page-right: 0px;" in css
    assert "@container main (min-width: 600px) { .o-cards { columns: 2;" in css           # Today: from the room it has
    # The rail is drawn from the first paint when the panel folds the sidebar (early.js: askai-fold).
    assert ":is(.is-collapsed, .askai-fold) .o-sidebar { width: var(--rail-w);" in css


def test_panel_breakpoints_and_drawer():
    css = (STATIC / "assistant.css").read_text()
    assert "@media (min-width: 1160px) { .o-aipanel { position: relative;" in css and "(min-width: 1100px)" not in css
    assert "@media (max-width: 1159px) { .o-askai-scrim:not([hidden])" in css
    js = (STATIC / "assistant.js").read_text()
    assert 'matchMedia("(max-width: 1159px)")' in js and 'matchMedia("(min-width: 1160px) and (max-width: 1399px)")' in js
    assert "HTMLDialogElement.prototype.showModal" in js                       # a dialog opened later takes the panel
    early = (STATIC / "early.js").read_text()
    assert 'w >= 1160 && w < 1400 && !d.hasAttribute("data-rail")' in early and 'classList.add("askai-fold")' in early


def test_shell_markup(client, core):
    page = client.get("/today").text
    assert '<div class="o-askai-scrim" data-ask-scrim hidden></div>' in page
    assert 'data-rail="1"' not in page
    tok = re.search(r'<meta name="csrf" content="([^"]+)"', page).group(1)
    client.post("/account/sidebar", data={"_csrf": tok, "collapsed": "1"})
    page = client.get("/today").text
    assert 'data-rail="1"' in page and 'class="o-shell is-collapsed"' in page    # the person's own fold, for early.js


def test_apps_lay_out_from_the_room_they_have():
    """Daily, Meals, Notes and the Calendar switch layouts on the page's width (@container main), not the window's."""
    for app, needles in (("daily", ["@container main (max-width: 1039px)", "@container main (max-width: 779px)",
                                    "right: var(--page-right, 0px)", ".dl-list { flex: 1; min-width: 340px;"]),
                         ("meals", ["@container main (max-width: 959px)", "@container main (max-width: 759px)",
                                    "@container main (max-width: 679px)"]),
                         ("notes", ["@container main (max-width: 799px)"]),
                         ("calendar", ["@container main (max-width: 979px)", "@container main (max-width: 859px)",
                                       "left: var(--page-left, 0px)"])):
        css = (ROOT / "apps" / app / "static" / f"{app}.css").read_text()
        for needle in needles:
            assert needle in css, (app, needle)
        for m in re.finditer(r"@media \(m(?:in|ax)-width: (\d+)px\)", css):
            assert int(m.group(1)) <= 767 or "@container" in css[m.end():m.end() + 80], (app, m.group(0))
        manifest = (ROOT / "apps" / app / "oustal-app.toml").read_text()
        assert 'core_api = ">=1.11,<2"' in manifest, app
