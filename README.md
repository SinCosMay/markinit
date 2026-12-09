# Markinit

Markinit is an evidence-driven research desk for Indian equities built during PromptWaves on December 9–10, 2026. It preserves source passages, runs three independent model analysts (bull, bear and skeptic), computes quantitative signals in code, and records a separate judge's synthesis. Its paper portfolio and forecasts are deterministic. The Market Shock lab shows what changes when a document is corroborated, withheld, quarantined or submitted as a hypothetical.

This is educational research and simulated allocation. Model output and historical probabilities carry uncertainty. There are no brokerage connections, real orders or personalized investment recommendations.

**Public demo** · [Open Markinit](https://webcams-association-attacks-fig.trycloudflare.com). The temporary HTTPS deployment runs the frozen V1 UI and API with RBI evidence and deterministic inference; this repository contains the updated local research version. The live-market demonstration uses the private desk because the public demo has no redistribution-licensed price feed.

## Run locally

Use Python 3.12 and Node 22.12 or later. From the repository root:

```sh
python3.12 -m venv .venv
.venv/bin/pip install -r backend/requirements-dev.txt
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

Place the container behind an HTTPS reverse proxy. Use one application worker and persistent SQLite storage. The public profile initializes a separate database, disables local credential management and defaults to RBI-only evidence. To serve price history, mount licensed MarketSeries JSON files under `MARKINIT_PUBLIC_MARKET_SNAPSHOT_DIR` (one file per ticker, e.g. `RELIANCE.json` and `^NSEI.json`). Use `MARKINIT_PUBLIC_LICENSED_FEEDS=1` only when the deployment is authorized to expose those feed excerpts. A reverse proxy without SSE can still show the audit timeline through polling.

## How a run works

1. The ingestion layer retains each passage and exact text hash, checks the origin and timestamps, groups duplicate coverage, and withholds weakly sourced or hostile content.
2. Three independent model analysts publish openings and directed peer challenges, combining challenge and revision in one response. A separate judge weighs source credibility, independence and factual support. The routine compact protocol uses seven calls, with an optional targeted follow-up, within the shared inference budget. The model receives data and has no tools. Local code checks every quote against a verified passage.
3. The forecast estimates the probability that a stock beats its stated benchmark over 20 common trading sessions. Non-overlapping walk-forward windows produce a Brier score, a rolling reference score and observed calibration, where data permits.
4. Paper positions are long-only, with a 20% position cap and a 35% sector cap. The ledger uses the recorded positions from the previous mark. A 10% drawdown moves the next allocation to cash. The risk dashboard reports market and sector stresses.
5. A shock checks independently retrieved evidence. Unverified inputs stay outside the factual thesis. Explicit hypothetical returns affect only the isolated stress calculation. Evidence revisions invalidate dependent graph nodes and schedule revised research.

[Architecture and contracts](docs/ARCHITECTURE.md) · [Progress tracker](PROGRESS.md)

## Evaluation

```sh
.venv/bin/python -m pytest -q
.venv/bin/python scripts/evaluate.py --url http://127.0.0.1:8000 --symbol RELIANCE
```

The offline suite (200 passing tests) uses explicit synthetic cases and mocked provider responses. The fresh private audit fetched seven NSE notices, eight RBI releases and 1,236 daily Reliance bars, passed 75/75 controlled source checks and four end-to-end shock checks. The compact protocol used 3,937 estimated tokens in a seven-call offline replay versus 56,975 for V1 (93.1% reduction); live compact usage and general semantic accuracy are unvalidated. [Fresh-source results](docs/LIVE_RESEARCH_VALIDATION.md). The HTTP script exercises live research, evidence and shock endpoints and measures wall time. Independent intake scores, citation entailment, the forecasting comparison, and instructions for the sealed ablation are in the depth report. [Evaluation](docs/EVALUATION.md) · [Depth results](docs/DEPTH_EVALUATION.md)

## Limitations and development disclosure

- Forecasts use price returns. Unadjusted closes can include split or dividend effects. Historical validation has few independent windows, and calibration can drift.
- Corroboration is conservative. All 14 legitimate non-verbatim submissions were withheld on the independent sealed corpus. News summaries and exchange excerpts cover only the supplied text.
- An authorized ChatGPT account completed the full local RELIANCE panel. The public demo retains deterministic fallback while a public project inference credential is unavailable. See the depth report for account-specific metering and remaining evaluation limitations.
- New application code was written for the hackathon with OpenAI Codex in T3 Code and ChatGPT (GPT-6.2) assisted development directly on Arch after Codex quota was exhausted. Implementation and review ran in separate worktrees. Standard open-source dependencies are described in the package manifests.
