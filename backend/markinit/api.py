"""Same-origin API for the research desk."""

import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .desk import Desk
from .policy_replay import router as policy_replay_router
from .rate_limit import RunLimiter, run_limits
from .research_api import router as research_router
from .settings import ProviderSettings
from .settings_api import router as settings_router
from .store import Store
from .synthetic_demo import router as demo_router
from .voice import router as voice_router

ROOT = Path(__file__).resolve().parents[2]


async def validation_error(request: Request, exc: RequestValidationError):
    issues = [{"loc": error["loc"], "msg": error["msg"], "type": error["type"]}
              for error in exc.errors()]
    return JSONResponse({"detail": issues}, status_code=422)

def _body_rejection(request: Request) -> JSONResponse | None:
    if request.method not in {"POST", "PUT"}:
        return None
    try:
        length = int(request.headers.get("content-length", "0"))
    except ValueError:
        return JSONResponse({"detail": "Invalid content length."}, status_code=400)
    if length <= 0:
        return JSONResponse({"detail": "A bounded JSON body is required."}, status_code=411)
    if length > 110_000:
        return JSONResponse({"detail": "Submission exceeds the request limit."}, status_code=413)
    return None


async def response_headers(request: Request, call_next):
    response = _body_rejection(request)
    if response is None:
        response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    if request.url.path != "/docs":
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' data: https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; "
            "media-src 'self' blob:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        )
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response

def mount_frontend(app: FastAPI, static: Path) -> None:
    entrypoint = (static / "index.html").resolve()
    if static.is_dir() and entrypoint.is_file():
        if (static / "assets").is_dir():
            app.mount("/assets", StaticFiles(directory=static / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def frontend(path: str):
            if path.startswith("api/") or path == "api":
                return JSONResponse({"detail": "API route not found."}, status_code=404)
            candidate = (static / path).resolve()
            if candidate != entrypoint and static.resolve() in candidate.parents and candidate.is_file():
                return FileResponse(candidate)
            # A prior HTML shell can reference a hashed bundle removed by a deployment.
            return FileResponse(entrypoint, headers={"Cache-Control": "no-store"})


def create_app(db_path: str | None = None, static_path: Path | None = None) -> FastAPI:
    def initialize(app):
        if getattr(app.state, "desk", None) is not None:
            return
        public = os.getenv("MARKINIT_PUBLIC_DEPLOYMENT") == "1"
        filename = "public.sqlite" if public else "markinit.sqlite"
        store = Store(db_path or os.getenv("MARKINIT_DB", str(ROOT / "data" / filename)))
        store.bind_profile("public" if public else "private")
        if not store.postgres:
            store.fail_abandoned()
        app.state.settings = ProviderSettings()
        app.state.desk = Desk(store, app.state.settings)
        per_client, global_limit = run_limits()
        app.state.run_limiter = RunLimiter(os.getenv("MARKINIT_TRUSTED_CF_PROXIES", ""),
                                           per_client=per_client, global_limit=global_limit)
        app.state.active_streams = 0

    @asynccontextmanager
    async def lifespan(app):
        initialize(app)
        try:
            yield
        finally:
            await app.state.desk.close()
            app.state.desk = None

    app = FastAPI(title="Markinit Research Desk", version="1.0", lifespan=lifespan)
    app.include_router(settings_router)

    app.add_exception_handler(RequestValidationError, validation_error)
    app.middleware("http")(response_headers)

    if os.getenv("MARKINIT_SERVERLESS") == "1":
        @app.middleware("http")
        async def initialize_cloud(request, call_next):
            initialize(request.app)
            return await call_next(request)

    app.include_router(policy_replay_router)
    app.include_router(research_router)
    app.include_router(demo_router)
    app.include_router(voice_router)

    mount_frontend(app, static_path or ROOT / "frontend" / "dist")
    return app


app = create_app()
