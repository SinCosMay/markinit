"""Conservative pre-close conditioning on comparable RBI policy decisions."""

from bisect import bisect_left
from datetime import date, time, timedelta
from hashlib import sha256
from math import sqrt
from statistics import mean, stdev
from zoneinfo import ZoneInfo

from .claims import extract_claims
from .connectors import archived_policy_change
from .contracts import (
    Company,
    EventConditionedForecast,
    Evidence,
    Forecast,
    MarketSeries,
    PolicyConditionedForecast,
    PolicyMarketObservation,
    Portfolio,
)
from .policy_model import (
    MAX_ADJUSTMENT,
    MIN_SCORED,
    adjustment_interval,
    chronological_scores,
    fit_policy,
    policy_windows,
    revised_probability,
    sparse_policy_validated,
)
from .quant import validated_prices

_IST = ZoneInfo("Asia/Kolkata")
_MIN_ANALOGUES = 8


def repo_change(item: Evidence) -> tuple[date, float] | None:
    if (item.status != "verified" or item.kind != "regulator" or not item.published_at
            or not item.source_url or item.source_url.host not in {"www.rbi.org.in", "rbi.org.in"}):
        return None
    day = item.published_at.astimezone(_IST).date()
    if "connector:rbi-policy-history" in item.flags:
        move = archived_policy_change(str(item.source_url), day, item.passage)
        return (day, move) if move is not None else None
    if "connector:rbi-policy" not in item.flags:
        return None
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


def compare_policy(
    company: Company, statistical: Forecast, stock: MarketSeries | None, benchmark: MarketSeries | None,
    decision: Evidence, historical: list[Evidence],
) -> tuple[PolicyConditionedForecast | None, str]:
    """Condition on completed, non-overlapping RBI windows before the new decision."""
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

    analogues: dict[date, tuple[float, Evidence]] = {}
    disputed: set[date] = set()
    for item in sorted(historical, key=lambda item: item.id):
        previous = repo_change(item)
        if previous is None or previous[0] > event_day:
            continue
        day, move = previous
        if day == event_day:
            if move != change:
                return None, "Independently retrieved RBI decisions disagree on the signed change."
            continue
        if day in analogues and analogues[day][0] != move:
            disputed.add(day)
        analogues.setdefault(day, (move, item))

    available = {day: move for day, (move, _) in analogues.items() if day not in disputed}
    comparable = {day: move for day, move in available.items() if move * change > 0 and abs(move - change) <= 25}
    window_options = {"as_of": statistical.as_of, "horizon": statistical.horizon_sessions}
    same_direction = policy_windows(stock, benchmark, comparable, **window_options)
    base = statistical.probability
    if len(same_direction) >= _MIN_ANALOGUES:
        selected = same_direction
        residuals = [row.outcome - row.baseline for row in selected]
        effect = mean(residuals)
        radius = 2.4 * stdev(residuals) / sqrt(len(selected))
        interval = (effect - radius, effect + radius)
        if interval[0] <= 0 <= interval[1]:
            return None, "Historical analogue uncertainty spans zero. The statistical probability is retained."
        toward_zero = interval[0] if effect > 0 else interval[1]
        shift = max(-MAX_ADJUSTMENT, min(MAX_ADJUSTMENT, toward_zero * len(selected) / (len(selected) + 20)))
        revised = max(base, min(0.99, base + shift)) if shift > 0 else min(base, max(0.01, base + shift))
        version = []
        note = "A bounded event-conditioned comparison was derived from comparable prior RBI decisions."
    else:
        if statistical.horizon_sessions != 20 or not 0 < base < 1:
            return None, "The sparse RBI model requires a 20-session statistical forecast."
        selected = policy_windows(stock, benchmark, available, **window_options)
        if sum(row.decision in comparable for row in selected) < 2:
            return None, "The sparse RBI model requires two prior windows with a comparable signed change."
        scores = chronological_scores(selected)
        if len(scores) < MIN_SCORED:
            return None, f"Found {len(scores)} chronological RBI validation windows. At least {MIN_SCORED} are needed."
        if not sparse_policy_validated(scores):
            return None, "The sparse RBI model did not improve reliably on the statistical and 50% baselines."
        slope, error = fit_policy(selected)
        if any(slope * fit_policy(selected[:index] + selected[index + 1:])[0] <= 0 for index in range(len(selected))):
            return None, "The direction of the fitted RBI effect changes when one prior decision is excluded."
        revised = revised_probability(base, change, slope)
        interval = adjustment_interval(base, change, slope, error)
        baseline_brier = mean(row.baseline_loss for row in scores)
        model_brier = mean(row.candidate_loss for row in scores)
        version = ["signed-ridge-v1"]
        note = (f"Sparse RBI comparison uses {len(selected)} completed decisions. "
                f"On {len(scores)} chronological decisions, the Brier score was {model_brier:.4f} "
                f"versus {baseline_brier:.4f} for the statistical forecast and 0.2500 for fixed 50%. "
                f"The approximate 95% probability-change interval before the cap is "
                f"{100 * interval[0]:+.1f} to {100 * interval[1]:+.1f} percentage points. "
                "The estimate uses realized rate changes and has substantial small-sample uncertainty.")
    if revised == base:
        return None, "The event estimate stays at the statistical probability after applying the bounds."
    count = len(selected)
    relative_moves = sorted(row.relative_move for row in selected if row.decision in comparable)
    supporting = [decision.id, *(analogues[row.decision][1].id for row in selected)]
    tail = min(0, relative_moves[(len(relative_moves) - 1) // 4] * 100)
    identifier = sha256("|".join([*version, statistical.id, *supporting]).encode()).hexdigest()
    return PolicyConditionedForecast(
        id=f"policy-conditioned:{identifier[:32]}", baseline_id=statistical.id, evidence_ids=supporting,
        sector=company.sector, rate_change_bps=change, historical_events=count,
        probability=revised, adjustment=revised - base, residual_interval=interval,
        focus_relative_stress_pct=tail,
    ), note


def condition_on_policy(
    company: Company, statistical: Forecast, stock: MarketSeries | None, benchmark: MarketSeries | None,
    decision: Evidence, historical: list[Evidence], paper: Portfolio,
) -> tuple[EventConditionedForecast | None, str]:
    comparison, note = compare_policy(company, statistical, stock, benchmark, decision, historical)
    if comparison is None:
        return None, note
    weight = sum(position.weight for position in paper.positions if position.symbol == company.symbol)
    return EventConditionedForecast(
        **comparison.model_dump(), portfolio_relative_stress_pct=weight * comparison.focus_relative_stress_pct,
    ), note
