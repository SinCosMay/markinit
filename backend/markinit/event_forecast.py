"""Conservative pre-close conditioning on comparable RBI policy decisions."""

from bisect import bisect_left
from datetime import date, time, timedelta
from hashlib import sha256
from math import sqrt
from statistics import mean, stdev
from zoneinfo import ZoneInfo

from .claims import extract_claims
from .contracts import (
    Company,
    EventConditionedForecast,
    Evidence,
    Forecast,
    MarketSeries,
    PolicyMarketObservation,
    Portfolio,
)
from .quant import forecast, validated_prices

_IST = ZoneInfo("Asia/Kolkata")
_MIN_ANALOGUES = 8
_MAX_ADJUSTMENT = 0.04


def repo_change(item: Evidence) -> tuple[date, float] | None:
    if (item.status != "verified" or item.kind != "regulator" or not item.published_at
            or "connector:rbi-policy" not in item.flags):
        return None
    day = item.published_at.astimezone(_IST).date()
    moves = {float(atom.value * 100) for atom in extract_claims(item.passage)
             if atom.scope[:3] == ("policy-rate-change-pp", "rbi", "repo rate")}
    if len(moves) != 1:
        return None
    change = moves.pop()
    return (day, change) if 0 < abs(change) <= 150 else None


def observe_policy_window(
    stock: MarketSeries | None, benchmark: MarketSeries | None, decision: Evidence,
) -> PolicyMarketObservation | None:
    """Compare actual common closes near the decision date without attributing causality."""
    event = repo_change(decision)
    if not event or not stock or not benchmark or stock.price_type != benchmark.price_type:
        return None
    event_day, change = event
    prices, _ = validated_prices(stock)
    reference, _ = validated_prices(benchmark)
    common = sorted(prices.keys() & reference.keys())
    published = decision.published_at.astimezone(_IST)
    first_possible_close = event_day + timedelta(days=published.time() >= time(15, 30))
    index = bisect_left(common, first_possible_close)
    if index == 0 or index == len(common):
        return None
    previous, next_close = common[index - 1:index + 1]
    if next_close - previous > timedelta(days=7):
        return None
    stock_pct = 100 * (prices[next_close] / prices[previous] - 1)
    benchmark_pct = 100 * (reference[next_close] / reference[previous] - 1)
    return PolicyMarketObservation(
        evidence_id=decision.id, rate_change_bps=change, decision_day=event_day,
        previous_close=previous, next_close=next_close, stock_return_pct=stock_pct,
        benchmark_return_pct=benchmark_pct, relative_return_pp=stock_pct - benchmark_pct,
    )


def condition_on_policy(
    company: Company, statistical: Forecast, stock: MarketSeries | None, benchmark: MarketSeries | None,
    decision: Evidence, historical: list[Evidence], paper: Portfolio,
) -> tuple[EventConditionedForecast | None, str]:
    """Estimate the signed proportion-of-wins residual after comparable moves.

    Every response interval ends before the new decision and does not overlap
    another selected interval. Each historical baseline sees only earlier data.
    """
    observed = repo_change(decision)
    if observed is None:
        return None, "No independently verified signed RBI repo-rate change was available for conditioning."
    event_day, change = observed
    if statistical.as_of >= event_day:
        return None, "The statistical inputs already reach the decision date, so no pre-close adjustment is applied."
    if (statistical.probability is None or not stock or not benchmark
            or stock.price_type != "adjusted_close" or benchmark.price_type != "adjusted_close"):
        return None, "Event conditioning requires an available forecast and adjusted stock and benchmark histories."
    if (event_day - statistical.as_of).days > 7:
        return None, "The pre-event market snapshot is too old for event conditioning."

    stock_prices, _ = validated_prices(stock)
    benchmark_prices, _ = validated_prices(benchmark)
    days = sorted(day for day in stock_prices.keys() & benchmark_prices.keys() if day <= statistical.as_of)
    analogues: dict[date, tuple[float, Evidence]] = {}
    disputed: set[date] = set()
    for item in historical:
        if (previous := repo_change(item)) and previous[0] < event_day:
            day, move = previous
            if day in analogues and analogues[day][0] != move:
                disputed.add(day)
            analogues[day] = (move, item)

    residuals = []
    relative_moves = []
    supporting = [decision.id]
    last_end = -1
    for day, (move, item) in sorted(analogues.items()):
        if day in disputed or move * change <= 0 or abs(move - change) > 25:
            continue
        start = bisect_left(days, day) - 1
        end = start + statistical.horizon_sessions
        if start < 0 or start < last_end or end >= len(days):
            continue
        anchor = days[start]
        past_stock = stock.model_copy(update={"bars": [bar for bar in stock.bars if bar.date <= anchor]})
        past_benchmark = benchmark.model_copy(update={"bars": [bar for bar in benchmark.bars if bar.date <= anchor]})
        prior = forecast(company.symbol, past_stock, past_benchmark, horizon=statistical.horizon_sessions)
        if prior.probability is None:
            continue
        last_end = end
        right = days[end]
        relative_move = (stock_prices[right] / stock_prices[anchor]
                         - benchmark_prices[right] / benchmark_prices[anchor])
        relative_moves.append(relative_move)
        residuals.append(float(relative_move > 1e-12) - prior.probability)
        supporting.append(item.id)
    count = len(residuals)
    if count < _MIN_ANALOGUES:
        return None, f"Found {count} comparable completed policy windows. At least {_MIN_ANALOGUES} are needed."

    effect = mean(residuals)
    # A conservative small-sample screen. It is not a test of surprise or causality.
    radius = 2.4 * stdev(residuals) / sqrt(count)
    interval = (effect - radius, effect + radius)
    if interval[0] <= 0 <= interval[1]:
        return None, "Historical analogue uncertainty spans zero. The statistical probability is retained."
    toward_zero = interval[0] if effect > 0 else interval[1]
    shift = max(-_MAX_ADJUSTMENT, min(_MAX_ADJUSTMENT, toward_zero * count / (count + 20)))
    revised = min(0.99, max(0.01, statistical.probability + shift))
    # Keep the direction and bound even for near-degenerate baseline probabilities.
    revised = max(statistical.probability, revised) if shift > 0 else min(statistical.probability, revised)
    if revised == statistical.probability:
        return None, "The event estimate stays at the statistical probability after applying the bounds."
    tail = min(0, sorted(relative_moves)[(count - 1) // 4] * 100)
    weight = sum(position.weight for position in paper.positions if position.symbol == company.symbol)
    identifier = sha256("|".join([statistical.id, *supporting]).encode()).hexdigest()
    return EventConditionedForecast(
        id=f"policy-conditioned:{identifier[:32]}", baseline_id=statistical.id, evidence_ids=supporting,
        sector=company.sector, rate_change_bps=change, historical_events=count,
        probability=revised, adjustment=revised - statistical.probability, residual_interval=interval,
        focus_relative_stress_pct=tail, portfolio_relative_stress_pct=weight * tail,
    ), "A bounded event-conditioned comparison was derived from comparable prior RBI decisions."
