import asyncio
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient
from markinit import connectors, debate
from markinit.api import create_app
from markinit.contracts import Bar, MarketSeries, utcnow
from markinit.market_input import MarketInput, benchmark_symbol
from markinit.store import Store
from markinit.universe import BENCHMARK


def snapshot(directory, source):
    directory.mkdir()
    series = MarketSeries(
        symbol="RELIANCE", source_url=source, retrieved_at=utcnow(),
        bars=[Bar(date=date(2026, 12, 1), close=100)], price_type="close",
    )
    (directory / "RELIANCE.json").write_text(series.model_dump_json())
    return series


def test_public_market_input_requires_a_separate_approved_directory(monkeypatch, tmp_path):
    private_path = tmp_path / "private"
    private = snapshot(private_path, "https://fixtures.example/private-data")
    monkeypatch.setenv("MARKINIT_MARKET_SNAPSHOT_DIR", str(private_path))
    monkeypatch.setenv("MARKINIT_MARKET_MODE", "tejhq-private")
    monkeypatch.delenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_DIR", raising=False)
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "0")
    assert asyncio.run(MarketInput().get("RELIANCE")) == private

    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    assert benchmark_symbol() == BENCHMARK
    with pytest.raises(LookupError, match="No licensed market snapshot"):
        asyncio.run(MarketInput().get("RELIANCE"))
    public_path = tmp_path / "public"
    approved = snapshot(public_path, "https://fixtures.example/approved-data")
    monkeypatch.setenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_DIR", str(public_path))
    assert asyncio.run(MarketInput().get("RELIANCE")) == approved
    with pytest.raises(LookupError, match="No licensed market snapshot"):
        asyncio.run(MarketInput().get("TCS"))


def test_remote_approved_market_origin_validates_symbol_and_preserves_provenance(monkeypatch, tmp_path):
    expected = snapshot(tmp_path / "approved", "https://fixtures.example/underlying-source")
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    monkeypatch.setenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_BASE_URL", "https://snapshots.example/market")
    monkeypatch.delenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_DIR", raising=False)
    original = httpx.AsyncClient

    def response(request):
        assert request.url.host == "snapshots.example"
        assert request.url.path.startswith("/market/")
        return httpx.Response(200, json=expected.model_dump(mode="json"))

    def mock_client(**kwargs):
        assert kwargs["follow_redirects"] is False
        return original(**kwargs, transport=httpx.MockTransport(response))

    monkeypatch.setattr(httpx, "AsyncClient", mock_client)
    assert asyncio.run(MarketInput().get("RELIANCE")) == expected
    with pytest.raises(ValueError, match="symbol"):
        asyncio.run(MarketInput().get("TCS"))


@pytest.mark.parametrize("approved", [False, True])
def test_public_research_only_returns_approved_market_data(monkeypatch, tmp_path, approved):
    upstream_calls = []

    def unexpected_network(*args, **kwargs):
        upstream_calls.append(True)
        raise AssertionError("Public fixture attempted to use an upstream market or inference provider")

    monkeypatch.setattr(connectors, "fetch_market", unexpected_network)
    monkeypatch.setattr(debate, "StructuredProvider", unexpected_network)
    private_dir = tmp_path / "private"
    snapshot(private_dir, "https://fixtures.example/private-data")
    monkeypatch.setenv("MARKINIT_MARKET_SNAPSHOT_DIR", str(private_dir))
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    monkeypatch.setenv("MARKINIT_EVIDENCE_MODE", "off")
    monkeypatch.setenv("MARKINIT_DEFAULT_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "personal-fixture-key")
    monkeypatch.setenv("MARKINIT_OPENAI_MODEL", "unavailable-fixture-model")
    monkeypatch.delenv("MARKINIT_OPENAI_API_KEY", raising=False)
    if approved:
        public_dir = tmp_path / "public"
        snapshot(public_dir, "https://fixtures.example/approved-data")
        monkeypatch.setenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_DIR", str(public_dir))
    else:
        monkeypatch.delenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_DIR", raising=False)
    with TestClient(create_app(str(tmp_path / "public.sqlite"))) as app:
        assert not app.get("/api/health").json()["frontier_configured"]
        run = app.post("/api/research", json={"symbol": "RELIANCE"}).raise_for_status().json()
        path = "/api/research/" + run["run_id"]
        assert "event: done" in app.get(path + "/events").raise_for_status().text
        response = app.get(path).raise_for_status()
        assert not upstream_calls
        assert "private-data" not in response.text and "personal-fixture-key" not in response.text
        payload = response.json()
        assert payload["state"] == "complete"
        market = payload["result"]["market"]
        if approved:
            assert market["source_url"] == "https://fixtures.example/approved-data"
        else:
            assert market is None


def test_public_db_cannot_serve_private_or_unclassified_archives(monkeypatch, tmp_path):
    monkeypatch.setenv("MARKINIT_LOCAL_SETTINGS", "0")
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    private = Store(str(tmp_path / "private.sqlite"))
    private.bind_profile("private")
    run_id = private.create("research", "RELIANCE")
    with TestClient(create_app(str(tmp_path / "public.sqlite"))) as app:
        for path in ("research", "audit", "graph", "revisions"):
            assert app.get(f"/api/{path}/{run_id}").status_code == 404
        assert app.get(f"/api/graph/{run_id}/market/private-input").status_code == 404
    with pytest.raises(RuntimeError, match="separate database"), TestClient(create_app(private.path)):
        pytest.fail("Public server started against a private database")

    unclassified = Store(str(tmp_path / "unclassified.sqlite"))
    series = snapshot(tmp_path / "archive", "https://fixtures.example/private-data")
    with unclassified.connect() as conn:
        conn.execute("INSERT INTO market_inputs VALUES (?, ?)", ("private-input", series.model_dump_json()))
    with pytest.raises(RuntimeError, match="unclassified research data"), TestClient(create_app(unclassified.path)):
        pytest.fail("Public server started against an unclassified market archive")


@pytest.mark.parametrize("source", [
    "https://fixtures.example/data?api-key=synthetic",
    "https://fixtures.example/data?access_token=",
    "https://synthetic:synthetic@fixtures.example/data",
])
def test_snapshot_rejects_authorization_in_source_url(monkeypatch, tmp_path, source):
    approved = tmp_path / "approved"
    snapshot(approved, source)
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    monkeypatch.setenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_DIR", str(approved))
    with pytest.raises(ValueError, match="authorization material"):
        asyncio.run(MarketInput().get("RELIANCE"))


def test_snapshot_rejects_path_escape_and_oversized_input(monkeypatch, tmp_path):
    approved = tmp_path / "approved"
    approved.mkdir()
    outside = tmp_path / "outside"
    snapshot(outside, "https://fixtures.example/outside")
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    monkeypatch.setenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_DIR", str(approved))
    with pytest.raises(ValueError, match="supported research universe"):
        asyncio.run(MarketInput().get("../outside/RELIANCE"))
    target = approved / "RELIANCE.json"
    target.symlink_to(outside / "RELIANCE.json")
    with pytest.raises(ValueError, match="approved directory"):
        asyncio.run(MarketInput().get("RELIANCE"))
    target.unlink()
    target.write_bytes(b"x" * 2_000_001)
    with pytest.raises(ValueError, match="input limit"):
        asyncio.run(MarketInput().get("RELIANCE"))
    target.write_text((outside / "RELIANCE.json").read_text().replace('"RELIANCE"', '"TCS"'))
    with pytest.raises(ValueError, match="does not match"):
        asyncio.run(MarketInput().get("RELIANCE"))
