"""Offline tests of inference admission, settlement and network guards."""

import asyncio
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace

import httpx
import pytest
from markinit.inference_budget import (
    INFERENCE_LEDGER_REQUIRED,
    INFERENCE_LEDGER_UNAVAILABLE,
    INFERENCE_PAUSED,
    INFERENCE_USAGE_OVERRUN,
    BudgetDenied,
    InferenceBudget,
    InferenceLimits,
)
from markinit.provider import (
    MODEL_OUTPUT_CAP_UNAVAILABLE,
    ProviderConfig,
    ProviderDiscoveryError,
    StructuredProvider,
    discover_models,
)
from markinit.store import Store
from test_provider import DATA, INSTRUCTIONS, Answer, chat_response, config, validate


def _reserve_in_process(path, run_id):
    budget = InferenceBudget(
        path, InferenceLimits(max_requests_per_day=5, max_requests_per_run=3), run_id=run_id,
    )
    for _ in range(8):
        try:
            budget.reserve(30, 40)
        except BudgetDenied as exc:
            assert "request budget exhausted" in str(exc)
            break


def test_provider_cooldown_is_durable_and_credential_scoped(tmp_path):
    store = Store(str(tmp_path / "desk.sqlite"))
    initial = InferenceBudget(store.path, InferenceLimits(), run_id="initial")
    initial.defer_provider("gemini-scope", 20)
    later = InferenceBudget(store.path, InferenceLimits(), run_id="later")
    with pytest.raises(BudgetDenied, match="shared rate-limit cooldown"):
        later.reserve(30, 40, provider_scope="gemini-scope")
    assert later.reserve(30, 40, provider_scope="other-credential").input_tokens == 30


def test_concurrent_processes_share_durable_daily_and_run_limits(tmp_path):
    store = Store(str(tmp_path / "desk.sqlite"))
    run_ids = ["shared-run", "shared-run", "different-run", "different-run"]
    with ProcessPoolExecutor(max_workers=4) as pool:
        list(pool.map(_reserve_in_process, [store.path] * len(run_ids), run_ids))
    with Store(store.path).connect() as conn:
        rows = conn.execute(
            "SELECT run_id, COUNT(*) FROM inference_reservations GROUP BY run_id",
        ).fetchall()
    assert sorted(row[1] for row in rows) == [2, 3]

    restarted = InferenceBudget(store.path, InferenceLimits(max_requests_per_day=5))
    with pytest.raises(BudgetDenied, match="request budget exhausted for this UTC day"):
        restarted.reserve(1, 1)


@pytest.mark.parametrize("period", ["run", "day"])
@pytest.mark.parametrize("dimension", ["input", "output"])
def test_token_dimensions_are_independently_bounded(tmp_path, dimension, period):
    store = Store(str(tmp_path / "desk.sqlite"))
    settings = replace(InferenceLimits(), **{f"max_{dimension}_tokens_per_{period}": 15})
    budget = InferenceBudget(store.path, settings)
    budget.reserve(10, 10)
    if period == "day":
        budget = InferenceBudget(store.path, settings)
    with pytest.raises(BudgetDenied, match=f"{dimension} token budget exhausted"):
        budget.reserve(6, 6)


def test_settlement_releases_tokens_only_with_both_usage_counts(tmp_path):
    store = Store(str(tmp_path / "desk.sqlite"))
    budget = InferenceBudget(store.path, InferenceLimits(
        max_requests_per_run=3, max_input_tokens_per_run=21, max_output_tokens_per_run=21,
    ))
    first = budget.reserve(10, 10)
    budget.settle(first, 1, None)
    with pytest.raises(BudgetDenied, match="input token budget exhausted"):
        budget.reserve(12, 1)
    with pytest.raises(BudgetDenied, match="output token budget exhausted"):
        budget.reserve(1, 12)

    second = budget.reserve(10, 10)
    budget.settle(second, 1, 1)
    budget.reserve(10, 10)
    with pytest.raises(BudgetDenied, match="request budget exhausted"):
        budget.reserve(1, 1)


def test_positive_partial_overrun_blocks_the_utc_day_after_restart(tmp_path):
    store = Store(str(tmp_path / "desk.sqlite"))
    budget = InferenceBudget.from_env(store.path)
    reservation = budget.reserve(10, 10)
    with pytest.raises(BudgetDenied, match=INFERENCE_USAGE_OVERRUN):
        budget.settle(reservation, 11, None)
    with Store(store.path).connect() as conn:
        row = conn.execute(
            "SELECT reserved_output, actual_input, actual_output, overrun FROM inference_reservations",
        ).fetchone()
    assert tuple(row) == (10, 11, None, 1)
    with pytest.raises(BudgetDenied, match=INFERENCE_USAGE_OVERRUN):
        InferenceBudget.from_env(store.path).reserve(1, 1)


def test_environment_limits_fail_closed_for_invalid_values(tmp_path, monkeypatch):
    store = Store(str(tmp_path / "desk.sqlite"))
    monkeypatch.setenv("MARKINIT_INFERENCE_MAX_REQUESTS_PER_RUN", "invalid")
    with pytest.raises(BudgetDenied, match="Invalid MARKINIT_INFERENCE budget configuration"):
        InferenceBudget.from_env(store.path).reserve(1, 1)
    monkeypatch.setenv("MARKINIT_INFERENCE_MAX_REQUESTS_PER_RUN", "0")
    with pytest.raises(BudgetDenied, match="request budget exhausted"):
        InferenceBudget.from_env(store.path).reserve(1, 1)


def test_busy_or_missing_database_fails_closed(tmp_path):
    path = tmp_path / "desk.sqlite"
    with pytest.raises(BudgetDenied, match=INFERENCE_LEDGER_UNAVAILABLE):
        InferenceBudget(path, InferenceLimits()).reserve(10, 10)
    assert not path.exists()

    store = Store(str(path))
    budget = InferenceBudget.from_env(store.path)
    with store.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        with pytest.raises(BudgetDenied, match=INFERENCE_LEDGER_UNAVAILABLE):
            budget.reserve(10, 10)
    with pytest.raises(BudgetDenied, match=INFERENCE_LEDGER_UNAVAILABLE):
        budget.reserve(10, 10)
    with store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM inference_reservations").fetchone()[0] == 0


def test_pause_blocks_inference_and_discovery_before_the_transport(monkeypatch, tmp_path):
    store = Store(str(tmp_path / "desk.sqlite"))
    settings = config("openai")
    transport = httpx.MockTransport(lambda _: pytest.fail("Pause must prevent HTTP exchanges"))

    async def scenario():
        async with StructuredProvider(
            settings, transport=transport, budget=InferenceBudget.from_env(store.path),
        ) as provider:
            monkeypatch.setenv("MARKINIT_DISABLE_LIVE_INFERENCE", "1")
            traces = []
            assert ProviderConfig.from_env() is None
            assert await provider.resolve(INSTRUCTIONS, DATA, Answer, validate, record=traces.append) is None
            assert traces[-1].failure == INFERENCE_PAUSED
            assert provider.snapshot().requests == 0
            with pytest.raises(ProviderDiscoveryError, match=INFERENCE_PAUSED):
                await discover_models(settings, transport=transport)

    asyncio.run(scenario())
    with store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM inference_reservations").fetchone()[0] == 0


def test_pause_is_rechecked_between_catalog_pages(monkeypatch):
    calls = 0

    def handler(_):
        nonlocal calls
        calls += 1
        monkeypatch.setenv("MARKINIT_DISABLE_LIVE_INFERENCE", "1")
        return httpx.Response(200, json={
            "data": [{"id": "first"}], "has_more": True, "last_id": "first",
        })

    with pytest.raises(ProviderDiscoveryError, match=INFERENCE_PAUSED):
        asyncio.run(discover_models(config("anthropic"), transport=httpx.MockTransport(handler)))
    assert calls == 1


def test_real_client_requires_an_attached_budget(monkeypatch):
    def stream(*args, **kwargs):
        pytest.fail("Inference without a ledger must fail before the HTTP exchange")

    monkeypatch.setattr(httpx.AsyncClient, "stream", stream)

    async def scenario():
        async with StructuredProvider(config("openai")) as provider:
            traces = []
            assert await provider.resolve(INSTRUCTIONS, DATA, Answer, validate, record=traces.append) is None
            assert traces[-1].failure == INFERENCE_LEDGER_REQUIRED
            assert provider.snapshot().requests == 0

    asyncio.run(scenario())


def test_chatgpt_without_output_cap_is_denied_by_strict_budget(tmp_path):
    store = Store(str(tmp_path / "desk.sqlite"))
    transport = httpx.MockTransport(lambda _: pytest.fail("Unsupported cap must prevent HTTP exchanges"))

    async def scenario():
        async with StructuredProvider(
            config("chatgpt"), transport=transport, budget=InferenceBudget.from_env(store.path),
        ) as provider:
            traces = []
            assert await provider.resolve(INSTRUCTIONS, DATA, Answer, validate, record=traces.append) is None
            assert traces[-1].failure == MODEL_OUTPUT_CAP_UNAVAILABLE
            assert provider.snapshot().requests == 0

    asyncio.run(scenario())


def test_reservation_visible_before_dispatch_and_shared_across_providers(tmp_path):
    store = Store(str(tmp_path / "desk.sqlite"))
    budget = InferenceBudget(store.path, InferenceLimits(max_requests_per_run=1))
    calls = 0

    def handler(_):
        nonlocal calls
        calls += 1
        with store.connect() as conn:
            row = conn.execute(
                "SELECT reserved_input, reserved_output, actual_input, actual_output FROM inference_reservations",
            ).fetchone()
        assert row[0] > len(INSTRUCTIONS.encode())
        assert tuple(row)[1:] == (1400, None, None)
        return httpx.Response(200, json=chat_response())

    async def scenario():
        transport = httpx.MockTransport(handler)
        for provider_id in ["openai", "openrouter"]:
            async with StructuredProvider(
                config(provider_id), transport=transport, budget=budget,
            ) as provider:
                traces = []
                await provider.resolve(INSTRUCTIONS, DATA, Answer, validate, record=traces.append)
                if provider_id == "openai":
                    assert traces[-1].source == "live"
                else:
                    assert traces[-1].failure == "Inference request budget exhausted for this run"
                    assert provider.snapshot().requests == 0

    asyncio.run(scenario())
    assert calls == 1
    with store.connect() as conn:
        row = conn.execute("SELECT actual_input, actual_output FROM inference_reservations").fetchone()
    assert tuple(row) == (100, 20)


def test_unmetered_request_retains_daily_reservation(tmp_path):
    store = Store(str(tmp_path / "desk.sqlite"))
    settings = config("openai", max_output_tokens=20)
    limits = InferenceLimits(max_output_tokens_per_day=20)

    def fail(request):
        raise httpx.ReadTimeout("Synthetic response deadline", request=request)

    async def scenario():
        async with StructuredProvider(
            settings, transport=httpx.MockTransport(fail), budget=InferenceBudget(store.path, limits),
        ) as provider:
            assert await provider.resolve(INSTRUCTIONS, DATA, Answer, validate) is None
            assert provider.snapshot().requests == 1

    asyncio.run(scenario())
    with pytest.raises(BudgetDenied, match="output token budget exhausted for this UTC day"):
        InferenceBudget(store.path, limits).reserve(1, 1)


def test_settlement_error_withholds_response_and_stops_run(tmp_path):
    store = Store(str(tmp_path / "desk.sqlite"))
    budget = InferenceBudget.from_env(store.path)

    def handler(_):
        with store.connect() as conn:
            conn.execute("DROP TABLE inference_reservations")
        return httpx.Response(200, json=chat_response())

    async def scenario():
        async with StructuredProvider(
            config("openai"), transport=httpx.MockTransport(handler), budget=budget,
        ) as provider:
            traces = []
            for _ in range(2):
                assert await provider.resolve(INSTRUCTIONS, DATA, Answer, validate, record=traces.append) is None
                assert traces[-1].failure == INFERENCE_LEDGER_UNAVAILABLE
            assert provider.snapshot().requests == 1

    asyncio.run(scenario())


def test_http_429_retains_reservation_and_cooldown_denies_without_reserving(tmp_path):
    store = Store(str(tmp_path / "desk.sqlite"))
    budget = InferenceBudget.from_env(store.path)
    calls = 0

    def handler(_):
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={"Retry-After": "15"})

    async def scenario():
        async with StructuredProvider(
            config("openai", rate_key="synthetic-ledger-429"),
            budget=budget, transport=httpx.MockTransport(handler),
        ) as provider:
            traces = []
            for _ in range(2):
                assert await provider.resolve(INSTRUCTIONS, DATA, Answer, validate, record=traces.append) is None
            assert traces[0].failure == "Provider returned HTTP 429"
            assert traces[1].failure == "Provider is temporarily rate limited"
            assert provider.snapshot().requests == 1

    asyncio.run(scenario())
    assert calls == 1
    with store.connect() as conn:
        rows = conn.execute("SELECT actual_input, actual_output FROM inference_reservations").fetchall()
    assert [tuple(row) for row in rows] == [(None, None)]


def test_reported_overrun_withholds_valid_reply_and_blocks_new_runs(tmp_path):
    store = Store(str(tmp_path / "desk.sqlite"))
    calls = 0

    def handler(_):
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=chat_response())

    async def scenario():
        for _ in range(2):
            async with StructuredProvider(
                config("openai", max_output_tokens=19), transport=httpx.MockTransport(handler),
                budget=InferenceBudget.from_env(store.path),
            ) as provider:
                traces = []
                assert await provider.resolve(INSTRUCTIONS, DATA, Answer, validate, record=traces.append) is None
                assert traces[-1].failure == INFERENCE_USAGE_OVERRUN

    asyncio.run(scenario())
    assert calls == 1
    with store.connect() as conn:
        row = conn.execute("SELECT reserved_output, actual_output, overrun FROM inference_reservations").fetchone()
    assert tuple(row) == (19, 20, 1)


def test_combined_token_budget_holds_across_dimensions_and_restart(tmp_path):
    from markinit.inference_budget import BudgetDenied, InferenceBudget, InferenceLimits
    from markinit.store import Store

    db = Store(str(tmp_path / "combined.sqlite"))
    limits = InferenceLimits(max_total_tokens_per_run=10, max_total_tokens_per_day=18)
    first = InferenceBudget(db.path, limits, run_id="first")
    admission = first.reserve(4, 4)
    with pytest.raises(BudgetDenied, match="total token.*run"):
        first.reserve(2, 2)
    first.settle(admission, 2, 1)
    first.reserve(3, 3)
    other_process = InferenceBudget(db.path, limits, run_id="second")
    with pytest.raises(BudgetDenied, match="total token.*UTC day"):
        other_process.reserve(5, 5)
    other_process.reserve(4, 4)
    with pytest.raises(ValueError, match="ceiling"):
        InferenceLimits(max_total_tokens_per_run=10_001)


def test_panel_can_use_unused_output_headroom_without_double_counting_the_shared_hold(tmp_path):
    store = Store(str(tmp_path / "shared.sqlite"))
    limits = InferenceLimits(max_total_tokens_per_run=100, max_total_tokens_per_day=110)
    panel, other = (InferenceBudget(store.path, limits, run_id=run_id) for run_id in ("panel", "other"))
    with panel.panel(output_tokens=45):
        panel.reserve(65, 15)
        other.reserve(5, 5)
        with pytest.raises(BudgetDenied, match="total token.*UTC day"):
            other.reserve(1, 1)
        panel.reserve(19, 1)
        with pytest.raises(BudgetDenied, match="total token.*run"):
            panel.reserve(1, 1)


def test_optional_telemetry_cannot_hide_a_known_overrun(tmp_path):
    calls = 0

    async def reply(_):
        nonlocal calls
        calls += 1
        payload = chat_response()
        payload["usage"].update(completion_tokens=300, completion_tokens_details="invalid")
        return httpx.Response(200, json=payload)

    async def run():
        store = Store(str(tmp_path / "overrun.sqlite"))
        budget = InferenceBudget(store.path, InferenceLimits(), run_id="synthetic-overrun")
        traces = []
        async with StructuredProvider(
            config("openai", max_output_tokens=256, cache_size=0),
            budget=budget, transport=httpx.MockTransport(reply),
        ) as client:
            assert await client.resolve(INSTRUCTIONS, DATA, Answer, validate, record=traces.append) is None
            assert await client.resolve(INSTRUCTIONS, DATA, Answer, validate, record=traces.append) is None
        assert calls == 1
        assert all(trace.failure == INFERENCE_USAGE_OVERRUN for trace in traces)
        assert traces[0].output_tokens == 300

    asyncio.run(run())
