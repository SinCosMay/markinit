"""Point-in-time policy windows and a regularized signed-change model."""

from bisect import bisect_left
from dataclasses import dataclass
from datetime import date
from math import exp, log, sqrt
from statistics import mean

from .contracts import MarketSeries
from .quant import forecast, validated_prices

MAX_ADJUSTMENT = 0.04
MIN_TRAINING = 4
MIN_SCORED = 4


@dataclass(frozen=True)
class PolicyWindow:
    decision: date
    end: date
    change_bps: float
    baseline: float
    outcome: int
    relative_move: float


def policy_windows(
    stock: MarketSeries, benchmark: MarketSeries, decisions: dict[date, float],
    *, horizon: int = 20, as_of: date = date.max,
) -> list[PolicyWindow]:
    if stock.price_type != "adjusted_close" or benchmark.price_type != "adjusted_close":
        return []
    prices, _ = validated_prices(stock)
    reference, _ = validated_prices(benchmark)
    days = sorted(day for day in prices.keys() & reference.keys() if day <= as_of)
    windows = []
    last_end = -1
    for day, move in sorted(decisions.items()):
        if day > as_of:
            break
        start = bisect_left(days, day) - 1
        end = start + horizon
        if start < 0 or start < last_end or end >= len(days) or (day - days[start]).days > 7:
            continue
        anchor, maturity = days[start], days[end]
        past_stock = stock.model_copy(update={"bars": [bar for bar in stock.bars if bar.date <= anchor]})
        past_benchmark = benchmark.model_copy(update={"bars": [bar for bar in benchmark.bars if bar.date <= anchor]})
        baseline = forecast(stock.symbol, past_stock, past_benchmark, horizon=horizon).probability
        if baseline is None:
            continue
        stock_return = prices[maturity] / prices[anchor]
        benchmark_return = reference[maturity] / reference[anchor]
        windows.append(PolicyWindow(
            day, maturity, move, baseline, int(log(stock_return) - log(benchmark_return) > 1e-12),
            stock_return - benchmark_return,
        ))
        last_end = end
    return windows


def _probability(base: float, move_bps: float, slope: float) -> float:
    logit = log(base / (1 - base)) + slope * move_bps / 50
    odds = exp(-abs(logit))
    return 1 / (1 + odds) if logit >= 0 else odds / (1 + odds)


def fit_policy(windows: list[PolicyWindow]) -> tuple[float, float]:
    """Fit the baseline-log-odds offset model with a standard normal slope prior."""
    # The gradient decreases strictly and is bounded by -slope ± total magnitude.
    magnitude = sum(abs(row.change_bps / 50) for row in windows)
    low, high = -magnitude, magnitude
    for _ in range(48):
        slope = (low + high) / 2
        gradient = sum(row.change_bps / 50 * (row.outcome - _probability(row.baseline, row.change_bps, slope))
                       for row in windows) - slope
        if gradient > 0:
            low = slope
        else:
            high = slope
    slope = (low + high) / 2
    curvature = 1.0
    for row in windows:
        predicted = _probability(row.baseline, row.change_bps, slope)
        curvature += (row.change_bps / 50) ** 2 * predicted * (1 - predicted)
    return slope, 1 / sqrt(curvature)


def revised_probability(baseline: float, change_bps: float, slope: float) -> float:
    predicted = _probability(baseline, change_bps, slope)
    return min(baseline + MAX_ADJUSTMENT, max(baseline - MAX_ADJUSTMENT, predicted))


def adjustment_interval(baseline: float, change_bps: float, slope: float, error: float) -> tuple[float, float]:
    """Approximate 95% model interval for the probability change before the cap."""
    low = _probability(baseline, change_bps, slope - 1.96 * error) - baseline
    high = _probability(baseline, change_bps, slope + 1.96 * error) - baseline
    return (low, high) if low <= high else (high, low)


@dataclass(frozen=True)
class PolicyScore:
    window: PolicyWindow
    candidate: float

    @property
    def baseline_loss(self) -> float:
        return (self.window.baseline - self.window.outcome) ** 2

    @property
    def candidate_loss(self) -> float:
        return (self.candidate - self.window.outcome) ** 2


def chronological_scores(windows: list[PolicyWindow]) -> list[PolicyScore]:
    scores = []
    for window in windows:
        training = [prior for prior in windows if prior.end < window.decision]
        if len(training) >= MIN_TRAINING:
            slope, _ = fit_policy(training)
            scores.append(PolicyScore(window, revised_probability(window.baseline, window.change_bps, slope)))
    return scores


def leave_one_date_out(differences: list[float]) -> tuple[float, float] | None:
    if len(differences) < 2:
        return None
    omissions = [mean(differences[:index] + differences[index + 1:]) for index in range(len(differences))]
    return min(omissions), max(omissions)


def sparse_policy_validated(scores: list[PolicyScore]) -> bool:
    if len(scores) < MIN_SCORED:
        return False
    versus_baseline = leave_one_date_out([row.candidate_loss - row.baseline_loss for row in scores])
    versus_half = leave_one_date_out([row.candidate_loss - 0.25 for row in scores])
    return bool(versus_baseline and versus_half and max(versus_baseline[1], versus_half[1]) < 0)
