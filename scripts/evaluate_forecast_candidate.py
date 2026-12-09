#!/usr/bin/env python3
"""Evaluate the registered forecast candidate offline and report aggregate results."""

import argparse
import json
import sqlite3
from collections import defaultdict
from datetime import date
from hashlib import sha256
from math import fsum, log, log1p
from pathlib import Path
from statistics import fmean

from markinit.contracts import MarketSeries
from markinit.forecast_candidate import (
    EVALUATION_START,
    FEATURES,
    HORIZON,
    PROTOCOL_DATE,
    Period,
    fit_candidate,
    periods,
)
from markinit.quant import forecast, validated_prices
from markinit.universe import BENCHMARK, COMPANIES
from pydantic import TypeAdapter, ValidationError

RUN_ID = "724ae65d83144c62a636f640594b2ad8"
SNAPSHOT_SHA256 = "49a66c6e171920469c440a3ede77a5b278d9a94c1f064a2231c7eacf889bab8e"
METHODS = ("candidate", "regime", "rolling_frequency", "constant_50")


def _series_by_symbol(series: list[MarketSeries]) -> dict[str, MarketSeries]:
    by_symbol = {item.symbol: item for item in series}
    if len(by_symbol) != len(series) or by_symbol.keys() != (COMPANIES.keys() | {BENCHMARK}):
        raise ValueError("Expected exactly one series for each registered company and the benchmark.")
    return by_symbol


def read_historical(database: Path, run_id: str) -> dict[str, MarketSeries]:
    with sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True) as db:
        payloads = [payload for payload, in db.execute(
            """SELECT market.payload FROM market_inputs AS market
               JOIN graph_members AS membership ON membership.node_id=market.node_id
               WHERE membership.run_id=?""",
            (run_id,),
        )]
    digest = sha256(json.dumps(sorted(payloads), separators=(",", ":")).encode()).hexdigest()
    if digest != SNAPSHOT_SHA256:
        raise ValueError("Stored market inputs do not match the registered snapshot digest.")
    return _series_by_symbol([MarketSeries.model_validate_json(payload) for payload in payloads])


def _append_forward(
    historical: dict[str, MarketSeries], forward: dict[str, MarketSeries], cutoff: date,
) -> dict[str, MarketSeries]:
    combined = {}
    for symbol, old in historical.items():
        new = forward[symbol]
        _, conflicts = validated_prices(new)
        if new.price_type != old.price_type:
            raise ValueError(f"Forward price type differs from the historical price type for {symbol}.")
        if conflicts or any(not cutoff < bar.date <= new.retrieved_at.date() for bar in new.bars):
            raise ValueError(
                f"Forward bars for {symbol} must be consistent and dated after the snapshot cutoff "
                "and on or before retrieval."
            )
        if not new.bars:
            combined[symbol] = old
            continue
        old_bars = [bar for bar in old.bars if bar.date <= old.retrieved_at.date()]
        combined[symbol] = old.model_copy(update={"bars": old_bars + new.bars, "retrieved_at": new.retrieved_at})
    return combined


def _scores(probabilities: list[float], outcomes: list[bool]) -> dict:
    clipped = [max(1e-12, min(1 - 1e-12, probability)) for probability in probabilities]
    bins = defaultdict(list)
    for probability, outcome in zip(probabilities, outcomes, strict=True):
        bins[min(int(5 * probability), 4)].append((probability, outcome))
    return {
        "brier": fmean((p - y) ** 2 for p, y in zip(probabilities, outcomes, strict=True)),
        "log_loss": -fmean(log(p) if y else log1p(-p) for p, y in zip(clipped, outcomes, strict=True)),
        "mean_probability": fmean(probabilities),
        "observed_rate": fmean(outcomes),
        "calibration": [
            {
                "lower": index / 5, "upper": (index + 1) / 5, "count": len(pairs),
                "mean_probability": fmean(p for p, _ in pairs), "observed_rate": fmean(y for _, y in pairs),
            }
            for index, pairs in sorted(bins.items())
        ],
    }


def _effective_blocks(differences: dict[int, list[float]]) -> float | None:
    block_means = {block: fmean(values) for block, values in differences.items()}
    count = len(block_means)
    if count < 5:
        return None
    mean = fmean(block_means.values())
    centered = {block: value - mean for block, value in block_means.items()}
    variance = fmean(value**2 for value in centered.values())
    if not variance:
        return None
    long_run_variance = variance + 2 * fsum(
        (1 - lag / 3) * fsum(value * centered.get(block - lag, 0.0) for block, value in centered.items()) / count
        for lag in (1, 2)
    )
    return max(1.0, count * variance / max(variance, long_run_variance))


def _disjoint_count(rows: list[Period]) -> int:
    end = date.min
    count = 0
    for row in sorted(rows, key=lambda item: item.maturity):
        if row.anchor >= end:
            count += 1
            end = row.maturity
    return count


def evaluate(historical: dict[str, MarketSeries], forward: dict[str, MarketSeries] | None = None) -> dict:
    historical_days = [day for series in historical.values() for day in validated_prices(series)[0]]
    cutoff = max(max(historical_days), max(series.retrieved_at.date() for series in historical.values()))
    forward_after = max(cutoff, PROTOCOL_DATE)
    training_rows = [row for symbol in COMPANIES for row in periods(historical[symbol], historical[BENCHMARK])]
    model = fit_candidate(training_rows)
    report = {
        "mode": "historical_exploratory_reused_snapshot" if forward is None else "post_snapshot_forward",
        "horizon_common_sessions": HORIZON,
        "benchmark": BENCHMARK,
        "snapshot_first_bar": min(historical_days).isoformat(),
        "snapshot_last_bar": max(historical_days).isoformat(),
        "snapshot_cutoff": cutoff.isoformat(),
        "snapshot_price_types": sorted({series.price_type for series in historical.values()}),
        "forward_anchors_strictly_after": forward_after.isoformat(),
        "forward_records_supplied": forward is not None,
        "features": FEATURES,
        "development_event_counts": dict(model.training),
        "selection_log_loss_by_penalty": dict(model.selection_losses),
        "selected_penalty": model.selected_penalty,
        "calibration_log_odds_offset": model.calibration_offset,
    }
    inputs = historical if forward is None else _append_forward(historical, forward, cutoff)
    benchmark = inputs[BENCHMARK]
    block_by_day = {day: index // HORIZON for index, day in enumerate(sorted(validated_prices(benchmark)[0]))}
    rows = []
    probabilities = {name: [] for name in METHODS}
    for symbol in COMPANIES:
        controls = {row.date: row for row in forecast(symbol, inputs[symbol], benchmark, horizon=HORIZON).validation}
        for row in periods(inputs[symbol], benchmark):
            in_window = row.anchor >= EVALUATION_START if forward is None else row.anchor > forward_after
            if not in_window:
                continue
            control = controls.get(row.anchor)
            if control is None:
                continue
            if control.outcome != row.outcome or control.baseline_probability is None:
                raise ValueError("Candidate and production controls disagree on a matched event.")
            rows.append(row)
            probabilities["candidate"].append(model.probability(row.features))
            probabilities["regime"].append(control.probability)
            probabilities["rolling_frequency"].append(control.baseline_probability)
            probabilities["constant_50"].append(0.5)

    report.update(status="scored" if rows else "no_mature_matched_outcomes", scored_company_events=len(rows))
    if not rows:
        return report
    outcomes = [row.outcome for row in rows]
    scores = {name: _scores(values, outcomes) for name, values in probabilities.items()}
    for control in METHODS[1:]:
        differences = defaultdict(list)
        for row, candidate, comparator in zip(rows, probabilities["candidate"], probabilities[control], strict=True):
            differences[block_by_day[row.anchor]].append((candidate - row.outcome)**2 - (comparator - row.outcome)**2)
        scores[control]["effective_time_blocks_for_paired_brier"] = _effective_blocks(differences)
    return report | {
        "symbols_scored": len({row.symbol for row in rows}),
        "first_anchor": min(row.anchor for row in rows).isoformat(),
        "last_anchor": max(row.anchor for row in rows).isoformat(),
        "last_maturity": max(row.maturity for row in rows).isoformat(),
        "nonempty_benchmark_time_blocks": len({block_by_day[row.anchor] for row in rows}),
        "max_nonoverlapping_calendar_intervals": _disjoint_count(rows),
        "scores": scores,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--db", type=Path, required=True, help="Read-only SQLite database containing the registered run",
    )
    parser.add_argument("--run-id", choices=[RUN_ID], default=RUN_ID)
    parser.add_argument("--forward-input", type=Path, help="Authorized append-only JSON array of MarketSeries")
    args = parser.parse_args()
    try:
        historical = read_historical(args.db, args.run_id)
        provenance = {"historical_run_id": args.run_id, "historical_market_payload_sha256": SNAPSHOT_SHA256}
        forward = None
        if args.forward_input is not None:
            raw = args.forward_input.read_bytes()
            forward = _series_by_symbol(TypeAdapter(list[MarketSeries]).validate_json(raw))
            provenance["forward_file_sha256"] = sha256(raw).hexdigest()
        report = evaluate(historical, forward)
    except ValidationError:
        parser.exit(2, "Market input could not be parsed as the validated MarketSeries contract.\n")
    except (OSError, sqlite3.Error, ValueError) as error:
        parser.exit(2, f"{error}\n")
    print(json.dumps(provenance | report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
