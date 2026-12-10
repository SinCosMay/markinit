# Deadline fixes (10 Dec 2026)

Educational only, not investment advice. Paper trades only. You can lose money.

## Integrated changes

The supplied markinit-changed-files.zip was reviewed and merged against the current main branch rather than replacing unrelated production work.

- **RBI shocks:** official signed decisions support more headline forms, including a new rate level and wire attribution. Historical conditioning remains preferred. For recent independently verified RBI events without adequate analogues or with post-event closes already present, a separately labelled, uncalibrated sector prior provides a capped illustrative probability adjustment (Financials: -1 pp per +25 bps, maximum absolute 3 pp). Already observed closes halve the prior. Explicit empirical failure, conflicting decisions and stale inputs do not trigger the prior. The illustrative paper tilt is capped at 15% of each position, respects cash, position, sector and drawdown limits, and recomputes supported static stress cases; it never overwrites the recorded forecast or ledger. A probability shift is not a measured return or a confidence interval.
- **Headline corroboration:** independently fetched, allowlisted publisher headlines can corroborate a matching URL-linked submission. Only ordered, normalized headline equality (with attribution, case and typography normalization) is accepted rather than fuzzy token overlap. Publication timestamp and issuer come from the retrieved page. Secondary reports are explicitly distinguished from primary facts; allegations and official rate changes require primary corroboration. Corrected publisher pages invalidate old reports. Public debates can use these reports only as attributed excerpts, not validated atomic facts. Disable publisher fetching with MARKINIT_PUBLISHER_FETCH=0. Plain-text unlinked news remains limited to independently corroborated evidence available through the existing connectors.
- **Disclosure:** English/Hindi explanation disclaimer, event comparison disclaimer, application footer and explicit primary/fallback model description in README.
- **Rate limits:** configurable shared 60/minute per visitor and 300/minute global admission in both local and PostgreSQL cloud modes. Concurrent execution, Free provider quotas, and shared inference token ceilings remain bounded.

## Local verification

- Full Python suite with captured RBI and Yahoo source fixtures: 362 passed, 9 PostgreSQL-dependent tests skipped locally.
- Uploaded headline regression set: 12/12 accepted, 16/16 withheld. This is a fixture regression set developed with the patch, not an independent sealed or live-news accuracy measurement.
- Additional adversarial checks cover role reversal, currencies, magnitude units, publication metadata, issuer mismatch, corrected headlines, and bounded paper tilts.
- Frontend TypeScript and Vite build passed; Ruff passed.

## After judging

Consider disabling scheduled market snapshot refreshes once judging is complete if they are no longer needed.
