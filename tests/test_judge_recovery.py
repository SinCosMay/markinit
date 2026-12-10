"""Operator judge recovery with archived mock calls and a real local quota ledger."""

import asyncio
import json
from functools import partial
from time import monotonic, sleep

import httpx
import pytest
from fastapi.testclient import TestClient
from markinit import desk, judge_recovery
from markinit.api import create_app
from markinit.compact_debate import deliberate_compact
from markinit.contracts import CompanyResearch
from markinit.graph import market_node_id, research_graph
from markinit.provider import ProviderConfig, StructuredProvider
from markinit.quant import forecast, portfolio
from markinit.universe import BENCHMARK, COMPANIES
from test_debate import reply, synthetic_evidence
from test_integration import series


@pytest.mark.parametrize("scenario", ("success", "evidence", "market", "archive", "audit", "truncated", "quota"))
def test_operator_recovery(monkeypatch, tmp_path, scenario):
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    monkeypatch.setenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_DIR", str(tmp_path))
    monkeypatch.setenv("MARKINIT_ADMIN_TOKEN", "synthetic-operator-token")
    monkeypatch.setenv("MARKINIT_INFERENCE_MAX_REQUESTS_PER_DAY", "0" if scenario == "quota" else "1")

    symbol = "BHARTIARTL"
    company = COMPANIES[symbol]
    markets = {ticker: series(ticker) for ticker in (*COMPANIES, BENCHMARK)}
    forecasts = {ticker: forecast(ticker, markets[ticker], markets[BENCHMARK]) for ticker in COMPANIES}
    allocation = portfolio(list(COMPANIES.values()), forecasts)
    evidence = [synthetic_evidence(
        "issuer", "Example Industries consolidated net profit for Q3 FY2027 was INR 90 crore.",
        symbols=[symbol], flags=["connector:nse-company"],
    )]
    config = ProviderConfig(api_key=f"synthetic-model-token-{scenario}", model="fixture", cache_size=8)
    calls = []

    async def handler(request):
        raw = json.loads(request.content)
        schema = raw["response_format"]["json_schema"]["name"]
        calls.append(schema)
        facts = list(json.loads(raw["messages"][1]["content"])["facts"])[:1]
        if schema == "CompactOpening":
            result = reply({"view": "neutral", "text": "The implications remain unclear.", "facts": facts})
        elif schema == "CompactChallenge":
            result = reply({"text": "How persistent is this effect?", "facts": facts, "change": {
                "view": "neutral", "text": "More context could clarify the outlook.", "facts": facts,
            }})
        elif schema == "CompactJudgment" or scenario == "truncated":
            result = httpx.Response(200, json={"choices": [{"finish_reason": "length"}]})
        else:
            assert schema == "RecoveryJudgment"
            result = reply({"view": "neutral", "english": "The effects remain unclear.", "facts": facts})
        result.headers["x-request-id"] = f"fixture-{len(calls)}"
        return result

    def factory(profile, **kwargs):
        return StructuredProvider(profile, transport=httpx.MockTransport(handler), **kwargs)

    async def configs():
        return {"judge": config}

    monkeypatch.setattr(desk, "recover_judgment", partial(judge_recovery.recover_judgment, provider_factory=factory))
    app = create_app(str(tmp_path / "desk.sqlite"))
    with TestClient(app) as client:
        engine = app.state.desk
        monkeypatch.setattr(engine.settings, "debate_configs", configs)
        source_id = engine.store.create("research", symbol)
        original = asyncio.run(deliberate_compact(
            company, evidence, forecasts[symbol], engine.event_sink(source_id),
            configurations={"default": config}, provider_factory=factory, hold_panel=True,
        ))
        assert original.thesis.mode == "mixed"
        assert len(calls) == 7
        original_events = engine.store.events(source_id)
        archive = CompanyResearch(
            run_id=source_id, company=company, market=markets[symbol], evidence=evidence,
            forecast=forecasts[symbol], forecast_history=[], portfolio=allocation, debate=original,
            provenance=engine.provenance(source_id, evidence),
        )
        graph = research_graph(source_id, evidence, original, forecasts, markets, allocation, symbol)
        engine.store.record_evidence(source_id, evidence if scenario != "evidence" else [
            evidence[0].model_copy(update={"status": "withdrawn"}),
        ])
        engine.store.complete(source_id, archive, graph, market_inputs={
            market_node_id(market): market for market in markets.values()
        })
        for ticker, market in markets.items():
            if ticker == BENCHMARK and scenario in {"success", "market"}:
                bars = market.bars.copy()
                bars[0] = bars[0].model_copy(update={"close": bars[0].close + 1})
                changes = {"bars": bars}
                if scenario == "market":
                    changes["source_url"] = "https://different.synthetic.invalid/benchmark"
                market = market.model_copy(update=changes)
            (tmp_path / f"{ticker}.json").write_text(market.model_dump_json())
        if scenario == "archive":
            with engine.store.connect() as connection:
                connection.execute("DELETE FROM market_inputs WHERE node_id=?", (market_node_id(markets[BENCHMARK]),))
        if scenario == "audit":
            with engine.store.connect() as connection:
                connection.execute("DELETE FROM events WHERE run_id=? AND seq=?", (source_id, next(
                    event.seq for event in original_events if event.stage == "analysis"
                )))

        if scenario != "evidence":
            assert client.get("/api/recorded").json() is None
            if scenario != "audit":
                recorded = client.get("/api/recorded", params={"symbol": symbol}).json()
                assert recorded["run_id"] == source_id and recorded["mode"] == "mixed"
            else:
                assert client.get("/api/recorded", params={"symbol": symbol}).json() is None

        url = f"/api/research/{source_id}/retry-judge"
        assert client.post(url, json={}).status_code == 404
        headers = {"Authorization": "Bearer synthetic-operator-token"}
        response = client.post(url, json={}, headers=headers)
        assert response.status_code == 202, response.text
        run_id = response.json()["run_id"]
        deadline = monotonic() + 5
        while (row := engine.store.get(run_id))["state"] in {"queued", "running"} and monotonic() < deadline:
            sleep(0.01)
        assert row["state"] == ("complete" if scenario == "success" else "failed"), row["error"]
        assert client.post(url, json={}, headers=headers).json() == {"run_id": run_id, "replayed": True}
        spent = scenario in {"success", "truncated"}
        assert calls[7:] == (["RecoveryJudgment"] if spent else [])
        with engine.store.connect() as connection:
            assert connection.execute(
                "SELECT COUNT(*) FROM inference_reservations WHERE run_id=?", (run_id,),
            ).fetchone()[0] == int(spent)

        if scenario == "success":
            result = client.get(f"/api/research/{run_id}").json()["result"]
            assert result["debate"]["thesis"]["mode"] == "mixed"
            assert result["debate"]["metrics"]["requests"] == 1
            assert result["forecast"] == archive.forecast.model_dump(mode="json")
            assert result["portfolio"] == archive.portfolio.model_dump(mode="json")
            recovered_events = engine.store.events(run_id)
            archived = [event for event in recovered_events if event.archived_from]
            assert all(event.archived_from == source_id for event in archived)
            assert [(event.at, event.stage, event.inference, event.archive_seq) for event in archived] == [
                (event.at, event.stage, event.inference, event.seq) for event in original_events[:-1]
            ]
            assert recovered_events[-2].stage == "judge"
            assert recovered_events[-2].inference.source == "live"
            assert "नियम-आधारित" in result["debate"]["thesis"]["explanation_hi"]
            assert client.get("/api/recorded", params={"symbol": symbol}).json()["run_id"] == run_id
            assert engine.store.events(source_id) == original_events
        else:
            assert row["result"] is None
