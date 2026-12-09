"""Blind paired replay of the three previously metered ablation cases."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

import tiktoken

from ablation import Opinion, RULES
from holdout import REFERENCE_TIME, load_suite, summarize, test_intake
from markinit.contracts import Company, Forecast
from markinit.provider import _structured_schema

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from replay_protocol import replay


def single_estimate(case, transcription: dict, encoder) -> int:
    reference = [{
        "evidence_id": index, "publication_days_ago": source.days_ago,
        "source_url": source.source_url, "publisher": source.publisher, "title": source.title,
        "text": source.text, "symbols": source.symbols,
    } for index, source in enumerate(case.sources, 1)]
    context = {
        "sources": reference, "submission": case.submission.model_dump(),
        "reference_date": REFERENCE_TIME.date().isoformat(),
    }
    schema = {"name": "Opinion", "schema": _structured_schema(Opinion), "strict": True}
    material = (
        RULES + "\nEvaluate the submission independently.",
        json.dumps(context, ensure_ascii=False, sort_keys=True),
        json.dumps(schema, ensure_ascii=False, separators=(",", ":")),
        json.dumps(transcription, ensure_ascii=False, separators=(",", ":")),
    )
    return 12 + sum(len(encoder.encode(value)) for value in material)


async def evaluate(args) -> dict:
    suite = load_suite(args.suite, args.sha256)
    archive = json.loads(args.ablations.read_text())
    if archive["suite_sha256"] != args.sha256:
        raise ValueError("The transcript suite digest differs")
    archived = {variant: {row["case_id"]: row for row in archive["variants"][variant]}
                for variant in ("single-model", "full-markinit")}
    if archived["single-model"].keys() != archived["full-markinit"].keys():
        raise ValueError("Replay requires identical cases in both arms")
    encoder = tiktoken.get_encoding("o200k_base")
    comparisons = {"single-model": [], "compact-replay": []}
    token_estimates = {key: 0 for key in comparisons}
    compact_call_count = 0
    for case in suite.cases:
        if case.id not in archived["single-model"]:
            continue
        single = archived["single-model"][case.id]
        comparisons["single-model"].append((case.expected, single["observed"]))
        token_estimates["single-model"] += single_estimate(case, single["structured_outputs"]["judgment"], encoder)
        observed, batch = test_intake(case)
        symbol = next(iter(case.submission.symbols), "") or next(
            (symbol for document in batch.evidence for symbol in document.symbols), "EVAL"
        )
        company = Company(symbol=symbol, name=symbol, sector="Sealed evaluation fixture")
        forecast = Forecast(id=f"holdout-{case.id}", symbol=symbol, benchmark="NIFTY 50",
                            as_of=REFERENCE_TIME.date(), horizon_sessions=20,
                            method="No market series in fixture")
        evidence = {item.id: item for item in (*batch.evidence, *batch.changed)}
        output = archived["full-markinit"][case.id]["structured_outputs"]
        report = await replay({
            "run_id": case.id, "company": company.model_dump(mode="json"),
            "forecast": forecast.model_dump(mode="json"),
            "evidence": [item.model_dump(mode="json") for item in evidence.values()],
            "debate": {"arguments": output["arguments"], "thesis": output["thesis"]},
        }, "compact")
        if report["validation_failures"] or report["requests_replayed"] != report["validated_replayed_stages"]:
            comparisons["compact-replay"].append((case.expected, None))
        else:
            comparisons["compact-replay"].append((case.expected, observed))
        token_estimates["compact-replay"] += report["total_token_estimate"]
        compact_call_count += report["requests_replayed"]
    return {
        "suite_sha256": args.sha256, "outbound_network_calls": 0,
        "scope": ("Previously scored three-case admission corpus. Single-model labels are recorded model "
                  "decisions. Compact output is replayed structure and independently enforced deterministic intake. "
                  "This comparison does not measure the quality of new frontier-model reasoning."),
        "estimated_tokens": token_estimates, "compact_calls_replayed": compact_call_count,
        "variants": {
            label: summarize(rows) | {"correct_cases_per_1000_estimated_tokens": (
                1_000 * sum(expected == observed for expected, observed in rows) / token_estimates[label]
            )}
            for label, rows in comparisons.items()
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--ablations", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(asyncio.run(evaluate(args)), indent=2))


if __name__ == "__main__":
    main()
