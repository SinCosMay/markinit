"""Compare the shared sparse policy candidate with point-in-time baselines."""

import argparse
import csv
import json
from datetime import date
from itertools import pairwise
from math import isfinite
from pathlib import Path
from statistics import mean

from markinit.contracts import MarketSeries
from markinit.policy_model import (
    PolicyWindow,
    chronological_scores,
    leave_one_date_out,
    policy_windows,
    sparse_policy_validated,
)
from markinit.universe import BENCHMARK


def changes(path: Path) -> dict[date, float]:
    """Read BIS SDMX CSV for the single Indian daily repo-rate series."""
    rates = {}
    with path.open(newline="") as stream:
        for row in csv.DictReader(stream):
            if row["REF_AREA"] != "IN" or row["FREQ"] != "D" or not row["OBS_VALUE"]:
                continue
            rate = float(row["OBS_VALUE"])
            if isfinite(rate):
                day = date.fromisoformat(row["TIME_PERIOD"])
                if day in rates and rates[day] != rate:
                    raise ValueError(f"Conflicting BIS rate observations on {day}")
                rates[day] = rate
    return {
        current: round((rates[current] - rates[previous]) * 100, 4)
        for previous, current in pairwise(sorted(rates))
        if (current - previous).days <= 4 and 0 < abs(rates[current] - rates[previous]) <= 1.5
    }


def score(windows: list[PolicyWindow]) -> dict:
    scores = chronological_scores(windows)
    differences = [row.candidate_loss - row.baseline_loss for row in scores]
    return {
        "available_windows": len(windows),
        "scored_windows": len(scores),
        "first_scored_decision": str(scores[0].window.decision) if scores else None,
        "last_scored_decision": str(scores[-1].window.decision) if scores else None,
        "brier_fixed_half": 0.25 if scores else None,
        "brier_baseline": mean(row.baseline_loss for row in scores) if scores else None,
        "brier_candidate": mean(row.candidate_loss for row in scores) if scores else None,
        "leave_one_scored_date_out_brier_difference": leave_one_date_out(differences),
        "archive_validation_gate": sparse_policy_validated(scores),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bis_csv", type=Path)
    parser.add_argument("snapshot_directory", type=Path)
    parser.add_argument("--symbol", default="TCS")
    args = parser.parse_args()
    benchmark = MarketSeries.model_validate_json((args.snapshot_directory / f"{BENCHMARK}.json").read_text())
    stock = MarketSeries.model_validate_json((args.snapshot_directory / f"{args.symbol}.json").read_text())
    print(json.dumps(score(policy_windows(stock, benchmark, changes(args.bis_csv))), indent=2))


if __name__ == "__main__":
    main()
