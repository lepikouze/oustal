"""Admin settings (LLM server, Hermes per account, sign-in, e-mail, Telegram, store) and account preferences."""
import json
import smtplib

import httpx

from conftest import admin_user, make_member, token
from oustal import accounts
from oustal_sdk.testing import password_for


def models_server(models, status=200, seen=None):
    def handler(request):
        if seen is not None:
            seen.append((str(request.url), request.headers.get("authorization")))
        if request.url.path.endswith("/models"):
            return httpx.Response(status, json={"object": "list", "data": [{"id": m} for m in models]})
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def raw_settings(core, key):
    with core.db.tx() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else ""


def provider_rows(core):
    with core.db.tx() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM ai_providers ORDER BY id").fetchall()]


def test_compatible_provider_models_and_default(client, core):
    from oustal.ai import providers
    seen = []
    core.http_transport = models_server(["gemma-4-26b-a4b", "qwen3.8-27b", "qwen3.8-flash-next"], seen=seen)
    r = client.post("/admin/providers", data={"_csrf": token(client), "kind": "openai_compatible", "name": "Maison",
                                              "base_url": "http://llm.lan:8080/v1/", "api_key": "k-123", "local": "1"},
                    follow_redirects=False)
    assert r.status_code == 303
    p = providers.all_providers(core)[0]
    assert p["url"] == "http://llm.lan:8080/v1" and [m["id"] for m in p["catalogue"]] == ["gemma-4-26b-a4b", "qwen3.8-27b", "qwen3.8-flash-next"]
    assert p["local"] and p["name"] == "Maison"
    assert seen == [("http://llm.lan:8080/v1/models", "Bearer k-123")]
    assert "k-123" not in json.dumps(provider_rows(core))                     # encrypted at rest
    page = client.get("/admin?tab=models").text
    assert "qwen3.8-flash-next" in page and "k-123" not in page
    client.post(f"/admin/providers/{p['id']}", data={"_csrf": token(client), "action": "models",
                                                     "models": ["gemma-4-26b-a4b", "qwen3.8-27b"]})
    client.post("/admin/models/defaults", data={"_csrf": token(client), "chat": f"p{p['id']}:gemma-4-26b-a4b"})
    p = providers.all_providers(core)[0]
    assert p["selected"] == ["gemma-4-26b-a4b", "qwen3.8-27b"]
    with core.db.tx() as conn:
        assert providers.defaults(conn)["chat"] == f"p{p['id']}:gemma-4-26b-a4b"
        assert [c["model"] for c in providers.choices(core, conn)] == ["gemma-4-26b-a4b", "qwen3.8-27b"]
    # Every model ticked again means "all", so new ones appear automatically.
    client.post(f"/admin/providers/{p['id']}", data={"_csrf": token(client), "action": "models",
                                                     "models": [m["id"] for m in p["catalogue"]]})
    assert providers.all_providers(core)[0]["selected"] is None
    # A default that is not offered is refused.
    r = client.post("/admin/models/defaults", data={"_csrf": token(client), "chat": "p99:nope"})
    assert r.status_code == 422


def test_provider_errors_are_reported(client, core):
    from oustal.ai import providers
    core.http_transport = models_server([], status=401)
    client.post("/admin/providers", data={"_csrf": token(client), "kind": "openai_compatible", "base_url": "http://llm.lan/v1"})
    assert providers.all_providers(core)[0]["last_error"] == "llm.err.auth"
    assert "Le serveur refuse la clé." in client.get("/admin?tab=models").text
    r = client.post("/admin/providers", data={"_csrf": token(client), "kind": "openai_compatible", "base_url": "ftp://x"},
                    follow_redirects=False)
    assert r.status_code == 303 and len(providers.all_providers(core)) == 1


def test_default_model_per_person_and_hermes(client, core):
    from oustal.ai import providers
    core.http_transport = models_server(["gemma-4-26b-a4b", "qwen3.8-27b"])
    with core.db.tx() as conn:
        pid = providers.create(core, conn, "openai_compatible", "Maison", "http://llm/v1")
    providers.refresh(core, pid)
    with core.db.tx() as conn:
        providers.set_defaults(conn, {"chat": f"p{pid}:qwen3.8-27b"})
    me = admin_user(core)
    with core.db.tx() as conn:
        assert providers.default_for(core, conn, me) == f"p{pid}:qwen3.8-27b"            # household default
    client.post("/account/preferences", data={"_csrf": token(client), "lang": "", "theme": "dark",
                                              "timezone": "Europe/Paris", "default_model": f"p{pid}:gemma-4-26b-a4b"})
    me = admin_user(core)
    assert me["theme"] == "dark" and me["settings"]["default_model"] == f"p{pid}:gemma-4-26b-a4b"
    assert 'class="dark"' in client.get("/today").text
    assert '<optgroup label="Maison">' in client.get("/account").text
    # Hermes, set by the admin for this account, becomes a choice; its token is encrypted.
    client.post(f"/admin/hermes/{me['id']}", data={"_csrf": token(client), "action": "save",
                                                   "url": "http://hermes.lan:8642/v1", "token": "hermes-secret"})
    with core.db.tx() as conn:
        raw = conn.execute("SELECT data FROM user_integrations WHERE user_id = ? AND kind = 'hermes'", (me["id"],)).fetchone()[0]
        choices = [c["value"] for c in providers.choices(core, conn, me)]
    assert "hermes-secret" not in raw and json.loads(raw)["url"] == "http://hermes.lan:8642/v1"
    assert choices == [f"p{pid}:gemma-4-26b-a4b", f"p{pid}:qwen3.8-27b", "hermes"]
    client.post("/account/preferences", data={"_csrf": token(client), "lang": "", "theme": "dark", "default_model": "hermes"})
    assert admin_user(core)["settings"]["default_model"] == "hermes"
    # Choosing something not offered is ignored.
    client.post("/account/preferences", data={"_csrf": token(client), "lang": "", "theme": "dark", "default_model": "gpt-9"})
    assert "default_model" not in admin_user(core)["settings"]
    # The Hermes test reaches its /models with the token
    seen = []
    core.http_transport = models_server(["hermes-agent"], seen=seen)
    client.post(f"/admin/hermes/{me['id']}", data={"_csrf": token(client), "action": "test", "url": "http://hermes.lan:8642/v1"})
    assert seen == [("http://hermes.lan:8642/v1/models", "Bearer hermes-secret")]
    assert "Relié : http://hermes.lan:8642/v1" in client.get("/account").text


def test_hermes_is_per_person(client, core):
    member = make_member(core)
    client.post(f"/admin/hermes/{member['id']}", data={"_csrf": token(client), "action": "save",
                                                       "url": "http://claire-hermes/v1", "token": "t"})
    admin_id = admin_user(core)["id"]
    with core.db.tx() as conn:
        assert accounts.get_integration(conn, core.sealer, member["id"], "hermes")["url"] == "http://claire-hermes/v1"
        assert not accounts.get_integration(conn, core.sealer, admin_id, "hermes")["configured"]


def test_oidc_and_public_url_settings(client, core):
    client.post("/admin/signin", data={"_csrf": token(client), "action": "save", "enabled": "1",
                                           "issuer": "https://auth.lan/application/o/oustal/", "client_id": "cid"})
    assert core.settings.get("oidc")["enabled"] is False                   # refused: no secret
    client.post("/admin/signin", data={"_csrf": token(client), "action": "save", "enabled": "1",
                                       "issuer": "https://auth.lan/application/o/oustal/", "client_id": "cid",
                                       "client_secret": "csecret", "button": "Authentik"})
    conf = core.settings.get("oidc")
    assert conf["enabled"] and conf["client_secret"] == "csecret" and "csecret" not in raw_settings(core, "oidc")
    page = client.get("/admin?tab=signin").text
    assert "Fournisseur reconnu : Authentik" in page and "/auth/oidc/callback" in page and "csecret" not in page
    client.post("/admin/signin", data={"_csrf": token(client), "action": "public_url", "public_url": "oustal.example.org"})
    assert core.public_url() == "https://oustal.example.org"
    assert "https://oustal.example.org/auth/oidc/callback" in client.get("/admin?tab=signin").text
    # Saving again without the secret keeps it.
    client.post("/admin/signin", data={"_csrf": token(client), "action": "save", "enabled": "1",
                                       "issuer": "https://auth.lan/application/o/oustal/", "client_id": "cid"})
    assert core.settings.get("oidc")["client_secret"] == "csecret"


def test_smtp_settings_and_test_mail(client, core, monkeypatch):
    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            sent.append(("connect", host, port))

        def starttls(self, context=None):
            sent.append(("starttls",))

        def login(self, user, password):
            sent.append(("login", user, password))

        def send_message(self, msg):
            sent.append(("send", msg["To"], msg["From"]))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    client.post("/admin/email", data={"_csrf": token(client), "action": "test", "host": "smtp.lan", "port": "587",
                                      "username": "oustal", "password": password_for("mail"), "from_addr": "oustal@example.org",
                                      "from_name": "Oustal", "starttls": "1", "test_to": "louis@example.org"})
    assert sent == [("connect", "smtp.lan", 587), ("starttls",), ("login", "oustal", password_for("mail")),
                    ("send", "louis@example.org", "Oustal <oustal@example.org>")]
    assert password_for("mail") not in raw_settings(core, "smtp")
    assert password_for("mail") not in client.get("/admin?tab=email").text


def test_store_and_telegram_settings_are_sealed(client, core):
    client.post("/admin/registries", data={"_csrf": token(client), "action": "add", "kind": "forgejo", "trust": "1",
                                           "address": "https://git.example.org/lepikouze/", "token": "pkg-token"})
    row = next(r for r in core.store.registries.rows() if r["kind"] == "forgejo")
    assert row["address"] == "https://git.example.org/lepikouze" and core.store.registries.reader(row["id"]).token == "pkg-token"
    with core.db.tx() as conn:
        assert "pkg-token" not in conn.execute("SELECT token FROM registries").fetchone()[0]
    client.post("/admin/notifications", data={"_csrf": token(client), "action": "bot", "bot_token": "123:ABC"})
    assert core.settings.get("telegram")["bot_token"] == "123:ABC" and "123:ABC" not in raw_settings(core, "telegram")
    client.post("/admin/notifications", data={"_csrf": token(client), "action": "bot", "bot_token": "", "clear_token": "1"})
    assert core.settings.get("telegram")["bot_token"] == ""


def test_profile_language_and_sidebar(client, core):
    client.post("/account/profile", data={"_csrf": token(client), "display_name": "Louis M", "email": "louis@example.org",
                                          "avatar_color": "#10B981"})
    me = admin_user(core)
    assert me["name"] == "Louis M" and me["color"] == "#10B981"
    assert "o-av-10b981" in client.get("/account").text
    client.post("/account/preferences", data={"_csrf": token(client), "lang": "en", "theme": "light"})
    assert '<html lang="en" class=""' in client.get("/today").text and "Customise" in client.get("/today").text
    r = client.post("/account/sidebar", data={"_csrf": token(client), "collapsed": "1"}, headers={"X-Requested-With": "fetch"})
    assert r.json() == {"collapsed": True}
    assert "o-shell is-collapsed" in client.get("/today").text
    r = client.post("/account/theme", data={"_csrf": token(client), "theme": "dark"}, headers={"X-Requested-With": "fetch"})
    assert r.json() == {"theme": "dark"} and admin_user(core)["theme"] == "dark"
    assert client.post("/account/theme", data={"_csrf": token(client), "theme": "pink"}).status_code == 400


def test_recent_activity_lists_sign_ins(client):
    page = client.get("/account").text
    assert "Connexion" in page and "testclient" in page
