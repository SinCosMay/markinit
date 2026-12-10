# Vercel public deployment

December 10, 2026. Public URL: https://markinit.vercel.app

- Vercel Hobby with FastAPI and compiled React assets; isolated Neon free PostgreSQL database, Singapore database region. Credentials and raw market snapshots stay outside Git. The market refresh stages the authorized snapshot in the deployment build.
- PostgreSQL preserves runs, evidence, forecasts, lineage, paper marks, and inference accounting. At most three distinct company scopes may be active at once. Publication of evidence and paper ledger writes use short serialized database transactions. Identical concurrent research joins the existing run. Concurrent requests that require an independent refresh of the same company receive a retryable status. Cloud executions finish before their POST returns. Expired leases permit later requests to recover interrupted primary runs. Local SQLite remains available.
- Python 3.12 and `uv.lock` pin Vercel dependencies. `backend/requirements.lock` is the hash-checked equivalent for pip and Docker. Regenerate the two from their declarations with `uv lock --python 3.12` and `uv pip compile --python-version 3.12 --universal --generate-hashes -o backend/requirements.lock backend/requirements.txt`.
- The production router requires an operator-verified Free project. Supported candidates are Groq GPT-OSS 120B or 20B and the approved Gemini models from the operator's quota dashboard. The panel caps reservations and reconciled usage at 10,000 tokens per run and shares daily ceilings of 240 requests, 120,000 combined tokens and 48,000 output tokens. The account and model caps may be lower. The ledger persists cooldowns. Models have no external tools. [Free provider setup](INFERENCE_BUDGETS.md)
- With only regulator evidence, the model panel explains macro channels and gaps in company evidence. The public site serves approved Yahoo Finance adjusted snapshots for the six-stock universe and Nifty 50. Forecasting and paper risk use these inputs in deterministic code independently of model availability. Vercel reads the staged bundle and does not call Yahoo.
- Public inference reserves the full panel before calling a model. Recorded research opens without inference. Repeat requests with the same evidence, market content, model configuration and analysis revision reuse the stored run.
- Deployments are CLI-managed. Build from a clean archive of the intended Git commit and pass its full SHA as `MARKINIT_RELEASE`. Verify that `/api/health` reports that exact SHA. GitHub pushes do not automatically deploy.

For a fresh deployment, use the repository root, an isolated authorized PostgreSQL database, and the included Vercel configuration. Never populate public storage with a private research database. Set authorized server inference and market inputs only in the hosting environment.

## Earlier checks before public price history

The TCS run `17c95684f43b4999ad458f7a651b8984` used 2,486 input and 611 output tokens in seven Gemini requests. Its mode was mixed because a rebuttal exceeded the combined reservation when other calls were still in flight. The other three analyst openings, two rebuttals, one follow-up and the judge returned accepted live responses. Inclusive client wall time was 10.4 seconds. The release settled later rebuttals in order to address this failure. Price history was unavailable.

Five public Market Shock requests completed and persisted across separate GETs. The December 4 RBI change was verified, the reversed move was contradicted, the synthetic allegation stayed unverified, the encoded directive was quarantined, and the hypothetical stayed isolated. The genuine release produced a verification change and disclosed the missing histories needed to calculate an event-conditioned adjustment.

```sh
python scripts/inspect_production.py 17c95684f43b4999ad458f7a651b8984
python scripts/inspect_production.py --shock c8d24d8d13334067947bdd40fc9dd431
```

The event-conditioned engine considers only attested RBI repo moves, recent pre-event adjusted equity and benchmark series and at least eight comparable non-overlapping historical windows. It uses historical errors from forecasts reconstructed before each window, screens for ambiguous direction, shrinks the result and caps the change at four percentage points. Its stress estimate is the focus position's weight times a downside historical relative return. Holdings and previously issued forecasts remain recorded. Production has authorized Yahoo daily adjusted snapshots. Matching closes can accompany a verified RBI decision as an observed market comparison. The observed return does not enter the probability calculation. [Chronological evaluation and limitations](FINAL_VERIFICATION.md)
