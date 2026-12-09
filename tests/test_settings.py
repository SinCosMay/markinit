import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from markinit.api import create_app
from markinit.settings import ProviderSettings

LOCAL = "http://127.0.0.1:8000"
EXAMPLE_KEY = "fixture-credential-never-returned"
PROFILES = {
    "default": {"provider": "openai", "model": "synthetic-openai", "effort": "high"},
    "roles": {"bear": {"provider": "anthropic", "model": "synthetic-claude", "effort": "low"}},
}


def configure(monkeypatch, tmp_path, *, public=False, storage="configured"):
    monkeypatch.setenv("MARKINIT_LOCAL_SETTINGS", "1")
    monkeypatch.setenv("MARKINIT_LOCAL_SETTINGS_DIR", str(tmp_path / "settings"))
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1" if public else "0")
    monkeypatch.setenv("MARKINIT_LOCAL_ORIGIN", LOCAL)
    for name in ("MARKINIT_LOCAL_VAULT_KEY", "MARKINIT_LOCAL_PERSIST_API_KEYS",
                 "OPENAI_API_KEY", "MARKINIT_OPENAI_API_KEY", "ANTHROPIC_API_KEY", "MARKINIT_ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    if storage == "configured":
        monkeypatch.setenv("MARKINIT_LOCAL_VAULT_KEY", Fernet.generate_key().decode())
    if storage == "generated":
        monkeypatch.setenv("MARKINIT_LOCAL_PERSIST_API_KEYS", "1")


def configured_client(tmp_path, *, peer="127.0.0.1"):
    return TestClient(create_app(str(tmp_path / "settings.sqlite")), base_url=LOCAL, client=(peer, 50_000))


def client(monkeypatch, tmp_path):
    configure(monkeypatch, tmp_path)
    return configured_client(tmp_path)


def connection(view, provider):
    return next(row for row in view["providers"] if row["id"] == provider)


def test_local_credentials_are_opaque_encrypted_and_routed_by_role(monkeypatch, tmp_path):
    with client(monkeypatch, tmp_path) as app:
        view = app.get("/api/settings").json()
        assert view["editable"] and view["storage"] == "encrypted"
        for provider in ("openai", "anthropic"):
            result = app.put(f"/api/settings/credentials/{provider}", json={"api_key": EXAMPLE_KEY})
            assert result.status_code == 200
            assert EXAMPLE_KEY not in result.text
        assert app.put("/api/settings", json=PROFILES).status_code == 200
        result = app.get("/api/settings").json()
        assert result["default"]["model"] == "synthetic-openai"
        assert result["roles"]["bear"]["provider"] == "anthropic"
        vault = tmp_path / "settings" / "providers.enc"
        assert EXAMPLE_KEY.encode() not in vault.read_bytes()
        assert vault.stat().st_mode & 0o777 == 0o600
        assert app.app.state.settings.vault.read().keys["openai"] == EXAMPLE_KEY
        assert app.delete("/api/settings/credentials/openai").status_code == 200
        assert not connection(app.get("/api/settings").json(), "openai")["connected"]


def test_nonlocal_and_public_requests_cannot_mutate_or_start_oauth(monkeypatch, tmp_path):
    configure(monkeypatch, tmp_path, public=True, storage="generated")
    monkeypatch.setenv("OPENAI_API_KEY", EXAMPLE_KEY)
    monkeypatch.setenv("OPENAI_MODEL", "private-env-model")
    monkeypatch.setenv("GOOGLE_API_KEY", EXAMPLE_KEY)
    monkeypatch.setenv("MARKINIT_GOOGLE_ADC", "1")
    monkeypatch.setenv("MARKINIT_DEFAULT_PROVIDER", "chatgpt")
    monkeypatch.setenv("MARKINIT_CHATGPT_MODEL", "private-chatgpt-model")
    monkeypatch.setenv("MARKINIT_BEAR_PROVIDER", "gemini-adc")
    monkeypatch.setenv("MARKINIT_BEAR_MODEL", "private-adc-model")
    with configured_client(tmp_path) as app:
        response = app.get("/api/settings").raise_for_status()
        view = response.json()
        assert not view["editable"] and view["storage"] == "server"
        assert view["default"] is None and not view["roles"]
        assert all(not row["connected"] and not row["auth_methods"] for row in view["providers"])
        assert EXAMPLE_KEY not in response.text and "private-" not in response.text
        assert app.app.state.settings.vault is None and app.app.state.settings.chatgpt is None
        assert app.app.state.settings.key("openai") == "" and app.app.state.settings.key("gemini") == ""
        assert not app.get("/api/health").json()["frontier_configured"]
        assert app.put("/api/settings/credentials/openai", json={"api_key": EXAMPLE_KEY}).status_code == 404
        assert app.put("/api/settings", json=PROFILES).status_code == 404
        assert app.delete("/api/settings/credentials/openai").status_code == 404
        assert app.get("/api/settings/models/openai").status_code == 404
        assert app.post("/api/settings/test/openai", json={"model": "synthetic-openai"}).status_code == 404
        assert app.post("/api/settings/google/connect", json={}).status_code == 404
        for route in ("start", "callback"):
            response = app.get(f"/api/settings/oauth/chatgpt/{route}", follow_redirects=False)
            assert response.status_code == 404 and "location" not in response.headers
        assert not (tmp_path / "settings").exists()

    configure(monkeypatch, tmp_path / "remote")
    with configured_client(tmp_path / "remote", peer="203.0.113.2") as app:
        assert not app.get("/api/settings").json()["editable"]
        assert app.put("/api/settings", json=PROFILES).status_code == 404


def test_google_application_default_credentials_require_local_connection(monkeypatch, tmp_path):
    import asyncio
    from types import SimpleNamespace

    import google.auth

    configure(monkeypatch, tmp_path)
    monkeypatch.setenv("MARKINIT_GOOGLE_ADC", "1")
    lookups = []

    def default(**options):
        lookups.append(options)
        return SimpleNamespace(token="fixture-bearer", valid=True, quota_project_id="fixture-project"), None

    monkeypatch.setattr(google.auth, "default", default)
    with configured_client(tmp_path) as app:
        settings = app.app.state.settings
        assert asyncio.run(settings.config("gemini-adc")) is None
        assert not lookups
        app.post("/api/settings/google/connect", json={}).raise_for_status()
    settings = ProviderSettings()
    config = asyncio.run(settings.config("gemini-adc"))
    assert config.api_key == "fixture-bearer" and config.quota_project == "fixture-project"
    assert len(lookups) == 1
    asyncio.run(settings.disconnect("gemini-adc"))
    settings = ProviderSettings()
    assert asyncio.run(settings.config("gemini-adc")) is None
    assert len(lookups) == 1


def test_public_accepts_only_explicit_project_inference_configuration(monkeypatch, tmp_path):
    import asyncio

    configure(monkeypatch, tmp_path, public=True)
    monkeypatch.setenv("MARKINIT_DEFAULT_PROVIDER", "openai")
    monkeypatch.setenv("MARKINIT_OPENAI_MODEL", "public-fixture-model")
    monkeypatch.setenv("MARKINIT_OPENAI_API_KEY", EXAMPLE_KEY)
    monkeypatch.setenv("OPENAI_BASE_URL", "https://private.example/v1")
    settings = ProviderSettings()
    config = asyncio.run(settings.debate_configs())["default"]
    assert config.api_key == EXAMPLE_KEY and config.base_url == "https://api.openai.com/v1"
    assert EXAMPLE_KEY not in json.dumps(settings.view())


def test_oauth_uses_documented_authorization_and_rejects_cross_origin_settings(monkeypatch, tmp_path):
    with client(monkeypatch, tmp_path) as app:
        blocked = app.put("/api/settings/credentials/openai", json={"api_key": EXAMPLE_KEY},
                          headers={"origin": "https://external.example"})
        assert blocked.status_code == 404
        initial = app.get("/api/settings/oauth/chatgpt/start", follow_redirects=False)
        assert initial.status_code == 303
        provider = urlsplit(initial.headers["location"])
        assert provider.hostname == "auth.openai.com"
        query = parse_qs(provider.query)
        assert query["redirect_uri"] == [f"{LOCAL}/api/settings/oauth/chatgpt/callback"]
        assert query["code_challenge_method"] == ["S256"]
        denied = app.get("/api/settings/oauth/chatgpt/callback", params={
            "error": "access_denied", "state": query["state"][0],
        }, follow_redirects=False)
        assert denied.status_code == 303 and denied.headers["location"].endswith("chatgpt=failed")


def _fresh_process(tmp_path, operations):
    program = """
import json
import sys
from fastapi.testclient import TestClient
from markinit.api import create_app
with TestClient(create_app(sys.argv[1]), base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)) as app:
    for method, path, body in json.load(sys.stdin):
        result = app.request(method, "/api/settings" + path, json=body).raise_for_status()
    print(result.text)
"""
    env = os.environ | {"PYTHONPATH": str(Path(__file__).resolve().parents[1] / "backend")}
    result = subprocess.run(
        [sys.executable, "-c", program, str(tmp_path / "settings.sqlite")],
        input=json.dumps(operations), capture_output=True, text=True, env=env, timeout=15, check=True,
    )
    assert EXAMPLE_KEY not in result.stdout
    return json.loads(result.stdout)


@pytest.mark.parametrize("storage", ["session", "generated", "configured"])
def test_restart_keeps_models_and_only_keeps_opted_in_keys(monkeypatch, tmp_path, storage):
    configure(monkeypatch, tmp_path, storage=storage)
    directory = tmp_path / "settings"
    saved = _fresh_process(tmp_path, [
        ("PUT", "/credentials/openai", {"api_key": EXAMPLE_KEY}),
        ("PUT", "", PROFILES),
    ])
    assert connection(saved, "openai")["connected"]
    assert (directory / "selection.json").stat().st_mode & 0o777 == 0o600
    assert json.loads((directory / "selection.json").read_bytes()) == PROFILES
    vault = directory / "providers.enc"
    key_file = directory / "providers.key"
    if storage == "session":
        assert not vault.exists() and not key_file.exists()
    else:
        assert vault.stat().st_mode & 0o777 == 0o600
        key = os.getenv("MARKINIT_LOCAL_VAULT_KEY", "").encode()
        if storage == "generated":
            assert key_file.stat().st_mode & 0o777 == 0o600
            key = key_file.read_bytes()
        else:
            assert not key_file.exists()
        assert EXAMPLE_KEY.encode() not in vault.read_bytes()
        assert json.loads(Fernet(key).decrypt(vault.read_bytes())) == {"keys": {"openai": EXAMPLE_KEY}}

    reopened = _fresh_process(tmp_path, [("GET", "", None)])
    assert reopened["storage"] == ("session" if storage == "session" else "encrypted")
    assert reopened["default"] == PROFILES["default"] and reopened["roles"] == PROFILES["roles"]
    assert connection(reopened, "openai")["connected"] == (storage != "session")
    disconnected = _fresh_process(tmp_path, [("DELETE", "/credentials/openai", None)])
    assert not connection(disconnected, "openai")["connected"]
    reopened = _fresh_process(tmp_path, [("GET", "", None)])
    assert not connection(reopened, "openai")["connected"] and reopened["default"] == PROFILES["default"]


@pytest.mark.parametrize("configured_key", ["missing", "incorrect"])
def test_legacy_profile_migrates_once_and_oauth_storage_stays_untouched(monkeypatch, tmp_path, configured_key):
    configure(monkeypatch, tmp_path)
    directory = tmp_path / "settings"
    directory.mkdir(mode=0o700)
    vault = directory / "providers.enc"
    key = os.environ["MARKINIT_LOCAL_VAULT_KEY"].encode()
    legacy = {"keys": {"openai": EXAMPLE_KEY}, "selection": PROFILES, "adc_disconnected": True}
    ciphertext = Fernet(key).encrypt(json.dumps(legacy).encode())
    vault.write_bytes(ciphertext)
    vault.chmod(0o600)
    oauth = directory / "chatgpt.json"
    oauth.write_bytes(b'{"host_id":"2d65d7f6-5ca7-4a38-8e3c-f829780a0ba2"}')
    oauth.chmod(0o600)
    oauth_original = oauth.read_bytes(), oauth.stat().st_ino

    with configured_client(tmp_path) as app:
        view = app.get("/api/settings").json()
        assert connection(view, "openai")["connected"] and view["roles"] == PROFILES["roles"]
        assert json.loads((directory / "selection.json").read_bytes()) == PROFILES
        assert vault.read_bytes() == ciphertext
        app.put("/api/settings", json={"default": None, "roles": {}}).raise_for_status()
    if configured_key == "missing":
        monkeypatch.delenv("MARKINIT_LOCAL_VAULT_KEY")
    else:
        monkeypatch.setenv("MARKINIT_LOCAL_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("MARKINIT_LOCAL_PERSIST_API_KEYS", "1")
    with configured_client(tmp_path) as app:
        view = app.get("/api/settings").json()
        assert view["storage"] == "unavailable"
        assert not connection(view, "openai")["connected"]
        assert view["default"] is None and not view["roles"]
        assert app.put("/api/settings/credentials/openai", json={"api_key": EXAMPLE_KEY}).status_code == 503
        app.put("/api/settings", json=PROFILES).raise_for_status()
    assert vault.read_bytes() == ciphertext and not (directory / "providers.key").exists()
    assert (oauth.read_bytes(), oauth.stat().st_ino) == oauth_original


@pytest.mark.parametrize("unsafe_key", ["permissions", "symlink"])
def test_generated_key_must_be_owner_only_and_regular(monkeypatch, tmp_path, unsafe_key):
    configure(monkeypatch, tmp_path, storage="generated")
    directory = tmp_path / "settings"
    directory.mkdir()
    key_file = directory / "providers.key"
    target = key_file if unsafe_key == "permissions" else tmp_path / "other.key"
    target.write_bytes(Fernet.generate_key())
    target.chmod(0o644 if unsafe_key == "permissions" else 0o600)
    if unsafe_key == "symlink":
        key_file.symlink_to(target)
    with configured_client(tmp_path) as app:
        assert app.get("/api/settings").json()["storage"] == "unavailable"
        assert app.put("/api/settings/credentials/openai", json={"api_key": EXAMPLE_KEY}).status_code == 503
        app.put("/api/settings", json=PROFILES).raise_for_status()
    assert not (directory / "providers.enc").exists()


def test_model_discovery_and_connection_checks_use_selected_local_provider(monkeypatch, tmp_path):
    import httpx
    from markinit import provider, settings_api

    async def discover(config):
        assert config.provider == "openai" and config.api_key == EXAMPLE_KEY
        return [{"id": "fixture-model", "label": "Fixture model", "reasoning_efforts": ["low"]}]

    async def reply(request):
        import json

        body = json.loads(request.content)
        assert request.headers["authorization"] == f"Bearer {EXAMPLE_KEY}"
        assert body["model"] == "fixture-model"
        assert body["reasoning_effort"] == "low"
        assert "tools" not in body
        return httpx.Response(200, json={
            "choices": [{"finish_reason": "stop", "message": {"content": '{"connected":true}'}}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 4},
        })

    monkeypatch.setattr(provider, "discover_models", discover)
    monkeypatch.setattr(settings_api, "StructuredProvider", lambda config, **kwargs: provider.StructuredProvider(
        config, transport=httpx.MockTransport(reply), **kwargs
    ))
    with client(monkeypatch, tmp_path) as app:
        app.put("/api/settings/credentials/openai", json={"api_key": EXAMPLE_KEY}).raise_for_status()
        catalog = app.get("/api/settings/models/openai").raise_for_status().json()
        assert catalog["models"][0]["id"] == "fixture-model"
        test = app.post("/api/settings/test/openai", json={"model": "fixture-model", "effort": "low"})
        assert test.status_code == 200 and test.json()["ok"]
        assert test.json()["metrics"]["input_tokens"] == 7
        assert EXAMPLE_KEY not in test.text
