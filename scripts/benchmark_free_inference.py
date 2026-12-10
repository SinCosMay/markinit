"""Compare one model at a time on the same open synthetic compact-debate fixture."""

import argparse
import asyncio
import json
import os
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from time import monotonic

from markinit.compact_debate import deliberate_compact
from markinit.connectors import _attest
from markinit.contracts import utcnow
from markinit.evidence import assess
from markinit.free_inference import FREE_MODELS
from markinit.inference_budget import InferenceBudget
from markinit.provider import ProviderConfig, discover_models
from markinit.quant import forecast
from markinit.settings import CATALOG, ProviderSettings
from markinit.store import Store
from markinit.universe import COMPANIES


async def benchmark(args):
    settings = ProviderSettings()
    if args.catalog:
        endpoint = CATALOG[args.provider][2]
        config = ProviderConfig.for_connection(settings.key(args.provider), "", endpoint, args.provider)
        return [entry for entry in await discover_models(config) if entry["id"] in FREE_MODELS[args.provider]]

    config = await settings.config(args.provider, args.model)
    if not config:
        raise SystemExit("A verified Free project and model are required to benchmark live inference.")
    if args.ledger is None:
        raise SystemExit("--ledger is required for a live benchmark.")
    store = Store(str(args.ledger))
    now = utcnow() - timedelta(hours=1)
    sources = []
    for index, sentence in enumerate((
        "TCS consolidated net profit for Q2 FY2027 was INR 430 crore.",
        "TCS consolidated revenue for Q2 FY2027 declined 2% year-on-year.",
        "TCS consolidated revenue for Q2 FY2027 was INR 2700 crore.",
    ), start=1):
        sources.append(_attest(
            "nse", title="Synthetic benchmark fixture", text=sentence,
            source_url=f"https://www.nseindia.com/benchmark-{index}.pdf",
            published_at=now, kind="filing", symbols=["TCS"], publisher="Synthetic fixture",
        ))
    evidence = assess(sources, []).evidence
    indexed = {item.id: item for item in evidence}
    events = []

    async def emit(event):
        events.append(event)

    config = replace(config, cache_size=0)
    budget = InferenceBudget.from_env(store.path)
    started = monotonic()
    debate = await deliberate_compact(
        COMPANIES["TCS"], evidence, forecast("TCS", None, None), emit,
        configurations={"default": config}, hold_panel=True, budget=budget,
    )
    stages = [event for event in events if event.inference]
    claims = [claim for argument in debate.arguments for claim in argument.claims]
    openings = [event for event in stages if event.stage == "analysis" and event.inference.source == "live"]
    rebuttals = [event for event in stages if event.stage == "challenge" and event.inference.source == "live"]
    return {
        "input": "synthetic benchmark", "mode": debate.thesis.mode, "provider": args.provider, "model": args.model,
        "wall_seconds": round(monotonic() - started, 2), "metrics": debate.metrics.model_dump(),
        "live_openings": len(openings), "distinct_openings": len({event.argument.analysis for event in openings}),
        "directed_rebuttals": sum(bool(event.argument.challenges) for event in rebuttals),
        "live_judge": any(event.stage == "judge" and event.inference.source == "live" for event in stages),
        "claim_references": len(claims),
        "exact_verified_references": sum(
            indexed[claim.evidence_id].status == "verified" and claim.quote in indexed[claim.evidence_id].passage
            for claim in claims
        ),
        "stages": [event.model_dump(mode="json", include={"stage", "actor", "argument", "inference"}) for event in stages],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=FREE_MODELS, required=True)
    parser.add_argument("--model")
    parser.add_argument("--catalog", action="store_true")
    parser.add_argument("--ledger", type=Path)
    args = parser.parse_args()
    if not args.catalog and not args.model:
        parser.error("--model is required for inference")
    os.environ["MARKINIT_PUBLIC_DEPLOYMENT"] = "1"
    os.environ["MARKINIT_FREE_INFERENCE_ONLY"] = "1"
    os.environ.setdefault("MARKINIT_MODEL_TIMEOUT_SECONDS", "20")
    os.environ.setdefault("MARKINIT_DEBATE_TIMEOUT_SECONDS", "55")
    print(json.dumps(asyncio.run(benchmark(args)), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
