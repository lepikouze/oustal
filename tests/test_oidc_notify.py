"""Single sign-on against a fake Authentik, and notifications (inbox + Telegram)."""
import base64
import json
import hashlib
import time
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient
from joserfc import jwt
from joserfc.jwk import RSAKey

from conftest import admin_user, make_member, token
from oustal import accounts, notify, oidc

ISSUER = "https://auth.example.org/application/o/oustal/"
KEY = RSAKey.generate_key(2048, parameters={"kid": "k1"})


class Provider:
    """Fake identity provider: discovery, token endpoint (checks PKCE and the client secret), keys."""

    def __init__(self, claims):
        self.claims, self.challenge, self.nonce = claims, None, None

    def handler(self, request):
        path = request.url.path
        base = ISSUER.rstrip("/")
        if path.endswith("/.well-known/openid-configuration"):
            return httpx.Response(200, json={"issuer": ISSUER, "authorization_endpoint": base + "/authorize",
                                             "token_endpoint": base + "/token", "jwks_uri": base + "/jwks",
                                             "end_session_endpoint": base + "/end-session"})
        if path.endswith("/jwks"):
            return httpx.Response(200, json={"keys": [KEY.as_dict(private=False)]})
        if path.endswith("/token"):
            form = parse_qs(request.content.decode())
            verifier = form["code_verifier"][0]
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
            basic = base64.b64encode(b"oustal:top-secret").decode()
            if form["code"][0] != "good-code" or challenge != self.challenge or request.headers.get("authorization") != f"Basic {basic}":
                return httpx.Response(400, json={"error": "invalid_grant"})
            now = int(time.time())
            payload = {"iss": ISSUER, "aud": "oustal", "iat": now, "exp": now + 300, "nonce": self.nonce, **self.claims}
            return httpx.Response(200, json={"id_token": jwt.encode({"alg": "RS256", "kid": "k1"}, payload, KEY),
                                             "access_token": "at", "token_type": "Bearer"})
        return httpx.Response(404)


def sso_sign_in(app, core, claims):
    from oustal.routes import auth_routes
    auth_routes._discovery_cache.clear()
    provider = Provider(claims)
    core.http_transport = httpx.MockTransport(provider.handler)
    core.settings.save("oidc", {"enabled": True, "issuer": ISSUER, "client_id": "oustal", "client_secret": "top-secret",
                                "button": "Authentik"})
    c = TestClient(app)
    assert "Authentik" in c.get("/auth/login").text
    r = c.get("/auth/oidc/start?next=/apps", follow_redirects=False)
    query = parse_qs(urlparse(r.headers["location"]).query)
    assert query["code_challenge_method"] == ["S256"] and query["redirect_uri"][0].endswith("/auth/oidc/callback")
    provider.challenge, provider.nonce = query["code_challenge"][0], query["nonce"][0]
    r = c.get(f"/auth/oidc/callback?code=good-code&state={query['state'][0]}", follow_redirects=False)
    return c, r


def test_sso_ties_the_account_with_the_same_verified_email(app, core):
    member = make_member(core, email="claire@example.org")
    c, r = sso_sign_in(app, core, {"sub": "ak-42", "email": "claire@example.org", "email_verified": True})
    assert r.status_code == 303 and r.headers["location"] == "/apps"
    assert c.get("/today").status_code == 200
    with core.db.tx() as conn:
        assert accounts.get(conn, member["id"])["oidc_sub"] == "ak-42"
    # Next time the provider identity alone is enough (even if the e-mail changed there).
    c2, r2 = sso_sign_in(app, core, {"sub": "ak-42", "email": "new@example.org", "email_verified": True})
    assert r2.headers["location"] == "/apps"


@pytest.mark.parametrize("claims,reason", [
    ({"sub": "x1", "email": "nobody@example.org", "email_verified": True}, "oidc.err.no_account"),
    ({"sub": "x2", "email": "claire@example.org", "email_verified": False}, "oidc.err.unverified"),
    ({"sub": "x3"}, "oidc.err.unverified"),
])
def test_sso_never_creates_accounts(app, core, claims, reason):
    make_member(core, email="claire@example.org")
    c, r = sso_sign_in(app, core, claims)
    assert r.headers["location"] == "/auth/login?error=" + reason
    with core.db.tx() as conn:
        assert accounts.count(conn) == 2


def test_sso_refuses_a_disabled_account_and_a_bad_state(app, core):
    member = make_member(core, email="claire@example.org")
    with core.db.tx() as conn:
        accounts.update(conn, member["id"], active=0)
    c, r = sso_sign_in(app, core, {"sub": "ak-1", "email": "claire@example.org", "email_verified": True})
    assert r.headers["location"] == "/auth/login?error=oidc.err.disabled"
    assert c.get("/auth/oidc/callback?code=good-code&state=forged", follow_redirects=False).headers["location"] == \
        "/auth/login?error=oidc.err.state"


def test_sso_is_404_when_disabled(app):
    assert TestClient(app).get("/auth/oidc/start", follow_redirects=False).status_code == 404


def test_issuer_detection_and_discovery_checks():
    assert oidc.detect(ISSUER)["provider"] == "authentik"
    bad = httpx.MockTransport(lambda r: httpx.Response(200, json={"issuer": "https://evil/", "authorization_endpoint": "a",
                                                                  "token_endpoint": "t", "jwks_uri": "j"}))
    with pytest.raises(oidc.OIDCError) as exc:
        oidc.discover(ISSUER, transport=bad)
    assert exc.value.args[0] == "oidc.err.mismatch"


# --- Notifications ---------------------------------------------------------------------------------------------------

def telegram(sent, ok=True):
    def handler(request):
        sent.append((request.url.path, request.read().decode()))
        return httpx.Response(200 if ok else 401, json={"ok": ok})
    return httpx.MockTransport(handler)


def test_inbox_unread_and_mark_read(client, core):
    me = admin_user(core)
    first = notify.notify(core, me["id"], "Premier", "corps", "/apps")
    notify.notify(core, me["id"], "Second", link="javascript:alert(1)")
    items, unread = notify.inbox(core, me["id"])
    assert unread == 2 and items[0]["title"] == "Second" and items[0]["link"] == ""      # unsafe link dropped
    page = client.get("/today").text
    assert 'data-unread>2<' in page and "Premier" in page
    r = client.get(f"/notifications/{first}/open", follow_redirects=False)
    assert r.headers["location"] == "/apps"
    assert notify.inbox(core, me["id"])[1] == 1
    client.post("/notifications/read", data={"_csrf": token(client)})
    assert notify.inbox(core, me["id"])[1] == 0
    assert client.get("/api/notifications").json()["unread"] == 0


def test_notifications_are_private(app, client, core):
    member = make_member(core)
    nid = notify.notify(core, member["id"], "Pour Claire")
    assert client.get(f"/notifications/{nid}/open").status_code == 404
    assert "Pour Claire" not in client.get("/notifications").text


def test_telegram_delivery_with_the_server_bot(client, core):
    sent = []
    core.http_transport = telegram(sent)
    core.settings.save("telegram", {"bot_token": "111:SERVER"})
    me = admin_user(core)
    client.post("/account/telegram", data={"_csrf": token(client), "chat_id": "424242"})
    nid = notify.notify(core, me["id"], "Rappel", "Arroser", "/apps/hello/")
    assert sent[0][0] == "/bot111:SERVER/sendMessage"
    body = json.loads(sent[0][1])
    assert body["chat_id"] == "424242" and body["text"] == "Rappel\nArroser"         # no public address: no link
    client.post("/admin/signin", data={"_csrf": token(client), "action": "public_url", "public_url": "https://oustal.example.org"})
    notify.notify(core, me["id"], "Rappel", "Arroser", "/apps/hello/")
    assert json.loads(sent[1][1])["text"] == "Rappel\nArroser\nhttps://oustal.example.org/apps/hello/"
    with core.db.tx() as conn:
        assert conn.execute("SELECT telegram FROM notifications WHERE id = ?", (nid,)).fetchone()[0] == "sent"


def test_telegram_own_bot_and_failures_are_recorded(client, core):
    sent = []
    core.http_transport = telegram(sent, ok=False)
    core.settings.save("telegram", {"bot_token": "111:SERVER"})
    client.post("/account/telegram", data={"_csrf": token(client), "chat_id": "7", "bot_token": "222:MINE"})
    me = admin_user(core)
    nid = notify.notify(core, me["id"], "Essai")
    assert sent[0][0] == "/bot222:MINE/sendMessage"
    with core.db.tx() as conn:
        status = conn.execute("SELECT telegram FROM notifications WHERE id = ?", (nid,)).fetchone()[0]
        raw = conn.execute("SELECT data FROM user_integrations WHERE kind = 'telegram'").fetchone()[0]
    assert status.startswith("error") and "222:MINE" not in raw
    assert notify.inbox(core, me["id"])[1] == 1                         # the inbox copy is there anyway


def test_no_telegram_without_chat_id(core):
    sent = []
    core.http_transport = telegram(sent)
    core.settings.save("telegram", {"bot_token": "111:SERVER"})
    notify.notify(core, admin_user(core)["id"], "Seulement dans Oustal")
    assert sent == []


def test_test_notification_buttons(client, core):
    client.post("/account/telegram", data={"_csrf": token(client), "chat_id": "", "test": "1"})
    items, _ = notify.inbox(core, admin_user(core)["id"])
    assert items[0]["title"] == "Essai de notification"
    member = make_member(core)
    client.post("/admin/notifications", data={"_csrf": token(client), "action": f"chat:{member['id']}",
                                              f"chat_id_{member['id']}": "999"})
    with core.db.tx() as conn:
        assert accounts.get_integration(conn, core.sealer, member["id"], "telegram")["chat_id"] == "999"
    client.post("/admin/notifications", data={"_csrf": token(client), "action": f"test:{member['id']}",
                                              f"chat_id_{member['id']}": "999"})
    assert notify.inbox(core, member["id"])[1] == 1
