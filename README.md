# Markinit

Markinit helps you research an Indian stock and see which sources support the analysis. Three analysts build and challenge separate arguments, then a judge weighs the evidence. Market Shock lets you submit a headline or document and see what the desk could verify and what changed. Forecasts and simulated holdings use rules implemented in code.

This is educational research and simulated allocation. Model output and historical probabilities carry uncertainty. There are no brokerage connections, real orders or personalized investment recommendations.

The public demo uses Vercel, Neon PostgreSQL, and RBI sources. A server-side Gemini connection supports live deliberation within a daily budget. The interface labels completed runs as live, mixed, recorded, or deterministic. Public price history remains unavailable pending a source cleared for public forecasts and paper portfolios. [Open Markinit](https://markinit.vercel.app) · [Deployment details](docs/VERCEL_DEPLOYMENT.md)

The [final verification report](docs/FINAL_VERIFICATION.md) links measured production runs and separates public checks, private price replay, synthetic controls and the independent sealed evaluation.

## Chosen vertical and problem statement

**Signal in the Noise — autonomous financial research assistant for Indian equities.**

The user selects an Indian equity, reviews a source-grounded thesis and a paper portfolio, and can submit a new disclosure, rumor or hypothetical event to test whether the thesis should change. The solution separates factual source verification, qualitative debate and statistical forecasting so that unsupported text cannot directly change a numerical forecast or trading position.

| Problem requirement | Implementation | Verification |
| --- | --- | --- |
| Live Indian financial sources | [Connectors](backend/markinit/connectors.py), [filing extraction](backend/markinit/filings.py) | 1,236 real RELIANCE daily bars, 7 NSE disclosures, 8 RBI releases retrieved in the private audit |
| Independent debate and judge | [Compact protocol](backend/markinit/compact_debate.py) | Three independent opening analysts, directed challenges, separate judge; seven-call offline replay |
| Verifiable citations and provenance | [Evidence](backend/markinit/evidence.py), [claim verification](backend/markinit/claims.py), [lineage](backend/markinit/graph.py) | Exact passages, source URLs, timestamps, hashes and explicit abstentions |
| Manipulation and arbitrary shock input | [Research desk](backend/markinit/desk.py), [evidence tests](tests/test_evidence.py) | 75/75 controlled original-source checks and 4/4 end-to-end shock checks; general paraphrase verification is still limited |
| Probabilistic forecast and time horizon | [Quantitative engine](backend/markinit/quant.py) | Chronological validation, Brier score and baseline comparison; no claim of superior predictive accuracy |
| Paper portfolio and risk controls | [Quantitative engine](backend/markinit/quant.py), [risk tests](tests/test_quant.py) | Position, sector and drawdown limits; hypothetical stress isolation |
| Explainable and accessible interface | [React workspace](frontend/src/App.tsx), [shared UI](frontend/src/ui.tsx) | English/Hindi explanations, source inspection, semantic landmarks, keyboard focus, labelled inputs and status announcements; full accessibility audit pending |
| Efficient engineering | [Inference budget](backend/markinit/inference_budget.py), [replay script](scripts/replay_protocol.py) | 93.1% estimated token reduction in an archived replay, not measured live usage |

## Approach and logic

1. Retrieve original available market and disclosure data. Validate issuer, source identity, time, and document provenance; classify unsupported or suspicious material separately.
2. Build a bounded evidence registry with stable references. Provide relevant source context to independent analysts, then exchange targeted challenges and record any revisions. A separate judge synthesizes the arguments.
3. Calculate the relative-return probability and paper allocation in deterministic code, using historical validation and explicit risk constraints. Do not permit model output to directly execute an order.
4. On a market shock, refresh eligible sources, check the submitted statement, and rerun deliberation only when trusted evidence changes. Keep hypothetical scenarios outside the factual ledger.

## Assumptions and scope

- The supported universe and benchmark are explicitly configured. Available market observations are daily closes, not real-time ticks. Feed coverage, freshness and redistribution rights depend on the source and deployment profile.
- An authorized model connection is optional for local deterministic operation and required for independent model deliberation. No specific proprietary model is mandatory. No judge needs to share their credentials with the developer.
- Source attestation establishes provenance, not universal truth. Unsupported paraphrases are withheld rather than presented as verified facts. A model interpretation is not a verified atomic assertion.
- Forecasts are relative to the configured benchmark over 20 common trading sessions. Historical performance is not a guarantee. Risk calculations are paper-only and cannot place real orders.
- The public V1 demo is intentionally distinct from the latest source release. Private market-data snapshots and credentials are excluded. The updated source is the Round 1 submission.

## Run locally

Use Python 3.12 and Node 22.12 or later. From the repository root:

```sh
python3.12 -m venv .venv
.venv/bin/pip install --require-hashes -r backend/requirements.lock
.venv/bin/pip install 'pytest>=8,<10'
npm --prefix frontend ci
npm --prefix frontend run build
PYTHONPATH=backend .venv/bin/uvicorn markinit.api:app --host 127.0.0.1 --port 8000 --no-proxy-headers --no-access-log
```

Open `http://127.0.0.1:8000`, choose a company and select **Run research**. For frontend development, run `npm --prefix frontend run dev` with the API on port 8000. Use the bundled same-origin app to configure local authentication.

### Model settings

The desk works without a model credential. The deterministic mode records the same research protocol and calculates the same statistical forecasts and allocation rules.

- To use a local connection, set `MARKINIT_LOCAL_SETTINGS=1`, launch the loopback server above, and open **Provider settings**. Each role can inherit the default profile or use an independently selected provider, model and supported reasoning effort. Cited extraction, verification and explanation models are optional. Verification models provide advisory analysis and cannot admit evidence.
- Choose **Sign in with ChatGPT** for the official local OAuth flow. For an eligible account, the picker discovers plan models, including supported Codex-capable models when present. The app calls the public OpenAI Responses API directly. [OpenAI local registration and inference](https://developers.openai.com/siwc/token-sharing-open-source)
- Choose a provider API key for OpenAI, Anthropic, Gemini or OpenRouter. An operator can configure a separate HTTPS OpenAI-compatible endpoint with `MARKINIT_COMPATIBLE_BASE_URL`. Verify structured inference with **Test connection** after discovery.
- For local Google account authentication, set `MARKINIT_GOOGLE_ADC=1` and `MARKINIT_GOOGLE_QUOTA_PROJECT` to an authorized Gemini project. Sign in with `gcloud auth application-default login` for that project, then enable the local Google account connection. [Gemini OAuth](https://aistudio.google.com/docs/oauth)
- Anthropic inference uses the Claude API key. Anthropic restricts third-party Claude subscription sign-in. [Claude Code terms](https://code.claude.com/docs/en/legal-and-compliance)
- Local API keys live in process memory by default. Set `MARKINIT_LOCAL_VAULT_KEY` to an operator-generated Fernet key from a secure environment to encrypt and persist them. The OAuth adapter stores its own registration and session with owner-only filesystem permissions outside source control. [Credential design](docs/CHATGPT_AUTH.md)

For a deployed project, set operator-managed server values only. For example, configure `MARKINIT_OPENAI_API_KEY` and `MARKINIT_OPENAI_MODEL` for the default OpenAI profile. For another provider set `MARKINIT_DEFAULT_PROVIDER` and its provider-specific `MARKINIT_<PROVIDER>_MODEL` and `MARKINIT_<PROVIDER>_API_KEY`. Supported per-role overrides use `MARKINIT_<ROLE>_PROVIDER`, `MARKINIT_<ROLE>_MODEL`, and `MARKINIT_<ROLE>_REASONING_EFFORT`. See [.env.example](.env.example) and the [provider reference](docs/PROVIDERS.md).

### Source access and deployment

The private desk can query the configured Yahoo Finance daily close connector, NSE/BSE disclosure feeds, RBI releases and publisher headlines. Provider errors are visible and a recent retained market snapshot can preserve continuity. `MARKINIT_NSE_WEB_API=1` adds the optional NSE issuer lookup where authorized. Enable `MARKINIT_FILING_PDFS=1` to extract a bounded, page-cited text excerpt from eligible exchange attachments on Linux. Where permitted, `MARKINIT_CORPORATE_PDFS=1` also enables enrichment of ordinary exchange disclosures. [Source coverage and terms](docs/EVIDENCE_SOURCES.md)

Build one image for the UI and API:

```sh
docker build --build-arg MARKINIT_RELEASE="$(git rev-parse HEAD)" -t markinit .
docker volume create markinit-data
docker run --rm -p 127.0.0.1:8000:8000 -e MARKINIT_PUBLIC_DEPLOYMENT=1 -v markinit-data:/data markinit
```

### Vercel deployment

Deploy the repository root as FastAPI with the supplied `vercel.json`, Python 3.12 and build command. Connect an isolated Neon PostgreSQL database to the project and provide its `DATABASE_URL` as a server-only environment variable. The ASGI entrypoint enables the public profile, initializes the PostgreSQL schema, and completes research requests within the invocation instead of detaching them. A database-backed global writer lease serializes research and shock runs; concurrent submissions can receive a retryable 503. Database-backed rate limits and inference reservations survive instance changes. The public profile disables local account login and cloud administrative withdrawals. No public inference credential or authorized price snapshot is bundled.

The deployed homepage, JavaScript, health and company APIs returned HTTP 200; a TCS research POST returned HTTP 202 and its stored result was subsequently retrieved as complete. The existing SQLite regression suite passed 219 tests after porting. The complete cloud shock path and distributed behavior under concurrent load have not yet been independently validated. See [deployment details](docs/VERCEL_DEPLOYMENT.md).

### Container deployment

Place the container behind an HTTPS reverse proxy. Use one application worker and persistent SQLite storage. The public profile initializes a separate database, disables local credential management and defaults to RBI-only evidence. To serve price history, mount licensed MarketSeries JSON files under `MARKINIT_PUBLIC_MARKET_SNAPSHOT_DIR` (one file per ticker, e.g. `RELIANCE.json` and `^NSEI.json`). Use `MARKINIT_PUBLIC_LICENSED_FEEDS=1` only when the deployment is authorized to expose those feed excerpts. A reverse proxy without SSE can still show the audit timeline through polling.

## How a run works

1. The ingestion layer retains each passage and exact text hash, checks the origin and timestamps, groups duplicate coverage, and withholds weakly sourced or hostile content.
2. Three independent model analysts publish openings and directed peer challenges, combining challenge and revision in one response. A separate judge weighs source credibility, independence and factual support. The routine compact protocol uses seven calls, with an optional targeted follow-up, within the shared inference budget. The model receives data and has no tools. Local code checks every quote against a verified passage.
3. The forecast estimates the probability that a stock beats its stated benchmark over 20 common trading sessions. Non-overlapping walk-forward windows produce a Brier score, a rolling reference score and observed calibration, where data permits.
4. Paper positions are long-only, with a 20% position cap and a 35% sector cap. The ledger uses the recorded positions from the previous mark. A 10% drawdown moves the next allocation to cash. The risk dashboard reports market and sector stresses.
5. A shock checks independently retrieved evidence. A unique recent primary publication can establish missing publication metadata for a text-only submission. Corroborated source passages, rather than the raw user text, receive priority in deliberation. Verified new events can trigger a forecast recomputation from newer comparable market observations; incomplete common-session inputs prevent a portfolio rebalance. Explicit hypothetical returns affect only isolated stress calculations. Evidence revisions invalidate dependent graph nodes and schedule revised research.

[Architecture and contracts](docs/ARCHITECTURE.md) · [Progress tracker](PROGRESS.md)

## Evaluation

```sh
.venv/bin/python -m pytest -q
.venv/bin/python scripts/evaluate.py --url http://127.0.0.1:8000 --symbol RELIANCE
```

The offline suite (219 passing tests in the latest local checkpoint) uses explicit synthetic cases and mocked provider responses. The fresh private audit fetched seven NSE notices, eight RBI releases and 1,236 daily Reliance bars, passed 75/75 controlled source checks and four end-to-end shock checks. The compact protocol used 3,937 estimated tokens in a seven-call offline replay versus 56,975 for V1 (93.1% reduction); live compact usage and general semantic accuracy are unvalidated. [Fresh-source results](docs/LIVE_RESEARCH_VALIDATION.md). The HTTP script exercises live research, evidence and shock endpoints and measures wall time. Independent intake scores, citation entailment, the forecasting comparison, and instructions for the sealed ablation are in the depth report. [Evaluation](docs/EVALUATION.md) · [Depth results](docs/DEPTH_EVALUATION.md)

## Limitations and development disclosure

- Forecasts use price returns. Unadjusted closes can include split or dividend effects. Historical validation has few independent windows, and calibration can drift.
- Corroboration is conservative. All 14 legitimate non-verbatim submissions were withheld on the independent sealed corpus. News summaries and exchange excerpts cover only the supplied text.
- An authorized ChatGPT account completed the full local RELIANCE panel. The public demo retains deterministic fallback while a public project inference credential is unavailable. See the depth report for account-specific metering and remaining evaluation limitations.
- New application code was written for the hackathon with OpenAI Codex in T3 Code and ChatGPT (GPT-6.2) assisted development directly on Arch after Codex quota was exhausted. Implementation and review ran in separate worktrees. Standard open-source dependencies are described in the package manifests.

## Automated quality checks

The [quality workflow](.github/workflows/quality.yml) runs backend tests with statement and branch coverage, Ruff lint checks, Bandit static security analysis, Python dependency auditing, and the frontend production build and npm audit. The first submitted commit passed 200 tests in CI with 88% combined coverage; its Python dependency audit identified an outdated cryptography dependency. The subsequent local quality checkpoint passed 206 tests with 88% combined coverage, the expanded Ruff configuration, and the dependency audit (no known vulnerabilities reported). Bandit reported zero findings at medium-or-higher severity and confidence. The frontend build and npm audit passed on the first submitted commit; frontend source is unchanged in this checkpoint. The next local checkpoint passed 219 tests with 89% combined coverage and zero configured Ruff findings. Its Bandit scan again reported zero medium-or-higher severity and confidence findings. The seven-call archived replay remained at 3,937 estimated tokens. These checks do not establish forecasting accuracy, complete security, accessibility compliance, or live inference quality. See [shock and quality validation](docs/SHOCK_REVISION_VALIDATION.md).

### Reverse-proxy run admission

Use `--no-proxy-headers` on the ASGI server. If Cloudflare Tunnel is the exclusive ingress to a private origin listener, set `MARKINIT_TRUSTED_CF_PROXIES` to the actual tunnel transport peer IP/CIDR, e.g. `127.0.0.1/32` for a loopback-only tunnel. Never trust a wildcard network or expose that listener directly to untrusted clients. The server ignores the visitor header from untrusted peers and accepts only one valid IP from a trusted peer. Separate 12-run/minute visitor limits, a 120-run/minute service ceiling, and the existing queue and inference budgets limit resource usage. Without a trusted proxy configuration, visitor identity is the transport peer.
