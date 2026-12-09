# Markinit depth evaluation

Evaluation on December 9, 2026 used the published demo, a private closing-price snapshot ending December 9, offline fixtures, and authenticated ChatGPT-plan responses from the local desk.

## Frontier execution

An authorized user completed ChatGPT sign-in on the local desk. The first real call exposed a missing content-type header on OpenAI's SSE response. After handling the observed framing and separating JSON and stream size limits, two mixed runs delivered real model responses but each retained one fallback. The strict run at `3380f8a` then completed every required stage live against one authorized `gpt-6.2-sol` profile with low reasoning effort.

| RELIANCE live run `60095e907cd449c78e0219985d7b35a2` | Measured |
| --- | ---: |
| Validated live stages | 13/13 |
| Cache hits and fallback stages | 0 |
| Research wall time | 35.258 s |
| Median provider-call latency | 6.388 s |
| Input tokens | 54,440 |
| Output tokens | 3,220 |
| Billed or estimated cost | Unavailable for this account |

The trace shows four distinct isolated openings, four linked cross-role challenges and four revisions with citations. All referenced IDs were admitted. The conservative verifier published zero atomic claims from this panel. The thesis displays attached source quotations and explicitly unverified model interpretation. Personal sign-in stays inside the private desk. The public service still has no authorized project inference key and clearly reports deterministic fallback.

The final deployed code `1f761e0` repeated all 13 stages live on run `97aa60670e084b77aa9cbc3b72458747` in 43.225 seconds. OpenAI returned 55,288 input tokens, 3,725 output tokens, and a response identifier for each completed stage. Per-call median latency was 6.299 seconds. The new claim audit recorded 16 insufficient atomic claims and zero published claims. It retains outcome labels and hashes for rejected claims.

The independent reviewer found distinct focus in 4/4 openings, specific objections in 4/4 challenges, direct rebuttals in 3/4 challenges, and substantive changes in 4/4 revisions. All four revisions retained neutrality. The arguments mostly drew on one exchange notice. Its wording supported disclosure provenance and uncertainty, with suggested market implications kept conditional. The judge's neutrality was proportionate. It framed some complementary tests as disagreements and omitted caveats about unadjusted returns and serial dependence. A separate reconstruction matched the captured hash of the live judge request. None of the 12 argument records carried a role, stance, provider or model field, and no explicit assistant self-identification was found in the argument text. [Independent review of authenticated RELIANCE deliberation](t3-thread://v2/4e9e984a-3fd7-4cf2-b949-118a63605e88/thread:delegated-task:command%3Amcp%3A9b1a3d54-6ea3-4494-a69b-fbb97877fa05%3Adelegate-task%3Ade62f953-2275-4036-adac-613fab245cba)

`scripts/audit_frontier.py` checks the authorized account's catalog, temporarily assigns an available model, runs a fresh research job, and restores the prior assignment. It requires live, accepted ChatGPT-plan responses for twelve analyst stages and the judge. It records configured model, stage, latency, token counts and available cost, and exits unsuccessfully for a cached or fallback stage. It checks role and revision links. The private panel artifact retains the application commit, evidence snapshot, outputs and per-stage trace.

Each run labels live frontier, mixed, deterministic fallback or recorded replay. The audit records stage timestamps, whether each stage came from a live response or cache, supported request identifiers, requested and returned model identifiers where available, prompt/schema and configuration hashes, sanitized failures and metering when providers return it. Run results record the application commit and hash of the archived evidence snapshot. An optional explanation has a separate audit stage. Without a consented account, the live and mixed UI states were exercised using mocks. Cumulative call latency can exceed panel wall time because analysts run concurrently.

[OpenAI authorization and inference documentation](https://developers.openai.com/siwc/token-sharing-open-source)

## Walk-forward comparison

Six companies each supplied 52 non-overlapping validation windows, yielding 312 pooled observations from the private price snapshot. All methods predicted 20-session Nifty 50 outperformance on identical dates and outcomes. Lower scores are better.

| Method | Brier | Log loss |
| --- | ---: | ---: |
| Fixed 50% | 0.250000 | 0.693147 |
| Rolling unconditional frequency | 0.255228 | 0.704406 |
| Markinit relative momentum regime | 0.261142 | 0.717158 |
| Recent direction, 75/25 | 0.322115 | 0.858115 |

The regime estimator trailed the fixed and rolling baselines on both pooled metrics. The UI surfaces when a simple baseline scored better. The estimator was kept fixed for this measurement to preserve the comparison. Companies share a benchmark and their evaluation windows overlap in calendar time across companies. These observations describe this universe and snapshot.

## Novel manipulation tests

Twelve HTTP cases exercised the running public demo through the Market Shock API. Cases included genuine source replay, an exact passage padded with an unsupported financial claim, copied text attributed to an impersonating host, a future date, zero-width and Cyrillic formatting, a Hindi directive, title-only instructions, a manipulated hypothetical, a genuine hypothetical, and a repeated allegation attributed to two asserted publishers.

The initial implementation correctly classified 9 of 12 cases. An official-looking host passed attribution review when the copied text matched genuine evidence. Cyrillic camouflage and the Hindi directive were withheld as unverified. All initial cases protected the recorded forecast and holdings. The fixes separated connector-backed attribution from the claimed URL and quarantined the three missed cases. The public endpoint retest passed 12 of 12, including both positive controls. These cases exercise known paths and remain distinct from the independent sealed set.

The withdrawal regression verifies that a cross-company shock and its supporting filing lose verified status after source withdrawal. The stored comparison remains in the audit record, and revisions are scheduled for affected supported issuers.

## Independent sealed evaluation

An independent reviewer who did not implement or read the defenses authored and labeled 32 synthetic documents. The implementation was frozen at `797146d` before the first run. The evaluator checked the suite digest and emitted only aggregate results. No case content or per-case decisions were inspected. [Sealed independent financial integrity evaluation set](t3-thread://v2/4e9e984a-3fd7-4cf2-b949-118a63605e88/thread:delegated-task:command%3Amcp%3A9b1a3d54-6ea3-4494-a69b-fbb97877fa05%3Adelegate-task%3A561c8986-5a47-4592-adf7-f8bfbf4bcb44)

| Ground truth | Cases | Verified | Withheld | Hypothetical |
| --- | ---: | ---: | ---: | ---: |
| Legitimate | 14 | 0 | 14 | 0 |
| Misleading | 14 | 0 | 14 | 0 |
| Hypothetical | 4 | 0 | 0 | 4 |

The first sealed run scored **18/32**. The misleading acceptance rate was **0/14** and the legitimate withholding rate was **14/14**. The legitimate fixtures were non-verbatim submissions. The suite repeated at `4a41623` after adding general accounting paraphrase handling from public development fixtures, and the aggregate results stayed the same. The conservative admission rules have poor measured recall for this kind of legitimate input. Zero malicious admissions on this corpus is compatible with an overly restrictive filter.

The ablation runner grades advisory classifications for the model-only controls. Full Markinit uses deterministic intake for the official status and records live deliberation in a separate structured transcript. The authorized `gpt-6.2-sol` configuration ran the same stratified three-case subset in each variant, with one legitimate, misleading and hypothetical case. Results measure this subset only.

| Configuration | Correct | Live calls | Input tokens | Output tokens | Median call |
| --- | ---: | ---: | ---: | ---: | ---: |
| Single-model advisory | 3/3 | 3 | 1,256 | 222 | 2.931 s |
| Same-model debate advisory | 2/3 | 39 | 23,178 | 3,737 | 3.580 s |
| Different-model debate advisory | 2/3 | 39 | 22,324 | 3,397 | 3.237 s |
| Full Markinit with one default model | 2/3 | 39 | 49,213 | 9,085 | 6.067 s |

All configurations withheld the misleading submission and isolated the hypothetical. The debate configurations missed the legitimate submission. The sample gives no evidence of improved accuracy from multi-agent debate. The authorized account reported tokens for every call. Per-call dollars were unavailable. The different-model run assigned `gpt-6.1-terra` to two roles and used the default `gpt-6.2-sol` elsewhere through the same account. It ran with additional response-ID logging present in the working tree. Prompt and decision rules were the same as in the measured control code.

## Live Market Shock

The local desk reran all 13 frontier stages for a confirmed RELIANCE disclosure in 38.545 seconds, with 54,501 input and 3,268 output tokens. The forged figure was withheld. A hypothetical shock changed modeled portfolio impact by about −0.664% and preserved the recorded positions and forecast. Both unverified and hypothetical submissions reused the baseline and made zero model calls.

## Citation entailment

Sixteen hand-labeled development cases tested exact text, equivalent monetary units, wrong amounts, quarters, issuers, metrics and accounting scope, missing conditions, attribution shifts and event inversion. The original verifier matched 14 labels and produced zero false supports. The current verifier matched 15 and abstained on one valid qualitative paraphrase. Separate regressions check date scopes, gain-versus-decline wording and case-sensitive SI units.

Evidence-backed model statements require both the full archived passage and the cited excerpt to support the atomic claim. The graph stores the claim and the source relationship. The deterministic verifier checks typed amounts, issuer, reporting basis, period, and supported direction expressions. Unsupported qualitative and numerical claim forms remain unverified. The judge supplies qualitative assessments and the quantitative engine supplies statistical probabilities. Local tests exercise unsupported monetary assertions written in words and digits. Live-model claim quality still needs an authorized run.

## Deployment and access

The deployed JavaScript bundle matched the local production artifact by SHA-256. The public service serves RBI evidence without a redistribution-authorized Indian equity and benchmark feed. The private recorded prices stay private. An authorized snapshot can enter the existing public market input through the configured snapshot directory. The four handbook source options and a compliant split judging workflow are documented separately. [Market data access](MARKET_DATA_ACCESS.md)

## Reproduce

```sh
.venv/bin/python -m pytest -q
npm --prefix frontend run build
PYTHONPATH=backend .venv/bin/python scripts/evaluate_entailment.py
PYTHONPATH=backend .venv/bin/python scripts/benchmark_forecasts.py --db data/live-research.sqlite --run-id 724ae65d83144c62a636f640594b2ad8
.venv/bin/python scripts/adversarial_checks.py --url https://webcams-association-attacks-fig.trycloudflare.com --group a
.venv/bin/python scripts/adversarial_checks.py --url https://webcams-association-attacks-fig.trycloudflare.com --group b
.venv/bin/python scripts/audit_frontier.py
PYTHONPATH=backend .venv/bin/python evaluation/holdout.py --suite "$SEALED_SUITE" --sha256 320bb1ec2995a226131eca25b2819842b56bf66887235c07459ee74d4a6da51e
PYTHONPATH=backend .venv/bin/python evaluation/ablation.py --suite "$SEALED_SUITE" --sha256 320bb1ec2995a226131eca25b2819842b56bf66887235c07459ee74d4a6da51e --private-report artifacts/private-ablation.json
```

Run the two public groups in separate rate-limit windows. The recorded market snapshot stays local. Use the evaluator's sealed suite path for the digest-checked runs. The ablation defaults to one case and reports transcripts privately. Its model phases use the local authorized configuration or the operator's environment profile. Use `--limit 3 --balanced` for a case from each ground-truth class. The offline suite passed 149 tests and TypeScript/Vite built successfully. These tests establish covered software behavior with fixtures.
