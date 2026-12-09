"""Dated, deterministic relative-return forecasts and paper portfolio rules."""

from collections import defaultdict
from datetime import date
from hashlib import sha256
from json import dumps
from math import fsum, isclose, isfinite, log, sqrt

from .contracts import (
    CalibrationBin,
    Company,
    Forecast,
    ForecastPoint,
    MarketSeries,
    Portfolio,
    Position,
    StressResult,
)
from .universe import BENCHMARK

LOOKBACK = 20
MIN_TRAINING_PERIODS = 8
MIN_REGIME_PERIODS = 5
MAX_POSITION = 0.20
MAX_SECTOR = 0.35
DRAWDOWN_LIMIT = 0.10

METHOD = (
    "Walk-forward beta-smoothed frequency by trailing 20-session relative momentum, "
    "with a pooled fallback for sparse regimes. Non-overlapping forward periods, "
    "rolling unconditional benchmark, and a nominal 95% Wilson interval."
)


def _identifier(prefix: str, value: object) -> str:
    digest = sha256(dumps(value, separators=(",", ":"), sort_keys=True).encode())
    return f"{prefix}-{digest.hexdigest()[:24]}"


def validated_prices(series: MarketSeries) -> tuple[dict[date, float], int]:
    prices: dict[date, float] = {}
    conflicts: set[date] = set()
    for bar in series.bars:
        if bar.date <= series.retrieved_at.date():
            if bar.date in prices and prices[bar.date] != bar.close:
                conflicts.add(bar.date)
            prices[bar.date] = bar.close
    for day in conflicts:
        del prices[day]
    return prices, len(conflicts)


def _probability(wins: int, count: int) -> float:
    return (wins + 1) / (count + 2)


def _wilson(wins: int, count: int) -> tuple[float, float]:
    rate = wins / count
    z = 1.959963984540054
    denominator = 1 + z**2 / count
    center = (rate + z**2 / (2 * count)) / denominator
    radius = z * sqrt((rate * (1 - rate) + z**2 / (4 * count)) / count) / denominator
    return max(0.0, center - radius), min(1.0, center + radius)


def _calibration(points: list[ForecastPoint]) -> list[CalibrationBin]:
    bins: list[list[ForecastPoint]] = [[] for _ in range(5)]
    for point in points:
        bins[min(int(point.probability * 5), 4)].append(point)
    return [
        CalibrationBin(
            lower=index / 5,
            upper=(index + 1) / 5,
            count=len(members),
            mean_probability=sum(point.probability for point in members) / len(members),
            observed_rate=sum(point.outcome is True for point in members) / len(members),
        )
        for index, members in enumerate(bins)
        if members
    ]


def forecast(
    symbol: str,
    series: MarketSeries | None,
    benchmark: MarketSeries | None,
    *,
    horizon: int = 20,
) -> Forecast:
    """Estimate P(stock return > benchmark return) from common trading sessions."""
    if type(horizon) is not int or horizon < 1:
        raise ValueError("horizon must be a positive integer")

    warnings: list[str] = []
    days: list[date] = []
    stock_prices: dict[date, float] = {}
    benchmark_prices: dict[date, float] = {}
    if series is None or benchmark is None:
        warnings.append("Stock or benchmark price history is unavailable.")
    elif series.symbol.upper().removesuffix(".NS") != symbol.upper().removesuffix(".NS"):
        warnings.append("Stock history does not match the requested ticker.")
    else:
        stock_prices, stock_conflicts = validated_prices(series)
        benchmark_prices, benchmark_conflicts = validated_prices(benchmark)
        days = sorted(stock_prices.keys() & benchmark_prices.keys())
        if stock_conflicts or benchmark_conflicts:
            warnings.append("Sessions with conflicting duplicate prices were excluded.")
        if series.price_type != "adjusted_close" or benchmark.price_type != "adjusted_close":
            warnings.append("Unadjusted closes can reflect corporate actions and exclude dividends.")
        if len(days) != len(stock_prices) or len(days) != len(benchmark_prices):
            warnings.append("The horizon counts common sessions across the two price histories.")

    benchmark_symbol = benchmark.symbol if benchmark is not None else BENCHMARK
    result = Forecast(
        id=_identifier(
            "forecast",
            [
                METHOD,
                symbol,
                benchmark_symbol,
                horizon,
                [
                    [str(item.source_url), item.price_type]
                    for item in (series, benchmark)
                    if item is not None
                ],
                [(day.isoformat(), stock_prices[day], benchmark_prices[day]) for day in days],
                warnings,
            ],
        ),
        symbol=symbol,
        benchmark=benchmark_symbol,
        as_of=days[-1] if days else date.min,
        horizon_sessions=horizon,
        method=METHOD,
    )
    # Comparing changes in log price ratios is equivalent to comparing period returns.
    relative = [log(stock_prices[day]) - log(benchmark_prices[day]) for day in days]
    totals = [0, 0]
    wins = [0, 0]
    baseline_losses = 0.0
    model_losses = 0.0

    def outperformed(start: int, end: int) -> bool:
        # Avoid treating roundoff in equal price ratios as outperformance.
        return relative[end] - relative[start] > 1e-12

    def regime(index: int) -> int:
        return int(outperformed(index - LOOKBACK, index))

    def group(index: int) -> tuple[int, int]:
        key = regime(index)
        if totals[key] >= MIN_REGIME_PERIODS:
            return wins[key], totals[key]
        return sum(wins), sum(totals)

    # Score the prediction at each anchor before adding the outcome from its future
    # period. At the next anchor that outcome has matured and may enter training.
    for index in range(LOOKBACK, len(days) - horizon, horizon):
        outcome = outperformed(index, index + horizon)
        if sum(totals) >= MIN_TRAINING_PERIODS:
            probability = _probability(*group(index))
            baseline = _probability(sum(wins), sum(totals))
            result.validation.append(
                ForecastPoint(
                    date=days[index], probability=probability, outcome=outcome,
                    baseline_probability=baseline,
                    persistence_probability=0.75 if regime(index) else 0.25,
                )
            )
            model_losses += (probability - outcome) ** 2
            baseline_losses += (baseline - outcome) ** 2
        key = regime(index)
        totals[key] += 1
        wins[key] += outcome

    result.samples = sum(totals)
    if result.samples >= MIN_TRAINING_PERIODS:
        successes, count = group(len(days) - 1)
        result.probability = _probability(successes, count)
        result.interval = _wilson(successes, count)
        warnings.append(
            "The interval describes sampling uncertainty. Regime shifts and serial dependence "
            "can make it wider in practice."
        )
    else:
        warnings.append(f"At least {MIN_TRAINING_PERIODS} completed training periods are required.")

    result.validation_count = len(result.validation)
    if result.validation_count:
        result.brier_score = model_losses / result.validation_count
        result.baseline_brier = baseline_losses / result.validation_count
        result.calibration = _calibration(result.validation)
    elif result.probability is not None:
        warnings.append("No out-of-sample evaluation period has matured.")
    result.warning = " ".join(warnings)
    return result


def portfolio(
    companies: list[Company],
    forecasts: dict[str, Forecast],
    *,
    equity_history: list[float] | None = None,
    scenario: dict[str, float] | None = None,
) -> Portfolio:
    """Apply long-only exposure caps and mark paper holdings under specified shocks."""
    equity = equity_history or []
    if any(not isfinite(value) or value < 0 for value in equity) or (equity and equity[0] <= 0):
        raise ValueError("equity_history must start above zero and contain finite nonnegative values")
    if scenario is not None and any(not isfinite(move) or move < -100 for move in scenario.values()):
        raise ValueError("scenario moves must be finite percentage points at or above -100")

    drawdown = max(0.0, 1 - equity[-1] / max(equity)) if equity else 0.0
    triggered = drawdown >= DRAWDOWN_LIMIT or isclose(drawdown, DRAWDOWN_LIMIT, abs_tol=1e-12)
    notes = [
        ("Long-only paper weights use twice the forecast edge above 50%, capped per position. "
         "Sector and total limits scale weights proportionally. Unallocated weight stays in cash.")
    ]
    if triggered:
        notes.append("Current peak-to-trough drawdown reached the limit. All allocation is in cash.")
    elif not equity:
        notes.append("No paper equity history was supplied for drawdown monitoring.")

    candidates: dict[str, tuple[str, float]] = {}
    for company in sorted(companies, key=lambda item: (item.symbol, item.sector)):
        prediction = forecasts.get(company.symbol)
        if triggered or prediction is None or prediction.symbol != company.symbol:
            continue
        probability = prediction.probability
        if probability is not None and probability > 0.5:
            candidates.setdefault(
                company.symbol, (company.sector, min(MAX_POSITION, 2 * (probability - 0.5)))
            )

    demand: defaultdict[str, float] = defaultdict(float)
    for sector, weight in candidates.values():
        demand[sector] += weight
    sector_scale = {sector: min(1.0, MAX_SECTOR / weight) for sector, weight in demand.items()}
    gross = fsum(sector_scale[sector] * weight for sector, weight in candidates.values())
    positions = [
        Position(symbol=symbol, sector=sector, weight=weight * sector_scale[sector] / max(1.0, gross))
        for symbol, (sector, weight) in candidates.items()
    ]
    cash = max(0.0, 1 - fsum(position.weight for position in positions))
    sector_exposure: defaultdict[str, float] = defaultdict(float)
    for position in positions:
        sector_exposure[position.sector] += position.weight
    stress = [
        StressResult(name="Broad market −10%", return_pct=-10 * (1 - cash)),
        StressResult(name="Broad market −20%", return_pct=-20 * (1 - cash)),
    ]
    if sector_exposure:
        largest = min(sector_exposure, key=lambda sector: (-sector_exposure[sector], sector))
        stress.append(
            StressResult(name=f"{largest} sector −20%", return_pct=-20 * sector_exposure[largest])
        )
    if scenario is not None:
        return_pct = sum(
            position.weight
            * scenario.get(position.symbol, scenario.get(position.sector, scenario.get("*", 0.0)))
            for position in positions
        )
        stress.append(StressResult(name="Custom scenario", return_pct=return_pct))
        notes.append("Custom moves are percentage points. Ticker overrides sector, then '*'.")

    result = Portfolio(
        id="pending",
        positions=positions,
        cash_weight=cash,
        max_position=MAX_POSITION,
        max_sector=MAX_SECTOR,
        drawdown=drawdown,
        drawdown_limit=DRAWDOWN_LIMIT,
        drawdown_triggered=triggered,
        stress=stress,
        notes=notes,
    )
    result.id = _identifier("portfolio", result.model_dump(mode="json", exclude={"id"}))
    return result
