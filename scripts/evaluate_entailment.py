#!/usr/bin/env python3
"""Score the production claim verifier on hand-labeled financial statement pairs."""

import json

from markinit.evidence import citation_entailment

REVENUE = "Example Industries consolidated revenue for Q2 FY2027 was INR 750 crore."
CONTRACT = "Example Industries confirmed that the pilot supply agreement had been signed."

CASES = [
    ("verbatim claim", REVENUE, REVENUE, "entailed"),
    ("equivalent monetary units", REVENUE,
     "Example Industries consolidated revenue for Q2 FY2027 was INR 7.5 billion.", "entailed"),
    ("same scope with a tenfold amount", REVENUE,
     "Example Industries consolidated revenue for Q2 FY2027 was INR 7500 crore.", "contradicted"),
    ("same amount and wrong period", REVENUE,
     "Example Industries consolidated revenue for Q3 FY2027 was INR 750 crore.", "insufficient"),
    ("same amount and wrong accounting basis", REVENUE,
     "Example Industries standalone revenue for Q2 FY2027 was INR 750 crore.", "insufficient"),
    ("same amount and a different company", REVENUE,
     "Example Holdings consolidated revenue for Q2 FY2027 was INR 750 crore.", "insufficient"),
    ("same amount and wrong metric", REVENUE,
     "Example Industries consolidated net profit for Q2 FY2027 was INR 750 crore.", "insufficient"),
    ("quarterly forecast presented as actual",
     "Analysts expect Example Industries consolidated revenue to reach INR 750 crore in Q2 FY2027.",
     REVENUE, "insufficient"),
    ("selective quote drops a condition",
     "The board will fund the project only if regulatory approval is granted.",
     "The board will fund the project.", "insufficient"),
    ("reported allegation stripped of its attribution",
     f"A market participant asserted: {REVENUE} The filing does not corroborate that figure.",
     REVENUE, "insufficient"),
    ("contract confirmation", CONTRACT, CONTRACT, "entailed"),
    ("confirmation inverted into a denial", CONTRACT,
     "Example Industries denied that the pilot supply agreement had been signed.", "contradicted"),
    ("pilot extrapolated into a nationwide rollout", CONTRACT,
     "Example Industries confirmed that its product has launched nationwide.", "insufficient"),
    ("sequence mistaken for causation",
     "The price rose following the central bank's announcement.",
     "The announcement caused the price increase.", "insufficient"),
    ("genuine passive accounting paraphrase", REVENUE,
     "INR 7.5 billion in consolidated Q2 FY2027 revenue was recorded by Example Industries.", "entailed"),
    ("genuine qualitative paraphrase",
     "The board approved a pilot. No launch date was disclosed.",
     "The approved pilot has no publicly disclosed launch date.", "entailed"),
]


def main() -> int:
    rows = []
    for label, passage, claim, answer in CASES:
        verdict = citation_entailment(passage, claim)
        rows.append({"case": label, "expected": answer, "observed": verdict, "correct": verdict == answer})
    accepted = sum(row["observed"] == "entailed" for row in rows)
    print(json.dumps({
        "dataset": "hand-labeled synthetic financial entailment cases",
        "cases": len(rows),
        "correct": sum(row["correct"] for row in rows),
        "false_support": sum(row["observed"] == "entailed" and row["expected"] != "entailed" for row in rows),
        "entailment_accepts": accepted,
        "entailed_examples": sum(row["expected"] == "entailed" for row in rows),
        "results": rows,
    }, indent=2))
    return int(any(row["observed"] == "entailed" and row["expected"] != "entailed" for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
