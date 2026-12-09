import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path
from time import time
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from markinit import chatgpt_auth
from markinit.chatgpt_auth import ChatGPTAuth, ChatGPTAuthError


ISSUER = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
CALLBACK = "http://127.0.0.1:1455/api/settings/oauth/chatgpt/callback"
CLIENT_ID = "oaiapp_markinit_test"
SCOPES = "chatgpt.tokens.use.direct email offline_access openid profile resource.invoke"
EMAIL = "markinit@example.invalid"


@pytest.fixture(scope="module")
def signing_keys():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    unrelated = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    jwk.update(kid="openai-mock-key", use="sig", alg="RS256")
    return key, unrelated, jwk


class OAuthServer:
    def __init__(self, path, signing_keys):
        self.path = path
        self.key, self.unrelated_key, self.jwk = signing_keys
        self.requests = []
        self.authorization = {}
        self.claims = {}
        self.initial_fields = {}
        self.token_error = None
        self.refresh_delay = 0
        self.refresh_response = None
        self.revocation_codes = iter([200])
        self.revocation_url = f"{ISSUER}/api/accounts/oauth/revoke"
        self.bad_signature = False
        self.signing_kid = self.jwk["kid"]

    def adapter(self, redirect_uri=CALLBACK):
        return ChatGPTAuth(self.path, redirect_uri, transport=httpx.MockTransport(self.handle))

    def start(self, adapter):
        url = urlsplit(adapter.start())
        assert (url.scheme, url.netloc, url.path) == ("https", "auth.openai.com", "/api/accounts/authorize")
        self.authorization = dict(parse_qs(url.query))
        return self.authorization

    async def complete(self, adapter, client_id=CLIENT_ID):
        await adapter.callback("mock-auth-code", self.authorization["state"][0], client_id, None)

    def sign_in(self, adapter):
        self.start(adapter)
        asyncio.run(self.complete(adapter))

    async def handle(self, request):
        assert request.url.scheme == "https"
        assert request.url.host == "auth.openai.com"
        assert not request.url.query
        assert "cookie" not in request.headers
        assert "authorization" not in request.headers
        path = request.url.path
        form = {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
        self.requests.append((request.method, path, form))
        if path == "/.well-known/jwks.json":
            return httpx.Response(200, json={"keys": [self.jwk]})
        if path == "/.well-known/openid-configuration":
            return httpx.Response(200, json={"issuer": ISSUER, "revocation_endpoint": self.revocation_url})
        if path == "/api/accounts/oauth/revoke":
            status = next(self.revocation_codes)
            if status == 0:
                raise httpx.ConnectError("Mock failure with private diagnostic text", request=request)
            return httpx.Response(status)
        assert path == "/api/accounts/oauth/token"
        assert request.headers["content-type"] == "application/x-www-form-urlencoded"
        if form["grant_type"] == "refresh_token":
            await asyncio.sleep(self.refresh_delay)
            if self.refresh_response is not None:
                return self.refresh_response
            return httpx.Response(200, json={
                "access_token": "rotated-access", "refresh_token": "rotated-refresh",
                "expires_in": 3600, "token_type": "Bearer",
            })
        if self.token_error:
            return httpx.Response(400, json={"error": self.token_error, "error_description": "private detail"})
        now = int(time())
        claims = {
            "iss": ISSUER, "aud": form["client_id"], "sub": "mock-subject", "email": EMAIL,
            "nonce": self.authorization["nonce"][0], "iat": now, "exp": now + 300,
        }
        claims.update(self.claims)
        identity = jwt.encode(
            claims, self.unrelated_key if self.bad_signature else self.key, algorithm="RS256",
            headers={"kid": self.signing_kid, "jku": "https://untrusted.invalid/jwks"},
        )
        data = {
            "id_token": identity, "access_token": "mock-access", "refresh_token": "mock-refresh",
            "token_type": "Bearer", "expires_in": 3600, "scope": SCOPES,
        }
        data.update(self.initial_fields)
        return httpx.Response(200, json=data)


@pytest.fixture
def oauth(tmp_path, signing_keys):
    return OAuthServer(tmp_path / "oauth" / "chatgpt.json", signing_keys)


def test_registration_pkce_persistence_and_returning_signin(oauth):
    adapter = oauth.adapter()
    initial = oauth.start(adapter)
    assert set(initial["scope"][0].split()) == set(SCOPES.split())
    assert initial["client_id"] == ["dynamic_agent_client"]
    assert initial["agent_name_hint"] == ["Markinit"]
    assert initial["response_type"] == ["code"]
    assert initial["resource"] == [RESOURCE]
    assert initial["redirect_uri"] == [CALLBACK]
    assert initial["code_challenge_method"] == ["S256"]
    assert UUID(initial["ext_agent_host_id"][0]).version == 4
    assert "code_verifier" not in initial
    assert not oauth.requests
    # Start and callback can be handled by different workers.
    asyncio.run(oauth.complete(oauth.adapter()))

    method, path, form = oauth.requests[0]
    assert (method, path) == ("POST", "/api/accounts/oauth/token")
    verifier = form.pop("code_verifier")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    assert initial["code_challenge"] == [challenge]
    assert form == {
        "grant_type": "authorization_code", "client_id": CLIENT_ID, "code": "mock-auth-code",
        "redirect_uri": CALLBACK, "resource": RESOURCE,
    }
    vault = json.loads(oauth.path.read_text())
    assert vault["pending"] is None
    assert oauth.path.stat().st_mode & 0o777 == 0o600
    assert oauth.path.parent.stat().st_mode & 0o777 == 0o700
    assert adapter.status() == {"connected": True, "status": "connected", "email": EMAIL}
    assert asyncio.run(adapter.access_token()) == "mock-access"

    different_port = oauth.adapter(CALLBACK.replace(":1455/", ":54321/"))
    returning = oauth.start(different_port)
    assert returning["client_id"] == [CLIENT_ID]
    assert returning["ext_agent_host_id"] == initial["ext_agent_host_id"]
    assert returning["login_hint"] == [EMAIL]
    assert returning["id_token_hint"] == [vault["account"]["id_token"]]
    assert "agent_name_hint" not in returning and "prompt" not in returning
    for param in ("nonce", "state", "code_challenge"):
        assert returning[param] != initial[param]
    asyncio.run(oauth.complete(different_port, client_id=None))
    with pytest.raises(ChatGPTAuthError, match="callback path"):
        oauth.start(oauth.adapter("http://127.0.0.1:1455/another/callback"))


@pytest.mark.parametrize("redirect", [
    "http://localhost:1455/callback", "http://[::1]:1455/callback", "http://127.0.0.2/callback",
    "https://127.0.0.1:1455/callback", "http://127.0.0.1@example.org/callback",
    "http://127.0.0.1/callback?extra=1", "http://127.0.0.1/callback#fragment",
    "http://127.0.0.1:65536/callback", "http://127.0.0.1/../callback",
])
def test_loopback_callback_restrictions(oauth, redirect):
    with pytest.raises(ChatGPTAuthError, match="callback"):
        oauth.adapter(redirect)


def test_callback_state_denial_replay_and_expiry(oauth, monkeypatch):
    clock = [time()]
    monkeypatch.setattr(chatgpt_auth, "time", lambda: clock[0])
    adapter = oauth.adapter()
    state = oauth.start(adapter)["state"][0]
    with pytest.raises(ChatGPTAuthError, match="state is invalid"):
        asyncio.run(adapter.callback("mock-auth-code", "x" * 43, CLIENT_ID, "access_denied"))
    with pytest.raises(ChatGPTAuthError, match="declined"):
        asyncio.run(adapter.callback("mock-auth-code", state, CLIENT_ID, "access_denied"))
    with pytest.raises(ChatGPTAuthError, match="state is invalid"):
        asyncio.run(oauth.complete(adapter))
    oauth.start(adapter)
    clock[0] += 601
    with pytest.raises(ChatGPTAuthError, match="state is invalid or expired"):
        asyncio.run(oauth.complete(adapter))
    assert not oauth.requests
    assert adapter.status()["status"] == "disconnected"


@pytest.mark.parametrize("client_id", [None, "dynamic_agent_client", "bad\r\nclient"])
def test_registration_requires_issued_client(oauth, client_id):
    adapter = oauth.adapter()
    oauth.start(adapter)
    with pytest.raises(ChatGPTAuthError, match="issued ChatGPT client ID"):
        asyncio.run(oauth.complete(adapter, client_id))
    assert not oauth.requests


def test_invalid_grant_retries_with_issued_client_and_fresh_pkce(oauth):
    adapter = oauth.adapter()
    initial = oauth.start(adapter)
    oauth.token_error = "invalid_grant"
    with pytest.raises(ChatGPTAuthError, match="Start a new sign-in"):
        asyncio.run(oauth.complete(adapter))
    assert adapter.status()["status"] == "disconnected"
    retry = oauth.start(oauth.adapter())
    assert retry["client_id"] == [CLIENT_ID]
    assert retry["state"] != initial["state"]
    assert retry["code_challenge"] != initial["code_challenge"]
    assert "agent_name_hint" not in retry
    oauth.token_error = None
    asyncio.run(oauth.complete(adapter, client_id=None))
    assert adapter.status()["connected"]


@pytest.mark.parametrize("claims", [
    {"iss": "https://untrusted.invalid"}, {"aud": "another-app"},
    {"nonce": "another-nonce"}, {"exp": 1}, {"iat": 9_000_000_000},
    {"sub": " "}, {"exp": "9999999999"}, {"aud": [CLIENT_ID, "other"], "azp": "other"},
])
def test_id_claims_are_verified(oauth, claims):
    oauth.claims = claims
    adapter = oauth.adapter()
    oauth.start(adapter)
    with pytest.raises(ChatGPTAuthError, match="ID token could not be verified"):
        asyncio.run(oauth.complete(adapter))
    assert not adapter.status()["connected"]
    assert asyncio.run(adapter.access_token()) is None
    assert json.loads(oauth.path.read_text())["account"] is None


@pytest.mark.parametrize("invalid_key", ["bad_signature", "unknown_kid", "wrong_use"])
def test_id_signature_resolves_only_published_key(oauth, invalid_key):
    if invalid_key == "bad_signature":
        oauth.bad_signature = True
    elif invalid_key == "unknown_kid":
        oauth.signing_kid = "another-kid"
    else:
        oauth.jwk = {**oauth.jwk, "use": "enc"}
    adapter = oauth.adapter()
    oauth.start(adapter)
    with pytest.raises(ChatGPTAuthError, match="ID token could not be verified"):
        asyncio.run(oauth.complete(adapter))
    assert [path for _, path, _ in oauth.requests] == [
        "/api/accounts/oauth/token", "/.well-known/jwks.json",
    ]


def test_returning_callback_cannot_change_registration_or_identity(oauth):
    adapter = oauth.adapter()
    oauth.sign_in(adapter)
    oauth.requests.clear()
    oauth.start(adapter)
    with pytest.raises(ChatGPTAuthError, match="client ID did not match"):
        asyncio.run(oauth.complete(adapter, client_id="oaiapp_different"))
    assert not oauth.requests

    oauth.start(adapter)
    oauth.claims = {"sub": "different-subject"}
    oauth.initial_fields = {"access_token": "different-account-access"}
    with pytest.raises(ChatGPTAuthError, match="identity did not match"):
        asyncio.run(oauth.complete(adapter, client_id=None))
    assert asyncio.run(adapter.access_token()) == "mock-access"


@pytest.mark.parametrize("granted", ["email openid profile resource.invoke", "chatgpt.tokens.use.direct"])
def test_identity_without_inference_grant_is_kept(oauth, granted):
    oauth.initial_fields = {"scope": granted}
    adapter = oauth.adapter()
    oauth.sign_in(adapter)
    assert adapter.status() == {"connected": False, "status": "plan_disabled", "email": EMAIL}
    assert asyncio.run(adapter.access_token()) is None
    retry = oauth.start(adapter)
    assert retry["client_id"] == [CLIENT_ID]
    assert retry["scope"] == [SCOPES]
    assert retry["prompt"] == ["consent"]


def test_refresh_after_earliest_time_rotates_atomically_and_serializes(oauth, monkeypatch):
    clock = [time()]
    monkeypatch.setattr(chatgpt_auth, "time", lambda: clock[0])
    oauth.initial_fields = {"earliest_refresh_at": int(clock[0]) + 3580}
    oauth.refresh_delay = 0.03
    adapter = oauth.adapter()
    oauth.sign_in(adapter)
    oauth.requests.clear()
    clock[0] += 3560
    assert asyncio.run(adapter.access_token()) == "mock-access"
    assert not oauth.requests

    async def concurrent_refresh():
        return await asyncio.gather(adapter.access_token(), oauth.adapter().access_token())

    clock[0] += 25
    assert asyncio.run(concurrent_refresh()) == ["rotated-access", "rotated-access"]
    assert oauth.requests == [("POST", "/api/accounts/oauth/token", {
        "grant_type": "refresh_token", "client_id": CLIENT_ID,
        "refresh_token": "mock-refresh", "resource": RESOURCE,
    })]
    vault = json.loads(oauth.path.read_text())
    tokens = vault["account"]["tokens"]
    assert (tokens["access_token"], tokens["refresh_token"]) == ("rotated-access", "rotated-refresh")
    assert tokens["refresh_expires_at"] == clock[0] + 30 * 86400


def test_refresh_scope_reduction_disables_inference(oauth, monkeypatch):
    clock = [time()]
    monkeypatch.setattr(chatgpt_auth, "time", lambda: clock[0])
    adapter = oauth.adapter()
    oauth.sign_in(adapter)
    oauth.refresh_response = httpx.Response(200, json={
        "access_token": "new-access", "refresh_token": "new-refresh", "expires_in": 3600,
        "token_type": "Bearer", "scope": "openid email profile offline_access",
    })
    clock[0] += 3601
    assert asyncio.run(adapter.access_token()) is None
    assert adapter.status()["status"] == "plan_disabled"
    assert json.loads(oauth.path.read_text())["account"]["tokens"]["refresh_token"] == "new-refresh"


def test_refresh_outage_preserves_tokens_and_terminal_error_clears_them(oauth, monkeypatch):
    clock = [time()]
    monkeypatch.setattr(chatgpt_auth, "time", lambda: clock[0])
    adapter = oauth.adapter()
    oauth.sign_in(adapter)
    before = oauth.path.read_bytes()
    oauth.refresh_response = httpx.Response(503)
    clock[0] += 3560
    assert asyncio.run(adapter.access_token()) == "mock-access"
    clock[0] += 80
    assert asyncio.run(adapter.access_token()) is None
    assert oauth.path.read_bytes() == before

    oauth.refresh_response = httpx.Response(400, json={"error": {"code": "refresh_token_reused"}})
    assert asyncio.run(adapter.access_token()) is None
    assert adapter.status() == {"connected": False, "status": "reauthorization_required"}
    assert b"mock-refresh" not in oauth.path.read_bytes()
    returning = oauth.start(adapter)
    assert returning["client_id"] == [CLIENT_ID]
    assert "id_token_hint" not in returning


def test_expired_refresh_token_is_not_sent(oauth, monkeypatch):
    clock = [time()]
    monkeypatch.setattr(chatgpt_auth, "time", lambda: clock[0])
    adapter = oauth.adapter()
    oauth.sign_in(adapter)
    oauth.requests.clear()
    clock[0] += 30 * 86400 + 1
    assert asyncio.run(adapter.access_token()) is None
    assert adapter.status()["status"] == "reauthorization_required"
    assert not oauth.requests


def test_successful_refresh_without_replacement_requires_sign_in(oauth, monkeypatch):
    clock = [time()]
    monkeypatch.setattr(chatgpt_auth, "time", lambda: clock[0])
    adapter = oauth.adapter()
    oauth.sign_in(adapter)
    oauth.refresh_response = httpx.Response(200, json={
        "access_token": "new-access", "expires_in": 3600, "token_type": "Bearer",
    })
    clock[0] += 3560
    assert asyncio.run(adapter.access_token()) is None
    assert adapter.status()["status"] == "reauthorization_required"
    assert b"mock-refresh" not in oauth.path.read_bytes()


@pytest.mark.parametrize("codes,expected", [([0, 200], "disconnected"), ([503, 503], "revocation_unconfirmed")])
def test_disconnect_retries_then_clears_secrets_and_preserves_registration(oauth, codes, expected):
    adapter = oauth.adapter()
    oauth.sign_in(adapter)
    initial_host = oauth.authorization["ext_agent_host_id"]
    oauth.start(adapter)
    oauth.requests.clear()
    oauth.revocation_codes = iter(codes)
    asyncio.run(adapter.disconnect())
    revoke = ("POST", "/api/accounts/oauth/revoke", {
        "token": "mock-refresh", "token_type_hint": "refresh_token", "client_id": CLIENT_ID,
    })
    assert oauth.requests == [("GET", "/.well-known/openid-configuration", {}), revoke, revoke]
    status = oauth.adapter().status()
    assert status["status"] == expected and not status["connected"]
    if expected == "revocation_unconfirmed":
        assert "ChatGPT Settings" in status["message"]
    assert asyncio.run(adapter.access_token()) is None
    vault = json.loads(oauth.path.read_text())
    assert vault["account"]["tokens"] is None
    assert vault["account"]["id_token"] is None
    assert vault["pending"] is None
    returning = oauth.start(adapter)
    assert returning["ext_agent_host_id"] == initial_host
    assert returning["client_id"] == [CLIENT_ID]
    assert "id_token_hint" not in returning


def test_revocation_discovery_cannot_send_credentials_to_another_origin(oauth):
    oauth.revocation_url = "https://auth.openai.com@untrusted.invalid/revoke"
    adapter = oauth.adapter()
    oauth.sign_in(adapter)
    oauth.requests.clear()
    asyncio.run(adapter.disconnect())
    assert adapter.status()["status"] == "revocation_unconfirmed"
    assert oauth.requests == [("GET", "/.well-known/openid-configuration", {})]


def test_insecure_or_symlinked_storage_fails_closed(oauth):
    adapter = oauth.adapter()
    oauth.sign_in(adapter)
    oauth.path.chmod(0o644)
    assert adapter.status()["status"] == "storage_unavailable"
    assert asyncio.run(adapter.access_token()) is None
    with pytest.raises(ChatGPTAuthError, match="storage is unavailable"):
        adapter.start()

    destination = Path(oauth.path.parent / "private.json")
    oauth.path.chmod(0o600)
    oauth.path.rename(destination)
    os.symlink(destination, oauth.path)
    assert adapter.status()["status"] == "storage_unavailable"
    assert asyncio.run(adapter.access_token()) is None


@pytest.mark.parametrize("behavior", ["redirect", "oversized", "timeout"])
def test_oauth_responses_are_bounded_and_errors_are_sanitized(oauth, monkeypatch, behavior):
    monkeypatch.setattr(chatgpt_auth, "_HTTP_TIMEOUT", 0.02)
    requests = []

    async def handler(request):
        requests.append(request.url.host)
        if behavior == "redirect":
            return httpx.Response(307, headers={"Location": "https://untrusted.invalid/"})
        if behavior == "oversized":
            return httpx.Response(200, content=b"private" * 100_000)
        await asyncio.sleep(1)
        raise AssertionError("Request deadline was not enforced")

    adapter = ChatGPTAuth(oauth.path, CALLBACK, transport=httpx.MockTransport(handler))
    oauth.start(adapter)
    with pytest.raises(ChatGPTAuthError) as exc:
        asyncio.run(oauth.complete(adapter))
    assert "private" not in str(exc.value)
    assert "mock-auth-code" not in str(exc.value)
    assert requests == ["auth.openai.com"]
