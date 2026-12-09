# Markinit integration contracts

FastAPI composes three independently testable Python modules and serves an optional React production build. SQLite stores append-only run events, forecasts, evidence revisions, and dependency graphs. Vite proxies /api in development. Host both together for same-origin SSE and asset delivery.

## Boundaries and ownership

| Workstream | Owned paths | Interface |
| --- | --- | --- |
| Ingestion and trust | backend/markinit/evidence.py, backend/markinit/connectors.py, tests/test_evidence.py | `assess(documents: list[Document], prior: list[Evidence]) -> EvidenceBatch`; `async fetch_documents(company: Company) -> tuple[list[Document], list[str]]`; `async fetch_market(symbol: str) -> MarketSeries` |
| Quantitative engine and deliberation | backend/markinit/quant.py, backend/markinit/debate.py, backend/markinit/provider.py, tests/test_quant.py, tests/test_debate.py | `forecast(symbol, series: MarketSeries | None, benchmark: MarketSeries | None, *, horizon: int = 20) -> Forecast`; `portfolio(companies: list[Company], forecasts: dict[str, Forecast], *, equity_history: list[float] | None = None, scenario: dict[str, float] | None = None) -> Portfolio` (scenario returns in percentage points); `async deliberate(company: Company, evidence: list[Evidence], forecast: Forecast, emit: Callable[[RunEvent], Awaitable[None]]) -> Debate` |
| Web workspace | frontend/ | API below, same-origin |
| Integration | backend/markinit/api.py, backend/markinit/desk.py, backend/markinit/store.py, backend/markinit/graph.py, ops and evaluation | Run coordination, persistence, provenance, shock reruns, deployment |

Shared models live in backend/markinit/contracts.py. Import via `markinit`. Use Python 3.11+ and Pydantic 2. Changes to shared models require coordinator agreement. Reviewers receive the integrated commit as a new task.

## HTTP contract

- `GET /api/health` returns service status.
- `GET /api/companies` returns Company[].
- `POST /api/research` accepts `{symbol, refresh?: boolean}`, returns `{run_id}` with 202.
- `GET /api/research/{run_id}` returns `{state, result: CompanyResearch|null, error: string|null}`.
- `GET /api/research/{run_id}/events` is SSE with default message events containing JSON RunEvent and an `event: done` terminal message. Supports Last-Event-ID.
- `POST /api/shocks` accepts ShockRequest plus `baseline_run_id`, returns `{run_id}` with 202. A hypothetical shock may include an explicit user-selected percent price move.
- `GET /api/shocks/{run_id}` returns `{state, result: ShockResult|null, error: string|null}`. Use the research events route for shock jobs as well.
- `GET /api/graph/{run_id}` returns EvidenceGraph.
- `GET /api/audit/{run_id}` returns RunEvent[].

## Trust and revision rules

Only platform-owned connectors attest origin. User-submitted URLs or publication timestamps are assertions; they do not create trusted origin. No arbitrary submitted URLs are requested. Admittance requires authenticated connector provenance or corroboration against independently retrieved sources. Missing identity, dates, source validation, or insufficient corroboration produces a visible withheld state. The trust pipeline preserves exact supporting passages and records source dependencies. Treat model output as untrusted, validate references against the admitted set, and keep free-form interpretations labeled as such.

Deterministic forecasts depend on dated market inputs and stay independent of hypothetical or unverified texts. Confirmed event discoveries can change the evidence-weighted thesis; statistical estimates change only when their inputs change. Scenario shocks remain isolated. The orchestrator persists graph changes and recomputes affected analyses on evidence invalidation. Snapshots are immutable and earlier states remain auditable. Portfolio weights and stress outcomes use deterministic rules.

## Provider profiles and authentication

The same structured debate runner selects a profile per research role. A profile carries a provider ID, model ID and optional supported reasoning effort. Fixed provider endpoints (OpenAI, ChatGPT plan, Anthropic, Gemini and OpenRouter) own the corresponding credential. An OpenAI-compatible endpoint is configured by the operator in server environment, never by research/shock inputs or public clients.

Local provider settings and OAuth are opt-in with `MARKINIT_LOCAL_SETTINGS=1`, loopback peer and loopback Host checks. Public production services launch with the setting disabled, bind credentials to operator-controlled environment variables, and never load the local-settings vault. The site can show deployment connection information without credentials. Browser requests must use same-origin local configuration, with no CORS.

OAuth adapter ownership: `backend/markinit/chatgpt_auth.py`, OAuth-specific dependencies and tests. Implement `ChatGPTAuth(path: Path, redirect_uri: str)`; methods `start() -> str` (authorization URL), `async callback(code: str|None, state: str|None, client_id: str|None, error: str|None) -> None`, `status() -> dict` (safe only), `async access_token() -> str | None`, and `async disconnect() -> None`. Callers enforce local-only routing. Use documented OpenAI loopback dynamic registration, PKCE, nonce, one-time state, verified ID token and scope consent, secure local credential persistence and refresh. No browser session or Codex harness credential access. OAuth provider uses fixed documented Responses API as a separate inference adapter. Document limitations honestly.

Settings HTTP contract: `GET /api/settings` returns `{editable, providers, default, roles}`, each provider `{id,label,auth_methods,connected,status,reasoning_efforts,models}`, model selection `{provider,model,effort?}`. Local-only: `PUT /api/settings/credentials/{provider}` accepts `{api_key}`, `DELETE /api/settings/credentials/{provider}` disconnects, `GET /api/settings/models/{provider}` returns `{models}`, `POST /api/settings/test/{provider}` accepts `{model,effort?}` and performs a minimal structured inference, and `PUT /api/settings` accepts `{default,roles}`. Use `GET /api/settings/oauth/chatgpt/start` then registered `GET /api/settings/oauth/chatgpt/callback`. Deployment profile is read-only.
