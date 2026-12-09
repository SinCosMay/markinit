"""Authentication and model settings for a single-user loopback desk."""

from contextlib import contextmanager
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

from .inference_budget import InferenceBudget, live_inference_disabled
from .provider import StructuredProvider
from .settings import (
    ConnectionProbe,
    KeyInput,
    ModelChoice,
    ProviderId,
    Selection,
    StorageError,
    TestInput,
)

router = APIRouter(prefix="/api/settings", tags=["settings"])


def is_local(request: Request) -> bool:
    settings = request.app.state.settings
    target = urlsplit(settings.local_url)
    browser_origin = request.headers.get("origin")
    return (
        settings.editable
        and target.scheme == "http"
        and target.hostname in {"127.0.0.1", "::1", "localhost"}
        and request.client is not None and request.client.host in {"127.0.0.1", "::1"}
        and request.headers.get("host") == target.netloc
        and browser_origin in {None, settings.local_url}
        and (request.method in {"GET", "HEAD", "OPTIONS"} or browser_origin == settings.local_url
             or request.headers.get("sec-fetch-site") is None)
    )


def local_settings(request: Request):
    if not is_local(request):
        raise HTTPException(404, "Local provider settings are unavailable on this deployment.")
    return request.app.state.settings


@contextmanager
def save_settings():
    try:
        yield
    except StorageError:
        raise HTTPException(503, "Local settings storage is unavailable. Check the server configuration.") from None


@router.get("")
def view(request: Request):
    return request.app.state.settings.view(allow_local=is_local(request))


@router.put("")
async def update(data: Selection, request: Request):
    settings = local_settings(request)
    with save_settings():
        settings.update(data)
    return settings.view()


@router.put("/credentials/{provider}")
async def store_key(provider: ProviderId, data: KeyInput, request: Request):
    settings = local_settings(request)
    try:
        with save_settings():
            settings.store_key(provider, data.api_key.get_secret_value())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return settings.view()


@router.delete("/credentials/{provider}")
async def disconnect(provider: ProviderId, request: Request):
    settings = local_settings(request)
    with save_settings():
        await settings.disconnect(provider)
    return settings.view()


@router.post("/google/connect")
async def enable_google(request: Request):
    settings = local_settings(request)
    try:
        with save_settings():
            settings.enable_adc()
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    return settings.view()


@router.get("/models/{provider}")
async def models(provider: ProviderId, request: Request):
    from .provider import discover_models

    settings = local_settings(request)
    if live_inference_disabled():
        raise HTTPException(409, "Live inference and model discovery are paused.")
    config = await settings.config(provider)
    if config is None:
        raise HTTPException(409, "Connect an account or key before discovering models.")
    try:
        entries = await discover_models(config)
    except (httpx.HTTPError, ValueError, TimeoutError, RuntimeError):
        settings._status[provider] = "unavailable"
        raise HTTPException(502, "The provider could not return its model catalog.") from None
    settings._model_cache[provider] = entries
    settings._status[provider] = "catalog available"
    return {"models": entries}


@router.post("/test/{provider}")
async def test_connection(provider: ProviderId, data: TestInput, request: Request):
    settings = local_settings(request)
    if live_inference_disabled():
        raise HTTPException(409, "Live inference is paused.")
    choice = ModelChoice(provider=provider, model=data.model, effort=data.effort)
    config = await settings.config(choice.provider, choice.model, choice.effort)
    if config is None:
        raise HTTPException(409, "Connect this provider before testing the model.")
    def confirm(value: ConnectionProbe):
        if not value.connected:
            raise ValueError("Provider did not acknowledge the connection probe")

    budget = InferenceBudget.from_env(request.app.state.desk.store.path)
    async with StructuredProvider(config, budget=budget) as client:
        result = await client.resolve(
            "Return JSON with connected set to true. This is a fixed connectivity probe.",
            {}, ConnectionProbe, confirm,
        )
        metrics = client.snapshot()
    settings._status[provider] = "verified" if result else "inference unavailable"
    return {"ok": result is not None, "metrics": metrics, "status": settings._status[provider]}


@router.get("/oauth/chatgpt/start")
def start_chatgpt(request: Request):
    settings = local_settings(request)
    try:
        url = settings.chatgpt.start()
    except (RuntimeError, ValueError):
        raise HTTPException(409, "The local sign-in flow could not start.") from None
    return RedirectResponse(url, 303, headers={"Cache-Control": "no-store"})


@router.get("/oauth/chatgpt/callback", include_in_schema=False)
async def callback_chatgpt(
    request: Request, code: str | None = None, state: str | None = None,
    client_id: str | None = None, error: str | None = None,
):
    settings = local_settings(request)
    outcome = "connected"
    try:
        await settings.chatgpt.callback(code, state, client_id, error)
        if not settings.chatgpt.status().get("connected"):
            outcome = "failed"
    except (RuntimeError, ValueError, httpx.HTTPError):
        outcome = "failed"
    return RedirectResponse(
        f"/?settings=1&chatgpt={outcome}", 303,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )
