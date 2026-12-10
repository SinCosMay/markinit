"""Use a fresh schema on an explicitly configured test-only PostgreSQL instance."""

import json
import os
from datetime import date
from uuid import uuid4

import psycopg
import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
from markinit.api import create_app
from markinit.cloud_runs import run_slot
from markinit.connectors import _attest
from markinit.contracts import Debate, InferenceTrace, RunEvent, Thesis, utcnow
from markinit.desk import Desk
from markinit.postgres import pool
from markinit.store import Store
from psycopg import sql
from psycopg.conninfo import make_conninfo


@pytest.fixture
def postgres_store(monkeypatch):
    url = os.getenv("MARKINIT_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set MARKINIT_TEST_DATABASE_URL to an isolated PostgreSQL service")
    schema_name = "markinit_test_" + uuid4().hex
    schema = sql.Identifier(schema_name)
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        monkeypatch.setenv("DATABASE_URL", make_conninfo(url, options="-csearch_path=" + schema_name))
        pool.cache_clear()
        try:
            yield Store("postgres")
        finally:
            pool().close()
            pool.cache_clear()
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


def test_postgres_cloud_leases_coalesce_and_recover_only_the_expired_run(postgres_store):
    store = postgres_store
    request = Request({"type": "http", "headers": [], "client": ("127.0.0.1", 40000)})
    old = store.create("research", "INFY")
    with store.connect() as conn:
        conn.execute("INSERT INTO run_lease VALUES ('INFY','old',NOW() - INTERVAL '1 second',?)", (old,))
    first, second, third = (uuid4().hex for _ in range(3))
    with run_slot(request, "TCS", first) as admitted:
        assert admitted is None
        store.create("research", "TCS", run_id=first)
        with run_slot(request, "TCS", second, coalesce=True) as duplicate:
            assert duplicate == first
        with (
            run_slot(request, "INFY", second), run_slot(request, "HDFCBANK", third),
            pytest.raises(HTTPException, match="capacity"), run_slot(request, "RELIANCE", uuid4().hex),
        ):
            pytest.fail("a fourth scope should fail")
        assert store.get(old)["state"] == "failed"
        assert store.get(first)["state"] == "queued"
    with store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM run_lease").fetchone()[0] == 0


@pytest.mark.parametrize("mode", ["frontier", "deterministic"])
def test_postgres_public_cache_reuses_the_committed_result_and_refreshes_on_evidence_change(
    monkeypatch, postgres_store, mode, approved_market,
):
    _, publish = approved_market
    publish()
    captures = []
    current = ["TCS consolidated net profit for Q2 FY2027 was INR 430 crore."]
    published = utcnow()

    async def documents(self, company):
        return [_attest("nse", title="Financial statement", published_at=published, text=current[0],
                        kind="exchange", source_url="https://www.nseindia.com/results.pdf",
                        symbols=[company.symbol], publisher="NSE")], []

    async def debate(self, company, evidence, statistical, emit, **kwargs):
        captures.append(current[0])
        await emit(RunEvent(stage="judge", actor="judge", state="complete", message="Mocked end-to-end panel",
                            inference=InferenceTrace(source="live", model="mock")))
        return Debate(arguments=[], thesis=Thesis(summary="Fixture", explanation_en="", explanation_hi="",
                                                   mode=mode))

    monkeypatch.setattr(Desk, "documents", documents)
    monkeypatch.setattr(Desk, "debate", debate)
    with TestClient(create_app("postgres")) as client:
        response = client.post("/api/research", json={"symbol": "TCS"}).json()
        assert response["replayed"] is False
        identifier = response["run_id"]
        recorded = client.get("/api/recorded").json()
        assert (recorded["run_id"] if recorded else None) == (identifier if mode == "frontier" else None)
        assert client.get(f"/api/research/{identifier}").json()["state"] == "complete"
        assert client.post("/api/research", json={"symbol": "TCS", "refresh": True}).json() == {
            "run_id": identifier, "replayed": True,
        }
        publish(date(2026, 12, 9))
        blocked = client.post("/api/research", json={"symbol": "TCS", "refresh": True}).json()
        assert not blocked["replayed"] and blocked["run_id"] != identifier
        failed = client.get(f"/api/research/{blocked['run_id']}").json()
        assert failed["state"] == "failed" and failed["result"] is None
        assert "2026-12-10" in failed["error"]
        assert len(captures) == 1
        publish()
        current[0] = "TCS consolidated net profit for Q2 FY2027 was INR 460 crore."
        response = client.post("/api/research", json={"symbol": "TCS"}).json()
        assert response["replayed"] is False and response["run_id"] != identifier
        assert len(captures) == 2


def test_public_recording_prefers_price_backed_frontier_run(postgres_store):
    store = postgres_store
    priced = store.create("research", "INFY")
    unpriced = store.create("research", "TCS")
    prices_only = store.create("research", "RELIANCE")
    with store.connect() as conn:
        for identifier, probability, market in (
            (priced, 0.45, {"symbol": "INFY"}),
            (unpriced, None, None),
            (prices_only, None, {"symbol": "RELIANCE"}),
        ):
            payload = {"forecast": {"probability": probability}, "market": market,
                       "debate": {"thesis": {"mode": "frontier"}}}
            conn.execute("UPDATE runs SET state='complete', result=? WHERE id=?", (json.dumps(payload), identifier))
    assert store.latest(frontier=True, prefer_priced=True)["id"] == priced
    assert store.latest("TCS", frontier=True, prefer_priced=True)["id"] == unpriced
    assert store.latest(frontier=True, prefer_priced=True, allow_priced=False)["id"] == unpriced
    assert store.latest(frontier=True, prefer_priced=True, preferred_symbol="TCS")["id"] == priced
    with store.connect() as conn:
        payload = {"forecast": {"probability": 0.45}, "market": {"symbol": "TCS"},
                   "debate": {"thesis": {"mode": "frontier"}}}
        conn.execute("UPDATE runs SET result=? WHERE id=?", (json.dumps(payload), unpriced))
    assert store.latest(frontier=True, prefer_priced=True, preferred_symbol="TCS")["id"] == unpriced


def test_postgres_rate_limit_is_shared_across_admissions(postgres_store, monkeypatch):
    monkeypatch.setenv("MARKINIT_RUNS_PER_CLIENT_PER_MINUTE", "12")
    request = Request({"type": "http", "headers": [(b"x-vercel-forwarded-for", b"192.0.2.53")]})
    for _ in range(12):
        with run_slot(request, "TCS", uuid4().hex) as duplicate:
            assert duplicate is None
    with pytest.raises(HTTPException) as failure, run_slot(request, "HDFCBANK", uuid4().hex):
        pytest.fail("A thirteenth admission must fail across successive transactions")
    assert failure.value.status_code == 429 and failure.value.headers["Retry-After"] == "60"
    with run_slot(Request({"type": "http", "headers": []}), "INFY", uuid4().hex) as admitted:
        assert admitted is None


@pytest.mark.parametrize("already_completed", [True, False])
def test_cloud_invocation_budget_clears_revisions_and_finishes_once(monkeypatch, postgres_store, already_completed):
    import asyncio

    from markinit import cloud_runs

    target = postgres_store.create("research", "TCS")
    revision = postgres_store.create("research", "INFY")
    engine = Desk(postgres_store)
    original_timeout = asyncio.timeout
    monkeypatch.setattr(cloud_runs.asyncio, "timeout", lambda value: original_timeout(0 if value == 230 else value))

    async def followup():
        try:
            await asyncio.sleep(1)
        finally:
            postgres_store.state(revision, "failed", "Interrupted revision")

    async def primary(run_id, work):
        assert run_id == target
        if already_completed:
            postgres_store.state(run_id, "complete")
        job = asyncio.create_task(followup())
        cloud_runs.track_revision(job)
        await asyncio.sleep(1)

    monkeypatch.setattr(engine, "_execute", primary)
    asyncio.run(cloud_runs.execute(engine, target, None))
    result = postgres_store.get(target)
    if already_completed:
        assert result["state"] == "complete"
    else:
        assert result["state"] == "failed" and result["error"] == "Cloud invocation budget expired."
    with postgres_store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM run_lease").fetchone()[0] == 0


def test_postgres_provider_quota_reconciles_actual_tokens_across_independent_runs(postgres_store):
    from markinit.inference_budget import BudgetDenied, InferenceBudget, InferenceLimits

    first = InferenceBudget(postgres_store.path, InferenceLimits(), run_id="free-first")
    second = InferenceBudget(postgres_store.path, InferenceLimits(), run_id="free-second")
    account = {"provider_scope": "provider-org", "project_limits": (10, 100, 20)}
    original = first.reserve(60, 20, **account, model_scope="model-a", model_limits=(1, 100, 5))
    with pytest.raises(BudgetDenied, match="project admission"):
        second.reserve(21, 10, **account, model_scope="model-b", model_limits=(4, 100, 5))
    first.settle(original, 12, 8)
    second.reserve(21, 10, **account, model_scope="model-b", model_limits=(4, 100, 5))
    with pytest.raises(BudgetDenied, match="model admission"):
        second.reserve(2, 2, **account, model_scope="model-a", model_limits=(1, 100, 5))
    with postgres_store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM inference_quota_usage").fetchone()[0] == 4


def test_priced_recording_requires_live_opening_panel_and_judge_to_display_mixed_result(postgres_store):
    store = postgres_store
    frontier = store.create("research", "TCS")
    priced = store.create("research", "HDFCBANK")
    trace = InferenceTrace(source="live", provider="gemini", model="fixture-model")
    with store.connect() as conn:
        for identifier, mode, market, p in ((frontier, "frontier", None, None),
                                             (priced, "mixed", {"symbol": "HDFCBANK"}, 0.45)):
            data = json.dumps({"debate": {"thesis": {"mode": mode}}, "market": market, "forecast": {"probability": p}})
            conn.execute("UPDATE runs SET state='complete', result=? WHERE id=?", (data, identifier))
    for actor in ("bull", "bear", "skeptic"):
        store.event(priced, RunEvent(actor=actor, stage="analysis", state="complete", message="Genuine fixture", inference=trace))
    options = {"frontier": True, "prefer_priced": True, "allow_priced_mixed": True}
    assert store.latest(**options)["id"] == frontier
    assert store.latest("HDFCBANK", **options, allow_analyst_mixed=True) is None
    for actor in ("bull", "bear", "skeptic"):
        store.event(priced, RunEvent(actor=actor, stage="challenge", state="complete", message="Fixture", inference=trace))
    assert store.latest("HDFCBANK", **options, allow_analyst_mixed=True)["id"] == priced
    assert store.latest(**options, allow_analyst_mixed=True)["id"] == frontier
    assert store.latest("HDFCBANK", **options, allow_analyst_mixed=True, allow_priced=False) is None
    store.event(priced, RunEvent(actor="judge", stage="judge", state="complete", message="Genuine fixture", inference=trace))
    assert store.latest(**options)["id"] == priced
    assert store.latest(**options, allow_priced=False)["id"] == frontier
    with store.connect() as conn:
        conn.execute("UPDATE runs SET result=? WHERE id=?", (json.dumps({
            "debate": {"thesis": {"mode": "frontier"}}, "market": {"symbol": "TCS"}, "forecast": {"probability": 0.58},
        }), frontier))
    assert store.latest(**options)["id"] == frontier
