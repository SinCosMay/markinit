"""Read-only shock replay over the deployment's approved closing-price bundle."""

import os
from contextlib import nullcontext
from datetime import date
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import AwareDatetime, Field, HttpUrl

from . import connectors
from .cloud_runs import run_slot
from .contracts import (
    Contract,
    Evidence,
    Forecast,
    MarketSeries,
    PolicyConditionedForecast,
)
from .event_forecast import compare_policy, repo_change
from .evidence import assess
from .market_input import bundle_version, public_snapshot_bundle, snapshot_bundle_info
from .quant import forecast
from .universe import BENCHMARK, COMPANIES

router = APIRouter()


class PolicyReplayRequest(Contract):
    symbol: str = Field(pattern=r"^[A-Za-z0-9]{1,20}$")
    release_id: str = Field(pattern=r"^[0-9]{1,8}$")


class ReplayMarketInput(Contract):
    symbol: str
    source_url: HttpUrl
    retrieved_at: AwareDatetime
    price_type: Literal["adjusted_close"]
    first_close: date | None
    last_close: date | None
    bar_count: int
    series_sha256: str


class PolicyReplayResult(Contract):
    mode: Literal["historical_policy_replay"] = "historical_policy_replay"
    application_commit: str
    decision_day: date
    decision_evidence_id: str
    source_evidence: list[Evidence]
    market_bundle_session: date
    market_bundle_version: str
    market_inputs: list[ReplayMarketInput]
    market_note: str = (
        "Reconstructed using the deployment's current adjusted-price bundle. "
        "Both series are restricted to completed bars strictly before the RBI publication date."
    )
    statistical_baseline: Forecast
    event_conditioned_forecast: PolicyConditionedForecast | None
    reason: str


def _predecision_series(series: MarketSeries, day: date) -> MarketSeries:
    incomplete = set(series.incomplete_sessions)
    return series.model_copy(update={
        "bars": [bar for bar in series.bars if bar.date < day and bar.date not in incomplete],
        "incomplete_sessions": [session for session in series.incomplete_sessions if session < day],
    })


def _market_provenance(series: MarketSeries) -> ReplayMarketInput:
    dates = [bar.date for bar in series.bars]
    return ReplayMarketInput(
        symbol=series.symbol, source_url=series.source_url, retrieved_at=series.retrieved_at,
        price_type="adjusted_close", first_close=min(dates, default=None), last_close=max(dates, default=None),
        bar_count=len(dates), series_sha256=bundle_version({series.symbol: series}),
    )


@router.post("/api/shocks/policy-replay")
async def policy_replay(data: PolicyReplayRequest, request: Request) -> PolicyReplayResult:
    """Recompute a historical RBI comparison without a research run or portfolio."""
    if (os.getenv("MARKINIT_PUBLIC_DEPLOYMENT") != "1"
            or os.getenv("MARKINIT_RBI_POLICY_RESOLUTIONS") != "1"
            or os.getenv("MARKINIT_EVIDENCE_MODE") == "off"):
        raise HTTPException(404, "Historical RBI replay is unavailable.")
    company = COMPANIES.get(data.symbol.upper())
    if company is None:
        raise HTTPException(404, "Company is outside the supported research universe.")
    engine = request.app.state.desk
    if not engine.store.postgres:
        request.app.state.run_limiter.admit(request)
    with run_slot(request, "policy-replay", uuid4().hex) if engine.store.postgres else nullcontext():
        market = public_snapshot_bundle()
        if not market or any(market[key].price_type != "adjusted_close" for key in (company.symbol, BENCHMARK)):
            raise HTTPException(503, "The approved adjusted-price bundle is unavailable.")
        bundle = snapshot_bundle_info(market)
        try:
            async with connectors._client() as client:
                documents = await connectors.fetch_rbi_policy_decisions(client, release_id=data.release_id)
        except connectors.ConnectorUnavailable as exc:
            raise HTTPException(502, "The official RBI policy index could not be retrieved.") from exc
        evidence = assess(documents, []).evidence
        proofs = [(item, move) for item in evidence if (move := repo_change(item)) is not None]
        if len(proofs) != 1:
            raise HTTPException(404, "A verified signed RBI repo-rate decision was unavailable for this release.")
        decision, (day, _) = proofs[0]
        if bundle["session"] < day:
            raise HTTPException(409, "The approved bundle has yet to close on or after this decision.")

        stock = _predecision_series(market[company.symbol], day)
        benchmark = _predecision_series(market[BENCHMARK], day)
        baseline = forecast(company.symbol, stock, benchmark)
        history = []
        if baseline.probability is not None and 0 < (day - baseline.as_of).days <= 7:
            # The connector limits retrieval to its fixed archive and dates before publication.
            documents = await connectors.fetch_rbi_policy_history(day, {str(decision.source_url)})
            history = [item for item in assess(documents, []).evidence if repo_change(item) is not None]
        comparison, reason = compare_policy(company, baseline, stock, benchmark, decision, history)
        return PolicyReplayResult(
            application_commit=engine.release, decision_day=day, decision_evidence_id=decision.id,
            source_evidence=[decision, *history],
            market_bundle_session=bundle["session"], market_bundle_version=bundle["version"],
            market_inputs=[_market_provenance(stock), _market_provenance(benchmark)],
            statistical_baseline=baseline, event_conditioned_forecast=comparison, reason=reason,
        )
