import asyncio
import json
from hashlib import sha256

import httpx
import pytest
from markinit import provider as provider_module
from markinit.free_inference import approved_project
from markinit.inference_budget import BudgetDenied, InferenceBudget, InferenceLimits
from markinit.provider import ProviderConfig, StructuredProvider
from markinit.settings import ProviderSettings
from markinit.store import Store
from pydantic import BaseModel, ConfigDict

GROQ = "openai/gpt-oss-120b"
GEMINI = "gemini-3.5-flash-lite"


@pytest.mark.parametrize("artifact", ["missing", "corrupt", "verified"])
def test_groq_reservation_only_loads_verified_local_vocabulary(monkeypatch, tmp_path, artifact):
    valid = b"known tokenizer fixture"
    monkeypatch.setattr(provider_module, "_HARMONY_VOCABULARY_SHA256", sha256(valid).hexdigest())
    monkeypatch.setenv("TIKTOKEN_CACHE_DIR", str(tmp_path))
    if artifact != "missing":
        (tmp_path / provider_module._HARMONY_VOCABULARY_CACHE_KEY).write_bytes(
            valid if artifact == "verified" else b"corrupt"
        )

    encoded = []

    class Encoding:
        def encode_ordinary(self, payload):
            encoded.append(json.loads(payload))
            return [0] * 700

    def tokenizer(name):
        assert artifact == "verified" and name == "o200k_harmony"
        return Encoding()

    monkeypatch.setattr(provider_module.tiktoken, "get_encoding", tokenizer)
    request = {"messages": [{"role": "user", "content": "Test price evidence. " * 160}], "response_format": {"type": "json"}}
    expected_bytes = len(json.dumps(request, separators=(",", ":")).encode()) + 256
    config = ProviderConfig("fixture-key", GROQ, provider="groq")
    assert provider_module._input_reservation(config, request) == (956 if artifact == "verified" else expected_bytes)
    assert encoded == ([request] if artifact == "verified" else [])
    assert provider_module._input_reservation(ProviderConfig("fixture-key", GEMINI, provider="gemini"), request) == expected_bytes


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


@pytest.mark.parametrize("already_cooling", (False, True))
def test_compact_free_panel_uses_one_retry_and_skips_a_full_model_quota(monkeypatch, tmp_path, already_cooling):
    from collections import OrderedDict
    from datetime import timedelta

    from markinit.compact_debate import deliberate_compact
    from markinit.connectors import _attest
    from markinit.contracts import utcnow
    from markinit.evidence import assess
    from markinit.provider import _model_scope, _rate_scope, _set_cooldown
    from markinit.provider_transport import base_url
    from markinit.quant import forecast
    from markinit.universe import COMPANIES

    second_model = "openai/gpt-oss-20b"
    monkeypatch.setattr("markinit.provider._COOLDOWNS", OrderedDict())
    groq = profile("groq-panel-fixture", [GROQ, second_model])
    groq["model_limits"][second_model] = [1, 8_000, 100]
    monkeypatch.setenv("MARKINIT_FREE_INFERENCE_ONLY", "1")
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    monkeypatch.setenv("MARKINIT_DEFAULT_PROVIDER", "groq")
    monkeypatch.setenv("MARKINIT_GROQ_MODEL", GROQ)
    monkeypatch.setenv("MARKINIT_MODEL_CACHE_SIZE", "0")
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
        primary = configured["default"]
        if already_cooling:
            _set_cooldown(_model_scope(primary, base_url(primary)), 90)
        second = primary.fallback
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
    assert outbound == ([] if already_cooling else [GROQ]) + [GEMINI] * 7
    assert debate.thesis.mode == "frontier" and debate.metrics.requests == len(outbound)
    switches = [event.inference for event in events if event.stage == "provider"]
    assert [(item.model, item.attempted) for item in switches] == [(GROQ, not already_cooling), (second_model, False)]
    if already_cooling:
        assert switches[0].failure == "Provider is temporarily rate limited"
    assert all(event.inference.response_model == GEMINI for event in events
               if event.inference and event.inference.source == "live")


@pytest.mark.parametrize("failure", ["unavailable", "truncated", "malformed", "schema", None])
def test_public_judge_fails_over_with_the_same_context_under_the_run_ceiling(monkeypatch, tmp_path, failure):
    from markinit.compact_debate import deliberate_compact
    from markinit.quant import forecast
    from markinit.universe import COMPANIES
    from test_debate import synthetic_evidence

    monkeypatch.setenv("MARKINIT_FREE_INFERENCE_ONLY", "1")
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    monkeypatch.setenv("MARKINIT_DEFAULT_PROVIDER", "gemini")
    monkeypatch.setenv("MARKINIT_GEMINI_MODEL", GEMINI)
    monkeypatch.setenv("MARKINIT_GEMINI_API_KEY", "gemini-judge-fixture")
    monkeypatch.setenv("MARKINIT_GROQ_API_KEY", "groq-judge-fixture")
    monkeypatch.setenv("MARKINIT_MODEL_CACHE_SIZE", "0")
    monkeypatch.setenv("MARKINIT_FREE_INFERENCE_PROJECTS", json.dumps({
        "gemini": profile("gemini-judge-fixture", [GEMINI]) | {"account": "gemini-judge-fixture"},
        "groq": profile("groq-judge-fixture", [GROQ]) | {"account": "groq-judge-fixture"},
    }))
    evidence = [
        synthetic_evidence(
            f"headline-{topic}",
            f"The outlook for {topic} remains uncertain as customers weigh a potential slowdown in spending, "
            "while suppliers consider whether longer-term contract commitments will extend to additional markets.",
            kind="news", publisher="Synthetic Independent Business News", symbols=["TCS"],
            flags=["connector:publisher", "trusted_publisher"],
        )
        for topic in ("operations", "subscriptions", "technology", "advisory", "outsourcing", "consulting")
    ]
    store = Store(str(tmp_path / "judge.sqlite"))
    limits = InferenceLimits(max_requests_per_day=20 if failure else 7)
    budget = InferenceBudget(store.path, limits)
    events, calls, judges, judge_bytes = [], [], [], []
    opening_inputs, opening_outputs = (264, 265, 266), (50, 43, 52)
    challenge_inputs, challenge_outputs = (448, 453, 458), (74, 109, 84)
    errors = {
        "unavailable": "Provider returned HTTP 503",
        "truncated": "Provider stopped at the output token limit",
        "malformed": "Provider did not complete the requested response",
        "schema": "Model output did not match the response schema",
    }

    def transport(request):
        body = json.loads(request.content)
        groq = request.url.host == "api.groq.com"
        if groq:
            schema = body["response_format"]["json_schema"]["schema"]
            instructions, raw = (message["content"] for message in body["messages"])
            assert body["reasoning_effort"] == "low" and body["include_reasoning"] is False
            assert body["max_completion_tokens"] == 576
        else:
            schema = body["generationConfig"]["responseJsonSchema"]
            instructions = body["systemInstruction"]["parts"][0]["text"]
            raw = body["contents"][0]["parts"][0]["text"]
        data = json.loads(raw)
        ids = list(data["facts"])
        name = schema["title"]
        index = len(calls)
        calls.append((GROQ if groq else GEMINI, name))
        if name == "CompactOpening":
            answer = {"view": "neutral", "facts": ids, "text": (
                "Could financing conditions benefit project demand if companies can demonstrate durable demand "
                "from customers and convert higher interest into signed work?"
            )}
            usage = opening_inputs[index], opening_outputs[index]
        elif name == "CompactChallenge":
            answer = {"facts": ids[:2], "change": None, "text": (
                "Could delayed purchasing and continued uncertainty about discretionary budgets undermine the "
                "assumption that improved financing would translate into sustainable demand?"
            )}
            usage = challenge_inputs[index - 3], challenge_outputs[index - 3]
        else:
            judges.append((schema, instructions, data))
            judge_bytes.append(len(request.content))
            assert 1 < len(ids) < len(evidence) and len(data["views_with_objections"]) == 3
            assert any(card[0] == evidence[-1].passage for card in data["facts"].values())
            assert all(len(packet) == 4 for packet in data["views_with_objections"])
            if not groq and failure == "unavailable":
                return httpx.Response(503, headers={"x-request-id": "gemini-failed-judge"})
            if not groq and failure == "malformed":
                return httpx.Response(200, content=b'{"candidates":[')
            answer = {"view": "neutral", "english": "Demand effects remain uncertain.",
                      "hindi": "मांग पर असर अभी अनिश्चित है।", "facts": ids[:3]}
            if not groq and failure == "schema":
                answer.pop("hindi")
            usage = (890, 489 if groq else 352 if failure == "truncated" else 140)
        if groq:
            return httpx.Response(200, json={
                "model": GROQ, "id": "groq-final-judgment",
                "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}],
                "usage": {"prompt_tokens": usage[0], "completion_tokens": usage[1],
                          "completion_tokens_details": {"reasoning_tokens": 318}},
            })
        return httpx.Response(200, json={
            "modelVersion": GEMINI, "responseId": "gemini-response",
            "candidates": [{
                "finishReason": "MAX_TOKENS" if failure == "truncated" and name == "CompactJudgment" else "STOP",
                "content": {"parts": [{"text": json.dumps(answer)}]},
            }],
            "usageMetadata": {"promptTokenCount": usage[0], "candidatesTokenCount": usage[1]},
        })

    async def emit(event):
        events.append(event)

    async def exercise():
        return await deliberate_compact(
            COMPANIES["TCS"], evidence, forecast("TCS", None, None), emit,
            configurations=await ProviderSettings().debate_configs(), hold_panel=True, budget=budget,
            priority_evidence_ids=frozenset({evidence[-1].id}),
            provider_factory=lambda config, **kw: StructuredProvider(config, transport=httpx.MockTransport(transport), **kw),
        )

    result = asyncio.run(exercise())
    assert calls[:7] == ([(GEMINI, "CompactOpening")] * 3 + [(GEMINI, "CompactChallenge")] * 3
                         + [(GEMINI, "CompactJudgment")])
    assert result.thesis.mode == "frontier", [(event.stage, event.inference.failure)
                                             for event in events if event.inference and event.inference.failure]
    assert result.metrics.requests == len(calls) == (8 if failure else 7)
    judge = next(event.inference for event in events if event.stage == "judge")
    assert judge.source == "live" and judge.response_model == (GROQ if failure else GEMINI)
    if failure:
        assert calls[-1] == (GROQ, "CompactJudgment") and judges[0] == judges[1]
        switched, = [event.inference for event in events if event.stage == "provider"]
        assert switched.attempted and switched.model == GEMINI and switched.failure.startswith(errors[failure])
        assert switched.input_sha256 == judge.input_sha256 and judge.response_id == "groq-final-judgment"
        assert judge.reasoning_tokens == 318 and judge.output_tokens == 489
        assert "मांग पर असर अभी अनिश्चित है।" in result.thesis.explanation_hi
    if failure == "unavailable":
        with store.connect() as conn:
            rows = conn.execute("""
                SELECT reserved_input, reserved_output, actual_input, actual_output
                FROM inference_reservations ORDER BY id
            """).fetchall()
        assert tuple(rows[6])[1:] == (352, None, None)
        assert [rows[6][0], rows[7][0]] == [size + 256 for size in judge_bytes]
        held_inputs = sum(opening_inputs + challenge_inputs) + rows[6][0] + rows[7][0]
        held_outputs = sum(opening_outputs + challenge_outputs) + rows[6][1] + rows[7][1]
        assert held_inputs > 7_184 and held_inputs + held_outputs <= 10_000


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
