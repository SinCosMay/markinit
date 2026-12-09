# Shock revision and quality checkpoint

Validated locally on December 10, 2026, after the first Hack2Skill submission. At that checkpoint the first submission and original tunnel demo were unchanged. A subsequent Vercel deployment is documented separately.

## Behavior and safeguards

- A text-only event with no supplied publication date can be matched against a unique, recent, independently retrieved primary publication. Ambiguous dates or unsupported claims remain unresolved. The submitted URL is never invented.
- Policy-rate changes distinguish basis points and percentage points from the resulting absolute rate. Tests cover reversed directions, altered magnitudes, differing event dates and unresolved adjacent qualifications.
- A corroborated submission is visible in the audit trail, but raw user text cannot enter analyst evidence context. Independently retrieved supporting passages receive priority for verified shock deliberations. Detected directives in source content and model output are rejected. These screens are heuristic and do not establish general injection immunity.
- A verified new event can refresh independently observed market prices and issue a revised focus forecast from newer comparable closing sessions. An unrelated unavailable ticker does not block the focus update. A complete common closing session is required for paper portfolio reallocation; the historical ledger is not overwritten. The graph links new forecast inputs to the portfolio only when the allocation was recomputed.
- Run admission uses individual visitor IP buckets only for explicitly trusted Cloudflare transport peers, plus a global service ceiling. Spoofed visitor headers from untrusted peers are ignored. Correct origin isolation and production configuration are prerequisites.

## Reproducible local results

- Backend: 219 passing tests, one Starlette dependency deprecation warning.
- Combined statement and branch coverage: 89%.
- Configured Ruff checks: passed.
- Bandit: zero medium-or-higher severity and confidence findings.
- Compact debate: seven archived replay calls, seven validated stages, 3,937 estimated tokens, zero network calls to model providers.
- The previous dependency audit found no known Python vulnerabilities after the cryptography upgrade; the dependency manifest is unchanged in this checkpoint.

The additional integration tests use synthetic authoritative documents and synthetic market prices. They demonstrate valid source admission, a later observed market forecast, drawdown enforcement and partial-feed failure handling. They are not evidence of forecasting accuracy or performance on independently held-out adversarial inputs. No live compact inference was performed.

## Remaining limitations

The revised numerical forecast uses observed prices, not an independently validated causal event-impact model before market reaction. General paraphrase verification, independent adversarial testing, persistent deployment, authorized public market data and public model credentials remain unresolved. The rate-limit change is not yet configured or tested on the deployed tunnel.

## Development provenance

The initial public repository was an independent source export rather than a fork, as required by the submission instructions. Original local development history remains preserved. Selected original author-date metadata in IST on December 9, 2026:

- 19:11:30 — `76c518c`: architecture and shared contracts
- 19:21:06 — `56b5d44`: quantitative forecasts and evidence-grounded deliberation
- 21:30:23 — `39895b6`: V1 release verification
- 23:16:12 — `53e483c`: compact research with fresh-source validation
- 23:30:41 — `bdfd691`: issuer evidence coverage and market shock validation
- 23:45:34 — `79c1bf8`: Round 1 implementation documentation

These are preserved local Git records, not an independent timestamp attestation. No history was rewritten or backdated to make this record.

Subsequent update: the permanent Vercel deployment is online with PostgreSQL-backed storage and a successful public research smoke test. See [deployment details](VERCEL_DEPLOYMENT.md). Live public inference and licensed prices remain unconfigured.
