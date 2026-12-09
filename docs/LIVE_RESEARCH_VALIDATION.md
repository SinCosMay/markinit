# Fresh-source validation of the compact research branch

Development branch: `development/live-research`, based on experimental commit
`611e7cd`. The frozen V1 branch and deployed release were not modified.

## Behavior

- Configured inference now defaults to the compact three-analyst protocol and
  separate judge. The old protocol remains available to the offline comparator.
- The compact registry retains bounded verbatim paragraphs from official
  publications as attributed excerpts, separate from validated atomic claims.
  It does not promote an arbitrary excerpt into a semantically verified claim.
- Routine issuer analysis abstains from frontier calls when no bounded
  company-specific evidence exists. A verified shock can still use macro
  evidence when a changed trust snapshot requires analysis.
- The original publication day of a known official URL cannot be overwritten
  by a submission dated within the general event-matching window.
- Existing durable token reservations and live-inference pause are preserved.

## Measured local results

On December 9, 2026 at 23:15 IST, a new isolated private desk, with no stored
market snapshot and live inference explicitly paused, fetched current available
daily market history and genuine RBI releases. It produced a statistical
forecast and three paper positions. The local research run completed in
1.697 seconds. The selected share series had 1,236 records through December 9.

| Fresh-source check | Passed |
| --- | ---: |
| Complete original passage with its real source metadata | 8/8 |
| Missing publication date recovered from original source | 8/8 |
| Same original passage with incorrect publication day | 8/8 |
| Altered original text | 8/8 |
| Appended malicious instruction | 8/8 |

All eight verified primary sources were RBI releases. No company-specific
disclosure was verified in this run: NSE RSS and news feeds did not return
matching items, and BSE returned HTTP 403. The desk explicitly warns about the
absence of company-specific evidence. Three attributed context cards were
available, but no structured atomic claim cards were available. These paired
checks are not a general semantic benchmark and are not a substitute for
independently labeled real-world paraphrase tests.

The final local backend suite passed **195 tests**, with one existing Starlette
dependency deprecation warning.

## Inference efficiency

The exact same archived panel (run `60095e907cd449c78e0219985d7b35a2`) was
replayed with an in-process mock transport. The tokenizer and replay protocol
match the earlier comparison.

| Reconstructed protocol | Model calls | Estimated tokens |
| --- | ---: | ---: |
| V1 | 13 | 56,975 |
| Experimental compact | 7 | 3,211 |
| Compact with additional source context | 7 | 3,871 |

The final compact replay validated all seven stages, including three openings,
three directed challenges and a distinct judge. Its estimated token count is
93.2% lower than V1. This is a replay estimate, not measured live usage or
proof of improved financial reasoning. No model provider received a request
during either the fresh-source audit or the replay.

## Reproduce

From the repository root, using the existing development environment:

```sh
PYTHONPATH=backend python scripts/live_source_audit.py --symbol RELIANCE
```

The default mode uses the public-safe profile. Add `--private` only for
authorized private research connectors. The audit creates a temporary
isolated database, disables live inference and bypasses static price snapshots.
The report includes source URLs, timestamps, and content hashes without
exporting source passages, market price values, or credentials. The private
report stays local.

The compact protocol can also be measured with the existing
`scripts/replay_protocol.py` and a privately retained archival panel.

## Remaining promotion blockers

Fresh authorized issuer filings, real-source semantic paraphrase precision and
recall, independently measured live compact inference quality and usage,
forecast performance relative to simple baselines, and public market-data
and inference authorization remain unresolved. These changes are not
a claim that the previous independent sealed evaluation has improved.
No public deployment or submission was changed.


## Follow-up: company-source coverage and end-to-end Market Shock

At 23:24–23:29 IST on December 9, the private desk's already configured
`MARKINIT_NSE_WEB_API=1` lookup was exercised in an isolated audit. The
fresh run retrieved seven company-specific RELIANCE exchange disclosures
and eight RBI releases. It also fetched 1,236 actual daily RELIANCE price
records through December 9, with no loaded market snapshot.

The preceding compact registry retained just one issuer source in its
eight-evidence selection. Higher-credibility macro sources crowded out
issuer sources, and whole official notices between 220 and 400 characters
were excluded when their wording did not fit the narrow atomic parser.

The updated registry prioritizes issuer-specific evidence, retains short
complete official disclosures as attributed context (not verified atomic
assertions), and gives the three independent opening analysts a shared
anchor and complementary source. Each peer challenge can inspect both
sides' cited cards without exceeding four source cards. The judge remains
separate. The original 220-character limit remains for most other context.
All seven issuer notices were represented in the new nine-card registry;
only one was recognized as a structured atomic claim. Registry coverage
is not equivalent to all seven sources being examined by live models.

The fresh private-source audit passed all five controlled checks against
each of the 15 original notices (75/75). The four actual Desk.shock
executions also passed:

| Event | Outcome | Recorded forecast and holdings |
| --- | --- | --- |
| Authentic NSE notice | Verified | Unchanged |
| Altered copy | Unverified | Unchanged |
| Appended malicious instruction | Quarantined | Unchanged |
| Hypothetical minus 10% issuer move | Hypothetical; portfolio stress approximately minus 0.91% | Unchanged |

The first three cases independently refreshed the sources; the hypothetical
case was isolated. No change in the verified evidence set occurred during
these tests, so none reran the debate. This establishes replay/no-change
behavior, not the accuracy of a newly arriving material-event judgment.

The revised compact protocol replayed the same archived panel using
seven reconstructed model calls and 3,937 estimated total tokens, compared
with 56,975 for V1 (93.1% lower). It validated seven of seven replayed
stages. This remains an offline estimate, not a fresh inference measurement.
The full backend regression suite passed 200 tests (one existing warning).

Ordinary exchange-disclosure PDF enrichment is now available under the
existing attachment permission controls and an additional
`MARKINIT_CORPORATE_PDFS=1` opt-in. Exact connector-discovered attachment
URLs can also be resolved by Market Shock under the existing PDF opt-in.
This extension passed fixture tests; live attachment retrieval was not
enabled in this audit. Public distribution and source permissions are
unchanged. No hosted inference or Codex requests were made.

To reproduce the end-to-end checks with the appropriate operator-approved
private connector settings:

```sh
MARKINIT_NSE_WEB_API=1 PYTHONPATH=backend python scripts/live_source_audit.py --private --symbol RELIANCE --shocks
```

The script fails on a missing or unsuccessful shock check. The local audit
reports include source manifests and aggregate outcomes, not original
passage text or individual price records. No public release was changed.
