"""First-run setup, local sign-in, sessions, roles, CSRF and security headers."""
import re
import time

from fastapi.testclient import TestClient

from conftest import ADMIN, csrf_from, login, make_member, token
from oustal import accounts, security
from oustal_sdk.testing import password_for


def test_first_run_setup_creates_the_admin_once(make_app):
    app = make_app(bootstrap_admin="")
    c = TestClient(app)
    assert c.get("/today", follow_redirects=False).headers["location"] == "/setup"
    page = c.get("/setup")
    assert page.status_code == 200
    weak = c.post("/setup", data={"_csrf": csrf_from(page.text), "username": "louis", "password": "short",
                                  "confirm": "short"})
    assert weak.status_code == 400
    r = c.post("/setup", data={"_csrf": csrf_from(page.text), "username": "louis", "display_name": "Louis",
                               "email": "louis@example.org", "password": ADMIN[1], "confirm": ADMIN[1]}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/today"
    assert "Louis" in c.get("/today").text
    with app.state.core.db.tx() as conn:
        user = accounts.by_username(conn, "louis")
    assert user["role"] == "admin" and user["password_hash"].startswith("scrypt$")
    # A second visit to /setup goes to sign-in: setup only works on an empty server.
    other = TestClient(app)
    assert other.get("/setup", follow_redirects=False).headers["location"] == "/auth/login"
    r = other.post("/setup", data={"_csrf": csrf_from(other.get("/auth/login").text), "username": "evil", "password": ADMIN[1],
                                   "confirm": ADMIN[1]}, follow_redirects=False)
    assert r.headers["location"] == "/auth/login"


def test_login_logout_and_wrong_password(app):
    c = TestClient(app)
    assert c.get("/today", follow_redirects=False).headers["location"].startswith("/auth/login")
    assert login(c, "louis", "nope").status_code == 401
    r = login(c, *ADMIN)
    assert r.status_code == 303
    assert c.get("/today").status_code == 200
    r = c.post("/auth/logout", data={"_csrf": token(c)}, follow_redirects=False)
    assert r.headers["location"] == "/auth/login?out=1"
    assert c.get("/today", follow_redirects=False).status_code == 303


def test_login_is_throttled(app):
    c = TestClient(app)
    for _ in range(8):
        login(c, "louis", password_for("wrong"))
    assert login(c, *ADMIN).status_code == 429


def test_forms_without_csrf_token_are_refused(client):
    assert client.post("/account/profile", data={"display_name": "X"}).status_code == 403
    assert client.post("/account/profile", data={"display_name": "X", "_csrf": "forged"}).status_code == 403
    assert client.post("/account/profile", data={"display_name": "X", "_csrf": token(client)}, follow_redirects=False).status_code == 303
    assert client.post("/api/ai/tools/hello__list_greetings", json={}).status_code == 403


def test_member_cannot_reach_admin_pages(member_client):
    assert member_client.get("/admin").status_code == 403
    assert member_client.post("/admin/users/create", data={"_csrf": token(member_client), "username": "x"}).status_code == 403
    assert member_client.post("/store/hello/install", data={"_csrf": token(member_client)}).status_code == 403
    assert member_client.get("/api/store").status_code == 403
    assert "Réglages" not in member_client.get("/today").text


def test_sign_out_everywhere_ends_every_session(app, client):
    other = TestClient(app)
    login(other, *ADMIN)
    assert other.get("/today").status_code == 200
    r = client.post("/account/signout-everywhere", data={"_csrf": token(client)}, follow_redirects=False)
    assert r.headers["location"] == "/auth/login?out=1"
    assert other.get("/today", follow_redirects=False).status_code == 303
    assert client.get("/today", follow_redirects=False).status_code == 303


def test_password_change_signs_out_other_devices_only(app, client):
    other = TestClient(app)
    login(other, *ADMIN)
    bad = client.post("/account/password", data={"_csrf": token(client), "current": password_for("wrong"), "new": password_for("new"),
                                                 "confirm": password_for("new")})
    assert bad.status_code == 400
    time.sleep(0.01)
    r = client.post("/account/password", data={"_csrf": token(client), "current": ADMIN[1], "new": password_for("new"),
                                               "confirm": password_for("new")}, follow_redirects=False)
    assert r.status_code == 303
    assert client.get("/today").status_code == 200
    assert other.get("/today", follow_redirects=False).status_code == 303
    fresh = TestClient(app)
    assert login(fresh, "louis", password_for("new")).status_code == 303


def test_must_change_password_is_enforced(app, core):
    with core.db.tx() as conn:
        accounts.create(conn, "temp", password_for("temp"), must_change=True)
    c = TestClient(app)
    r = login(c, "temp", password_for("temp"))
    assert r.headers["location"] == "/account/password"
    assert c.get("/today", follow_redirects=False).headers["location"] == "/account/password"
    c.post("/account/password", data={"_csrf": token(c), "current": password_for("temp"), "new": password_for("mine"),
                                      "confirm": password_for("mine")})
    assert c.get("/today").status_code == 200


def test_password_rules():
    assert security.password_problems("short1!")
    assert "pw.rule.digit" in security.password_problems("NoDigitsHere!")
    assert "pw.rule.symbol" in security.password_problems("NoSymbol12345")
    assert security.password_problems(password_for("good")) == []


def test_admin_creates_edits_and_deletes_a_member(client, core):
    r = client.post("/admin/users/create", data={"_csrf": token(client), "username": "claire", "display_name": "Claire",
                                                 "email": "claire@example.org", "password": password_for("claire"), "role": "member",
                                                 "must_change": "1"}, follow_redirects=False)
    assert r.status_code == 303
    with core.db.tx() as conn:
        claire = accounts.by_username(conn, "claire")
    assert claire["must_change_password"] and claire["role"] == "member"
    client.post(f"/admin/users/{claire['id']}", data={"_csrf": token(client), "action": "save", "role": "admin", "active": "1",
                                                      "email": "claire@example.org", "display_name": "Claire B"})
    with core.db.tx() as conn:
        assert accounts.get(conn, claire["id"])["role"] == "admin"
        events = conn.execute("SELECT kind, by_admin FROM security_events WHERE user_id = ?", (claire["id"],)).fetchall()
    assert ("role.changed", 1) in [tuple(e) for e in events]
    client.post(f"/admin/users/{claire['id']}", data={"_csrf": token(client), "action": "delete"})
    with core.db.tx() as conn:
        assert accounts.get(conn, claire["id"]) is None


def test_last_admin_cannot_be_demoted(client, core):
    with core.db.tx() as conn:
        me = accounts.by_username(conn, "louis")
    client.post(f"/admin/users/{me['id']}", data={"_csrf": token(client), "action": "save", "role": "member", "active": "1"})
    with core.db.tx() as conn:
        assert accounts.get(conn, me["id"])["role"] == "admin"


def test_disabled_account_cannot_sign_in(app, core):
    member = make_member(core)
    with core.db.tx() as conn:
        accounts.update(conn, member["id"], active=0)
    assert login(TestClient(app), "claire", password_for("member")).status_code == 401


PAGES = ["/today", "/apps", "/apps?edit=1", "/apps/store", "/account", "/account/password", "/notifications", "/chat",
         "/chat?temporary=1", "/ai-task"] + [f"/admin?tab={t}" for t in
                                             ("users", "models", "hermes", "signin", "email", "notifications", "apps", "usage")]


def test_security_headers_and_no_inline_script_or_style(client, core):
    core.store.install("hello", "1.2.0")
    for path in PAGES + ["/apps/hello/", "/apps/hello/about", "/auth/login"]:
        r = client.get(path)
        assert r.status_code == 200, path
        csp = r.headers["content-security-policy"]
        assert "script-src 'self'" in csp and "'unsafe-inline'" not in csp
        assert r.headers["x-frame-options"] == "DENY"
        html = r.text
        for tag in re.findall(r"<script\b[^>]*>", html):
            assert "src=" in tag, f"inline script on {path}: {tag}"
        assert not re.search(r"\sstyle=\"", html), f"inline style attribute on {path}"
        assert not re.search(r"\son[a-z]+=\"", html), f"inline event handler on {path}"
    assert client.get("/static/oustal.css").headers["content-security-policy"]


def test_health(app):
    r = TestClient(app).get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"
