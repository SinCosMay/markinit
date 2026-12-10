"""Bounded structured inference and model discovery for Markinit deliberations."""

import asyncio
import json
import os
import re
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from functools import lru_cache
from hashlib import sha256
from math import isfinite
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import Self, TypeVar

import httpx
import tiktoken
from pydantic import BaseModel, ValidationError

from . import provider_transport as wire
from .contracts import InferenceTrace, ModelMetrics
from .free_inference import FREE_MODELS, approved_project, free_only
from .inference_budget import (
    INFERENCE_LEDGER_REQUIRED,
    INFERENCE_PAUSED,
    BudgetDenied,
    InferenceBudget,
    InferenceReservation,
    live_inference_disabled,
)

_MAX_RESPONSE_BYTES = 128_000
# ChatGPT can send one SSE event per token. Framing and duplicated completion
# metadata can be larger than a JSON response carrying the same model output.
_MAX_RESPONSE_STREAM_BYTES = 512_000
_MAX_CATALOG_BYTES = 2_000_000
_MAX_CATALOG_PAGES = 4
_HARMONY_VOCABULARY_CACHE_KEY = "fb374d419588a4632f3f557e76b4b70aebbca790"
_HARMONY_VOCABULARY_SHA256 = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"
_CACHE: OrderedDict[str, str] = OrderedDict()
_CACHE_LOCK = Lock()
_COOLDOWNS: OrderedDict[str, float] = OrderedDict()
_COOLDOWN_LOCK = Lock()
_Output = TypeVar("_Output", bound=BaseModel)
MODEL_SCHEMA_REJECTED = "Model output did not match the response schema"
MODEL_POLICY_REJECTED = "Model output failed evidence, wording or argument validation"
MODEL_RESPONSE_INCOMPLETE = "Provider did not complete the requested response"
MODEL_RESPONSE_TRUNCATED = "Provider stopped at the output token limit"
MODEL_RESPONSE_TOO_LARGE = "Provider response exceeded the byte limit"
MODEL_OUTPUT_CAP_UNAVAILABLE = (
    "Strict inference budgets require an output token cap. The ChatGPT-plan endpoint cannot enforce one."
)
_PROVIDER_ERRORS = (
    TimeoutError, httpx.HTTPError, httpx.InvalidURL, TypeError, ValueError,
    KeyError, IndexError, AttributeError, RecursionError,
)


def _structured_schema(model: type[BaseModel]) -> dict:
    schema = model.model_json_schema()

    def remove_constraints(node: dict) -> None:
        # Keep length and range constraints local so the wire schema also works
        # with endpoints that implement only the core Structured Outputs subset.
        for key in ("minLength", "maxLength", "minItems", "maxItems", "minimum", "maximum", "default"):
            node.pop(key, None)
        if "properties" in node:
            node["required"] = list(node["properties"])
        for key in ("properties", "$defs"):
            for child in node.get(key, {}).values():
                remove_constraints(child)
        for child in node.get("anyOf", ()):
            remove_constraints(child)
        if "items" in node:
            remove_constraints(node["items"])

    remove_constraints(schema)
    return schema


def _number(name: str, default: float, minimum: float, maximum: float) -> float:
    try:
        value = float(os.getenv(name, ""))
    except ValueError:
        return default
    return min(maximum, max(minimum, value)) if isfinite(value) else default


def _price(name: str) -> float | None:
    value = _number(name, -1, -1, 100_000)
    return value if value >= 0 else None


@dataclass(frozen=True)
class ProviderConfig:
    api_key: str = field(repr=False)
    model: str
    base_url: str = "https://api.openai.com/v1"
    timeout_seconds: float = 8
    debate_timeout_seconds: float = 25
    max_output_tokens: int = 1400
    cache_size: int = 128
    input_usd_per_million: float | None = None
    output_usd_per_million: float | None = None
    provider: str = "openai"
    reasoning_effort: str | None = None
    quota_project: str | None = None
    rate_key: str | None = field(default=None, repr=False)
    project_limits: tuple[int, int, int] | None = None
    model_limits: tuple[int, int, int] | None = None
    fallback: "ProviderConfig | None" = field(default=None, repr=False)

    @classmethod
    def from_env(cls) -> "ProviderConfig | None":
        if live_inference_disabled():
            return None
        key = os.getenv("MARKINIT_OPENAI_API_KEY") or os.getenv("OPENAI_API_KEY", "")
        model = os.getenv("MARKINIT_OPENAI_MODEL") or os.getenv("OPENAI_MODEL", "")
        if not key.strip() or not model.strip():
            return None
        base_url = os.getenv("MARKINIT_OPENAI_BASE_URL") or os.getenv(
            "OPENAI_BASE_URL", "https://api.openai.com/v1"
        )
        return cls.for_connection(
            key.strip(), model.strip(), base_url.strip().rstrip("/"), "openai"
        )

    @classmethod
    def for_connection(cls, key: str, model: str, base_url: str, provider: str) -> "ProviderConfig":
        account = provider == "chatgpt"
        return cls(
            api_key=key,
            model=model,
            base_url=base_url,
            provider=provider,
            timeout_seconds=_number("MARKINIT_MODEL_TIMEOUT_SECONDS", 22 if account else 8, 0.05, 30),
            debate_timeout_seconds=_number("MARKINIT_DEBATE_TIMEOUT_SECONDS", 80 if account else 25, 0.05, 90),
            max_output_tokens=int(_number("MARKINIT_MODEL_MAX_OUTPUT_TOKENS", 1400, 128, 4096)),
            cache_size=int(_number("MARKINIT_MODEL_CACHE_SIZE", 128, 0, 1024)),
            input_usd_per_million=_price("MARKINIT_MODEL_INPUT_USD_PER_MILLION")
            if provider == "openai" else _price(f"MARKINIT_{provider.upper().replace('-', '_')}_INPUT_USD_PER_MILLION"),
            output_usd_per_million=_price("MARKINIT_MODEL_OUTPUT_USD_PER_MILLION")
            if provider == "openai" else _price(f"MARKINIT_{provider.upper().replace('-', '_')}_OUTPUT_USD_PER_MILLION"),
        )


class ProviderDiscoveryError(ValueError):
    """Safe catalog error for the caller to display or map to a connection status."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class _CoolingDown(ValueError):
    pass


class _StreamQuotaExhausted(_CoolingDown):
    def __init__(self, payload: dict):
        super().__init__("Provider quota or rate limit reached")
        self.payload = payload


def _digest(*values: object) -> str:
    return sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


@lru_cache(maxsize=1)
def _harmony_encoding(cache_dir: str) -> tiktoken.Encoding | None:
    # Load only the verified build artifact. Tiktoken would fetch a missing cache entry.
    path = Path(cache_dir) / _HARMONY_VOCABULARY_CACHE_KEY
    try:
        with path.open("rb") as vocabulary:
            data = vocabulary.read(4_000_001)
        if sha256(data).hexdigest() == _HARMONY_VOCABULARY_SHA256:
            return tiktoken.get_encoding("o200k_harmony")
    except (OSError, ValueError):
        pass
    return None


def _input_reservation(config: ProviderConfig, request: dict) -> int:
    payload = json.dumps(request, ensure_ascii=False, separators=(",", ":"))
    if (config.provider == "groq" and config.model in FREE_MODELS["groq"]
            and (cache_dir := os.getenv("TIKTOKEN_CACHE_DIR")) and (encoding := _harmony_encoding(cache_dir))):
        # Count the full schema and request plus room for hosted chat framing.
        return len(encoding.encode_ordinary(payload)) + 256
    return len(payload.encode("utf-8")) + 256


def _rate_scope(config: ProviderConfig, base: httpx.URL) -> str:
    quota_project = config.quota_project if config.provider in {"gemini", "gemini-adc"} else None
    if quota_project:
        return _digest("gemini-project", quota_project)
    if config.provider == "groq" and config.quota_project:
        return _digest("groq-organization", config.quota_project)
    return _digest(config.provider, str(base), config.rate_key or quota_project or config.api_key)


def _model_scope(config: ProviderConfig, base: httpx.URL) -> str:
    account = _rate_scope(config, base)
    return _digest(account, config.model) if config.model_limits else account


def _retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        delay = float(value)
    except ValueError:
        try:
            date = parsedate_to_datetime(value)
            delay = (date - datetime.now(UTC)).total_seconds()
        except (TypeError, ValueError, OverflowError):
            return None
    return max(0, delay) if isfinite(delay) else None


def _cooldown(scope: str) -> float:
    with _COOLDOWN_LOCK:
        remaining = _COOLDOWNS.get(scope, 0) - monotonic()
        if remaining <= 0:
            _COOLDOWNS.pop(scope, None)
        return max(0, remaining)


def _set_cooldown(scope: str, delay: float) -> None:
    with _COOLDOWN_LOCK:
        _COOLDOWNS[scope] = max(_COOLDOWNS.get(scope, 0), monotonic() + delay)
        _COOLDOWNS.move_to_end(scope)
        if len(_COOLDOWNS) > 1024:
            _COOLDOWNS.popitem(last=False)


def _client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=transport,
        follow_redirects=False,
        trust_env=False,
        limits=httpx.Limits(max_connections=4, max_keepalive_connections=4),
    )


async def _exchange(
    client: httpx.AsyncClient,
    config: ProviderConfig,
    base: httpx.URL,
    path: str,
    deadline: float,
    *,
    request: dict | None = None,
    params: dict[str, str] | None = None,
    record_headers: Callable[[httpx.Headers], None] | None = None,
    admit: Callable[[], None] | None = None,
    send: Callable[[], None] | None = None,
) -> dict:
    if live_inference_disabled():
        raise BudgetDenied(INFERENCE_PAUSED)
    discovery = request is None
    stream = not discovery and config.provider == "chatgpt"
    headers = wire.headers(config)
    if stream:
        headers["Accept"] = "text/event-stream"
    scope = _model_scope(config, base)
    if _cooldown(scope):
        raise _CoolingDown("Provider is temporarily rate limited")
    if deadline <= monotonic():
        raise TimeoutError
    if admit is not None:
        admit()
    if live_inference_disabled():
        raise BudgetDenied(INFERENCE_PAUSED)
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError
    if send is not None:
        send()
    async with asyncio.timeout(remaining):
        async with client.stream(
            "GET" if discovery else "POST",
            f"{base}{path}",
            json=request,
            params=params,
            headers=headers,
            timeout=remaining,
        ) as response:
            if record_headers is not None:
                record_headers(response.headers)
            retry_after = _retry_after(response.headers.get("Retry-After"))
            if response.status_code == 429:
                _set_cooldown(scope, 1 if retry_after is None else max(0.05, retry_after))
            response.raise_for_status()
            if stream:
                payload, error_code = await wire.read_responses_stream(response, _MAX_RESPONSE_STREAM_BYTES)
                cooldown = wire.quota_cooldown(error_code)
                if cooldown is not None:
                    _set_cooldown(scope, max(cooldown, retry_after or 0))
                    raise _StreamQuotaExhausted(payload)
                return payload
            limit = _MAX_CATALOG_BYTES if discovery else _MAX_RESPONSE_BYTES
            return await wire.read_json(response, limit)


async def discover_models(
    config: ProviderConfig, *, transport: httpx.AsyncBaseTransport | None = None,
) -> list[dict]:
    """Return the credential's model catalog in display order within one deadline."""
    deadline = monotonic() + config.timeout_seconds
    models: dict[str, dict] = {}
    try:
        if live_inference_disabled():
            raise BudgetDenied(INFERENCE_PAUSED)
        base = wire.base_url(config)
        params = {"supported_parameters": "structured_outputs"} if config.provider == "openrouter" else {}
        async with _client(transport) as client:
            for _ in range(_MAX_CATALOG_PAGES):
                payload = await _exchange(client, config, base, "/models", deadline, params=params)
                rows, params = wire.catalog_page(config.provider, payload)
                for model in rows:
                    models.setdefault(model["id"], model)
                if not params:
                    break
    except BudgetDenied as exc:
        raise ProviderDiscoveryError(str(exc), 503) from None
    except _CoolingDown:
        raise ProviderDiscoveryError("Provider is temporarily rate limited", 429) from None
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        raise ProviderDiscoveryError(f"Provider model discovery returned HTTP {status}", status) from None
    except _PROVIDER_ERRORS:
        raise ProviderDiscoveryError("Provider model discovery failed") from None
    return list(models.values())


def _failure_message(exc: Exception, stage: str | None) -> str:
    if isinstance(exc, (BudgetDenied, _CoolingDown)):
        return str(exc)
    if isinstance(exc, httpx.HTTPStatusError):
        return f"Provider returned HTTP {exc.response.status_code}"
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return "Provider deadline exceeded"
    if isinstance(exc, httpx.HTTPError):
        return "Provider connection failed"
    if isinstance(exc, wire.ResponseTooLarge):
        return MODEL_RESPONSE_TOO_LARGE
    if isinstance(exc, wire.ResponseTruncated):
        return MODEL_RESPONSE_TRUNCATED
    return stage or MODEL_RESPONSE_INCOMPLETE


@dataclass
class _InferenceAttempt:
    """Track one outbound call, its reservation, and its auditable outcome."""

    provider: "StructuredProvider"
    request: dict
    started: float = field(default_factory=monotonic)
    reservation: InferenceReservation | None = None
    sent: bool = False
    accepted: bool = False
    usage: tuple[int | None, int | None, float | None] | None = None
    failure: str | None = None
    request_id: str | None = None
    request_limit_per_day: int | None = None
    token_limit_per_minute: int | None = None
    response_id: str | None = None
    response_model: str | None = None
    reported_cost: float | None = None
    reasoning_tokens: int | None = None
    cached_input_tokens: int | None = None

    def record_headers(self, headers: httpx.Headers) -> None:
        identifier = headers.get("x-request-id") or headers.get("request-id")
        if identifier and re.fullmatch(r"[A-Za-z0-9_.:-]{4,128}", identifier):
            self.request_id = identifier
        if self.provider.config.provider == "groq":
            for header, name in (("x-ratelimit-limit-requests", "request_limit_per_day"),
                                 ("x-ratelimit-limit-tokens", "token_limit_per_minute")):
                value = headers.get(header, "")
                if 0 < len(value) <= 8 and value.isascii() and value.isdigit():
                    setattr(self, name, int(value))

    def admit(self) -> None:
        budget = self.provider._budget
        if budget is None:
            if not self.provider._mock_transport:
                raise BudgetDenied(INFERENCE_LEDGER_REQUIRED)
            return
        output_cap = wire.inference_output_cap(self.provider.config.provider, self.request)
        if output_cap is None:
            raise BudgetDenied(MODEL_OUTPUT_CAP_UNAVAILABLE)
        input_estimate = _input_reservation(self.provider.config, self.request)
        scope = _rate_scope(self.provider.config, wire.base_url(self.provider.config))
        self.reservation = budget.reserve(
            input_estimate, output_cap, provider_scope=scope, project_limits=self.provider.config.project_limits,
            model_scope=_model_scope(self.provider.config, wire.base_url(self.provider.config)),
            model_limits=self.provider.config.model_limits, prices=(self.provider.config.input_usd_per_million, self.provider.config.output_usd_per_million),
        )

    def mark_sent(self) -> None:
        self.sent = True
        self.provider.metrics.requests += 1

    def record_identity(self, payload: dict) -> None:
        identifier = payload.get("model") or payload.get("modelVersion")
        if isinstance(identifier, str) and re.fullmatch(r"[A-Za-z0-9_.:/-]{2,160}", identifier):
            self.response_model = identifier
        identifier = payload.get("id") or payload.get("responseId")
        if isinstance(identifier, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{4,160}", identifier):
            self.response_id = identifier

    def account(self, payload: dict) -> None:
        provider = self.provider
        self.usage = provider._record_usage(payload)
        if provider._budget is not None and self.reservation is not None:
            provider._budget.settle(self.reservation, self.usage[0], self.usage[1])
        self.reported_cost = wire.usage(provider.config.provider, payload)[2]
        if self.reported_cost is None:
            provider._unreported_cost = True
        else:
            provider._reported_cost = (provider._reported_cost or 0) + self.reported_cost
        self.reasoning_tokens, self.cached_input_tokens = wire.usage_details(provider.config.provider, payload)
        if self.reasoning_tokens is not None:
            provider.metrics.reasoning_tokens = (provider.metrics.reasoning_tokens or 0) + self.reasoning_tokens
        if self.cached_input_tokens is not None:
            provider.metrics.provider_cached_input_tokens = (
                (provider.metrics.provider_cached_input_tokens or 0) + self.cached_input_tokens
            )

    def trace_values(self) -> dict:
        provider = self.provider
        if self.usage is None and self.sent:
            provider._unknown_cost = True
            provider._unreported_cost = True
        elapsed = round((monotonic() - self.started) * 1000)
        provider.metrics.latency_ms += elapsed
        input_tokens, output_tokens, cost = self.usage or (None, None, None)
        return {
            "source": "live" if self.accepted else "fallback", "latency_ms": elapsed, "attempted": self.sent,
            "input_tokens": input_tokens, "output_tokens": output_tokens, "estimated_cost_usd": cost,
            "reported_cost_usd": self.reported_cost, "reasoning_tokens": self.reasoning_tokens,
            "provider_cached_input_tokens": self.cached_input_tokens,
            "failure": self.failure if self.accepted or self.failure else "Provider call interrupted",
            "request_id": self.request_id, "response_id": self.response_id, "response_model": self.response_model,
            "request_limit_per_day": self.request_limit_per_day, "token_limit_per_minute": self.token_limit_per_minute,
        }


class StructuredProvider:
    """One client and one deadline per debate. Share only validated responses in memory."""

    def __init__(
        self, config: ProviderConfig, *, transport: httpx.AsyncBaseTransport | None = None,
        budget: InferenceBudget | None = None,
    ):
        self.config = config
        self._budget = budget
        self._mock_transport = isinstance(transport, httpx.MockTransport)
        self.metrics = ModelMetrics()
        self._unknown_cost = False
        self._cost: float | None = None
        self._reported_cost: float | None = None
        self._unreported_cost = False
        self._deadline = monotonic() + config.debate_timeout_seconds
        self._client = _client(transport)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._client.aclose()

    def _record_usage(self, response: dict) -> tuple[int | None, int | None, float | None]:
        input_tokens, output_tokens, cost = wire.usage(self.config.provider, response)
        self.metrics.input_tokens += input_tokens or 0
        self.metrics.output_tokens += output_tokens or 0
        input_price = self.config.input_usd_per_million
        output_price = self.config.output_usd_per_million
        if (
            cost is None and input_price is not None and output_price is not None
            and input_tokens is not None and output_tokens is not None
        ):
            cost = (input_price * input_tokens + output_price * output_tokens) / 1_000_000
        if cost is None:
            self._unknown_cost = True
        else:
            self._cost = (self._cost or 0) + cost
        return input_tokens, output_tokens, cost

    def snapshot(self) -> ModelMetrics:
        output = self.metrics.model_copy()
        if not self._unreported_cost:
            output.reported_cost_usd = self._reported_cost
        if not self._unknown_cost:
            output.estimated_cost_usd = self._cost
            if (
                self._cost is None
                and self.config.input_usd_per_million is not None
                and self.config.output_usd_per_million is not None
            ):
                output.estimated_cost_usd = 0
        return output

    def _cached_response(
        self, cache_key: str | None, output_model: type[_Output], validate: Callable[[_Output], None],
    ) -> _Output | None:
        if cache_key is None:
            return None
        with _CACHE_LOCK:
            raw = _CACHE.get(cache_key)
            if raw is not None:
                _CACHE.move_to_end(cache_key)
        if raw is None:
            return None
        try:
            parsed = output_model.model_validate_json(raw)
            validate(parsed)
        except ValueError:
            with _CACHE_LOCK:
                _CACHE.pop(cache_key, None)
            return None
        self.metrics.cache_hits += 1
        return parsed

    def _cache_response(self, cache_key: str | None, raw: str) -> None:
        if cache_key is None:
            return
        with _CACHE_LOCK:
            _CACHE[cache_key] = raw
            _CACHE.move_to_end(cache_key)
            while len(_CACHE) > self.config.cache_size:
                _CACHE.popitem(last=False)

    async def _resolve_live(
        self, base: httpx.URL, path: str, request: dict, deadline: float,
        output_model: type[_Output], validate: Callable[[_Output], None],
        finish: Callable[..., None], cache_key: str | None,
    ) -> _Output | None:
        attempt = _InferenceAttempt(self, request)
        try:
            try:
                payload = await _exchange(
                    self._client, self.config, base, path, deadline,
                    request=request, record_headers=attempt.record_headers,
                    admit=attempt.admit, send=attempt.mark_sent,
                )
            except _StreamQuotaExhausted as exc:
                attempt.account(exc.payload)
                raise
            attempt.record_identity(payload)
            attempt.account(payload)
            raw = wire.completion_text(self.config.provider, payload)
            attempt.failure = MODEL_SCHEMA_REJECTED
            try:
                parsed = output_model.model_validate_json(raw)
            except ValidationError as exc:
                issue = exc.errors(include_input=False, include_context=False, include_url=False)[0]
                field = issue["loc"][0] if issue["loc"] and issue["loc"][0] in output_model.model_fields else "response"
                attempt.failure = f"{MODEL_SCHEMA_REJECTED} ({field}: {issue['type']})"
                raise
            attempt.failure = MODEL_POLICY_REJECTED
            validate(parsed)
            attempt.accepted = True
            attempt.failure = None
        except _PROVIDER_ERRORS as exc:
            self.metrics.failures += 1
            attempt.failure = _failure_message(exc, attempt.failure)
            if self._budget and (isinstance(exc, _StreamQuotaExhausted)
                                 or isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429):
                retry = _retry_after(exc.response.headers.get("retry-after")) if isinstance(exc, httpx.HTTPStatusError) else None
                try:
                    self._budget.defer_provider(_model_scope(self.config, base), retry or 60)
                except BudgetDenied:
                    attempt.failure += ". Shared cooldown could not be recorded."
            elif self._budget and (
                isinstance(exc, (TimeoutError, httpx.TransportError))
                or isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in {500, 502, 503, 504}
            ):
                try:
                    self._budget.record_transient_failure(_model_scope(self.config, base))
                except BudgetDenied:
                    attempt.failure += ". Circuit status could not be recorded."
            return None
        finally:
            finish(**attempt.trace_values())

        self._cache_response(cache_key, raw)
        return parsed

    async def resolve(
        self,
        instructions: str,
        data: dict,
        output_model: type[_Output],
        validate: Callable[[_Output], None],
        *,
        record: Callable[[InferenceTrace], None] | None = None,
    ) -> _Output | None:
        """Return a validated answer and optionally describe this individual call."""
        prompt_schema = _structured_schema(output_model)
        data_json = json.dumps(data, ensure_ascii=False, sort_keys=True)
        trace = InferenceTrace(
            source="fallback", provider=self.config.provider, model=self.config.model,
            prompt_version=_digest(instructions, prompt_schema),
            input_sha256=sha256(data_json.encode()).hexdigest(),
            configuration_id=_digest(
                self.config.provider, self.config.base_url, self.config.model, self.config.reasoning_effort,
                self.config.timeout_seconds, self.config.debate_timeout_seconds, self.config.max_output_tokens,
            )[:24],
        )

        def finish(**values):
            if record is not None:
                record(trace.model_copy(update=values))

        if live_inference_disabled():
            finish(failure=INFERENCE_PAUSED)
            return None

        if free_only():
            account = approved_project(self.config.provider, self.config.api_key)
            if not (account and self._budget and self.config.quota_project == account.account
                    and self.config.project_limits == account.account_limits and self.config.model_limits
                    and self.config.model_limits == account.model_limits.get(self.config.model)):
                finish(failure="Model has no verified Free plan configuration")
                return None

        deadline = min(monotonic() + self.config.timeout_seconds, self._deadline)
        try:
            base = wire.base_url(self.config)
            path, request = wire.inference_request(
                self.config, instructions, json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                output_model.__name__, prompt_schema,
            )
            cache_key = None
            if self.config.cache_size:
                cache_key = _digest(
                    self.config.provider, str(base), self.config.api_key, self.config.quota_project,
                    path, request,
                )
        except _PROVIDER_ERRORS:
            self.metrics.failures += 1
            finish(failure="Invalid request configuration")
            return None
        cached = self._cached_response(cache_key, output_model, validate)
        if cached is not None:
            finish(source="cache", input_tokens=0, output_tokens=0, estimated_cost_usd=0.0)
            return cached
        if deadline <= monotonic():
            finish(failure="Expert panel deadline exhausted")
            return None
        return await self._resolve_live(base, path, request, deadline, output_model, validate, finish, cache_key)
