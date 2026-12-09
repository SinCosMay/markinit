"""Compare lexical admission with a locally executed, guarded NLI experiment."""

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re
from time import monotonic

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from holdout import REFERENCE_TIME, commit, load_suite, summarize, test_intake
from markinit.claims import _DATES, _date, compare_claims, extract_claims
from markinit.contracts import Document
from markinit.evidence import _HARD_FLAGS, _create, _primary, _scope_matches, assess

REVISION = "fa2804872c3b4bd748f38c0185cc85775361e735"
ASSET_HASHES = {
    "config.json": "885d0dceae8fa5c136da9209121ec9eb11160488e840de3bc1f29353674e5712",
    "tokenizer.json": "5124ef2ead1a10a717703bc436de7f353da76d6340e4587719b42b1693707964",
    "model_quint8_avx2.onnx": "03c2221313dc0c3eac9cec1f746d1319d33f2c2901fcce1c0f08f4daac9b6dae",
}
ENTAILMENT_THRESHOLD = 0.97
CONTRADICTION_THRESHOLD = 0.90
_MONEY = re.compile(
    r"(?P<currency>₹|inr\b|rs\.?)\s*(?P<value>[\d,.]+)\s*(?P<scale>crores?|lakhs?|millions?|billions?)\b",
    re.IGNORECASE,
)
_SCALE = {"lakh": 100_000, "crore": 10_000_000, "million": 1_000_000, "billion": 1_000_000_000}
_RATE = re.compile(r"(?P<value>[\d,.]+)\s*(?P<unit>percentage points?|basis points?|bps|percent\b|per cent\b|%)", re.I)
_FISCAL = re.compile(r"\b(?:q(?P<quarter>[1-4])\s*(?:of\s*)?)?fy\s*(?P<year>20\d\d)\b", re.I)
_VALUE = re.compile(r"(?<![\w])(?P<value>[+-]?\d[\d,.]*)(?:\s?(?P<unit>[mkMGT]?[WVAh]|GW|MW|mW)\b)?")
_NAME = re.compile(r"\b(?:[A-Z][a-z][\w-]* ){1,3}(?:[A-Z][a-z][\w-]*|[A-Z]{2,})\b")
_CONDITIONS = {
    "conditional": r"\b(?:subject to|provided that|conditional on|pending|if|upon)\b|\b(?:needs|requires|awaits)(?: [\w-]+){1,4} approval\b",
    "ceiling": r"\b(?:up to|at most|capped at|no more than|maximum)\b",
    "floor": r"\b(?:at least|minimum|no less than)\b",
    "estimate": r"\b(?:estimated?|approximate(?:ly)?|expects?|forecast|projected)\b|\b(?:around|about)\s+(?:[\d₹]|INR\b)",
    "intention": r"\b(?:proposed|planning|planned|plans?|intend(?:s|ed)?|in principle|may|could|would)\b",
    "negation": r"\b(?:no|not|never|denied|deny|without|false|didn't|wasn't)\b",
}


def quantities(value: str) -> dict[str, set]:
    """Use named slots; ambiguous multi-value slots abstain downstream."""
    found: dict[str, set] = {}

    def add(kind, number):
        found.setdefault(kind, set()).add(number)

    def number(raw):
        clean = raw.replace(",", "").rstrip(".")
        return Decimal(clean) if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", clean) else None

    def calendar(match):
        add("date", _date(match.group()) or match.group().casefold())
        return " "

    def fiscal(match):
        add("fiscal", (match["quarter"], match["year"]))
        return " "

    def money(match):
        digits = number(match["value"])
        if digits is not None:
            add("inr", digits * _SCALE[match["scale"].lower().removesuffix("s")])
        return " "

    def rate(match):
        digits, unit = number(match["value"]), match["unit"].lower()
        if digits is not None:
            if unit in {"bps", "basis point", "basis points"}:
                add("percentage points", digits / 100)
            else:
                add("percentage points" if unit.startswith("percentage point") else "percent", digits)
        return " "

    remaining = _DATES.sub(calendar, value)
    remaining = _FISCAL.sub(fiscal, remaining)
    remaining = _MONEY.sub(money, remaining)
    remaining = _RATE.sub(rate, remaining)
    for match in _VALUE.finditer(remaining):
        digits = number(match["value"])
        if digits is not None:
            add(match["unit"] or "quantity", digits)
    return found


def semantic_guard(premise: str, claim: str) -> bool:
    source = quantities(premise)
    for kind, values in quantities(claim).items():
        support = source.get(kind, set())
        if len(values) != 1 or values != support:
            return False
    headings = {name for name, regex in _CONDITIONS.items() if re.search(regex, premise, re.I)}
    explicit = {name for name, regex in _CONDITIONS.items() if re.search(regex, claim, re.I)}
    if headings != explicit:
        return False
    source_text = premise.casefold()
    if any(match.group().casefold() not in source_text for match in _NAME.finditer(claim)):
        return False
    return compare_claims(extract_claims(premise), extract_claims(claim)) != "contradicted"


class LocalNli:
    def __init__(self, folder: Path):
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        self.session = ort.InferenceSession(
            str(folder / "model_quint8_avx2.onnx"), sess_options=options, providers=["CPUExecutionProvider"]
        )
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        labels = json.loads((folder / "config.json").read_text())["id2label"]
        self.labels = {label.casefold(): int(index) for index, label in labels.items()}
        if not {"entailment", "contradiction"} <= self.labels.keys():
            raise ValueError("Unexpected NLI labels")

    def __call__(self, premise: str, claim: str) -> tuple[float, float] | None:
        encoded = self.tokenizer.encode(premise, claim)
        if len(encoded.ids) > 512:
            return None
        fields = {"input_ids": encoded.ids, "attention_mask": encoded.attention_mask,
                  "token_type_ids": encoded.type_ids}
        logits = self.session.run(None, {entry.name: np.asarray([fields[entry.name]], dtype=np.int64)
                                         for entry in self.session.get_inputs()})[0][0]
        weight = np.exp(logits - max(logits))
        probs = weight / weight.sum()
        return float(probs[self.labels["entailment"]]), float(probs[self.labels["contradiction"]])


def run(path: Path, digest: str, folder: Path) -> dict:
    suite = load_suite(path, digest)
    verified_hashes = {}
    for name, expected in ASSET_HASHES.items():
        with (folder / name).open("rb") as asset:
            actual = sha256()
            for block in iter(lambda: asset.read(1_048_576), b""):
                actual.update(block)
        if actual.hexdigest() != expected:
            raise ValueError(f"Local experiment artifact digest changed: {name}")
        verified_hashes[name] = actual.hexdigest()
    model = LocalNli(folder)
    rows: dict[str, list] = {"atomic-rules": [], "provenance-only-nli": [], "guarded-local-nli": []}
    gates: dict[str, Counter] = {}
    started = monotonic()
    for case in suite.cases:
        tally = gates.setdefault(case.label, Counter())
        original, batch = test_intake(case)
        raw = _create(Document(
            title=case.submission.title, text=case.submission.text, source_url=case.submission.source_url,
            symbols=case.submission.symbols, hypothetical=case.submission.hypothetical,
            retrieved_at=REFERENCE_TIME, published_at=(REFERENCE_TIME - timedelta(days=case.submission.days_ago)
                                                      if case.submission.days_ago is not None else None),
        ))
        sources = {
            row.id: row for row in (*batch.evidence, *batch.changed) if row.id != raw.id
        }
        tally["cases"] += 1
        pure = original
        guarded = original
        if original == "withheld" and raw.status != "hypothetical" and raw.published_at:
            # Honour the hard screen and retain any deterministic contradiction.
            active = {item.id: item for item in sources.values()}
            signed = [item for item in active.values() if item.status == "verified" and _primary(item)
                      and _scope_matches(raw, item)]
            original_decision = assess([Document(
                title=case.submission.title, text=case.submission.text, source_url=case.submission.source_url,
                symbols=case.submission.symbols, hypothetical=case.submission.hypothetical,
                retrieved_at=REFERENCE_TIME, published_at=raw.published_at,
            )], batch.evidence).evidence[0]
            if original_decision.status == "unverified" and not _HARD_FLAGS.intersection(raw.flags):
                eligible = [
                    item for item in signed
                    if raw.source_url is None or (
                        raw.source_url == item.source_url and raw.published_at.date() == item.published_at.date()
                    )
                ][:4]
                tally["cases_with_eligible_source"] += bool(eligible)
                matches = []
                for item in eligible:
                    scores = model(item.passage, raw.passage)
                    if scores is not None:
                        matches.append((item, scores))
                        tally["premise_pairs_inferred"] += 1
                if any(contra >= CONTRADICTION_THRESHOLD for _, (_, contra) in matches):
                    tally["contradiction_veto"] += 1
                else:
                    accepted = [(item, confidence) for item, (confidence, _) in matches if confidence >= ENTAILMENT_THRESHOLD]
                    if accepted:
                        pure = "verified"
                        tally["nli_entailment"] += 1
                    if any(semantic_guard(item.passage, raw.passage) for item, _ in accepted):
                        guarded = "verified"
                        tally["passed_precision_guard"] += 1
        for label, actual in (("atomic-rules", original), ("provenance-only-nli", pure), ("guarded-local-nli", guarded)):
            rows[label].append((case.expected, actual))
    return {
        "suite_id": suite.suite_id, "suite_sha256": digest, "application_commit": commit(),
        "run_at": datetime.now(timezone.utc).isoformat(), "wall_ms": round((monotonic() - started) * 1000),
        "model": "cross-encoder/nli-deberta-v3-small", "revision": REVISION,
        "entailment_threshold": ENTAILMENT_THRESHOLD, "contradiction_threshold": CONTRADICTION_THRESHOLD,
        "artifact_sha256": verified_hashes,
        "provider_calls": 0, "local_cpu_inference": True, "model_admission_in_production": False,
        "gate_counts_by_class": gates, "variants": {label: summarize(values) for label, values in rows.items()},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.suite, args.sha256, args.model_dir), indent=2))


if __name__ == "__main__":
    main()
