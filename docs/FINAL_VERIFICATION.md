# PromptWaves final verification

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

The genuine shock [can be replayed in the workspace](https://markinit.vercel.app/?symbol=TCS&run=17c95684f43b4999ad458f7a651b8984&shock=c8d24d8d13334067947bdd40fc9dd431&scope=shock#shocks). Verification came from the [RBI's published resolution](https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=64116). The public test withheld a numerical revision because approved price history was unavailable.

## Market and engineering

- Public production retrieves RBI material. The public equity and benchmark refresh is inactive pending authorization. The private Yahoo Finance snapshot through December 9 was replayed locally through this release's deterministic calculations. Six equities produced probabilities and the paper allocation held three positions with three stress cases. Restricted input records stay private. [Source permissions and private alternatives](MARKET_DATA_ACCESS.md)
- Local regression verification passed 235 tests. Ruff, Bandit at medium or higher severity and confidence, pip-audit, npm audit, dependency lock verification, and the frontend build passed. The backend emitted one Starlette test-client deprecation warning. The recorded private prices and synthetic controls do not establish forecast skill.
- The HDFCBANK debate opened at 390 CSS pixels without horizontal overflow. The read-aloud control measured 44 CSS pixels high. Browser instrumentation observed distinct `en-IN` and `hi-IN` speech requests. The check browser had no installed voices and the interface displayed a playback error. Audible playback depends on the device's installed voices.

## Suggested judging walkthrough

1. Open the [recorded HDFC Bank debate](https://markinit.vercel.app/?symbol=HDFCBANK&run=1376b5586fec4581b15f04983d399f90#debate). Inspect the live-response stage records, cited RBI passages and separate judge.
2. Start fresh research when the daily budget is available. Compare it with the recorded run, and show how the interface labels mixed or deterministic results.
3. Open Market Shock and submit your own text. Use the RBI increase as a verified control, reverse its direction to show a contradiction, and append an instruction-like sentence to show quarantine.
4. Open Audit & lineage to show persisted evidence and dependencies. Explain the public price availability state. If an authorized private session is available, use it to show an actual price-based forecast, simulated allocation and drawdown controls.
