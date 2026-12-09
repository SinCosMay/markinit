"""Chronological and matching regressions using synthetic market data only."""

from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from math import exp, sin
from pathlib import Path
from runpy import run_path
from statistics import fmean

import pytest

from markinit.contracts import Bar, MarketSeries
from markinit.forecast_candidate import PROTOCOL_DATE, Period, fit_candidate, periods
from markinit.quant import forecast
from markinit.universe import BENCHMARK, COMPANIES


def _period(anchor: str, maturity: str, outcome: bool) -> Period:
    return Period("SYNTH", date.fromisoformat(anchor), date.fromisoformat(maturity), (1., 2., 3., 4.), outcome)


def test_selection_and_refit_exclude_unavailable_outcomes_and_calibration_stays_frozen():
    rows = [
        _period("2023-01-01", "2023-02-01", True),
        _period("2023-02-01", "2023-03-01", False),
        _period("2023-12-01", "2024-01-01", False),
        _period("2024-01-01", "2024-02-01", True),
        _period("2024-12-01", "2025-01-01", False),
        _period("2025-01-01", "2025-02-01", False),
        _period("2025-12-01", "2026-01-01", True),
        _period("2026-01-01", "2026-02-01", True),
    ]
    model = fit_candidate(rows)
    assert dict(model.training) == {"initial_fit": 2, "selection": 1, "refit": 4, "calibration": 1}
    assert model.selected_penalty == 3.0  # All four training features are constant.
    assert model.calibration_offset < 0
    changed_future = [replace(row, features=(50.,) * 4, outcome=not row.outcome) for row in rows[-2:]]
    assert fit_candidate(rows[:-2] + changed_future) == model


def _series(symbol: str, start: date, end: date, *, missing: date | None = None) -> MarketSeries:
    start_of_history = date(2021, 12, 9)
    weight = 0 if symbol == BENCHMARK else list(COMPANIES).index(symbol) + 1
    bars = []
    for index in range((start - start_of_history).days, (end - start_of_history).days + 1):
        day = start_of_history + timedelta(days=index)
        if day.weekday() < 5 and day != missing:
            base = exp(0.0003 * index + 0.05 * sin(index / 120))
            bars.append(Bar(date=day, close=100 * base * exp(0.01 * weight * sin(index / (19 + weight)))))
    return MarketSeries(
        symbol=symbol, source_url="https://synthetic.invalid/prices",
        retrieved_at=datetime.combine(end, datetime.min.time(), timezone.utc), bars=bars,
    )


def test_features_are_prefix_stable_and_rows_match_production_even_with_a_missing_session():
    stock = _series("TCS", date(2021, 12, 9), date(2023, 4, 30), missing=date(2022, 4, 13))
    benchmark = _series(BENCHMARK, date(2021, 12, 9), date(2023, 4, 30))
    rows = periods(stock, benchmark)
    controls = {row.date: row.outcome for row in forecast(stock.symbol, stock, benchmark).validation}
    assert controls
    assert {row.anchor: row.outcome for row in rows if row.anchor in controls} == controls
    chosen = next(row for row in reversed(rows) if row.outcome)
    original = stock.model_copy(update={"bars": [bar for bar in stock.bars if bar.date <= chosen.maturity]})
    changed = original.model_copy(update={"bars": [
        bar.model_copy(update={"close": bar.close / 100}) if bar.date == chosen.maturity else bar
        for bar in original.bars
    ]})
    assert periods(original, benchmark)[-1] == chosen
    assert periods(changed, benchmark)[-1].features == chosen.features
    assert periods(changed, benchmark)[-1].outcome is False


def test_forward_mode_requires_new_mature_outcomes_and_matches_production_controls():
    script = Path(__file__).resolve().parents[1] / "scripts" / "evaluate_forecast_candidate.py"
    evaluate = run_path(str(script))["evaluate"]
    symbols = (*COMPANIES, BENCHMARK)
    historical = {symbol: _series(symbol, date(2021, 12, 9), PROTOCOL_DATE) for symbol in symbols}
    first_new_day = PROTOCOL_DATE + timedelta(days=1)
    short_forward = {symbol: _series(symbol, first_new_day, first_new_day) for symbol in symbols}
    short = evaluate(historical, short_forward)
    assert short["mode"] == "post_snapshot_forward"
    assert short["status"] == "no_mature_matched_outcomes"
    assert short["scored_company_events"] == 0
    assert "scores" not in short

    end = date(2027, 3, 31)
    forward = {symbol: _series(symbol, first_new_day, end) for symbol in symbols}
    result = evaluate(historical, forward)
    expected = [
        row for symbol in COMPANIES
        for row in forecast(symbol, _series(symbol, date(2021, 12, 9), end),
                            _series(BENCHMARK, date(2021, 12, 9), end)).validation
        if row.date > PROTOCOL_DATE
    ]
    exploratory = evaluate(historical)
    assert exploratory["mode"] == "historical_exploratory_reused_snapshot"
    assert result["status"] == "scored"
    assert result["scored_company_events"] == len(expected) > 0
    assert result["max_nonoverlapping_calendar_intervals"] * len(COMPANIES) == len(expected)
    assert result["selection_log_loss_by_penalty"] == exploratory["selection_log_loss_by_penalty"]
    assert result["calibration_log_odds_offset"] == exploratory["calibration_log_odds_offset"]
    regime_brier = fmean((row.probability - row.outcome) ** 2 for row in expected)
    assert result["scores"]["regime"]["brier"] == pytest.approx(regime_brier)
    assert result["scores"]["constant_50"]["brier"] == 0.25
    assert sum(bucket["count"] for bucket in result["scores"]["candidate"]["calibration"]) == len(expected)

    forward["TCS"] = _series("TCS", PROTOCOL_DATE, end)
    with pytest.raises(ValueError, match="after the snapshot cutoff"):
        evaluate(historical, forward)
