import asyncio
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from markinit import connectors, debate
from markinit.api import create_app
from markinit.contracts import Bar, Debate, MarketSeries, Thesis, utcnow
from markinit.desk import Desk
from markinit.market_input import MarketInput, benchmark_symbol, expected_market_session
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


@pytest.mark.parametrize(("status", "mime", "payload", "exception"), [
    (503, "application/json", b"{}", LookupError),
    (302, "application/json", b"{}", LookupError),
    (200, "text/html", b"<html></html>", ValueError),
    (200, "application/json", b"x" * 1_025, ValueError),
])
def test_unhealthy_approved_remote_market_does_not_publish(monkeypatch, status, mime, payload, exception):
    from markinit import market_input

    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    monkeypatch.setenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_BASE_URL", "https://snapshots.example/market")
    monkeypatch.delenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_DIR", raising=False)
    monkeypatch.setattr(market_input, "MAX_SNAPSHOT_BYTES", 1_024)
    original = httpx.AsyncClient

    def reply(request):
        assert request.url.path == "/market/TCS.json"
        return httpx.Response(status, headers={"content-type": mime, "location": "https://outside.invalid"}, content=payload)

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(**kwargs, transport=httpx.MockTransport(reply)))
    with pytest.raises(exception):
        asyncio.run(MarketInput().get("TCS"))


@pytest.mark.parametrize("origin", [
    "http://snapshots.example/data", "https://example.invalid/?api_key=example", "https://user@example.invalid",
])
def test_remote_market_rejects_an_unsafe_origin_before_request(monkeypatch, origin):
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    monkeypatch.setenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_BASE_URL", origin)
    monkeypatch.delenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_DIR", raising=False)
    with pytest.raises(ValueError, match="without credentials or query"):
        asyncio.run(MarketInput().get("TCS"))


def test_private_market_connector_normalizes_observations_and_does_not_affect_public_benchmark(monkeypatch):
    monkeypatch.setenv("MARKINIT_MARKET_MODE", "tejhq-private")
    monkeypatch.delenv("MARKINIT_MARKET_SNAPSHOT_DIR", raising=False)
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "0")
    original = httpx.AsyncClient

    def reply(request):
        assert request.url.host == "api.tejhq.dev" and request.url.path.endswith("/NIFTYBEES")
        assert len(request.url.params) == 2
        return httpx.Response(200, json={"data": [
            {"date": "2024-09-16", "close": 120, "volume": 125},
            {"date": "2024-09-15", "close": 118},
        ]})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(**kwargs, transport=httpx.MockTransport(reply)))
    key = benchmark_symbol()
    prices = asyncio.run(MarketInput().get(key))
    assert key == "NIFTYBEES" and prices.symbol == key and prices.price_type == "close"
    assert [bar.close for bar in prices.bars] == [118, 120]
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    assert benchmark_symbol() == BENCHMARK


def test_api_rejects_bad_body_lengths_and_keeps_errors_private(tmp_path):
    with TestClient(create_app(str(tmp_path / "isolated.sqlite"))) as app:
        for body, length, code in (
            (b"x", "bad", 400), (b"", "0", 411), (b"x", "110001", 413),
        ):
            result = app.post("/api/research", content=body, headers={"content-length": length})
            assert result.status_code == code
            assert result.headers["x-content-type-options"] == "nosniff"
        assert app.post("/api/research", json={"symbol": {"sensitive-fixture": "never echo"}}).status_code == 422
        result = app.post("/api/research", json={"symbol": {"sensitive-fixture": "never echo"}})
        assert "sensitive-fixture" not in result.text
        assert app.get("/api/nonexistent").status_code == 404


def test_serverless_initializes_without_lifespan_and_routes_static_separately(monkeypatch, tmp_path):
    monkeypatch.setenv("MARKINIT_SERVERLESS", "1")
    monkeypatch.setenv("MARKINIT_DISABLE_LIVE_INFERENCE", "1")
    static = tmp_path / "dist"
    static.mkdir()
    (static / "assets").mkdir()
    (static / "index.html").write_text("<title>Desk fixture</title>")
    (static / "readme.txt").write_text("Public static file")
    (static / "assets" / "studio.css").write_text("body{margin:0}")
    (tmp_path / "sensitive.txt").write_text("Hidden outside static root.")
    app = create_app(str(tmp_path / "serverless.sqlite"), static)
    client = TestClient(app)
    assert client.get("/api/health").raise_for_status().json()["frontier_configured"] is False
    assert client.get("/page/portfolio").text == "<title>Desk fixture</title>"
    assert client.get("/readme.txt").text == "Public static file"
    assert client.get("/assets/studio.css").text == "body{margin:0}"
    assert client.get("/api/unknown").status_code == 404
    result = client.get("/%2e%2e/sensitive.txt")
    assert "Hidden outside static root." not in result.text


def test_shared_market_refresh_never_reuses_retained_prices_on_failure(monkeypatch, tmp_path):
    from markinit import desk as runtime

    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    monkeypatch.setenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_DIR", str(tmp_path / "missing-upstream"))
    prices = snapshot(tmp_path / "fixture", "https://fixtures.example/approved/yahoo")
    engine = runtime.Desk(Store(str(tmp_path / "desk.sqlite")))
    calls = []

    async def calculate():
        ready, proceed = asyncio.Event(), asyncio.Event()

        async def fetch(symbol):
            calls.append(symbol)
            ready.set()
            await proceed.wait()
            if len(calls) > 1:
                return prices.model_copy(update={"symbol": "WRONG"})
            return prices

        monkeypatch.setattr(engine._market_input, "get", fetch)
        left = asyncio.create_task(engine.market("RELIANCE", True))
        await ready.wait()
        right = asyncio.create_task(engine.market("RELIANCE", True))
        await asyncio.sleep(0)
        proceed.set()
        assert await asyncio.gather(left, right) == [prices, prices]
        assert await engine.market("RELIANCE", False) == prices
        assert calls == ["RELIANCE"]
        with pytest.raises(ValueError, match="invalid or empty series"):
            await engine.market("RELIANCE", True)
        monkeypatch.setattr(runtime, "monotonic", lambda: engine._market_cache["RELIANCE"][0] + 901)
        assert await engine.market("RELIANCE", False) == prices
        monkeypatch.setattr(runtime, "utcnow", lambda: prices.retrieved_at + timedelta(days=11))
        with pytest.raises(ValueError, match="invalid or empty series"):
            await engine.market("RELIANCE", False)
        assert calls == ["RELIANCE"] * 4
        await engine.close()

    asyncio.run(calculate())


@pytest.mark.parametrize(("instant", "session"), [
    ("2026-12-10T11:59:59", "2026-12-09"),
    ("2026-12-10T12:00:00", "2026-12-10"),
    ("2026-12-13T12:00:00", "2026-12-11"),
    ("2026-12-14T11:59:59", "2026-12-11"),
])
def test_expected_market_session_uses_indian_publishing_cutoff(instant, session):
    now = datetime.fromisoformat(instant).replace(tzinfo=UTC)
    assert expected_market_session(now) == date.fromisoformat(session)


def test_fresh_research_requires_current_complete_prices_and_keeps_homepage_archive(
    monkeypatch, tmp_path, approved_market,
):
    directory, publish = approved_market
    saved_session = date(2026, 12, 9)
    latest_session = "2026-12-10"
    attempted = []

    async def documents(self, company):
        attempted.append("evidence")
        return [], []

    async def debate_fixture(self, company, evidence, forecast, emit, **kwargs):
        attempted.append(forecast.as_of.isoformat())
        return Debate(arguments=[], thesis=Thesis(
            mode="frontier" if forecast.as_of == saved_session else "deterministic",
            summary="Fixture", explanation_en="", explanation_hi="",
        ))

    async def unexpected_market(*args, **kwargs):
        pytest.fail("Public research attempted to fetch Yahoo directly")

    monkeypatch.setattr(connectors, "fetch_market", unexpected_market)
    monkeypatch.setattr(Desk, "documents", documents)
    monkeypatch.setattr(Desk, "debate", debate_fixture)
    publish(saved_session)
    with TestClient(create_app(str(tmp_path / "fresh.sqlite"))) as client:
        def research(refresh):
            created = client.post("/api/research", json={"symbol": "TCS", "refresh": refresh}).raise_for_status().json()
            path = f"/api/research/{created['run_id']}"
            assert "event: done" in client.get(path + "/events").raise_for_status().text
            return created, client.get(path).raise_for_status().json()

        archived, archive_payload = research(False)
        assert archive_payload["result"]["forecast"]["as_of"] == str(saved_session)
        assert client.get("/api/market/version").json()["expected_session"] == latest_session

        def assert_rejected():
            created, failed = research(True)
            assert created["run_id"] != archived["run_id"] and not created["replayed"]
            assert failed["state"] == "failed" and failed["result"] is None
            assert latest_session in failed["error"]
            assert attempted == ["evidence", str(saved_session)]

        assert_rejected()  # An approved but outdated bundle and a retained archive both exist.
        publish()
        unrelated = directory / "INFY.json"
        current_file = unrelated.read_bytes()
        series = MarketSeries.model_validate_json(current_file)
        unrelated.unlink()
        assert client.get("/api/market/version").json() is None
        assert_rejected()
        unrelated.write_text(series.model_copy(update={"bars": series.bars[:-1]}).model_dump_json())
        assert_rejected()
        unrelated.write_text(series.model_copy(update={
            "incomplete_sessions": [date.fromisoformat(latest_session)],
        }).model_dump_json())
        assert_rejected()
        unrelated.write_bytes(current_file)

        latest, result = research(True)
        assert latest["run_id"] != archived["run_id"] and not latest["replayed"]
        assert result["result"]["forecast"]["as_of"] == latest_session
        assert result["result"]["forecast"]["probability"] is not None
        assert attempted == ["evidence", str(saved_session), "evidence", latest_session]
        assert client.get("/api/recorded").json()["run_id"] == archived["run_id"]
        assert client.get(f"/api/research/{archived['run_id']}").json() == archive_payload


def test_revoking_public_snapshot_scope_hides_priced_runs_and_market_graph_nodes(monkeypatch, tmp_path):
    import json

    approved = tmp_path / "public"
    prices = snapshot(approved, "https://fixtures.example/approved/market")
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    monkeypatch.setenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_DIR", str(approved))
    monkeypatch.delenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_BASE_URL", raising=False)
    path = str(tmp_path / "desk.sqlite")
    with TestClient(create_app(path)) as client:
        store = Store(path)
        run = store.create("research", "RELIANCE")
        independent = store.create("research", "TCS")
        with store.connect() as conn:
            for identifier, market in ((run, prices.model_dump(mode="json")), (independent, None)):
                payload = json.dumps({"market": market, "debate": {"thesis": {"mode": "frontier"}}})
                conn.execute("UPDATE runs SET state='complete', result=? WHERE id=?", (payload, identifier))
        assert client.get(f"/api/research/{run}").status_code == 200
        assert client.get("/api/market/latest/RELIANCE").json()["symbol"] == "RELIANCE"
        assert client.get("/api/market/latest/TCS").json() is None
        assert client.get("/api/market/version").json() is None  # Only one symbol is present.
        monkeypatch.delenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_DIR")
        assert client.get(f"/api/research/{run}").status_code == 410
        assert client.get(f"/api/graph/{run}/market/missing").status_code == 410
        assert client.get(f"/api/graph/{independent}/market/missing").status_code == 404
        assert client.get("/api/recorded").json()["run_id"] == independent
        assert client.get("/api/market/latest/RELIANCE").json() is None


def test_invalid_public_bundle_fails_closed_instead_of_leaking_parse_errors(monkeypatch, tmp_path):
    approved = tmp_path / "public"
    snapshot(approved, "https://fixtures.example/approved")
    target = approved / "RELIANCE.json"
    target.write_bytes(b"{ truncated json")
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    monkeypatch.setenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_DIR", str(approved))
    with TestClient(create_app(str(tmp_path / "desk.sqlite"))) as client:
        assert client.get("/api/market/version").json() is None
        assert client.get("/api/market/latest/RELIANCE").json() is None
