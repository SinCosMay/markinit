"""Quantitative regression tests using exclusively synthetic prices and companies."""

from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from math import exp

import pytest
from markinit.contracts import Bar, Company, Forecast, MarketSeries
from markinit.quant import forecast, portfolio

START = date(2020, 1, 1)
RETRIEVED = datetime(2026, 1, 1, tzinfo=UTC)


def synthetic_series(symbol: str, closes: list[float]) -> MarketSeries:
    return MarketSeries(
        symbol=symbol,
        source_url=f"https://synthetic.invalid/prices/{symbol}",
        retrieved_at=RETRIEVED,
        price_type="adjusted_close",
        bars=[Bar(date=START + timedelta(days=index), close=close) for index, close in enumerate(closes)],
    )


def test_walk_forward_predictions_match_their_prefix_without_future_bars():
    horizon = 5
    benchmark_closes = [100 * exp(index * 0.001) for index in range(160)]
    stock_closes = [close * exp(((i % 23) - (i % 13)) * 0.012) for i, close in enumerate(benchmark_closes)]
    stock = synthetic_series("SYNTH", stock_closes)
    benchmark = synthetic_series("SYNTH-INDEX", benchmark_closes)
    complete = forecast("SYNTH", stock, benchmark, horizon=horizon)

    assert complete.validation_count > 10
    for point in complete.validation:
        index = (point.date - START).days
        prefix = forecast(
            "SYNTH",
            stock.model_copy(update={"bars": stock.bars[: index + 1]}),
            benchmark.model_copy(update={"bars": benchmark.bars[: index + 1]}),
            horizon=horizon,
        )
        assert prefix.as_of == point.date
        assert prefix.probability == point.probability
        stock_return = stock_closes[index + horizon] / stock_closes[index]
        bench_return = benchmark_closes[index + horizon] / benchmark_closes[index]
        assert point.outcome == (stock_return - bench_return > 1e-12)

    assert complete.brier_score == pytest.approx(
        sum((point.probability - point.outcome) ** 2 for point in complete.validation)
        / complete.validation_count
    )
    assert 0 <= complete.baseline_brier <= 1
    assert sum(bucket.count for bucket in complete.calibration) == complete.validation_count
    assert 0 <= complete.interval[0] <= complete.probability <= complete.interval[1] <= 1
    dates = [point.date for point in complete.validation]
    assert all((later - earlier).days == horizon for earlier, later in pairwise(dates))


def test_forecast_handles_missing_and_duplicate_sessions_without_fabricating_estimates():
    stock = synthetic_series("SYNTH", [100 * (1 + i / 500) for i in range(18)])
    benchmark = synthetic_series("SYNTH-INDEX", [100] * 20)
    missing_date = stock.bars[-1].date
    conflict = Bar(date=missing_date, close=500)
    stock.bars.append(conflict)
    stock.bars.reverse()

    result = forecast("SYNTH", stock, benchmark)
    assert result.probability is None
    assert result.interval is None
    assert result.as_of == missing_date - timedelta(days=1)
    assert "conflicting duplicate" in result.warning
    assert "common sessions" in result.warning
    assert forecast("SYNTH", None, benchmark).probability is None
    assert forecast("OTHER", stock, benchmark).probability is None
    with pytest.raises(ValueError, match="positive integer"):
        forecast("SYNTH", stock, benchmark, horizon=0)


def test_equal_relative_returns_are_never_counted_as_wins():
    levels = [100 + 1.37 * i for i in range(100)]
    stock = synthetic_series("SYNTH", [value * 0.8 for value in levels])
    benchmark = synthetic_series("SYNTH-INDEX", levels)
    result = forecast("SYNTH", stock, benchmark, horizon=5)
    same = forecast("SYNTH", stock, benchmark, horizon=5)
    assert all(point.outcome is False for point in result.validation)
    assert result.probability == pytest.approx(1 / (result.samples + 2))
    assert result.id == same.id
    assert result.interval[1] < 0.3
    assert result.brier_score == result.baseline_brier


def synthetic_universe() -> tuple[list[Company], dict[str, Forecast]]:
    sectors = ["Synthetic Energy"] * 4 + ["Synthetic Finance", "Synthetic Health", "Synthetic IT"]
    companies = [
        Company(symbol=f"SYNTH-{index}", name=f"Synthetic Company {index}", sector=sector)
        for index, sector in enumerate(sectors)
    ]
    forecasts = {
        company.symbol: Forecast(
            id=f"synthetic-{company.symbol}",
            symbol=company.symbol,
            benchmark="SYNTH-INDEX",
            as_of=START,
            horizon_sessions=20,
            probability=0.9 if index != 6 else 0.4,
            method="Synthetic fixture",
        )
        for index, company in enumerate(companies)
    }
    return companies, forecasts


def test_portfolio_applies_caps_preserves_cash_and_stresses_symbol_sector_and_market():
    companies, forecasts = synthetic_universe()
    scenario = {"SYNTH-0": -10, "Synthetic Energy": -20, "*": 5}
    result = portfolio(companies, forecasts, equity_history=[100, 110, 107], scenario=scenario)
    positions = {item.symbol: item.weight for item in result.positions}

    assert set(positions) == set(forecasts) - {"SYNTH-6"}
    assert all(weight <= result.max_position for weight in positions.values())
    assert sum(positions[f"SYNTH-{index}"] for index in range(4)) <= result.max_sector
    assert result.cash_weight == pytest.approx(0.25)
    assert result.cash_weight + sum(positions.values()) == pytest.approx(1)
    assert not result.drawdown_triggered
    stress = {item.name: item.return_pct for item in result.stress}
    assert stress["Broad market −10%"] == pytest.approx(-7.5)
    assert stress["Synthetic Energy sector −20%"] == pytest.approx(-7)
    assert stress["Custom scenario"] == pytest.approx(0.0875 * (-10 - 20 * 3) + 0.4 * 5)
    assert portfolio(list(reversed(companies)), forecasts, equity_history=[100, 110, 107],
                     scenario=scenario).id == result.id


def test_drawdown_threshold_moves_to_cash_and_full_investment_stays_bounded():
    companies, forecasts = synthetic_universe()
    triggered = portfolio(companies, forecasts, equity_history=[100, 120, 108], scenario={"*": -40})
    assert triggered.drawdown == pytest.approx(0.1)
    assert triggered.drawdown_triggered
    assert triggered.cash_weight == 1 and triggered.positions == []
    assert all(stress.return_pct == 0 for stress in triggered.stress)
    assert not portfolio(companies, forecasts, equity_history=[100, 120, 121]).drawdown_triggered

    abundant = [item.model_copy(update={"sector": item.symbol}) for item in companies]
    result = portfolio(abundant, forecasts)
    assert result.cash_weight == pytest.approx(0)
    assert sum(item.weight for item in result.positions) == pytest.approx(1)
    assert all(item.weight <= result.max_position for item in result.positions)
    with pytest.raises(ValueError, match="equity_history"):
        portfolio(companies, forecasts, equity_history=[0])
    with pytest.raises(ValueError, match="scenario moves"):
        portfolio(companies, forecasts, scenario={"*": -110})
