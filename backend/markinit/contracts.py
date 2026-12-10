"""Contracts shared by ingestion, quantitative analysis, research and the API."""

from datetime import UTC, date, datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl


def utcnow() -> datetime:
    return datetime.now(UTC)


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Company(Contract):
    symbol: str
    name: str
    sector: str
    bse_code: str | None = None


class Bar(Contract):
    date: date
    close: float = Field(gt=0)
    volume: int | None = Field(default=None, ge=0)


class MarketSeries(Contract):
    symbol: str
    source_url: HttpUrl
    retrieved_at: AwareDatetime
    bars: list[Bar]
    price_type: Literal["adjusted_close", "close"] = "close"
    incomplete_sessions: list[date] = Field(default_factory=list, max_length=7)


class Document(Contract):
    source_url: HttpUrl | None = None
    retrieval_url: HttpUrl | None = None
    attachment_url: HttpUrl | None = None
    title: str = Field(min_length=1, max_length=500)
    text: str = Field(min_length=1, max_length=100_000)
    published_at: AwareDatetime | None = None
    retrieved_at: AwareDatetime = Field(default_factory=utcnow)
    publisher: str = Field(default="Submission", max_length=120)
    kind: Literal["exchange", "filing", "regulator", "news", "market", "submission"] = "submission"
    origin: Literal["connector", "submission"] = "submission"
    symbols: list[str] = Field(default_factory=list, max_length=25)
    hypothetical: bool = False


Status = Literal["verified", "unverified", "quarantined", "contradicted", "withdrawn", "hypothetical"]


class Evidence(Contract):
    id: str
    document_id: str
    source_url: HttpUrl | None
    retrieval_url: HttpUrl | None = None
    attachment_url: HttpUrl | None = None
    title: str
    passage: str
    published_at: AwareDatetime | None
    retrieved_at: AwareDatetime
    content_hash: str
    publisher: str
    kind: str
    status: Status
    credibility: float = Field(ge=0, le=1)
    flags: list[str] = Field(default_factory=list)
    corroborates: list[str] = Field(default_factory=list)
    contradicts: list[str] = Field(default_factory=list)
    symbols: list[str] = Field(default_factory=list)


class EvidenceBatch(Contract):
    evidence: list[Evidence] = Field(default_factory=list)
    changed: list[Evidence] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class CalibrationBin(Contract):
    lower: float
    upper: float
    count: int
    mean_probability: float
    observed_rate: float


class ForecastPoint(Contract):
    date: date
    probability: float = Field(ge=0, le=1)
    outcome: bool | None = None
    baseline_probability: float | None = Field(default=None, ge=0, le=1)
    persistence_probability: float | None = Field(default=None, ge=0, le=1)


class Forecast(Contract):
    id: str
    symbol: str
    benchmark: str
    as_of: date
    created_at: AwareDatetime = Field(default_factory=utcnow)
    horizon_sessions: int
    event: str = "Stock return exceeds benchmark return"
    probability: float | None = Field(default=None, ge=0, le=1)
    interval: tuple[float, float] | None = None
    samples: int = 0
    brier_score: float | None = None
    baseline_brier: float | None = None
    validation_count: int = 0
    calibration: list[CalibrationBin] = Field(default_factory=list)
    validation: list[ForecastPoint] = Field(default_factory=list)
    method: str
    warning: str | None = None


class Position(Contract):
    symbol: str
    sector: str
    weight: float = Field(ge=0, le=1)


class StressResult(Contract):
    name: str
    return_pct: float


class Portfolio(Contract):
    id: str
    positions: list[Position] = Field(default_factory=list)
    cash_weight: float = 1
    max_position: float
    max_sector: float
    drawdown: float
    drawdown_limit: float
    drawdown_triggered: bool
    stress: list[StressResult] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


Role = Literal["bull", "bear", "quant", "skeptic", "judge"]


class GroundedClaim(Contract):
    id: str
    evidence_id: str
    statement: str
    quote: str


class ClaimCheck(Contract):
    evidence_id: str
    statement_sha256: str
    passage: Literal["entailed", "contradicted", "insufficient"]
    quote: Literal["entailed", "contradicted", "insufficient"]


class Argument(Contract):
    id: str
    role: Role
    round: int
    stance: Literal["bullish", "bearish", "neutral"]
    analysis: str
    evidence_ids: list[str] = Field(default_factory=list)
    challenges: list[str] = Field(default_factory=list)
    revises: str | None = None
    claims: list[GroundedClaim] = Field(default_factory=list)
    claim_checks: list[ClaimCheck] = Field(default_factory=list)


class Thesis(Contract):
    summary: str
    evidence_ids: list[str] = Field(default_factory=list)
    argument_ids: list[str] = Field(default_factory=list)
    disagreements: list[str] = Field(default_factory=list)
    subjective_probability: float | None = Field(default=None, ge=0, le=1)
    explanation_en: str
    explanation_hi: str
    mode: Literal["frontier", "deterministic", "mixed", "replayed"]


class InferenceTrace(Contract):
    source: Literal["live", "cache", "fallback"]
    attempted: bool = False
    request_limit_per_day: int | None = None
    token_limit_per_minute: int | None = None
    provider: str | None = None
    model: str | None = None
    latency_ms: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    estimated_cost_usd: float | None = None
    reported_cost_usd: float | None = None
    reasoning_tokens: int | None = None
    provider_cached_input_tokens: int | None = None
    failure: str | None = None
    request_id: str | None = None
    response_id: str | None = None
    response_model: str | None = None
    prompt_version: str | None = None
    input_sha256: str | None = None
    configuration_id: str | None = None


class ModelMetrics(Contract):
    requests: int = 0
    failures: int = 0
    cache_hits: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    estimated_cost_usd: float | None = None
    reported_cost_usd: float | None = None
    reasoning_tokens: int | None = None
    provider_cached_input_tokens: int | None = None


class Debate(Contract):
    arguments: list[Argument]
    thesis: Thesis
    metrics: ModelMetrics = Field(default_factory=ModelMetrics)


class RunEvent(Contract):
    seq: int = 0
    at: AwareDatetime = Field(default_factory=utcnow)
    stage: str
    actor: str
    state: Literal["queued", "running", "complete", "degraded", "failed"]
    message: str
    argument: Argument | None = None
    inference: InferenceTrace | None = None
    archived_from: str | None = None
    archive_seq: int | None = None


class ShockRequest(Contract):
    title: str = Field(default="Market event", min_length=1, max_length=160)
    text: str = Field(min_length=1, max_length=24_000)
    source_url: HttpUrl | None = None
    published_at: AwareDatetime | None = None
    hypothetical: bool = False
    return_shock_pct: float | None = Field(default=None, ge=-100, le=100)


class RunProvenance(Contract):
    application_commit: str
    evidence_snapshot_sha256: str
    created_at: AwareDatetime


class PolicyConditionedForecast(Contract):
    id: str
    baseline_id: str
    evidence_ids: list[str]
    sector: str
    rate_change_bps: float
    historical_events: int
    probability: float = Field(ge=0, le=1)
    adjustment: float
    residual_interval: tuple[float, float]
    focus_relative_stress_pct: float


class EventConditionedForecast(PolicyConditionedForecast):
    portfolio_relative_stress_pct: float
    method: Literal["historical_analogue", "sector_prior"] = "historical_analogue"
    explanation: str | None = None


class HypotheticalPolicyForecast(EventConditionedForecast):
    modeled_rate_change_bps: float | None = None
    covered_portfolio_weight: float | None = Field(default=None, ge=0, le=1)
    equity_weight: float | None = Field(default=None, ge=0, le=1)


class PolicyMarketObservation(Contract):
    evidence_id: str
    rate_change_bps: float
    decision_day: date
    previous_close: date
    next_close: date
    stock_return_pct: float
    benchmark_return_pct: float
    relative_return_pp: float


class ShockResult(Contract):
    id: str
    baseline_run_id: str
    title: str
    status: Status
    affected_companies: list[str]
    affected_sectors: list[str]
    evidence: list[Evidence]
    source_evidence: list[Evidence] = Field(default_factory=list)
    previous_forecast: Forecast
    revised_forecast: Forecast
    event_conditioned_forecast: EventConditionedForecast | None = None
    policy_market_observation: PolicyMarketObservation | None = None
    hypothetical_policy_forecast: HypotheticalPolicyForecast | None = None
    previous_thesis: Thesis
    revised_thesis: Thesis
    deliberation_rerun: bool | None = None
    previous_portfolio: Portfolio
    revised_portfolio: Portfolio
    scenario_impact_pct: float | None = None
    reasons: list[str]
    provenance: RunProvenance | None = None


class CompanyResearch(Contract):
    run_id: str
    company: Company
    market: MarketSeries | None
    evidence: list[Evidence]
    forecast: Forecast
    forecast_history: list[Forecast]
    portfolio: Portfolio
    debate: Debate
    warnings: list[str] = Field(default_factory=list)
    provenance: RunProvenance | None = None


class GraphNode(Contract):
    id: str
    kind: Literal["document", "evidence", "claim", "argument", "forecast", "portfolio", "thesis"]
    label: str
    state: Literal["active", "invalidated"] = "active"


class GraphEdge(Contract):
    source: str
    target: str
    relation: str


class EvidenceGraph(Contract):
    nodes: list[GraphNode]
    edges: list[GraphEdge]
