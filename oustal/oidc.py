"""Single sign-on with plain OpenID Connect (authorization code + PKCE). Nothing in the sign-in path depends on a
particular identity provider (Authentik in the house); the provider is only *recognised* to show the right set-up
hints."""
import base64
import hashlib
import re
import secrets
from urllib.parse import urlencode

import httpx
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet

TIMEOUT = 8
DEFAULT_SCOPES = "openid profile email"
CALLBACK = "/auth/oidc/callback"
SIGNED_OUT = "/auth/login?out=1"


class OIDCError(Exception):
    """Carries an i18n key."""


def normalise_public_url(url):
    url = (url or "").strip().rstrip("/")
    if url and not re.match(r"^https?://", url):
        url = "https://" + url
    return url


def redirect_uris(base):
    return {"callback": base + CALLBACK, "post_logout": base + SIGNED_OUT}


def normalise_issuer(issuer):
    issuer = (issuer or "").strip()
    issuer = re.sub(r"/\.well-known/openid-configuration/?$", "", issuer)
    return issuer


def detect(issuer, doc=None):
    """Recognise the provider from the issuer and the discovery document.
    Returns {"provider": "authentik"|"keycloak"|"generic", "name", "slug"|"realm", "groups_claim"}."""
    doc = doc or {}
    text = " ".join([issuer or "", str(doc.get("issuer", "")), str(doc.get("authorization_endpoint", "")),
                     str(doc.get("end_session_endpoint", ""))])
    m = re.search(r"/application/o/([^/\s]+)/?", issuer or "") or re.search(r"/application/o/([^/\s]+)/", text)
    if m and m.group(1) not in ("authorize", "token", "userinfo"):
        return {"provider": "authentik", "name": "Authentik", "slug": m.group(1), "groups_claim": "groups"}
    m = re.search(r"/realms/([^/\s]+)", text)
    if m:
        return {"provider": "keycloak", "name": "Keycloak", "realm": m.group(1), "groups_claim": "groups"}
    return {"provider": "generic", "name": "", "groups_claim": "groups"}


def discover(issuer, transport=None):
    """Read /.well-known/openid-configuration and check it describes this issuer."""
    issuer = normalise_issuer(issuer)
    if not re.match(r"^https?://[^/\s]+", issuer):
        raise OIDCError("oidc.err.issuer")
    kw = {"timeout": TIMEOUT, "follow_redirects": True}
    if transport is not None:
        kw["transport"] = transport
    try:
        with httpx.Client(**kw) as client:
            r = client.get(issuer.rstrip("/") + "/.well-known/openid-configuration")
    except httpx.HTTPError:
        raise OIDCError("oidc.err.unreachable")
    if r.status_code != 200:
        raise OIDCError("oidc.err.status")
    try:
        doc = r.json()
    except ValueError:
        raise OIDCError("oidc.err.json")
    for key in ("issuer", "authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not doc.get(key):
            raise OIDCError("oidc.err.incomplete")
    if doc["issuer"].rstrip("/") != issuer.rstrip("/"):
        raise OIDCError("oidc.err.mismatch")
    return doc


def pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def authorization_url(conf, doc, base, state, nonce, challenge):
    q = {"response_type": "code", "client_id": conf["client_id"], "redirect_uri": base + CALLBACK, "scope": conf["scopes"],
         "state": state, "nonce": nonce, "code_challenge": challenge, "code_challenge_method": "S256"}
    sep = "&" if "?" in doc["authorization_endpoint"] else "?"
    return doc["authorization_endpoint"] + sep + urlencode(q)


def exchange(conf, doc, base, code, verifier, nonce, transport=None):
    """Trade the code for tokens and return the verified identity claims."""
    kw = {"timeout": TIMEOUT}
    if transport is not None:
        kw["transport"] = transport
    data = {"grant_type": "authorization_code", "code": code, "redirect_uri": base + CALLBACK, "code_verifier": verifier}
    methods = doc.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]
    auth = None
    if "client_secret_basic" in methods or "client_secret_post" not in methods:
        auth = (conf["client_id"], conf["client_secret"])
    else:
        data.update(client_id=conf["client_id"], client_secret=conf["client_secret"])
    try:
        with httpx.Client(**kw) as client:
            r = client.post(doc["token_endpoint"], data=data, auth=auth)
            if r.status_code != 200:
                raise OIDCError("oidc.err.token")
            tokens = r.json()
            keys = client.get(doc["jwks_uri"]).json()
            claims = _verify(tokens.get("id_token", ""), keys, doc["issuer"], conf["client_id"], nonce)
            if doc.get("userinfo_endpoint") and tokens.get("access_token") and "email" not in claims:
                u = client.get(doc["userinfo_endpoint"], headers={"Authorization": f"Bearer {tokens['access_token']}"})
                if u.status_code == 200 and u.json().get("sub") == claims.get("sub"):
                    claims = {**u.json(), **claims}
    except (httpx.HTTPError, ValueError):
        raise OIDCError("oidc.err.unreachable")
    return claims


SIGNATURES = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA"]     # never "none", never a shared secret


def _verify(id_token, jwks, issuer, client_id, nonce):
    try:
        claims = jwt.decode(id_token, KeySet.import_key_set(jwks), algorithms=SIGNATURES).claims
        jwt.JWTClaimsRegistry(leeway=60).validate(claims)            # expiry, not-before, issued-at
    except (JoseError, ValueError, KeyError, TypeError):
        raise OIDCError("oidc.err.id_token")
    aud = claims.get("aud")
    if "exp" not in claims or str(claims.get("iss", "")).rstrip("/") != issuer.rstrip("/") or client_id not in (aud if isinstance(aud, list) else [aud]):
        raise OIDCError("oidc.err.id_token")
    if not claims.get("sub") or claims.get("nonce") != nonce:
        raise OIDCError("oidc.err.id_token")
    return dict(claims)


def end_session_url(conf, doc, base):
    end = (doc or {}).get("end_session_endpoint")
    if not end:
        return None
    sep = "&" if "?" in end else "?"
    return end + sep + urlencode({"post_logout_redirect_uri": base + SIGNED_OUT, "client_id": conf["client_id"]})
