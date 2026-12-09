# Markinit evaluation

The reproducible offline suite runs with pytest. It uses synthetic data for verification, market and provider fault tests. The live probe runs against a deployed app without synthetic market data.

| December 9, 2026 probe | Private RELIANCE desk | Public RELIANCE demo |
| --- | ---: | ---: |
| Passing application checks | 5 / 5 | 5 / 5 |
| Median case wall-clock latency | 687 ms | 879 ms |
| Fresh research wall-clock latency | 8,329 ms | 934 ms |
| Verified passages | 15 | 8 |
| Price-series cutoff | December 9 close | Unavailable in public profile |
| Out-of-sample periods | 52 | Unavailable |
| Walk-forward Brier score | 0.264882 | Unavailable |
| Live frontier-model requests | 0 | 0 |
| Live frontier inference latency and estimated cost | Unmeasured | Unmeasured |

The case list covers research and citation integrity, a fabricated financial claim, a pasted indirect instruction, an isolated hypothetical scenario and replay of a genuinely retrieved primary passage. Both desks quarantined the instruction, withheld the unverified financial figure, isolated the hypothetical and accepted the source replay.

The private run assigned a 54.55% chance of RELIANCE outperforming the Nifty 50 over 20 common sessions. This was one run on the stated date. The Brier result describes historical validation and does not imply current accuracy or investment suitability. The public profile only served sources authorized for the demo.

## Reproduce

Run the application, wait for `GET /api/health`, then execute `.venv/bin/python scripts/evaluate.py --url http://127.0.0.1:8000 --symbol RELIANCE`. A live run reports missing market inputs and can skip genuine replay when no source passage is available. The test suite covers the same paths without network access, including provider timeouts, OAuth rejection and rotation, exact quote checks, temporal leakage, and portfolio constraints.

The final integrated build passed 141 automated backend tests and the TypeScript/Vite production build. The public retest passed 5 of 5 checks with a 935 ms median after the provider settings and filing modules were integrated.
