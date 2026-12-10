"""Fill authorized public replay records without bypassing normal budgets or cache."""

import argparse
import json
from time import monotonic, sleep

import httpx

DEFAULT_URL = "https://markinit.vercel.app"


def verify(client: httpx.Client, identifier: str, expected_session: str, required_provider: str | None):
    archive = client.get(f"/api/research/{identifier}").raise_for_status().json()
    if archive["state"] != "complete":
        raise ValueError(f"Research is {archive['state']}")
    result = archive["result"]
    forecast, market, portfolio = result["forecast"], result["market"], result["portfolio"]
    debate = result["debate"]
    stages = [
        event["inference"] for event in client.get(f"/api/audit/{identifier}").raise_for_status().json()
        if event.get("inference") and event["stage"] in {"analysis", "challenge", "judge"}
    ]
    claims = [claim for argument in debate["arguments"] for claim in argument["claims"]]
    evidence = {item["id"]: item for item in result["evidence"]}
    providers = sorted({item["provider"] for item in stages if item["source"] == "live"})
    if (
        debate["thesis"]["mode"] != "frontier" or not stages or any(item["source"] != "live" for item in stages)
        or not market or forecast["probability"] is None or forecast["as_of"] != expected_session
        or not portfolio["positions"] or not portfolio["stress"] or not claims
        or any(not (proof := evidence.get(claim["evidence_id"])) or proof["status"] != "verified"
               or claim["quote"] not in proof["passage"] for claim in claims)
        or (required_provider and required_provider not in providers)
    ):
        raise ValueError("Run does not meet the verified recording criteria")
    return {
        "run_id": identifier, "symbol": result["company"]["symbol"], "session": forecast["as_of"],
        "probability": forecast["probability"], "horizon_sessions": forecast["horizon_sessions"],
        "positions": len(portfolio["positions"]), "stress_cases": len(portfolio["stress"]),
        "citation_references": len(claims), "providers": providers,
        "models": sorted({item.get("response_model") or item["model"] for item in stages}),
        "usage": debate["metrics"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument("--symbol", action="append")
    parser.add_argument("--require-provider", choices=("gemini", "groq"))
    parser.add_argument("--interval", type=int, default=61)
    parser.add_argument("--max-new", type=int, default=1, help="Maximum number of fresh recording attempts.")
    parser.add_argument("--start", action="store_true", help="Authorize new requests within the service's Free quotas.")
    args = parser.parse_args()
    if not args.start or not 0 <= args.interval <= 300 or not 0 <= args.max_new <= 6:
        parser.error("Use --start, an interval from 0 to 300 seconds and a fresh-run limit from 0 to 6.")
    with httpx.Client(base_url=args.url, timeout=180) as client:
        health = client.get("/api/health").raise_for_status().json()
        batch = client.get("/api/market/version").raise_for_status().json()
        if not health["frontier_configured"] or not batch:
            raise SystemExit("A configured Free provider and an authorized market batch are required.")
        available = {item["symbol"] for item in client.get("/api/companies").raise_for_status().json()}
        companies = args.symbol or sorted(available)
        if not set(companies) <= available:
            parser.error("Company is outside the supported research universe.")
        fresh = 0
        for index, symbol in enumerate(dict.fromkeys(companies)):
            recorded = client.get("/api/recorded", params={"symbol": symbol}).raise_for_status().json()
            if recorded and recorded.get("mode") == "frontier":
                try:
                    result = verify(client, recorded["run_id"], batch["session"], args.require_provider)
                except ValueError:
                    pass
                else:
                    print(json.dumps(result | {"reused": True}), flush=True)
                    continue
            if fresh >= args.max_new:
                print(json.dumps({"symbol": symbol, "status": "deferred", "reason": "Fresh recording limit reached"}), flush=True)
                continue
            sent = monotonic()
            fresh += 1
            request = client.post("/api/research", json={"symbol": symbol})
            request.raise_for_status()
            row = request.json()
            try:
                result = verify(client, row["run_id"], batch["session"], args.require_provider)
            except ValueError as exc:
                print(json.dumps({"symbol": symbol, "run_id": row["run_id"], "status": "incomplete", "reason": str(exc)}))
                raise SystemExit("Stopped without retrying; inspect the saved run before continuing.") from None
            result["reused"] = row["replayed"]
            print(json.dumps(result), flush=True)
            if index + 1 < len(companies) and not row["replayed"]:
                sleep(max(0, args.interval - (monotonic() - sent)))


if __name__ == "__main__":
    main()
