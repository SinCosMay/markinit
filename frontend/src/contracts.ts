export interface Company {
  symbol: string
  name: string
  sector: string
  bse_code: string | null
}

export interface Bar {
  date: string
  close: number
  volume: number | null
}

export interface MarketSeries {
  symbol: string
  source_url: string
  retrieved_at: string
  bars: Bar[]
  price_type: 'adjusted_close' | 'close'
  incomplete_sessions?: string[]
}

export type EvidenceStatus = 'verified' | 'unverified' | 'quarantined' | 'contradicted' | 'withdrawn' | 'hypothetical'

export interface Evidence {
  id: string
  document_id: string
  source_url: string | null
  retrieval_url?: string | null
  attachment_url?: string | null
  title: string
  passage: string
  published_at: string | null
  retrieved_at: string
  content_hash: string
  publisher: string
  kind: string
  status: EvidenceStatus
  credibility: number
  flags: string[]
  corroborates: string[]
  contradicts: string[]
  symbols: string[]
}

export interface CalibrationBin {
  lower: number
  upper: number
  count: number
  mean_probability: number
  observed_rate: number
}

export interface ForecastPoint {
  date: string
  probability: number
  outcome: boolean | null
}

export interface Forecast {
  id: string
  symbol: string
  benchmark: string
  as_of: string
  created_at: string
  horizon_sessions: number
  event: string
  probability: number | null
  interval: [number, number] | null
  samples: number
  brier_score: number | null
  baseline_brier: number | null
  validation_count: number
  calibration: CalibrationBin[]
  validation: ForecastPoint[]
  method: string
  warning: string | null
}

export interface Position {
  symbol: string
  sector: string
  weight: number
}

export interface StressResult {
  name: string
  return_pct: number
}

export interface Portfolio {
  id: string
  positions: Position[]
  cash_weight: number
  max_position: number
  max_sector: number
  drawdown: number
  drawdown_limit: number
  drawdown_triggered: boolean
  stress: StressResult[]
  notes: string[]
}

export type Role = 'bull' | 'bear' | 'quant' | 'skeptic' | 'judge'

export interface GroundedClaim {
  id: string
  evidence_id: string
  statement: string
  quote: string
}

export interface Argument {
  id: string
  role: Role
  round: number
  stance: 'bullish' | 'bearish' | 'neutral'
  analysis: string
  evidence_ids: string[]
  challenges: string[]
  revises: string | null
  claims?: GroundedClaim[]
}

export interface Thesis {
  summary: string
  evidence_ids: string[]
  argument_ids: string[]
  disagreements: string[]
  subjective_probability: number | null
  explanation_en: string
  explanation_hi: string
  mode: 'frontier' | 'deterministic' | 'mixed' | 'replayed'
}

export interface ModelMetrics {
  requests: number
  failures: number
  cache_hits: number
  input_tokens: number
  output_tokens: number
  latency_ms: number
  estimated_cost_usd: number | null
}

export type ProviderId = 'openai' | 'chatgpt' | 'anthropic' | 'gemini' | 'gemini-adc' | 'openrouter' | 'groq' | 'compatible'
export type ReasoningEffort = 'minimal' | 'low' | 'medium' | 'high' | 'xhigh'
export type ModelRole = Role | 'extraction' | 'verification' | 'explanation'

export interface ProviderModel {
  id: string
  label: string
  reasoning_efforts: ReasoningEffort[]
}

export interface ProviderConnection {
  id: ProviderId
  label: string
  auth_methods: ('api_key' | 'oauth' | 'application_default')[]
  connected: boolean
  status: string
  managed: boolean
  available: boolean
  models: ProviderModel[]
  reasoning_efforts: ReasoningEffort[]
}

export interface ModelChoice {
  provider: ProviderId
  model: string
  effort: ReasoningEffort | null
}

export interface ModelSelection {
  default: ModelChoice | null
  roles: Partial<Record<ModelRole, ModelChoice>>
}

export interface ProviderSettings extends ModelSelection {
  editable: boolean
  storage: 'server' | 'session' | 'encrypted' | 'unavailable'
  providers: ProviderConnection[]
}

export interface ConnectionTest {
  ok: boolean
  metrics: ModelMetrics
  status: string
}

export interface Debate {
  arguments: Argument[]
  thesis: Thesis
  metrics: ModelMetrics
}

export interface InferenceTrace {
  source: 'live' | 'cache' | 'fallback'
  provider: string | null
  model: string | null
  response_model?: string | null
  latency_ms: number | null
  input_tokens: number | null
  output_tokens: number | null
  estimated_cost_usd: number | null
  failure: string | null
}

export interface RunEvent {
  seq: number
  at: string
  stage: string
  actor: string
  state: 'queued' | 'running' | 'complete' | 'degraded' | 'failed'
  message: string
  argument: Argument | null
  inference?: InferenceTrace | null
  archived_from?: string | null
}

export interface ShockRequest {
  title: string
  text: string
  source_url?: string | null
  published_at?: string | null
  hypothetical?: boolean
  return_shock_pct?: number | null
}

export interface ShockResult {
  id: string
  baseline_run_id: string
  title: string
  status: EvidenceStatus
  affected_companies: string[]
  affected_sectors: string[]
  evidence: Evidence[]
  source_evidence?: Evidence[]
  previous_forecast: Forecast
  revised_forecast: Forecast
  event_conditioned_forecast?: {
    id: string
    evidence_ids: string[]
    sector: string
    rate_change_bps: number
    historical_events: number
    probability: number
    adjustment: number
    residual_interval: [number, number]
    focus_relative_stress_pct: number
    portfolio_relative_stress_pct: number
    method?: "historical_analogue" | "sector_prior"
    explanation?: string | null
  } | null
  hypothetical_policy_forecast?: (NonNullable<ShockResult["event_conditioned_forecast"]> & {
    modeled_rate_change_bps?: number | null
    covered_portfolio_weight?: number | null
    equity_weight?: number | null
  }) | null
  policy_market_observation?: {
    evidence_id: string
    rate_change_bps: number
    decision_day: string
    previous_close: string
    next_close: string
    stock_return_pct: number
    benchmark_return_pct: number
    relative_return_pp: number
  } | null
  previous_thesis: Thesis
  revised_thesis: Thesis
  deliberation_rerun?: boolean | null
  previous_portfolio: Portfolio
  revised_portfolio: Portfolio
  scenario_impact_pct: number | null
  reasons: string[]
}

export interface CompanyResearch {
  run_id: string
  provenance?: { application_commit: string; evidence_snapshot_sha256: string; created_at: string } | null
  company: Company
  market: MarketSeries | null
  evidence: Evidence[]
  forecast: Forecast
  forecast_history: Forecast[]
  portfolio: Portfolio
  debate: Debate
  warnings: string[]
}

export interface GraphNode {
  id: string
  kind: 'document' | 'evidence' | 'claim' | 'argument' | 'forecast' | 'portfolio' | 'thesis'
  label: string
  state: 'active' | 'invalidated'
}

export interface GraphEdge {
  source: string
  target: string
  relation: string
}

export interface EvidenceGraph {
  nodes: GraphNode[]
  edges: GraphEdge[]
}

export interface RunSnapshot<T> {
  state: 'queued' | 'running' | 'complete' | 'failed'
  result: T | null
  error: string | null
}

export interface RunRevision {
  original_id: string
  trigger_id: string
  revision_id: string
  symbol: string
  state: RunSnapshot<unknown>['state']
}
