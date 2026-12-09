#!/usr/bin/env python3
"""Inspect existing public results without starting research or using model quota."""

import argparse
import json
from collections import Counter

import httpx


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id")
    parser.add_argument("--url", default="https://markinit.vercel.app")
    parser.add_argument("--shock", action="store_true")
    args = parser.parse_args()
    with httpx.Client(base_url=args.url, timeout=20) as client:
        endpoint = "shocks" if args.shock else "research"
        response = client.get(f"/api/{endpoint}/{args.run_id}")
        response.raise_for_status()
        run = response.json()
        if run["state"] != "complete":
            raise SystemExit(f"Run state {run['state']}")
        value = run["result"]
        report = {"run_id": args.run_id, "provenance": value["provenance"]}
        if args.shock:
            report.update(
                status=value["status"], evidence_flags=[item["flags"] for item in value["evidence"]],
                previous_forecast=value["previous_forecast"]["probability"], forecast=value["revised_forecast"]["probability"],
                same_holdings=value["previous_portfolio"]["positions"] == value["revised_portfolio"]["positions"],
                event_conditioned=value["event_conditioned_forecast"], reasons=value["reasons"],
            )
        else:
            audit = client.get(f"/api/audit/{args.run_id}")
            audit.raise_for_status()
            events = audit.json()["events"]
            stages = []
            for event in events:
                if event["inference"]:
                    trace = event["inference"]
                    stages.append({
                        "stage": event["stage"], "role": event["actor"],
                        **{key: trace.get(key) for key in (
                            "source", "provider", "model", "response_id", "input_tokens",
                            "output_tokens", "latency_ms", "failure",
                        )},
                    })
            report.update(
                mode=value["debate"]["thesis"]["mode"], usage=value["debate"]["metrics"],
                stages=stages, sources=Counter(stage["source"] for stage in stages),
                forecast=value["forecast"]["probability"],
                positions=len(value["portfolio"]["positions"]),
            )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
