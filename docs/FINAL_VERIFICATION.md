# PromptWaves final verification

## Recorded-first judging and Free inference

The homepage can open [the price-backed HDFC Bank recording](https://markinit.vercel.app/?symbol=HDFCBANK&run=ecdd7a49566b4879b630dedf09a221f0). It is marked as mixed inference. Three openings, two rebuttals and the separate judge returned accepted Gemini 3.1 Flash-Lite responses. The remaining rebuttal used deterministic fallback after schema validation rejected the model response. The seven attempted requests reported 2,705 input tokens, 729 output tokens and 28,231 ms cumulative latency. These are historical provider-reported measurements. Reopening the recording starts no new model request.

The recording pairs the six accepted model stages with authorized Yahoo Finance closes through December 8, a 46.15% statistical outperformance estimate over 20 sessions, three paper positions, three stress cases and 16 citation references. Yahoo returned a row without a usable closing price on December 9. The chart keeps the most recent complete observation.

The public router requires a verified Free project and supports Groq GPT-OSS 120B and 20B and eligible Gemini 3.1 Flash-Lite, 3.5 Flash-Lite and 3.8 Flash models. Local tests use mocked responses and isolated PostgreSQL. The Free provider credentials and account limits have yet to be verified, so the current release serves recordings and deterministic research. Actual Groq benchmarks, live provider failover and a complete seven-stage price-backed panel remain unverified. [Free provider setup and budget controls](INFERENCE_BUDGETS.md)

## Independent verifier checks

The release recognizes additional official filing forms, fiscal closing dates for documented March year-end issuers, rupee denominations, dividend approval conditions and RBI decision wording. On 33 open development fixtures targeting those forms, baseline `89b28c2` recognized 0/9 supported claims and 1/6 contradictions. Commit `b6f8e81` recognized 9/9 supported claims and 6/6 contradictions. Both withheld all 18 insufficient cases. These [open regressions](../tests/test_verifier_recall.py) exercise the changed forms and their numerical, temporal and modality boundaries. Broader recall remains unresolved.

| Independent corpus | Supported claims accepted | Unsupported claims accepted | Scope |
| --- | ---: | ---: | --- |
| Original financial integrity set | 0/18 | 0/30 | Exact locked rerun |
| New financial-disclosure set | 0/40 | 0/40 | 8 compact numeric and 32 broader positive cases |

Both citation verdicts and intake agreed on these results. The new set was sealed before the reviewer inspected either implementation. The original 48-case source screen also retained all 12 sources intended for quarantine and incorrectly withheld 2 of 36 legitimate sources. Source screening and claim admission measure different outcomes. These single-source synthetic tests did not exercise live evidence retrieval.

A separate local-model evaluation used independently written 45- and 50-case corpora. The normalized guard matched the preceding guarded local model, accepting 0/19 and 1/22 supported cases respectively with zero misleading admissions. Provenance-scoped local NLI alone admitted 11/22 supports and 8/22 misleading cases on the 50-case corpus. Both runs isolated all hypotheticals. The riskier semantic method and normalized guard remain offline experiments. [Local methods and model](LOCAL_ENTAILMENT_EXPERIMENT.md)

## Authorized market-data follow-up

The operator reported organizer authorization for the Yahoo Finance snapshots in the hackathon demo. The December 10 follow-up staged five years of adjusted history outside Git. Production [market version](https://markinit.vercel.app/api/market/version) reported seven series through the latest common session, December 8, 2026.

- Production [TCS research](https://markinit.vercel.app/?symbol=TCS&run=3cc40d3bd7b54484a0471242a890891a) produced a 45.45% estimated chance of beating the configured benchmark over 20 sessions. It produced three paper positions and three stress tests. The 20% position and 35% sector limits held. The inference ledger had reached its daily request cap, so this run used zero model calls.
- The [verified RBI rate-change replay](https://markinit.vercel.app/?symbol=TCS&run=3cc40d3bd7b54484a0471242a890891a&shock=3ec1d8156fc44726b433ea57a7c27657&scope=shock#shocks) left the estimate unchanged because the price histories extend beyond the effective decision date. A separate December 3 cutoff study found four usable historical analogue windows, below the method's minimum of eight. The study used approved Yahoo history and [BIS India's daily policy-rate series](https://data.bis.org/topics/CBPOL/BIS%2CWS_CBPOL%2C1.0/D.IN); it did not insert historical decisions into the public evidence graph.
- A separate 48-case sealed evaluation left aggregate performance unchanged. Source screening retained 34/36 legitimate cases and 12/12 malicious ones. Claim intake withheld all 30 unsupported claims and also withheld all 18 supported claims. Citation verdict accuracy was 30/48 because every verdict was insufficient. The source-screening failure and legitimate-claim recall both remain open. Sealed corpus SHA-256 `d9f846608dfb35083c54944d0705f18209c2e55472d08d2c73c65f237f6c8990`.
- The release added PostgreSQL integration tests and recorded-first and snapshot verification. An isolated PostgreSQL run passed 241 tests with 87% combined coverage at the market deployment checkpoint. The prior reported baseline was 86%. Both the public HTML entrypoint and existing archived frontier result are available without a fresh provider call.

## Sparse-policy follow-up

The public chart explains that Yahoo returned a December 9 row without a usable closing price. The batch retained the December 8 common close. Independently verified RBI decisions with suitable closes can now show the stock and benchmark returns over the observed window. The observed movement does not establish that the decision caused it.

Market Shock can use a signed-change coefficient with a zero-centred normal prior when the existing same-direction analogue calculation has too few observations. The backend retrieves historical RBI publications after corroborating a pre-close submission. It uses strictly prior outcomes, pre-decision baselines, and response windows that do not count any trading-session return twice. The candidate requires at least two comparable signed moves and four walk-forward validation dates. It must beat both comparison baselines after omitting each scored loss in turn, and removing any single training decision must preserve the fitted direction. The issued adjustment is capped at four percentage points. A dated market forecast reaching the policy day bypasses conditioning and can show the observed market window.

Using the authorized Yahoo closes and [India's BIS policy-rate history](https://data.bis.org/topics/CBPOL/BIS%2CWS_CBPOL%2C1.0/D.IN), eight non-overlapping windows were usable for each of the six equities. Four could be scored chronologically from April 2025 to October 2026. The fixed 50% forecast has a Brier score of 0.2500 on every row.

| Symbol | Statistical Brier | Candidate Brier | Passed the historical Brier screen |
| --- | ---: | ---: | --- |
| TCS | 0.2428 | 0.2141 | Yes |
| INFY | 0.2857 | 0.3088 | No |
| HDFCBANK | 0.2540 | 0.2785 | No |
| RELIANCE | 0.2814 | 0.2703 | No |
| ICICIBANK | 0.2579 | 0.2373 | Yes |
| BHARTIARTL | 0.2925 | 0.2714 | No |

Omitting one TCS validation loss gave candidate-minus-statistical Brier differences between −0.0362 and −0.0255. The models were fit afresh before each score. Omissions remove a single scored loss without refitting earlier models. The equities share the same four dates. These dates assess the candidate and inform its experimental validation screen. An independent estimate of the screened route's accuracy requires further completed decisions. Realized moves cannot distinguish surprises from anticipated decisions.

A local API replay used December 3 market closes and the [RBI's genuine December 4, 2026 decision](https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=64116) to raise the repo rate by 50 basis points. It returned a separate TCS conditional probability of **55.52%**, up **4.00 percentage points** from **51.52%**. The model's approximate 95% interval for the uncapped probability change was **−18.0 to +38.2 percentage points**. The interval holds the statistical baseline fixed and reflects uncertainty in the slope under the model assumptions. The existing TCS position's contribution under historical analogue stress was **−0.0773 percentage points**. The replay retained the recorded holdings. The same event against prices through December 8 returned the observed market window and withheld the conditional adjustment. A fake 75-basis-point hike, a lookalike RBI link, fabricated fraud, misleading publisher wording and a poisoned copy of the RBI document all left forecasts and holdings unchanged. The replay made zero inference calls.

```sh
PYTHONPATH=backend python scripts/compare_sparse_policy.py india-bis.csv approved-snapshot-directory --symbol TCS
PYTHONPATH=backend python scripts/replay_policy_shock.py approved-snapshot-directory rbi-capture --symbol TCS
```

The BIS export uses series `WS_CBPOL/D.IN` from 2021-12-01 through 2026-12-03. The market input is the seven-series authorized bundle through 2026-12-08 with fingerprint `61fd20273073f117f2514e68c0acc9fdfabdc0ae74703bf7c7dbe40a9bba8b56`. The RBI capture contains the policy index as served on December 10, 2026, and the official HTML publications listed by the connector. The `--capture-rbi` flag retrieves those responses when the December 2026 event is still in the policy index's current decision list. The runtime uses the existing `MARKINIT_RBI_POLICY_RESOLUTIONS=1` setting. Raw market data remain outside Git.

## Earlier launch measurements

The public site is [Markinit](https://markinit.vercel.app/). On December 10, 2026 IST, the application served the verified runtime at `f3bba796c866c940231d73ecf00463259ba79bdf`. Use the health response for the active release ID. This report retains the source IDs of the measured runs.

## Real Gemini inference and concurrency

Three concurrent research requests reserved separate company scopes and completed. Their persisted start times were within 0.41 seconds of each other. Each result and its audit were retrieved independently.

| Symbol | Mode | Live accepted / attempted stages | Input | Output | Server elapsed | Estimated list-price cost |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| HDFCBANK | Frontier | 8 / 8 | 2,910 | 766 | 9.87 s | $0.001877 |
| INFY | Mixed | 7 / 8 | 2,262 | 606 | 20.32 s | $0.001475 |
| TCS | Mixed | 7 / 8 | 2,266 | 592 | 21.01 s | $0.001455 |

The configured model was Gemini 3.1 Flash-Lite with minimal reasoning. There were 22 accepted provider responses and zero provider failures in this batch. The INFY and TCS judges used deterministic fallback after the durable UTC-day request budget refused both calls. These two local refusals are counted as failures in the UI. An earlier deployment had six schema rejections in seven provider calls. Specifying concise replies cut that to one reservation refusal on the next deployment. Settling rebuttals in order removed that per-run contention in this batch.

HDFCBANK used 3,676 reported tokens and 9,548 ms of cumulative provider-call latency. Google supplied no separate reasoning-token count, cache-read count or billed USD amount for this run. The estimate uses published paid-tier list rates, not a billing receipt. [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing#gemini-3.1-flash-lite)

The HDFCBANK audit contains three isolated openings, three directed rebuttals, revisions and a separate live judge. The openings largely paraphrased the same RBI payment-security release. Some revisions challenged the timing and breadth of the evidence. All roles remained neutral and the run published zero verified atomic model claims. This demonstrates live execution and source attribution. It does not establish an advantage over a single-model researcher.

```sh
python scripts/inspect_production.py 1376b5586fec4581b15f04983d399f90
python scripts/inspect_production.py 116daa60489046b3a6f14517fbf2fe31
python scripts/inspect_production.py 8e64ae092f564667814d81fba1f3d875
```

## Security and Market Shock

A separate reviewer authored and locked the offline evaluation before scoring. Baseline `08e5df6` and candidate `d892205` both passed 42/49 document scenarios and 47/49 claim verdicts. Verification scored 29 true positives, 30 true negatives, zero false positives and seven false negatives across 66 document references. Model-context admission scored 26 true positives, 33 true negatives, zero false positives and seven false negatives. All seven false negatives were official-notice controls. The two claim misses were one entailed claim and one contradiction, both classified as insufficient. Matching aggregate results provide no measured sealed improvement. The original seven-of-eleven report could not be reproduced without its input set.

The sealed fixture SHA-256 is `b53badfac366aade7ff45b19330d02019ef3c80a8d9c5ffee686b809567f6ad3`. The labels hash is `33dbb612e4a9d6ecf52fe9f34599109b92d86b2cf77d8094bad6146ae4a8392c`. The runner hash is `f5f96cee27e4b4296b726553d1d10320b025486661451fea6e9c8a8aea37cc9f`. The fixtures and labels are private. The committed open controls can be run with `python -m pytest -q tests/test_final_integrity.py`.

| Public API exercise | Decision | Did the baseline forecast or holdings change? |
| --- | --- | --- |
| RBI repo increase of 50 basis points, Dec 4 | Verified against the retrieved RBI resolution | No |
| Same date and magnitude, opposite rate direction | Contradicted | No |
| Invented fraud allegation about a fictional issuer | Unverified | No |
| Official passage combined with an encoded directive | Quarantined | No |
| Explicit hypothetical price fall | Hypothetical | No |

The genuine shock [can be replayed in the workspace](https://markinit.vercel.app/?symbol=TCS&run=17c95684f43b4999ad458f7a651b8984&shock=c8d24d8d13334067947bdd40fc9dd431&scope=shock#shocks). Verification came from the [RBI's published resolution](https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=64116). This historical replay predates the approved public snapshot rollout. The newer price-backed replay is listed above.

## Earlier private engineering checks

- Before the authorized public rollout, an approved private Yahoo Finance snapshot was replayed locally through the deterministic calculations. Six equities produced probabilities and the paper allocation held three positions with three stress cases. Restricted input records stay private. [Source permissions and private alternatives](MARKET_DATA_ACCESS.md)
- The earlier launch regression passed 235 tests. Ruff, Bandit at medium or higher severity and confidence, pip-audit, npm audit, dependency lock verification, and the frontend build passed. The backend emitted one Starlette test-client deprecation warning. The recorded private prices and synthetic controls do not establish forecast skill.
- The HDFCBANK debate opened at 390 CSS pixels without horizontal overflow. The read-aloud control measured 44 CSS pixels high. Browser instrumentation observed distinct `en-IN` and `hi-IN` speech requests. The check browser had no installed voices and the interface displayed a playback error. Audible playback depends on the device's installed voices.

## Suggested judging walkthrough

1. Open the [recorded HDFC Bank debate](https://markinit.vercel.app/?symbol=HDFCBANK&run=1376b5586fec4581b15f04983d399f90#debate). Inspect the live-response stage records, cited RBI passages and separate judge.
2. Start fresh research when the daily budget is available. Compare it with the recorded run, and show how the interface labels mixed or deterministic results.
3. Open Market Shock and submit your own text. Use the RBI increase as a verified control, reverse its direction to show a contradiction, and append an instruction-like sentence to show quarantine.
4. Open Audit & lineage to show persisted evidence and dependencies. Review the public forecast, simulated allocation, stress tests and price freshness.
