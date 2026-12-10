"""Research, shock, audit and evidence endpoints for the same-origin desk."""

import asyncio
import hmac
import logging
import os
from contextlib import nullcontext
from functools import wraps
from hashlib import sha256
from time import monotonic
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from psycopg import OperationalError
from psycopg_pool import PoolTimeout
from pydantic import Field

from .cloud_runs import execute as execute_cloud
from .cloud_runs import run_slot
from .contracts import CompanyResearch, Contract, RunEvent, ShockRequest, utcnow
from .desk import Desk
from .inference_budget import live_inference_disabled
from .market_input import (
    MarketInput,
    expected_market_session,
    public_market_enabled,
    snapshot_bundle_info,
    snapshot_dir,
)
from .universe import COMPANIES

router = APIRouter()
TERMINAL = {"complete", "failed"}
HOMEPAGE_COMPANY = "TCS"
log = logging.getLogger(__name__)


def retry_archive_read(fn):
    """Retry a disconnected read once; never repeat a write or inference."""
    @wraps(fn)
    def read(*args, **kwargs):
        for attempt in range(2):
            try:
                return fn(*args, **kwargs)
            except (OperationalError, PoolTimeout) as exc:
                log.warning("Archive read connection failure (%s), attempt %s", type(exc).__name__, attempt + 1)
                if attempt:
                    raise HTTPException(503, "The archive database is temporarily unavailable. Retry shortly.",
                                        headers={"Retry-After": "2"}) from exc
    return read



class ResearchRequest(Contract):
    symbol: str = Field(pattern=r"^[A-Za-z0-9]{1,20}$")
    refresh: bool = False


class ShockInput(ShockRequest):
    baseline_run_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class Withdrawal(Contract):
    reason: str = Field(min_length=5, max_length=240)


def desk(request: Request) -> Desk:
    return request.app.state.desk

def budget(request: Request):
    engine = desk(request)
    if len(engine.tasks) >= 16:
        raise HTTPException(503, "The research queue is full. Try again shortly.")
    request.app.state.run_limiter.admit(request)


def row_for(engine: Desk, run_id: str, kind: str | None = None):
    row = engine.store.get(run_id)
    if row and row["kind"] == "research" and row["state"] == "complete" and not row["result"]:
        source_id = engine.store.replay_source(run_id)
        if source_id:
            row = engine.store.get(source_id)
            if engine.store.invalid_graph_members(source_id).intersection(engine.store.used_members(source_id)):
                raise HTTPException(409, "The recorded analysis needs revalidation.")
    if row is None or (kind and row["kind"] != kind):
        raise HTTPException(404, "Run not found.")
    result = row["result"] or {}
    if os.getenv("MARKINIT_PUBLIC_DEPLOYMENT") == "1" and not public_market_enabled() and (
        result.get("market") or (result.get("forecast") or {}).get("probability") is not None
        or (result.get("previous_forecast") or {}).get("probability") is not None
        or (result.get("revised_forecast") or {}).get("probability") is not None
        or result.get("policy_market_observation")
    ):
        raise HTTPException(410, "This archive relies on an inactive public market feed.")
    return row

@router.get("/api/health")
def health(request: Request):
    settings = request.app.state.settings
    profiles = settings.view(allow_local=False)
    selected = [profiles["default"], *profiles["roles"].values()]
    available = {provider["id"] for provider in profiles["providers"] if provider["connected"]}
    return {
        "status": "ok", "mode": "paper", "version": request.app.version,
        "public_deployment": os.getenv("MARKINIT_PUBLIC_DEPLOYMENT") == "1",
        "application_commit": desk(request).release,
        "frontier_configured": not live_inference_disabled() and any(
            choice and choice["provider"] in available for choice in selected
        ),
    }

@router.get("/api/companies")
def companies():
    return list(COMPANIES.values())


@router.get("/api/market/version")
async def market_version():
    if os.getenv("MARKINIT_PUBLIC_DEPLOYMENT") != "1":
        return None
    expected = expected_market_session(utcnow())
    market, session = await MarketInput().approved_bundle(expected)
    if session is None:
        return None
    return {**snapshot_bundle_info(market), "expected_session": expected}


@router.get("/api/market/latest/{symbol}")
async def latest_market(symbol: str):
    if (symbol not in COMPANIES or os.getenv("MARKINIT_PUBLIC_DEPLOYMENT") != "1"
            or not snapshot_dir(public=True)):
        return None
    try:
        return await MarketInput().get(symbol)
    except (LookupError, OSError, ValueError):
        return None

@router.get("/api/recorded")
@retry_archive_read
def recorded(request: Request, symbol: str | None = Query(default=None, pattern=r"^[A-Z0-9]{1,20}$")):
    if os.getenv("MARKINIT_PUBLIC_DEPLOYMENT") != "1":
        return None
    engine = desk(request)
    row = engine.store.latest(symbol, frontier=True, prefer_priced=True, allow_priced=public_market_enabled(),
                              allow_priced_mixed=True, preferred_symbol=HOMEPAGE_COMPANY if symbol is None else None)
    if row is None and symbol is not None:
        # For an explicitly selected issuer, expose an archived full analyst panel
        # with its honest mixed-mode label if only the judge fell back.
        row = engine.store.latest(symbol, frontier=True, prefer_priced=True,
                                  allow_priced=public_market_enabled(), allow_priced_mixed=True,
                                  allow_analyst_mixed=True)
    if row is None:
        return None
    events = engine.store.events(row["id"])
    models = sorted({event.inference.model for event in events
                     if event.inference and event.inference.model and event.inference.source == "live"})
    return {"run_id": row["id"], "symbol": row["symbol"], "executed_at": row["created_at"], "models": models,
            "mode": row["result"]["debate"]["thesis"]["mode"]}

@router.post("/api/research", status_code=202)
async def run_research(data: ResearchRequest, request: Request):
    engine = desk(request)
    symbol = data.symbol.upper()
    if symbol not in COMPANIES:
        raise HTTPException(404, "Company is outside the supported research universe.")
    cloud = engine.store.postgres
    reservation_id = uuid4().hex if cloud else None
    with (run_slot(request, symbol, reservation_id, coalesce=not data.refresh) if cloud else nullcontext()) as active:
        if active:
            return {"run_id": active, "replayed": True}
        if not cloud:
            budget(request)
        run_id = engine.store.create("research", symbol, run_id=reservation_id)
        engine.store.event(run_id, RunEvent(
            stage="run", actor="desk", state="queued", message=f"Research queued for {symbol}.",
        ))
        async def task():
            await engine.research(run_id, symbol, data.refresh)
        if cloud:
            await execute_cloud(engine, run_id, task)
        else:
            engine.schedule(run_id, task)
    source = engine.store.replay_source(run_id) if cloud else None
    return {"run_id": source or run_id, "replayed": source is not None}

@router.post("/api/research/{source_id}/retry-judge", status_code=202)
async def retry_judge(source_id: str, request: Request, authorization: str | None = Header(default=None)):
    require_operator(authorization)
    if os.getenv("MARKINIT_PUBLIC_DEPLOYMENT") != "1":
        raise HTTPException(404, "Endpoint unavailable.")
    engine = desk(request)
    source = row_for(engine, source_id, "research")
    if not source["result"] or source["id"] != source_id:
        raise HTTPException(409, "A complete original research record is required.")
    # Deduplicate repeated operator submissions, including a lost HTTP reply.
    run_id = sha256(f"judge-recovery:{source_id}".encode()).hexdigest()[:32]
    with run_slot(request, source["symbol"], run_id) if engine.store.postgres else nullcontext():
        existing = engine.store.get(run_id)
        if existing:
            if existing["kind"] != "research" or existing["baseline_id"] != source_id:
                raise HTTPException(409, "Recovery identifier is already in use.")
            return {"run_id": run_id, "replayed": True}
        if not engine.store.postgres:
            budget(request)
        engine.store.create("research", source["symbol"], source_id, run_id=run_id)

        async def task():
            await engine.recover_judge(run_id, source_id)

        if engine.store.postgres:
            await execute_cloud(engine, run_id, task)
        else:
            engine.schedule(run_id, task)
    return {"run_id": run_id, "replayed": False}


@router.get("/api/research/{run_id}")
@retry_archive_read
def research_status(run_id: str, request: Request):
    row = row_for(desk(request), run_id, "research")
    return {key: row[key] for key in ("state", "result", "error")}

@router.post("/api/shocks", status_code=202)
async def run_shock(data: ShockInput, request: Request):
    engine = desk(request)
    row = row_for(engine, data.baseline_run_id, "research")
    if not row["result"]:
        raise HTTPException(409, "Complete baseline research before submitting a market shock.")
    cloud = engine.store.postgres
    reservation_id = uuid4().hex if cloud else None
    with run_slot(request, row["symbol"], reservation_id) if cloud else nullcontext():
        if not cloud:
            budget(request)
        baseline = CompanyResearch.model_validate(row["result"])
        shock = ShockRequest.model_validate(data.model_dump(exclude={"baseline_run_id"}))
        run_id = engine.store.create("shock", baseline.company.symbol, baseline.run_id, run_id=reservation_id)
        engine.store.event(run_id, RunEvent(
            stage="shock", actor="desk", state="queued", message="Market shock queued for evaluation.",
        ))
        async def task():
            await engine.shock(run_id, baseline, shock)
        if cloud:
            await execute_cloud(engine, run_id, task)
        else:
            engine.schedule(run_id, task)
    return {"run_id": run_id, "replayed": False}

@router.get("/api/shocks/{run_id}")
@retry_archive_read
def shock_status(run_id: str, request: Request):
    engine = desk(request)
    row = row_for(engine, run_id, "shock")
    result = row["result"]
    if result:
        scenario = result.get("hypothetical_policy_forecast")
        if scenario and engine.store.invalid_graph_members(run_id).intersection(scenario["evidence_ids"]):
            result["hypothetical_policy_forecast"] = None
            result["reasons"].insert(0, "Historical scenario evidence changed. Reevaluate the scenario.")
    if result and result["status"] == "verified":
        invalid = engine.store.invalid_graph_members(run_id)
        lost_proof = [
            item for item in result["evidence"]
            if invalid.intersection(item["corroborates"])
        ]
        if lost_proof:
            result["status"] = "withdrawn"
            result["reasons"].insert(0, "Supporting evidence changed after this run. "
                                        "The previous comparison remains in the audit history.")
            for item in lost_proof:
                item["status"] = "withdrawn"
            for original in result.get("source_evidence", []):
                if original["id"] in invalid:
                    original["status"] = "withdrawn"
        conditioned = result.get("event_conditioned_forecast")
        if conditioned and invalid.intersection(conditioned["evidence_ids"]):
            result["event_conditioned_forecast"] = None
            result["reasons"].insert(0, "A source used by the event-conditioned comparison changed. "
                                        "The comparison is held pending revalidation.")
        observation = result.get("policy_market_observation")
        if observation and observation["evidence_id"] in invalid:
            result["policy_market_observation"] = None
    return {key: row[key] for key in ("state", "result", "error")}

@router.get("/api/research/{run_id}/events")
async def stream(
    run_id: str, request: Request,
    last_event_id: str | None = Header(default=None),
    after: int = Query(default=0, ge=0, le=10**15),
):
    engine = desk(request)
    run_id = row_for(engine, run_id)["id"]
    if request.app.state.active_streams >= 20:
        raise HTTPException(429, "The live stream queue is full. Use the audit timeline until a slot opens.")
    if last_event_id and last_event_id.isascii() and last_event_id.isdigit() and len(last_event_id) <= 15:
        after = max(after, int(last_event_id))

    async def messages():
        request.app.state.active_streams += 1
        try:
            cursor = after
            next_ping = monotonic()
            deadline = next_ping + 140
            while monotonic() < deadline and not await request.is_disconnected():
                for event in engine.store.events(run_id, cursor):
                    cursor = event.seq
                    yield f"id: {cursor}\ndata: {event.model_dump_json()}\n\n"
                row = engine.store.get(run_id)
                if row["state"] in TERMINAL:
                    for event in engine.store.events(run_id, cursor):
                        yield f"id: {event.seq}\ndata: {event.model_dump_json()}\n\n"
                    yield f'event: done\ndata: {{"state":"{row["state"]}"}}\n\n'
                    return
                if monotonic() >= next_ping:
                    yield ": keepalive\n\n"
                    next_ping = monotonic() + 10
                await asyncio.sleep(0.35)
        finally:
            request.app.state.active_streams -= 1

    return StreamingResponse(messages(), media_type="text/event-stream", headers={
        "X-Accel-Buffering": "no",
    })

@router.get("/api/graph/{run_id}")
def graph(run_id: str, request: Request):
    engine = desk(request)
    run_id = row_for(engine, run_id)["id"]
    result = engine.graph_for(run_id)
    if result is None:
        raise HTTPException(409, "The evidence graph is still being assembled.")
    return result

@router.get("/api/audit/{run_id}")
def audit(run_id: str, request: Request, after: int = Query(default=0, ge=0, le=10**15)):
    engine = desk(request)
    run_id = row_for(engine, run_id)["id"]
    return engine.store.events(run_id, after)

@router.get("/api/revisions/{run_id}")
def revisions(run_id: str, request: Request):
    engine = desk(request)
    run_id = row_for(engine, run_id)["id"]
    return engine.store.revisions(run_id)

@router.get("/api/graph/{run_id}/market/{node_id}")
def market_input(run_id: str, node_id: str, request: Request):
    engine = desk(request)
    run_id = row_for(engine, run_id)["id"]
    if os.getenv("MARKINIT_PUBLIC_DEPLOYMENT") == "1" and not public_market_enabled():
        raise HTTPException(404, "No approved public market feed is configured.")
    series = engine.store.market_input(run_id, node_id)
    if series is None:
        raise HTTPException(404, "No market snapshot for this node.")
    return series

def require_operator(authorization: str | None):
    key = os.getenv("MARKINIT_ADMIN_TOKEN")
    if not key or not authorization or not hmac.compare_digest(
        authorization.encode(), f"Bearer {key}".encode()
    ):
        raise HTTPException(404, "Endpoint unavailable.")


@router.post("/api/evidence/{evidence_id}/withdraw")
async def withdraw(
    evidence_id: str, data: Withdrawal, request: Request,
    authorization: str | None = Header(default=None),
):
    if desk(request).store.postgres:
        raise HTTPException(404, "Endpoint unavailable.")
    require_operator(authorization)
    try:
        revision_id, affected = await desk(request).withdraw(evidence_id, data.reason)
    except KeyError:
        raise HTTPException(404, "Evidence item not found.") from None
    return {"revision_id": revision_id, "affected_runs": affected}

