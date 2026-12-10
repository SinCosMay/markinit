import asyncio
import json
from hashlib import sha256

import httpx
import pytest
from markinit.free_inference import approved_project
from markinit.inference_budget import BudgetDenied, InferenceBudget, InferenceLimits
from markinit.provider import ProviderConfig, StructuredProvider
from markinit.settings import ProviderSettings
from markinit.store import Store
from pydantic import BaseModel, ConfigDict

GROQ = "openai/gpt-oss-120b"
GEMINI = "gemini-3.5-flash-lite"


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reply: str


def profile(key, models):
    return {
        "account": "free-test",
        "key_sha256": sha256(key.encode()).hexdigest(),
        "account_limits": [30, 8_000, 1_000],
        "model_limits": dict.fromkeys(models, [10, 8_000, 100]),
    }


def test_paid_or_unverified_model_cannot_reach_transport(monkeypatch, tmp_path):
    monkeypatch.setenv("MARKINIT_FREE_INFERENCE_ONLY", "1")
    monkeypatch.setenv("MARKINIT_FREE_INFERENCE_PROJECTS", json.dumps({
        "groq": profile("fixture-key", [GROQ]),
    }))
    store = Store(str(tmp_path / "desk.sqlite"))
    budget = InferenceBudget(store.path, InferenceLimits())
    calls = []

    def endpoint(request):
        assert request.url.host == "api.groq.com"
        body = json.loads(request.content)
        assert body["model"] == GROQ and body["max_completion_tokens"] == 352
        assert body["response_format"]["json_schema"]["strict"] is True
        assert body["include_reasoning"] is False
        calls.append(request.url.path)
        return httpx.Response(200, json={
            "model": GROQ,
            "choices": [{"finish_reason": "stop", "message": {"content": '{"reply":"Verified."}'}}],
            "usage": {"prompt_tokens": 80, "completion_tokens": 20},
        })

    async def exercise():
        config = ProviderConfig("fixture-key", GROQ, provider="groq", max_output_tokens=352)
        history = []
        async with StructuredProvider(config, budget=budget, transport=httpx.MockTransport(endpoint)) as provider:
            assert await provider.resolve("fixture", {}, Answer, lambda _: None, record=history.append) is None
        assert history[-1].attempted is False
        signed = await ProviderSettings().config("groq", GROQ)
        assert signed is not None
        from dataclasses import replace
        async with StructuredProvider(
            replace(signed, max_output_tokens=352), budget=budget, transport=httpx.MockTransport(endpoint),
        ) as provider:
            result = await provider.resolve("fixture", {}, Answer, lambda _: None, record=history.append)
        assert result.reply == "Verified."
        assert history[-1].attempted is True and history[-1].response_model == GROQ

    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    monkeypatch.setenv("MARKINIT_GROQ_API_KEY", "fixture-key")
    asyncio.run(exercise())
    assert calls == ["/openai/v1/chat/completions"]
    assert approved_project("groq", "different-key") is None
    monkeypatch.setenv("MARKINIT_FREE_INFERENCE_PROJECTS", json.dumps({"groq": profile("fixture-key", ["paid-only"])}))
    assert approved_project("groq", "fixture-key") is None


def test_free_chain_uses_only_confirmed_model_and_project_pairs(monkeypatch):
    monkeypatch.setenv("MARKINIT_FREE_INFERENCE_ONLY", "1")
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    monkeypatch.setenv("MARKINIT_DEFAULT_PROVIDER", "groq")
    monkeypatch.setenv("MARKINIT_GROQ_MODEL", GROQ)
    monkeypatch.setenv("MARKINIT_GROQ_API_KEY", "groq-fixture")
    monkeypatch.setenv("MARKINIT_GEMINI_API_KEY", "gemini-fixture")
    monkeypatch.setenv("MARKINIT_FREE_INFERENCE_PROJECTS", json.dumps({
        "groq": profile("groq-fixture", [GROQ, "openai/gpt-oss-20b"]),
        "gemini": profile("gemini-fixture", [GEMINI]),
    }))
    configurations = asyncio.run(ProviderSettings().debate_configs())
    primary = configurations["default"]
    assert primary.model == GROQ
    assert primary.fallback.model == "openai/gpt-oss-20b"
    assert primary.fallback.fallback.model == GEMINI
    assert primary.fallback.fallback.fallback is None


def test_model_cooldown_and_admission_are_durable_and_project_limits_are_shared(tmp_path):
    store = Store(str(tmp_path / "desk.sqlite"))
    left = InferenceBudget(store.path, InferenceLimits(), run_id="worker-one")
    right = InferenceBudget(store.path, InferenceLimits(), run_id="worker-two")
    project = {"provider_scope": "free-project", "project_limits": (2, 1000, 100)}
    left.reserve(20, 10, **project, model_scope="model-1", model_limits=(1, 100, 20))
    with pytest.raises(BudgetDenied, match="model admission"):
        right.reserve(20, 10, **project, model_scope="model-1", model_limits=(1, 100, 20))
    left.defer_provider("model-1", 90)
    with pytest.raises(BudgetDenied, match="cooldown"):
        right.reserve(20, 10, **project, model_scope="model-1", model_limits=(5, 1000, 20))
    right.reserve(20, 10, **project, model_scope="model-2", model_limits=(5, 1000, 20))
    with pytest.raises(BudgetDenied, match="project admission"):
        right.reserve(20, 10, **project, model_scope="model-3", model_limits=(5, 1000, 20))


def test_compact_free_panel_uses_one_retry_and_skips_a_full_model_quota(monkeypatch, tmp_path):
    from datetime import timedelta

    from markinit.compact_debate import deliberate_compact
    from markinit.connectors import _attest
    from markinit.contracts import utcnow
    from markinit.evidence import assess
    from markinit.provider import _model_scope, _rate_scope
    from markinit.provider_transport import base_url
    from markinit.quant import forecast
    from markinit.universe import COMPANIES

    second_model = "openai/gpt-oss-20b"
    groq = profile("groq-panel-fixture", [GROQ, second_model])
    groq["model_limits"][second_model] = [1, 8_000, 100]
    monkeypatch.setenv("MARKINIT_FREE_INFERENCE_ONLY", "1")
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    monkeypatch.setenv("MARKINIT_DEFAULT_PROVIDER", "groq")
    monkeypatch.setenv("MARKINIT_GROQ_MODEL", GROQ)
    monkeypatch.setenv("MARKINIT_GROQ_API_KEY", "groq-panel-fixture")
    monkeypatch.setenv("MARKINIT_GEMINI_API_KEY", "gemini-panel-fixture")
    monkeypatch.setenv("MARKINIT_FREE_INFERENCE_PROJECTS", json.dumps({
        "groq": groq, "gemini": profile("gemini-panel-fixture", [GEMINI]),
    }))
    source = _attest(
        "rbi-policy", source_url="https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=74158",
        title="Synthetic fixture", text="The MPC voted to cut the policy repo rate by 50 basis points to 5.5%.",
        published_at=utcnow() - timedelta(hours=1), kind="regulator", publisher="RBI",
    )
    evidence = assess([source], []).evidence
    store = Store(str(tmp_path / "panel.sqlite"))
    events, outbound = [], []

    def transport(request):
        if request.url.host == "api.groq.com":
            model = json.loads(request.content)["model"]
            outbound.append(model)
            assert model == GROQ
            return httpx.Response(429, headers={"retry-after": "90"}, json={"error": {"message": "fixture"}})
        assert request.url.path.endswith(f"/{GEMINI}:generateContent")
        outbound.append(GEMINI)
        body = json.loads(request.content)
        name = body["generationConfig"]["responseJsonSchema"]["title"]
        ids = list(json.loads(body["contents"][0]["parts"][0]["text"])["facts"])
        if name == "CompactOpening":
            payload = {"view": "neutral", "text": "The sector could benefit if demand responds.", "facts": ids}
        elif name == "CompactChallenge":
            payload = {"text": "What evidence connects rates to issuer demand?", "facts": ids, "change": None}
        else:
            payload = {"view": "neutral", "english": "Issuer effects remain uncertain.", "hindi": "असर अनिश्चित है।", "facts": ids}
        return httpx.Response(200, json={
            "modelVersion": GEMINI,
            "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": json.dumps(payload)}]}}],
            "usageMetadata": {"promptTokenCount": 170, "candidatesTokenCount": 50},
        })

    async def emit(event):
        events.append(event)

    async def exercise():
        settings = ProviderSettings()
        configured = await settings.debate_configs()
        second = configured["default"].fallback
        seed = InferenceBudget(store.path, InferenceLimits(), run_id="other-run")
        base = base_url(second)
        seed.reserve(20, 10, provider_scope=_rate_scope(second, base), project_limits=second.project_limits,
                     model_scope=_model_scope(second, base), model_limits=second.model_limits)
        budget = InferenceBudget(store.path, InferenceLimits(), run_id="panel")
        return await deliberate_compact(
            COMPANIES["TCS"], evidence, forecast("TCS", None, None), emit,
            configurations=configured, hold_panel=True, budget=budget,
            provider_factory=lambda config, **kw: StructuredProvider(config, transport=httpx.MockTransport(transport), **kw),
        )

    debate = asyncio.run(exercise())
    assert outbound == [GROQ, *([GEMINI] * 7)]
    assert debate.thesis.mode == "frontier" and debate.metrics.requests == 8
    switches = [event.inference for event in events if event.stage == "provider"]
    assert [(item.model, item.attempted) for item in switches] == [(GROQ, True), (second_model, False)]
    assert all(event.inference.response_model == GEMINI for event in events
               if event.inference and event.inference.source == "live")


def test_gemini_build_profile_requires_operator_confirmation_and_same_key(monkeypatch, tmp_path):
    from markinit import free_inference

    monkeypatch.setattr(free_inference, "__file__", str(tmp_path / "free_inference.py"))
    monkeypatch.delenv("MARKINIT_FREE_INFERENCE_PROJECTS", raising=False)
    monkeypatch.delenv("MARKINIT_GEMINI_FREE_CONFIRMED", raising=False)
    (tmp_path / "_verified_gemini_free.json").write_text(json.dumps(profile("fixture-key", [GEMINI])))
    assert approved_project("gemini", "fixture-key") is None
    monkeypatch.setenv("MARKINIT_GEMINI_FREE_CONFIRMED", "1")
    assert approved_project("gemini", "fixture-key").model_limits == {GEMINI: (10, 8000, 100)}
    assert approved_project("gemini", "changed-key") is None


def test_groq_build_profile_requires_confirmation_and_matching_key(monkeypatch, tmp_path):
    from markinit import free_inference

    monkeypatch.setattr(free_inference, "__file__", str(tmp_path / "free_inference.py"))
    monkeypatch.delenv("MARKINIT_FREE_INFERENCE_PROJECTS", raising=False)
    monkeypatch.delenv("MARKINIT_GROQ_FREE_CONFIRMED", raising=False)
    (tmp_path / "_verified_groq_free.json").write_text(json.dumps(profile("fixture-key", [GROQ])))
    assert approved_project("groq", "fixture-key") is None
    monkeypatch.setenv("MARKINIT_GROQ_FREE_CONFIRMED", "1")
    assert approved_project("groq", "fixture-key").model_limits == {GROQ: (10, 8000, 100)}
    assert approved_project("groq", "changed-key") is None


def test_groq_manifest_falls_back_from_gemini(monkeypatch, tmp_path):
    from markinit import free_inference

    monkeypatch.setattr(free_inference, "__file__", str(tmp_path / "free_inference.py"))
    monkeypatch.delenv("MARKINIT_FREE_INFERENCE_PROJECTS", raising=False)
    for provider, key, models in [
        ("gemini", "gemini-fixture", [GEMINI]),
        ("groq", "groq-fixture", [GROQ, "openai/gpt-oss-20b"]),
    ]:
        monkeypatch.setenv(f"MARKINIT_{provider.upper()}_FREE_CONFIRMED", "1")
        monkeypatch.setenv(f"MARKINIT_{provider.upper()}_API_KEY", key)
        (tmp_path / f"_verified_{provider}_free.json").write_text(json.dumps(profile(key, models)))
    monkeypatch.setenv("MARKINIT_FREE_INFERENCE_ONLY", "1")
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    monkeypatch.setenv("MARKINIT_DEFAULT_PROVIDER", "gemini")
    monkeypatch.setenv("MARKINIT_GEMINI_MODEL", GEMINI)
    configs = asyncio.run(ProviderSettings().debate_configs())
    default = configs["default"]
    assert default.model == GEMINI
    assert default.fallback.model == GROQ
    assert default.fallback.fallback.model == "openai/gpt-oss-20b"
