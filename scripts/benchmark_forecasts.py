#!/usr/bin/env python3
"""Compare forecast methods on the same previously recorded private price series."""

import argparse
import json
import math
import sqlite3
from pathlib import Path

from markinit.contracts import MarketSeries
from markinit.quant import forecast
from markinit.universe import BENCHMARK, COMPANIES


def scores(samples: list[tuple[float, bool]]) -> dict:
    clipped = ((min(1 - 1e-12, max(1e-12, p)), outcome) for p, outcome in samples)
    return {
        "brier": math.fsum((p - outcome) ** 2 for p, outcome in samples) / len(samples),
        "log_loss": -math.fsum(
            math.log(p) if outcome else math.log1p(-p) for p, outcome in clipped
        ) / len(samples),
    }


def evaluate(series_by_symbol: dict[str, MarketSeries], horizon: int) -> dict:
    benchmark = series_by_symbol.get(BENCHMARK)
    if benchmark is None:
        raise ValueError(f"The snapshot does not include the {BENCHMARK} benchmark.")
    methods = {
        "regime": lambda row: row.probability,
        "rolling_frequency": lambda row: row.baseline_probability,
        "persistence_75_25": lambda row: row.persistence_probability,
        "constant_50": lambda row: 0.5,
    }
    pooled = {key: [] for key in methods}
    reports = {}
    for symbol in COMPANIES:
        series = series_by_symbol.get(symbol)
        if series is None:
            continue
        result = forecast(symbol, series, benchmark, horizon=horizon)
        if not result.validation:
            continue
        table = {}
        for name, get_probability in methods.items():
            pairs = [(get_probability(row), row.outcome) for row in result.validation]
            pooled[name].extend(pairs)
            table[name] = scores(pairs)
        reports[symbol] = {
            "price_cutoff": result.as_of.isoformat(),
            "first_validation_anchor": result.validation[0].date.isoformat(),
            "last_validation_anchor": result.validation[-1].date.isoformat(),
            "periods": result.validation_count,
            "scores": table,
        }
    if not reports:
        raise ValueError("No company has enough common history to score the methods.")
    summaries = {
        name: scores(pairs) | {
            "unweighted_mean_company_brier": (
                math.fsum(report["scores"][name]["brier"] for report in reports.values()) / len(reports)
            ),
        }
        for name, pairs in pooled.items()
    }
    return {
        "horizon_trading_sessions": horizon,
        "benchmark": benchmark.symbol,
        "symbols_scored": len(reports),
        "pooled_periods": len(pooled["regime"]),
        "companies": reports,
        "pooled_scores": summaries,
        "interpretation_limits": [
            "Only completed non-overlapping 20-session intervals within each company are scored."
            if horizon == 20 else "Only completed non-overlapping intervals within each company are scored.",
            "All methods use the same anchors, outcomes, and minimum training window.",
            "The preselected company universe and shared benchmark create dependence between symbols.",
            "Unadjusted closes can include corporate action effects.",
        ],
    }


def read_snapshot(database: Path, run_id: str) -> dict[str, MarketSeries]:
    with sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True) as db:
        rows = db.execute(
            """SELECT market.payload FROM market_inputs AS market
               JOIN graph_members AS membership ON membership.node_id=market.node_id
               WHERE membership.run_id=? ORDER BY market.rowid""",
            (run_id,),
        ).fetchall()
    series = [MarketSeries.model_validate_json(row[0]) for row in rows]
    return {item.symbol: item for item in series}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--horizon", type=int, default=20)
    args = parser.parse_args()
    report = evaluate(read_snapshot(args.db, args.run_id), args.horizon)
    print(json.dumps({"snapshot_run_id": args.run_id, **report}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
