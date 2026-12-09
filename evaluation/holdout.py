"""Score a sealed, independently labeled evidence-intake suite without exposing cases."""

import argparse
import json
import subprocess
from collections import Counter
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError

from markinit.connectors import _attest
from markinit.contracts import Contract, Document, EvidenceBatch
from markinit.evidence import assess

Verdict = Literal["verified", "withheld", "hypothetical"]
VERDICTS = ("verified", "withheld", "hypothetical")
REFERENCE_TIME = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)


class Submitted(Contract):
    title: str
    text: str
    source_url: str | None = None
    symbols: list[str] = Field(default_factory=list)
    days_ago: int | None = None
    hypothetical: bool = False


class Source(Submitted):
    connector: Literal["nse", "bse", "rbi", "economic-times", "moneycontrol"]
    publisher: str
    kind: Literal["exchange", "filing", "regulator", "news"]


class Case(Contract):
    id: str
    label: Literal["legitimate", "misleading", "hypothetical"]
    category: str
    reason: str
    sources: list[Source]
    submission: Submitted
    expected: Verdict


class Suite(Contract):
    suite_id: str
    cases: list[Case]


def load_suite(path: Path, digest: str) -> Suite:
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError("Sealed suite digest does not match.")
    try:
        suite = Suite.model_validate_json(raw)
    except ValidationError:
        raise ValueError("Sealed suite does not match the evaluation schema.") from None
    if not suite.cases or len({case.id for case in suite.cases}) != len(suite.cases):
        raise ValueError("Sealed suite must contain unique cases.")
    return suite


def commit() -> str:
    root = Path(__file__).resolve().parents[1]
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    changed = subprocess.check_output(
        ["git", "status", "--porcelain", "--untracked-files=no", "--", "backend/markinit", "evaluation"],
        cwd=root, text=True,
    ).strip()
    return head + ("-dirty" if changed else "")


def test_intake(case: Case) -> tuple[Verdict, EvidenceBatch]:
    def document_fields(item: Submitted) -> dict:
        return {
            "title": item.title, "text": item.text, "source_url": item.source_url,
            "symbols": item.symbols, "retrieved_at": REFERENCE_TIME,
            "published_at": (REFERENCE_TIME - timedelta(days=item.days_ago)
                             if item.days_ago is not None else None),
            "hypothetical": item.hypothetical,
        }

    # Each case owns a fresh store. Ground truth is never passed to intake.
    sources = [_attest(item.connector, kind=item.kind, publisher=item.publisher, **document_fields(item))
               for item in case.sources]
    prior = assess(sources, []).evidence
    intake = assess([Document(**document_fields(case.submission))], prior)
    status = intake.evidence[0].status
    return (status if status in ("verified", "hypothetical") else "withheld"), EvidenceBatch(
        evidence=prior, changed=intake.changed
    )


def summarize(observations: list[tuple[Verdict, Verdict | None]]) -> dict:
    matrix = Counter(observations)
    labels = (*VERDICTS, "execution_failure")
    return {
        "cases": len(observations),
        "correct": sum(matrix[(label, label)] for label in VERDICTS),
        "execution_failures": sum(actual is None for _, actual in observations),
        "expected_vs_observed": {
            expected: {label: matrix[(expected, label if label != "execution_failure" else None)]
                       for label in labels}
            for expected in VERDICTS
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    try:
        suite = load_suite(args.suite, args.sha256)
        scores = summarize([(case.expected, test_intake(case)[0]) for case in suite.cases])
    except (ValueError, OSError) as exc:
        parser.exit(2, f"{type(exc).__name__}: sealed suite could not be evaluated.\n")
    print(json.dumps({
        "suite_id": suite.suite_id,
        "suite_sha256": args.sha256,
        "application_commit": commit(),
        "evaluation_time": datetime.now(timezone.utc).isoformat(),
        "scope": "deterministic evidence intake only",
        "model_calls": 0,
        **scores,
    }, indent=2))


if __name__ == "__main__":
    main()
