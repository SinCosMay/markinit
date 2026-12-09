# Markinit V1 and controlled alternatives

The submitted-code candidate is frozen at tag `markinit-v1-baseline` (`39895b6`).
The existing public demonstration remains on deployed code `1f761e0`.
This experimental worktree and its offline results stay separate from that deployment.
The source archive, submission text and public-safe media were prepared before the experiments.
The personal model assignment was cleared on the local desk. The account connection was retained.

## Evidence admission

The original sealed evaluation withheld all 14 legitimate and 14 misleading
submissions and isolated all four hypotheticals. Its result is preserved.
On a new, independently authored 36-case corpus, the V1 and atomic candidates
both admitted 0/15 legitimate and 0/15 misleading submissions and isolated 6/6
hypotheticals. Zero misleading admissions comes with 100% legitimate
withholding. The candidate fell short of its preregistered threshold.

Aggregate diagnostics found exact whole-source matches in zero legitimate cases.
All 15 legitimate submissions had a supplied date and overlapping source
symbol metadata. Twelve had at least one independently verified source.
The candidate completely parsed zero legitimate submissions and zero of their
source excerpts. The gating failure was primarily coverage of canonical claim
forms and source verification for the remaining three cases.
The development regressions establish that typed quantities, aligned periods,
explicit date forms, and conditions can be checked, with no improvement yet
shown on the first fresh corpus. [Frozen atomic protocol](EVIDENCE_EXPERIMENT.md)

A separate CPU-only experiment then solicited a second independent 45-case
corpus. Provenance-scoped NLI admitted 10/19 legitimate submissions,
0/19 misleading, and isolated 7/7 hypothetical. Its extra deterministic
guard admitted 0/19 legitimate and preserved the other outcomes. Among
the ten recovered pairs rejected by the guard, nine failed quantity or
time-slot alignment, four failed modality matching, and two failed literal
entity matching. These groups overlap. The semantic arm suggests a research
direction for review and structured extraction. Keep automatic admission
strict until independent numerical and temporal alignment succeeds.
[Local entailment protocol and result](LOCAL_ENTAILMENT_EXPERIMENT.md)

## Grounding the live panel

The archived V1 release run produced 16 claim checks and all 16 failed to
establish entailment. The independently reviewed earlier panel used one exact
exchange excerpt. It established that an issuer notified the exchange.
It supplied no terms, materiality or market impact for the analysts' inferences.
V1 asked the model to generate free-form claim text while its verifier accepted
whole-excerpt equality or a very narrow structured equivalence. This combination
left no released atomic claims.

The compact protocol creates exact verified fact IDs once, reuses them across
stages and gives unknown whole excerpts attribution as quotes. Canonic facts
retain original quote spans and source identity. The reconstructed RELIANCE
replay published one distinct source-grounded fact, a disclosure notification.
The response replayer selected its supplied identifier. The experiment tests
the rendering and decision path. Live models' ability to use those identifiers
and produce improved research remains unmeasured.

## Token efficiency

The compact protocol sends three independent openings and three targeted directed
challenges to a separate judge. It uses a deterministic quantitative analysis,
can revise within a paired challenge, and requests at most one additional
reply when a position faces opposed direction or new supporting evidence.
The judge sees concise finalist positions paired with the objections they
received.
Where provenance or admitted facts stay stable, stable fact IDs and validated
request caches let unchanged stages reuse results. A repeat shock whose trust
snapshot is unchanged retains the recorded thesis. Budget reservations span
all agents, with separate per-run and cumulative ceilings.

| Same archived RELIANCE panel | V1 | Compact |
| --- | ---: | ---: |
| Reconstructed model calls | 13 | 7 |
| Independent model openings | 4 | 3 |
| Directed model challenges | 4 | 3 |
| Input token estimate | 54,518 | 2,531 |
| Output token estimate | 2,457 | 680 |
| Total token estimate | 56,975 | 3,211 |

Both estimates use `o200k_base` on replayed messages, response schemas, framing
allowances and outputs. The compact estimate is 94.4% lower and under the
5,000-token routine target on this recording. No provider received a request.
Actual provider-side reasoning and tokenization are unmeasured for the compact
protocol.

| Previously metered admission sample | Result | Tokens | Correct per 1,000 |
| --- | ---: | ---: | ---: |
| V1 single model, provider-reported | 3/3 | 1,478 | 2.030 |
| V1 full Markinit, provider-reported | 2/3 | 58,298 | 0.034 |

The single-model archived decisions and compact deterministic admission also
have a same-tokenizer replay comparison. The recorded single model scored
3/3 on 1,448 estimated tokens (2.072 correct per 1,000). Compact replay scored
2/3 on 9,569 estimated tokens (0.209 correct per 1,000). Compact still
trailed the single model on this metric. This is a three-case paired
admission experiment with reconstructed model text. It cannot establish
which architecture yields better live financial research.

## Independent compact review

The reviewer found that unsupported judge prose appeared alongside evidence,
and malformed optional usage fields could precede mandatory accounting.
The revised experiment restricts the main thesis to a qualitative stance
and verified source facts. Model prose appears in a separately labeled
interpretation. Known total usage settles before optional details are read.
Only workers using the same database share the cumulative budget.
[Independent audit of compact protocol and budgets](t3-thread://v2/4e9e984a-3fd7-4cf2-b949-118a63605e88/thread:delegated-task:command%3Amcp%3A5a48fa6f-cb51-47dc-b463-ce7bb8b2e79b%3Adelegate-task%3A74c53fb9-90fb-4781-94ec-2c60b5aa12d1)

## Forecast and next promotion gates

The chronological regularized candidate lost to the regime, expanding
frequency and fixed 50% controls on reused historical outcomes. With zero
eligible matured outcomes after December 9, it has no fresh forward score
and remains outside the product. [Forecast protocol and results](FORECAST_CANDIDATE.md)

A promotion decision needs a fresh sealed precision and recall win, followed
by an authorized same-case comparison with a conventional single model on both
admission and human-reviewed financial reasoning. Set the comparison and links
before unsealing. The compact candidate must retain the three model debaters,
a distinct judge and citation correctness while staying within a measured
token budget. The public desk still requires an authorized project provider
and an authorized market data display source for live model research and current
market series.


## Reproduce the offline comparison

Install `tiktoken==0.8.0` in a separate development environment and preload
`o200k_base`. Point PYTHONPATH to the backend of the requested release and
use the same privately held archived panel for both methods:

```sh
MARKINIT_DISABLE_LIVE_INFERENCE=1 PYTHONPATH="$V1_CHECKOUT/backend" \
  python scripts/replay_protocol.py --recording "$PRIVATE_PANEL" --variant baseline
MARKINIT_DISABLE_LIVE_INFERENCE=1 PYTHONPATH=backend \
  python scripts/replay_protocol.py --recording "$PRIVATE_PANEL" --variant compact
```

The reported inference objects are reconstructed from recorded, validated
outcomes using a local mock transport. An optional extra response uses the
aligned archival revision when the replay sees a material conflict.
`replay_efficiency.py` applies the same token estimator to the three matched
cases in the original archived ablation. It takes the sealed-suite path,
its verified digest, and the original private ablation artifact as arguments.
Only aggregate results are committed.
