#!/usr/bin/env python3
"""Run an authorized ChatGPT-plan panel and fail if any role falls back or uses cache."""

import argparse
import json
import os
from statistics import median
from urllib.parse import urlsplit

import httpx

from evaluate import run

PANEL = ("bull", "bear", "quant", "skeptic")
REQUIRED = {(role, stage) for role in PANEL for stage in ("analysis", "challenge", "revision")} | {
    ("judge", "judge")
}
PREFERRED = ("gpt-6.2-sol", "gpt-6.1-sol", "gpt-6.1-terra")


def inspect(result: dict, events: list[dict], wall_ms: int) -> dict:
    records = {}
    for event in events:
        key = (event["actor"], event["stage"])
        if key in REQUIRED and event.get("argument"):
            records[key] = event
    calls = []
    for role, stage in sorted(REQUIRED):
        found = records.get((role, stage), {})
        inference = found.get("inference") or {}
        argument = found.get("argument") or {}
        calls.append({
            "role": role, "stage": stage, **inference,
            "argument_id": argument.get("id"),
            "citations": argument.get("evidence_ids", []),
            "grounded_statements": len(argument.get("claims", [])),
        })
    arguments = result["debate"]["arguments"]
    by_id = {record["id"]: record for record in arguments}
    openings = [item for item in arguments if item["round"] == 1]
    objections = [item for item in arguments if item["round"] == 2]
    revisions = [item for item in arguments if item["round"] == 3]
    verified_evidence = {item["id"] for item in result["evidence"] if item["status"] == "verified"}
    opening_roles = {item["role"] for item in openings}
    cross_role = sum(
        any(key in by_id and by_id[key]["round"] == 1 and by_id[key]["role"] != item["role"]
            for key in item["challenges"])
        for item in objections
    )
    linked_revisions = sum(
        item["revises"] in by_id and by_id[item["revises"]]["role"] == item["role"]
        for item in revisions
    )
    citations_allowed = all(set(item["evidence_ids"]) <= verified_evidence for item in arguments)
    latencies = [item["latency_ms"] for item in calls if item.get("latency_ms") is not None]
    live = sum(item.get("source") == "live" and item.get("provider") == "chatgpt" for item in calls)
    accounted = all(item.get("input_tokens") is not None and item.get("output_tokens") is not None for item in calls)
    mode = result["debate"]["thesis"]["mode"]
    return {
        "run_id": result["run_id"],
        "mode": mode,
        "fresh_chatgpt_panel_complete": mode == "frontier" and live == len(REQUIRED),
        "live_chatgpt_panel_calls": live,
        "required_panel_calls": len(REQUIRED),
        "research_wall_ms": wall_ms,
        "median_panel_call_ms": median(latencies) if latencies else None,
        "usage_complete_for_panel": accounted,
        "metrics": result["debate"]["metrics"],
        "roles_and_structure": {
            "independent_opening_roles": sorted(opening_roles),
            "distinct_opening_texts": len({item["analysis"] for item in openings}),
            "cross_role_challenges": cross_role,
            "revisions_linked_to_opening": linked_revisions,
            "revisions_with_cited_evidence": sum(bool(item["evidence_ids"]) for item in revisions),
            "all_citations_admitted": citations_allowed,
            "human_semantic_review_required": True,
        },
        "calls": calls,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:19656")
    parser.add_argument("--symbol", default="RELIANCE")
    parser.add_argument("--model", help="Model ID from the authorized account's catalog")
    parser.add_argument("--allow-live", action="store_true")
    args = parser.parse_args()
    if not args.allow_live or os.getenv("MARKINIT_DISABLE_LIVE_INFERENCE") == "1":
        print(json.dumps({"status": "blocked", "reason": "Live panel audit requires explicit authorization."}))
        return 2
    url = urlsplit(args.url)
    if url.scheme != "http" or url.hostname != "127.0.0.1":
        parser.error("Use the private Markinit loopback server.")
    with httpx.Client(base_url=args.url, timeout=45) as client:
        settings = client.get("/api/settings").raise_for_status().json()
        chatgpt = next(item for item in settings["providers"] if item["id"] == "chatgpt")
        if not settings["editable"] or not chatgpt["connected"]:
            print(json.dumps({"status": "blocked", "reason": "Authorized ChatGPT account consent is required."}))
            return 2
        catalog = client.get("/api/settings/models/chatgpt").raise_for_status().json()["models"]
        by_id = {item["id"]: item for item in catalog}
        model_id = args.model or next((name for name in PREFERRED if name in by_id), None)
        if model_id not in by_id:
            print(json.dumps({"status": "blocked", "reason": "No requested test model is in the account catalog.",
                              "available_models": list(by_id)}))
            return 2
        model = by_id[model_id]
        profile = {"provider": "chatgpt", "model": model_id,
                   "effort": "low" if "low" in model["reasoning_efforts"] else None}
        previous = {key: settings[key] for key in ("default", "roles")}
        client.put("/api/settings", json={"default": profile, "roles": {}}).raise_for_status()
        try:
            result, lat = run(client, "research", {"symbol": args.symbol, "refresh": True})
            events = client.get(f"/api/audit/{result['run_id']}").raise_for_status().json()
            report = inspect(result, events, lat)
            print(json.dumps(report, indent=2))
        finally:
            client.put("/api/settings", json=previous).raise_for_status()
    return int(not report["fresh_chatgpt_panel_complete"])


if __name__ == "__main__":
    raise SystemExit(main())
