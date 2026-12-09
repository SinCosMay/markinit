#!/usr/bin/env python3
"""Estimate protocol tokens by replaying archived public argument text without model calls.

Supply PYTHONPATH for the desired code release. The optional o200k_base tokenizer
is a consistent estimator across both releases, not provider metering.
"""

import argparse
import asyncio
import json
import os
import re
from pathlib import Path

import httpx
import tiktoken

from markinit import debate
from markinit.contracts import Company, Evidence, Forecast
from markinit.provider import ProviderConfig, StructuredProvider


def recover(analysis: str) -> tuple[str, list[dict]]:
    prose, *sources = analysis.split("\nVerified passage [")
    if match := re.search(r"(?:[Ii]nterpretation|[Oo]bjection):\s*(.+)", prose, re.DOTALL):
        prose = match[1]
    elif ": " in prose:
        prose = prose.split(": ", 1)[-1]
    citations = []
    for part in sources:
        if match := re.match(r'([^\]]+)\]: “([\s\S]+)”$', part):
            citations.append({"evidence_id": match[1], "quote": match[2], "claim": None})
    return prose, citations


async def replay(recording: dict, variant: str) -> dict:
    encoder = tiktoken.get_encoding("o200k_base")
    arguments = {(arg["role"], arg["round"]): arg for arg in recording["debate"]["arguments"]}
    metering = []
    events = []
    pairs = ("bull", "bear", "skeptic")

    async def emit(event):
        events.append(event)

    async def exchange(request: httpx.Request) -> httpx.Response:
        if request.url.host != "offline-replay.invalid":
            raise AssertionError("Replay attempted to leave its transport")
        envelope = json.loads(request.content)
        schema = envelope["response_format"]["json_schema"]
        message = json.loads(envelope["messages"][1]["content"])
        name = schema["name"]
        rank = {"OpeningAnalysis": 1, "PeerChallenge": 2, "RevisedAnalysis": 3,
                "EvidenceJudgment": 4, "CompactOpening": 1, "CompactChallenge": 2, "CompactJudgment": 4}[name]
        if name.startswith("Compact"):
            if name == "CompactOpening" and "challenge" in message:
                rank = 3
                role = next((peer for peer in pairs if
                             any(recover(arguments[peer, step]["analysis"])[0][:230] == message["view"]
                                 for step in (1, 3))), pairs[0])
            else:
                role = "judge" if rank == 4 else pairs[len([x for x in metering if x["stage"] == rank])]
            view_name = {"bullish": "up", "neutral": "neutral", "bearish": "down"}
        else:
            role = message.get("role", "judge")
        entry = arguments[role, rank]
        prose, citations = recover(entry["analysis"])
        if name.startswith("Compact"):
            allowed = list(message["facts"])
            facts = [
                key for key, source in message["facts"].items()
                if any(citation["quote"] in source[0] or source[0] in citation["quote"] for citation in citations)
            ][:2]
            facts = facts or allowed[:1]
            if name == "CompactOpening":
                answer = {"view": view_name[entry["stance"]], "text": prose[:230], "facts": facts}
            elif name == "CompactChallenge":
                revised = arguments[role, 3]
                revised_text, _ = recover(revised["analysis"])
                answer = {
                    "text": prose[:185], "facts": facts,
                    "change": {"view": view_name[revised["stance"]], "text": revised_text[:230], "facts": facts},
                }
            else:
                hi = recording["debate"]["thesis"]["explanation_hi"].split("समीक्षक की अप्रमाणित व्याख्या: ")[-1].split("\n")[0]
                answer = {"view": view_name[entry["stance"]], "english": prose[:300], "hindi": hi[:300], "facts": facts}
        else:
            if name in {"OpeningAnalysis", "RevisedAnalysis"}:
                answer = {"stance": entry["stance"], "interpretation": prose[:600], "citations": citations}
                if rank == 3:
                    answer["addressed_challenge_id"] = message["incoming_challenge"]["id"]
            elif name == "PeerChallenge":
                answer = {"target_id": message["peer_opening"]["id"], "objection": prose[:600], "citations": citations}
            else:
                hi = recording["debate"]["thesis"]["explanation_hi"].split("समीक्षक की अप्रमाणित व्याख्या: ")[-1].split("\n")[0]
                finalists = message.get("finalist_ids") or [a["id"] for a in message["arguments"] if a["round"] == 3]
                answer = {"summary_en": prose[:600], "summary_hi": hi[:600], "citations": citations,
                          "argument_ids": finalists, "disagreements": []}
        output = json.dumps(answer, ensure_ascii=False, separators=(",", ":"))
        input_tokens = sum(len(encoder.encode(item["content"])) for item in envelope["messages"])
        input_tokens += len(encoder.encode(json.dumps(schema, separators=(",", ":"), ensure_ascii=False))) + 12
        output_tokens = len(encoder.encode(output))
        metering.append({"stage": rank, "input": input_tokens, "output": output_tokens, "request_bytes": len(request.content)})
        return httpx.Response(200, json={
            "choices": [{"message": {"content": output}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": input_tokens, "completion_tokens": output_tokens},
        })

    # Every provider client has an in-process transport. Removing the pause
    # here cannot issue a live request and lets the paused protocol be replayed.
    os.environ.pop("MARKINIT_DISABLE_LIVE_INFERENCE", None)
    transport = httpx.MockTransport(exchange)

    def provider(config, **kwargs):
        return StructuredProvider(config, transport=transport, **kwargs)

    debate.StructuredProvider = provider
    args = (
        Company.model_validate(recording["company"]),
        [Evidence.model_validate(item) for item in recording["evidence"]],
        Forecast.model_validate(recording["forecast"]),
        emit,
    )
    config = {"default": ProviderConfig(
        api_key="synthetic-replay-only", model="replay-fixture", base_url="https://offline-replay.invalid/v1",
        cache_size=0, max_output_tokens=512,
    )}
    if variant == "compact":
        from markinit.compact_debate import deliberate_compact

        result = await deliberate_compact(*args, configurations=config, provider_factory=provider)
    else:
        result = await debate.deliberate(*args, configurations=config)
    return {
        "recording_run_id": recording["run_id"], "variant": variant, "outbound_network_calls": 0,
        "method": "o200k_base on reconstructed input messages, response schema, 12 framing tokens, and replay output",
        "requests_replayed": len(metering),
        "validated_replayed_stages": sum(event.inference is not None and event.inference.source == "live" for event in events),
        "validation_failures": result.metrics.failures,
        "input_token_estimate": sum(row["input"] for row in metering),
        "output_token_estimate": sum(row["output"] for row in metering),
        "total_token_estimate": sum(row["input"] + row["output"] for row in metering),
        "request_bytes": sum(row["request_bytes"] for row in metering),
        "published_grounded_statements": len({claim.id for arg in result.arguments for claim in arg.claims}),
        "independent_openings": sum(event.stage == "analysis" and bool(event.argument) for event in events),
        "directed_challenges": sum(bool(arg.challenges) for arg in result.arguments),
        "separate_judge": result.arguments[-1].role == "judge",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recording", type=Path, required=True)
    parser.add_argument("--variant", choices=("baseline", "compact"), required=True)
    args = parser.parse_args()
    report = asyncio.run(replay(json.loads(args.recording.read_text()), args.variant))
    print(json.dumps(report, indent=2))
    if report["validation_failures"] or report["requests_replayed"] != report["validated_replayed_stages"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
