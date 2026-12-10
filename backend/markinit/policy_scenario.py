"""Exploratory rate scenarios: never an attestation or a factual forecast update."""
import re
from hashlib import sha256
from math import fsum
from statistics import mean

from .contracts import HypotheticalPolicyForecast
from .event_forecast import repo_change
from .policy_model import (
    adjustment_interval,
    chronological_scores,
    fit_policy,
    policy_windows,
    revised_probability,
)

# Full-match the event rather than extracting a number from unrelated prose.
_RATE = re.compile(
    r"(?:(?:what if|assume|suppose|simulate|hypothetical(?:ly)?|scenario:?)\s+)?"
    r"(?:the\s+)?(?:rbi|reserve bank of india)\s+"
    r"(?:(?:will|were to|would)\s+)?"
    r"(?P<verb>hikes?|hiked|raises?|raised|increases?|increased|cuts?|reduced?|reduces?|lowers?|lowered)"
    r"\s+(?:the\s+)?(?:policy\s+)?(?:repo\s+rate|interest\s+rates?|rates?)"
    r"\s+(?:by\s+)?(?P<amount>\d{1,4}(?:\.\d{1,4})?)\s*"
    r"(?P<unit>basis points?|bps?|percentage points?|pp)"
    r"(?:\s+to\s+\d{1,2}(?:\.\d+)?\s*(?:%|percent|per cent))?"
    r"(?:\s+(?:today|tomorrow|now))?[.!?]?",
    re.IGNORECASE,
)
_NOUN = re.compile(
    r"(?:(?:hypothetical|simulate|assume|scenario:?)\s+)?"
    r"(?:rbi|reserve bank of india)\s+(?:(?:policy|repo|interest)\s+)?(?:rate\s+)?"
    r"(?P<verb>hike|cut|increase|decrease)\s+(?:of\s+|by\s+)?"
    r"(?P<amount>\d{1,4}(?:\.\d{1,4})?)\s*(?P<unit>basis points?|bps?|percentage points?|pp)[.!?]?",
    re.IGNORECASE,
)


def rate_move(text: str) -> float | None:
    text = " ".join(text.split())
    match = _RATE.fullmatch(text) or _NOUN.fullmatch(text)
    if not match:
        return None
    amount = float(match["amount"])
    if match["unit"].lower().startswith("percentage") or match["unit"].lower() == "pp":
        amount *= 100
    if not 0 < amount <= 1000:
        return None
    return -amount if match["verb"].lower().startswith(("cut", "reduc", "lower", "decrease")) else amount


def _relative_downside(rows, values, applied):
    xs = [row.change_bps / 50 for row in rows]
    mx, my = mean(xs), mean(values)
    beta = fsum((x - mx) * (y - my) for x, y in zip(xs, values, strict=True)) / (
        1 + fsum((x - mx) ** 2 for x in xs)
    )
    residuals = sorted(y - my - beta * (x - mx) for x, y in zip(xs, values, strict=True))
    return min(0.0, 100 * (beta * applied / 50 + residuals[(len(rows) - 1) // 4]))


def scenario(baseline, benchmark, historical, requested, *, portfolio_markets=None):
    """Fit only completed pre-baseline windows, shrink and cap extrapolation."""
    f, stock = baseline.forecast, baseline.market
    if f.probability is None or not 0 < f.probability < 1 or not stock or not benchmark:
        return None, "The scenario needs a priced baseline and its archived benchmark."
    if f.horizon_sessions != 20:
        return None, "The rate scenario needs a 20-session forecast."
    decisions = {}
    disputed = set()
    for item in sorted(historical, key=lambda item: item.id):
        if (move := repo_change(item)) and move[0] < f.as_of:
            day, magnitude = move
            if day in decisions and decisions[day][0] != magnitude:
                disputed.add(day)
            decisions.setdefault(day, (magnitude, item))
    moves = {day: value[0] for day, value in decisions.items() if day not in disputed}
    rows = policy_windows(stock, benchmark, moves, as_of=f.as_of, horizon=f.horizon_sessions)
    if len(rows) < 4 or len({row.change_bps > 0 for row in rows}) < 2:
        return None, "Too few completed historical policy windows in both directions."
    bound = max(abs(row.change_bps) for row in rows)
    applied = max(-bound, min(bound, requested))
    slope, error = fit_policy(rows)
    prediction = revised_probability(f.probability, applied, slope)
    # Fit a regularized signed-move sensitivity and lower-quartile residual.
    downside = _relative_downside(rows, [row.relative_move for row in rows], applied)
    # Match the same decision/maturity windows across actual recorded holdings.
    # Cash and unavailable holdings are not assumed to earn a benchmark return.
    archived = dict(portfolio_markets or {})
    archived[baseline.company.symbol] = stock
    returns = [0.0] * len(rows)
    covered = 0.0
    equity = fsum(p.weight for p in baseline.portfolio.positions)
    for position in baseline.portfolio.positions:
        series = archived.get(position.symbol)
        if not series:
            continue
        windows = rows if position.symbol == baseline.company.symbol else policy_windows(
            series, benchmark, moves, as_of=f.as_of, horizon=f.horizon_sessions
        )
        indexed = {(w.decision, w.end): w.relative_move for w in windows}
        if not all((w.decision, w.end) in indexed for w in rows):
            continue
        covered += position.weight
        for i, row in enumerate(rows):
            returns[i] += position.weight * indexed[(row.decision, row.end)]
    portfolio_downside = _relative_downside(rows, returns, applied)
    ids = [decisions[row.decision][1].id for row in rows]
    result = HypotheticalPolicyForecast(
        id="scenario-policy:"+sha256(repr((f.id, requested, ids)).encode()).hexdigest()[:32],
        baseline_id=f.id, evidence_ids=ids, sector=baseline.company.sector,
        rate_change_bps=requested, historical_events=len(rows), probability=prediction,
        adjustment=prediction-f.probability, residual_interval=adjustment_interval(f.probability, applied,slope,error),
        focus_relative_stress_pct=downside, portfolio_relative_stress_pct=portfolio_downside,
        modeled_rate_change_bps=applied, covered_portfolio_weight=min(1.0, covered),
        equity_weight=min(1.0, equity),
    )
    scores = chronological_scores(rows)
    note = (f"Exploratory hypothetical sensitivity, not a verified event or causal prediction. "
            f"{len(rows)} completed historical windows; requested {requested:+g} bps, modeled {applied:+g} bps "
            f"(limited to observed magnitude). Probability change capped at 4 percentage points. "
            f"Portfolio sensitivity covers {100*covered:.1f}% of portfolio value "
            f"out of {100*equity:.1f}% invested in equities; it measures covered holdings' "
            "relative downside contribution, not total portfolio return.")
    if scores:
        note += (f" On {len(scores)} chronological windows, scenario model Brier "
                 f"{mean(s.candidate_loss for s in scores):.4f}, statistical baseline "
                 f"{mean(s.baseline_loss for s in scores):.4f}. Small sample; no predictive superiority implied.")
    else:
        note += " Too few matured validation windows for a reliability claim."
    return result, note
