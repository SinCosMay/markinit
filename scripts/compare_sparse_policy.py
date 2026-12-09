"""Offline, chronological test of a one-coefficient, shrunk policy adjustment."""

import argparse
import csv
import json
from bisect import bisect_left
from dataclasses import dataclass
from datetime import date
from itertools import pairwise
from math import exp, isfinite, log
from pathlib import Path
from statistics import mean

from markinit.contracts import MarketSeries
from markinit.quant import forecast, validated_prices
from markinit.universe import BENCHMARK


@dataclass(frozen=True)
class Window:
    decision: date
    end: date
    change_bps: float
    baseline: float
    outcome: int


def changes(path: Path) -> list[tuple[date, float]]:
    """Read BIS SDMX CSV for the single Indian daily repo-rate series."""
    rates = {}
    with path.open(newline="") as stream:
        for row in csv.DictReader(stream):
            if row["REF_AREA"] != "IN" or row["FREQ"] != "D" or not row["OBS_VALUE"]:
                continue
            rate = float(row["OBS_VALUE"])
            if isfinite(rate):
                rates[date.fromisoformat(row["TIME_PERIOD"])] = rate
    days = sorted(rates)
    return [
        (current, round((rates[current] - rates[previous]) * 100, 4))
        for previous, current in pairwise(days)
        if (current - previous).days <= 4 and 0 < abs(rates[current] - rates[previous]) <= 1.5
    ]


def windows(stock: MarketSeries, benchmark: MarketSeries, decisions: list[tuple[date, float]]) -> list[Window]:
    prices, _ = validated_prices(stock)
    reference, _ = validated_prices(benchmark)
    common = sorted(prices.keys() & reference.keys())
    cursor = -1
    outcomes = []
    for day, move in sorted(decisions):
        prior = bisect_left(common, day) - 1
        end = prior + 20
        if prior < 0 or prior < cursor or end >= len(common) or (day - common[prior]).days > 7:
            continue
        anchor = common[prior]
        left = stock.model_copy(update={"bars": [bar for bar in stock.bars if bar.date <= anchor]})
        right = benchmark.model_copy(update={"bars": [bar for bar in benchmark.bars if bar.date <= anchor]})
        estimate = forecast(stock.symbol, left, right)
        if estimate.probability is None:
            continue
        end_day = common[end]
        relative = prices[end_day] / prices[anchor] - reference[end_day] / reference[anchor]
        outcomes.append(Window(day, end_day, move, estimate.probability, int(relative > 1e-12)))
        cursor = end
    return outcomes


def probability(base: float, move_bps: float, slope: float) -> float:
    return 1 / (1 + exp(-(log(base / (1 - base)) + slope * move_bps / 50)))


def fit(training: list[Window]) -> float:
    # A zero-centred Gaussian prior with unit variance shrinks the coefficient.
    slope = 0.0
    for _ in range(12):
        gradient, curvature = -slope, 1.0
        for row in training:
            movement = row.change_bps / 50
            predicted = probability(row.baseline, row.change_bps, slope)
            gradient += movement * (row.outcome - predicted)
            curvature += movement ** 2 * predicted * (1 - predicted)
        step = gradient / curvature
        slope += step
        if abs(step) < 1e-10:
            break
    return slope


def score(rows: list[Window]) -> dict:
    scores = []
    for row in rows:
        training = [past for past in rows if past.end < row.decision]
        if len(training) < 4:
            continue
        predicted = probability(row.baseline, row.change_bps, fit(training))
        bounded = min(row.baseline + 0.04, max(row.baseline - 0.04, predicted))
        scores.append((row, bounded))
    return {
        "available_windows": len(rows), "scored_windows": len(scores),
        "first_scored_decision": str(scores[0][0].decision) if scores else None,
        "last_scored_decision": str(scores[-1][0].decision) if scores else None,
        "brier_fixed_half": 0.25 if scores else None,
        "brier_baseline": mean((row.baseline - row.outcome) ** 2 for row, _ in scores) if scores else None,
        "brier_candidate": mean((predicted - row.outcome) ** 2 for row, predicted in scores) if scores else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bis_csv", type=Path)
    parser.add_argument("snapshot_directory", type=Path)
    parser.add_argument("--symbol", default="TCS")
    args = parser.parse_args()
    benchmark = MarketSeries.model_validate_json((args.snapshot_directory / f"{BENCHMARK}.json").read_text())
    stock = MarketSeries.model_validate_json((args.snapshot_directory / f"{args.symbol}.json").read_text())
    print(json.dumps(score(windows(stock, benchmark, changes(args.bis_csv))), indent=2))


if __name__ == "__main__":
    main()
