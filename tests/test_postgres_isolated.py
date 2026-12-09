"""Use a fresh schema on an explicitly configured test-only PostgreSQL instance."""

import json
import os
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
def test_postgres_public_cache_reuses_the_committed_result_and_refreshes_on_evidence_change(monkeypatch, postgres_store, mode):
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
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
        assert len(captures) == 1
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
