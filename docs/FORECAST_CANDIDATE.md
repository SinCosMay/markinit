# Forecast candidate evaluation

Protocol recorded on 2026-12-09 before scoring the candidate. The research target is the probability that a stock's price return exceeds the Nifty 50 price return over the next 20 common sessions. The target uses production's log-ratio comparison and tolerance. The company universe and each company's non-overlapping anchor schedule are inherited from production. Keeping that schedule makes the regime comparison exact on the matched rows. The historical source is the private market input for run `724ae65d83144c62a636f640594b2ad8` from the existing benchmark. Its outcomes were already scored in the earlier comparison, so the historical evaluation is exploratory even though it is outside model development in calendar time.

## Model and time splits

The candidate uses pooled ridge logistic regression with four close-to-close features at the anchor. They are the trailing 20- and 60-common-session stock-minus-index log returns, the population standard deviation of the last 20 one-session stock-minus-index log returns, and the trailing 20-common-session index log return. The model has a shared intercept and uses the same four features for every company. Training rows set the feature means and population standard deviations, standardized features are clipped at four standard deviations, and constant training features contribute zero. The intercept is unpenalized. Choose among `3`, `0.3`, and `0.03` for the L2 penalty on the standardized slopes, using mean selection log loss and favoring the larger penalty on a tie. After refitting, estimate one regularized additive log-odds offset with a fixed L2 penalty of `0.25` for calibration.

| Phase | Permitted rows |
|---|---|
| Initial fit of each candidate | Outcome matures before 2024-01-01 |
| Penalty selection | Anchor on or after 2024-01-01 and outcome matures before 2025-01-01 |
| Refit the selected penalty | Outcome matures before 2025-01-01 |
| Calibration | Anchor on or after 2025-01-01 and outcome matures before 2026-01-01 |
| Exploratory historical evaluation | Stored snapshot only, anchor on or after 2026-01-01 and a matured 20-session outcome |
| Forward evaluation | Anchor strictly after 2026-12-09 and the stored snapshot's latest bar and retrieval dates, with a matured 20-session outcome |

The fitted slopes, scaling and calibration offset are fixed before either evaluation. Per-company controls use the production regime probability, its beta-smoothed expanding historical frequency, and a fixed 50% probability. The production controls can update at an anchor with outcomes already mature at that anchor. Every method scores the same eligible events. Report pooled Brier score, log loss, and reliability in five equal-width probability bins for each method.

The report counts scored company events and the largest set of scored calendar intervals without overlapping returns. Those intervals may still be dependent. It also estimates the effective number of time blocks separately for the candidate's paired Brier difference against each control. Use nonempty 20-session benchmark blocks indexed from the first benchmark session, average the paired differences within each block, and apply Bartlett autocovariance weights through lag two. Bound the estimate between one and the observed block count, and omit it if there are fewer than five blocks or no variation. The preselected universe, shared benchmark, potential serial dependence, and price adjustments limit interpretation.

Use the recorded data only for exploratory results. A forward test needs newly authorized local records and mature outcomes after the fixed cutoff. The evaluator will freeze the historical data used for model development. The availability of authorized records and the history of who has seen the outcomes must be established outside the evaluator before claiming prospective evidence.

## Exploratory results

The stored run contains unadjusted closes for the six registered companies and Nifty 50, covering 2021-12-09 through 2026-12-09. The evaluator verifies SHA-256 `49a66c6e171920469c440a3ede77a5b278d9a94c1f064a2231c7eacf889bab8e` over the sorted market payload strings serialized as a compact JSON array. It reads SQLite in read-only mode and includes committed data in the WAL. Reports contain aggregate results and input fingerprints.

Initial fit, selection, refit, and calibration used 132, 66, 204, and 72 company events respectively. Selection log loss was 0.69236 for penalty `3`, 0.68885 for `0.3`, and 0.68671 for `0.03`. The selected fit used penalty `0.03` and the calibration offset was −0.09933 log odds.

The evaluation scored 60 company forecasts on ten non-overlapping calendar intervals. Anchors ran from 2026-01-23 to 2026-10-19 and the last outcome matured on 2026-11-18. The effective-block estimate was 10.0 for each paired Brier comparison, at the estimator's upper bound. Ten windows offer limited evidence about serial dependence or performance in another market period.

| Method | Brier | Log loss | Mean probability |
|---|---:|---:|---:|
| Candidate | 0.25694 | 0.70765 | 0.55202 |
| Production regime | 0.23520 | 0.66309 | 0.52044 |
| Rolling historical frequency | 0.24127 | 0.67549 | 0.51343 |
| Fixed 50% | 0.25000 | 0.69315 | 0.50000 |

The observed win rate was 0.48333. The candidate averaged 0.51357 versus an observed 0.46512 in the [0.40, 0.60) bin (43 events), and 0.64929 versus 0.52941 in [0.60, 0.80) (17 events). The evaluator reports populated calibration bins for every control as well.

The candidate trailed all three controls on both scores. No authorized forward records were supplied. The registered snapshot ends on 2026-12-09, and zero mature post-cutoff outcomes were available to this evaluation. Keep the production forecast in place.

## Reproduce

Use the project's Python environment with the backend requirements installed. Set `MARKINIT_RECORDED_DB` to the authorized local SQLite path. Keep any SQLite sidecars with the original database.

```sh
PYTHONPATH=backend python scripts/evaluate_forecast_candidate.py \
  --db "$MARKINIT_RECORDED_DB" --run-id 724ae65d83144c62a636f640594b2ad8
python -m pytest -q tests/test_forecast_candidate.py tests/test_quant.py
```

To run the forward evaluation, set `MARKINIT_FORWARD_INPUT` to an authorized private JSON file. The root is an array of `MarketSeries` objects containing exactly the six registered symbols and `^NSEI`, with the original price type for each series. Supply the complete available post-snapshot session history through the data cutoff. Every supplied bar must be dated after 2026-12-09 and on or before its series' recorded retrieval date. The evaluator appends these records locally, fits the candidate from the pinned historical run, and scores only eligible forward anchors with matured outcomes. An immature input produces `no_mature_matched_outcomes` and zero scored events.

```sh
PYTHONPATH=backend python scripts/evaluate_forecast_candidate.py \
  --db "$MARKINIT_RECORDED_DB" --forward-input "$MARKINIT_FORWARD_INPUT"
```
