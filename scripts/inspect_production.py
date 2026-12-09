#!/usr/bin/env python3
"""Inspect existing public results without starting research or using model quota."""

import argparse
import json
from collections import Counter
from urllib.parse import urlsplit

import httpx


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id")
    parser.add_argument("--url", default="https://markinit.vercel.app")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--shock", action="store_true")
    modes.add_argument("--showcase", action="store_true",
                       help="Verify the default recorded page combines a complete provider panel and Yahoo prices.")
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
                event_conditioned=value["event_conditioned_forecast"],
                observed_policy_window=value.get("policy_market_observation"), reasons=value["reasons"],
            )
        else:
            audit = client.get(f"/api/audit/{args.run_id}")
            audit.raise_for_status()
            events = audit.json()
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
            market, forecast, portfolio = value["market"], value["forecast"], value["portfolio"]
            evidence = {item["id"]: item for item in value["evidence"]}
            claims = [claim for argument in value["debate"]["arguments"] for claim in argument["claims"]]
            exact_claim_refs = sum(
                1 for claim in claims
                if (proof := evidence.get(claim["evidence_id"])) and proof["status"] == "verified"
                and claim["quote"] in proof["passage"]
            )
            report.update(
                mode=value["debate"]["thesis"]["mode"], usage=value["debate"]["metrics"],
                stages=stages, sources=Counter(stage["source"] for stage in stages),
                forecast=forecast["probability"], horizon=forecast["horizon_sessions"], as_of=forecast["as_of"],
                market_source=market["source_url"] if market else None,
                incomplete_sessions=market.get("incomplete_sessions", []) if market else [],
                positions=len(portfolio["positions"]), stress_cases=len(portfolio["stress"]),
                exact_claim_references=exact_claim_refs, total_claim_references=len(claims),
            )
            if args.showcase:
                homepage = client.get("/api/recorded").raise_for_status().json()
                report["homepage"] = homepage
                panel = {(stage["stage"], stage["role"]) for stage in stages
                         if stage["source"] == "live" and not stage["failure"]}
                roles = {"bull", "bear", "skeptic"}
                expected = {(stage, role) for stage in ("analysis", "challenge") for role in roles}
                expected.add(("judge", "judge"))
                if not (
                    homepage and homepage["run_id"] == args.run_id and report["mode"] == "frontier"
                    and panel == expected and len(stages) == len(expected)
                    and forecast["probability"] is not None and market and market["price_type"] == "adjusted_close"
                    and urlsplit(market["source_url"]).hostname == "finance.yahoo.com"
                    and portfolio["positions"] and portfolio["stress"] and exact_claim_refs == len(claims)
                ):
                    print(json.dumps(report, indent=2))
                    raise SystemExit("Recorded showcase did not meet the verification criteria.")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
