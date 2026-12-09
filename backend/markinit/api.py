"""Same-origin API for the research desk."""

import asyncio
import hmac
import os
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from time import monotonic

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field

from .contracts import CompanyResearch, Contract, RunEvent, ShockRequest, utcnow
from .desk import Desk
from .settings import ProviderSettings
from .settings_api import router as settings_router
from .store import Store
from .universe import COMPANIES

ROOT = Path(__file__).resolve().parents[2]
TERMINAL = {"complete", "failed"}


class ResearchRequest(Contract):
    symbol: str = Field(pattern=r"^[A-Za-z0-9]{1,20}$")
    refresh: bool = False


class ShockInput(ShockRequest):
    baseline_run_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class Withdrawal(Contract):
    reason: str = Field(min_length=5, max_length=240)


def create_app(db_path: str | None = None, static_path: Path | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        public = os.getenv("MARKINIT_PUBLIC_DEPLOYMENT") == "1"
        filename = "public.sqlite" if public else "markinit.sqlite"
        store = Store(db_path or os.getenv("MARKINIT_DB", str(ROOT / "data" / filename)))
        store.bind_profile("public" if public else "private")
        store.fail_abandoned()
        app.state.settings = ProviderSettings()
        app.state.desk = Desk(store, app.state.settings)
        app.state.write_times = defaultdict(deque)
        app.state.active_streams = 0
        try:
            yield
        finally:
            await app.state.desk.close()

    app = FastAPI(title="Markinit Research Desk", version="1.0", lifespan=lifespan)
    app.include_router(settings_router)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        issues = [{"loc": error["loc"], "msg": error["msg"], "type": error["type"]}
                  for error in exc.errors()]
        return JSONResponse({"detail": issues}, status_code=422)

    @app.middleware("http")
    async def response_headers(request: Request, call_next):
        if request.method in {"POST", "PUT"}:
            try:
                length = int(request.headers.get("content-length", "0"))
            except ValueError:
                return JSONResponse({"detail": "Invalid content length."}, status_code=400)
            if length <= 0:
                return JSONResponse({"detail": "A bounded JSON body is required."}, status_code=411)
            if length > 110_000:
                return JSONResponse({"detail": "Submission exceeds the request limit."}, status_code=413)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path != "/docs":
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                "font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; "
                "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
            )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def desk(request: Request) -> Desk:
        return request.app.state.desk

    def budget(request: Request):
        engine = desk(request)
        if len(engine.tasks) >= 16:
            raise HTTPException(503, "The research queue is full. Try again shortly.")
        now = monotonic()
        by_client = request.app.state.write_times
        for key in list(by_client):
            if now - by_client[key][-1] > 60:
                del by_client[key]
        client = request.client.host if request.client else "local"
        hits = by_client[client]
        while hits and now - hits[0] > 60:
            hits.popleft()
        if len(hits) >= 12:
            raise HTTPException(429, "Run quota reached. Try again in a minute.")
        hits.append(now)

    def row_for(engine: Desk, run_id: str, kind: str | None = None):
        row = engine.store.get(run_id)
        if row is None or (kind and row["kind"] != kind):
            raise HTTPException(404, "Run not found.")
        return row

    @app.get("/api/health")
    def health(request: Request):
        settings = request.app.state.settings
        profiles = settings.view(allow_local=False)
        selected = [profiles["default"], *profiles["roles"].values()]
        available = {provider["id"] for provider in profiles["providers"] if provider["connected"]}
        return {
            "status": "ok", "mode": "paper", "version": app.version,
            "application_commit": desk(request).release,
            "frontier_configured": any(choice and choice["provider"] in available for choice in selected),
        }

    @app.get("/api/companies")
    def companies():
        return list(COMPANIES.values())

    @app.post("/api/research", status_code=202)
    async def run_research(data: ResearchRequest, request: Request):
        engine = desk(request)
        symbol = data.symbol.upper()
        if symbol not in COMPANIES:
            raise HTTPException(404, "Company is outside the supported research universe.")
        if not data.refresh and not request.app.state.settings.editable:
            latest = engine.store.latest(symbol)
            if latest and latest["result"]:
                if (utcnow() - datetime.fromisoformat(latest["created_at"])).total_seconds() < 900:
                    return {"run_id": latest["id"], "replayed": True}
        budget(request)
        run_id = engine.store.create("research", symbol)
        engine.store.event(run_id, RunEvent(
            stage="run", actor="desk", state="queued", message=f"Research queued for {symbol}.",
        ))
        engine.schedule(run_id, lambda: engine.research(run_id, symbol, data.refresh))
        return {"run_id": run_id, "replayed": False}

    @app.get("/api/research/{run_id}")
    def research_status(run_id: str, request: Request):
        row = row_for(desk(request), run_id, "research")
        return {key: row[key] for key in ("state", "result", "error")}

    @app.post("/api/shocks", status_code=202)
    async def run_shock(data: ShockInput, request: Request):
        engine = desk(request)
        row = row_for(engine, data.baseline_run_id, "research")
        if not row["result"]:
            raise HTTPException(409, "Complete baseline research before submitting a market shock.")
        budget(request)
        baseline = CompanyResearch.model_validate(row["result"])
        shock = ShockRequest.model_validate(data.model_dump(exclude={"baseline_run_id"}))
        run_id = engine.store.create("shock", baseline.company.symbol, baseline.run_id)
        engine.store.event(run_id, RunEvent(
            stage="shock", actor="desk", state="queued", message="Market shock queued for evaluation.",
        ))
        engine.schedule(run_id, lambda: engine.shock(run_id, baseline, shock))
        return {"run_id": run_id, "replayed": False}

    @app.get("/api/shocks/{run_id}")
    def shock_status(run_id: str, request: Request):
        engine = desk(request)
        row = row_for(engine, run_id, "shock")
        result = row["result"]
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
        return {key: row[key] for key in ("state", "result", "error")}

    @app.get("/api/research/{run_id}/events")
    async def stream(
        run_id: str, request: Request,
        last_event_id: str | None = Header(default=None),
        after: int = Query(default=0, ge=0, le=10**15),
    ):
        engine = desk(request)
        row_for(engine, run_id)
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

    @app.get("/api/graph/{run_id}")
    def graph(run_id: str, request: Request):
        engine = desk(request)
        row_for(engine, run_id)
        result = engine.graph_for(run_id)
        if result is None:
            raise HTTPException(409, "The evidence graph is still being assembled.")
        return result

    @app.get("/api/audit/{run_id}")
    def audit(run_id: str, request: Request, after: int = Query(default=0, ge=0, le=10**15)):
        engine = desk(request)
        row_for(engine, run_id)
        return engine.store.events(run_id, after)

    @app.get("/api/revisions/{run_id}")
    def revisions(run_id: str, request: Request):
        engine = desk(request)
        row_for(engine, run_id)
        return engine.store.revisions(run_id)

    @app.get("/api/graph/{run_id}/market/{node_id}")
    def market_input(run_id: str, node_id: str, request: Request):
        engine = desk(request)
        row_for(engine, run_id)
        series = engine.store.market_input(run_id, node_id)
        if series is None:
            raise HTTPException(404, "No market snapshot for this node.")
        return series

    @app.post("/api/evidence/{evidence_id}/withdraw")
    async def withdraw(
        evidence_id: str, data: Withdrawal, request: Request,
        authorization: str | None = Header(default=None),
    ):
        key = os.getenv("MARKINIT_ADMIN_TOKEN")
        if not key or not authorization or not hmac.compare_digest(
            authorization.encode(), f"Bearer {key}".encode()
        ):
            raise HTTPException(404, "Endpoint unavailable.")
        try:
            revision_id, affected = await desk(request).withdraw(evidence_id, data.reason)
        except KeyError:
            raise HTTPException(404, "Evidence item not found.") from None
        return {"revision_id": revision_id, "affected_runs": affected}

    static = static_path or ROOT / "frontend" / "dist"
    if static.is_dir() and (static / "index.html").is_file():
        if (static / "assets").is_dir():
            app.mount("/assets", StaticFiles(directory=static / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def frontend(path: str):
            if path.startswith("api/") or path == "api":
                return JSONResponse({"detail": "API route not found."}, status_code=404)
            candidate = (static / path).resolve()
            if static.resolve() in candidate.parents and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(static / "index.html")
    return app


app = create_app()
