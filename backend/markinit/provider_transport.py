"""HTTP request and response formats for tool-free structured inference."""

import json
import re
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

import httpx

if TYPE_CHECKING:
    from .provider import ProviderConfig

_BASE_URLS = {
    "chatgpt": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "gemini-adc": "https://generativelanguage.googleapis.com/v1beta",
    "openrouter": "https://openrouter.ai/api/v1",
    "groq": "https://api.groq.com/openai/v1",
}
_GEMINI = {"gemini", "gemini-adc"}


class ResponseTooLarge(ValueError):
    """A response exceeded its configured transport budget."""


class ResponseTruncated(ValueError):
    """The provider stopped at its output token cap."""


_LOW_HIGH = ("low", "medium", "high")
_ANTHROPIC_EFFORTS = (*_LOW_HIGH, "xhigh", "max")
_ALL_EFFORTS = ("none", "minimal", *_ANTHROPIC_EFFORTS)
_OPENAI_EFFORTS = {
    "gpt-6.2-astra": (*_LOW_HIGH, "xhigh", "max"),
    "gpt-6.2-sol": (*_LOW_HIGH, "xhigh", "max"),
    "gpt-6.1-sol": (*_LOW_HIGH, "xhigh", "max"),
    "gpt-6.1-terra": ("none", *_LOW_HIGH, "xhigh", "max"),
    "gpt-6-astra": (*_LOW_HIGH, "xhigh", "max"),
    "gpt-6-sol": ("none", *_LOW_HIGH, "xhigh", "max"),
    "gpt-6-luna": ("none", *_LOW_HIGH, "xhigh", "max"),
    "gpt-5.6-astra": _ALL_EFFORTS,
    "gpt-5.6-sol": _ALL_EFFORTS,
    "gpt-5.5": ("none", *_LOW_HIGH, "xhigh"),
    "gpt-5.4": ("none", *_LOW_HIGH, "xhigh"),
    "gpt-5.4-mini": ("none", *_LOW_HIGH, "xhigh"),
    "gpt-5.4-nano": ("none", *_LOW_HIGH, "xhigh"),
    "gpt-5.3-codex": (*_LOW_HIGH, "xhigh"),
    "gpt-5.2": ("none", *_LOW_HIGH, "xhigh"),
    "gpt-5.2-codex": (*_LOW_HIGH, "xhigh"),
    "gpt-5.1": ("none", *_LOW_HIGH),
    "gpt-5": ("minimal", *_LOW_HIGH),
    "gpt-5-mini": ("minimal", *_LOW_HIGH),
    "gpt-5-nano": ("minimal", *_LOW_HIGH),
    "o3": _LOW_HIGH,
    "o4-mini": _LOW_HIGH,
}
_GEMINI_EFFORTS = {
    "gemini-3-pro-preview": ("low", "high"),
    "gemini-3-flash-preview": ("minimal", *_LOW_HIGH),
    "gemini-3.1-pro-preview": _LOW_HIGH,
    "gemini-3.1-flash-lite": ("minimal", *_LOW_HIGH),
    "gemini-3.5-flash-lite": ("minimal", *_LOW_HIGH),
    "gemini-3.6-flash": ("minimal", *_LOW_HIGH),
    "gemini-3.8-flash": _LOW_HIGH,
    "gemini-4-carbon": _LOW_HIGH,
    "gemini-4-argon": _LOW_HIGH,
    "gemini-4-neon": (*_LOW_HIGH, "xhigh"),
    "gemini-4-hydrogen": (*_LOW_HIGH, "xhigh"),
}


def base_url(config: "ProviderConfig") -> httpx.URL:
    if config.provider in {"openai", "compatible"}:
        raw = config.base_url
    else:
        raw = _BASE_URLS.get(config.provider, "")
    url = httpx.URL(raw.rstrip("/"))
    if url.scheme != "https" or not url.host or url.userinfo or "?" in raw or "#" in raw:
        raise ValueError("Invalid model endpoint")
    return url


def headers(config: "ProviderConfig") -> dict[str, str]:
    if not config.api_key.strip():
        raise ValueError("Provider credentials are missing")
    result = {"Accept-Encoding": "identity", "Accept": "application/json"}
    if config.provider == "anthropic":
        return result | {"x-api-key": config.api_key, "anthropic-version": "2023-06-01"}
    if config.provider == "gemini":
        return result | {"x-goog-api-key": config.api_key}
    result["Authorization"] = f"Bearer {config.api_key}"
    if config.provider == "gemini-adc":
        if not config.quota_project:
            raise ValueError("Gemini requires a quota project for OAuth")
        result["x-goog-user-project"] = config.quota_project
    return result


def inference_output_cap(provider: str, request: dict) -> int | None:
    if provider == "chatgpt":
        return None
    if provider in _GEMINI:
        return request["generationConfig"]["maxOutputTokens"]
    if provider in {"openai", "groq"}:
        return request["max_completion_tokens"]
    return request["max_tokens"]


def quota_cooldown(code: object) -> float | None:
    if not isinstance(code, str):
        return None
    code = code.lower()
    if code in {
        "insufficient_quota", "quota_exceeded", "quota_exhausted", "resource_exhausted",
        "subscription_sharing_usage_limit_exceeded", "usage_limit_exceeded",
    }:
        return 30
    if code in {"rate_limit_error", "rate_limit_exceeded", "subscription_sharing_usage_unavailable"}:
        return 1
    return None


def inference_request(
    config: "ProviderConfig", instructions: str, data: str, name: str, schema: dict,
) -> tuple[str, dict]:
    provider, effort = config.provider, config.reasoning_effort
    fmt = {"type": "json_schema", "name": name, "schema": schema, "strict": True}
    message = {"role": "user", "content": data}
    if provider == "chatgpt":
        request = {
            "model": config.model,
            "instructions": instructions,
            "input": [message],
            "text": {"format": fmt},
            "store": False,
            "stream": True,
        }
        if effort:
            request["reasoning"] = {"effort": effort}
        return "/responses", request
    if provider == "anthropic":
        settings = {"format": {"type": "json_schema", "schema": schema}}
        if effort:
            settings["effort"] = effort
        return "/messages", {
            "model": config.model,
            "system": instructions,
            "messages": [message],
            "output_config": settings,
            "max_tokens": config.max_output_tokens,
        }
    if provider in _GEMINI:
        model = config.model.removeprefix("models/")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,255}", model):
            raise ValueError("Invalid Gemini model ID")
        generation = {
            "responseMimeType": "application/json",
            "responseJsonSchema": schema,
            "maxOutputTokens": config.max_output_tokens,
        }
        if effort:
            generation["thinkingConfig"] = {"thinkingLevel": effort.upper()}
        return f"/models/{model}:generateContent", {
            "systemInstruction": {"parts": [{"text": instructions}]},
            "contents": [{"role": "user", "parts": [{"text": data}]}],
            "generationConfig": generation,
        }

    request = {
        "model": config.model,
        "messages": [{"role": "system", "content": instructions}, message],
        "response_format": {
            "type": "json_schema",
            "json_schema": {key: fmt[key] for key in ("name", "schema", "strict")},
        },
    }
    if provider == "openai":
        request.update(max_completion_tokens=config.max_output_tokens, store=False)
    elif provider == "groq":
        request["max_completion_tokens"] = config.max_output_tokens
        request["include_reasoning"] = False
    else:
        request["max_tokens"] = config.max_output_tokens
    if provider == "openrouter":
        request["provider"] = {"require_parameters": True}
        if effort:
            request["reasoning"] = {"effort": effort}
    elif effort:
        request["reasoning_effort"] = effort
    return "/chat/completions", request


async def bounded_chunks(response: httpx.Response, limit: int) -> AsyncIterator[bytes]:
    size = 0
    async for chunk in response.aiter_bytes():
        size += len(chunk)
        if size > limit:
            raise ResponseTooLarge("Provider response exceeded its size limit")
        yield chunk


def json_object(data: bytes | bytearray) -> dict:
    payload = json.loads(data)
    if not isinstance(payload, dict):
        raise TypeError("Expected a provider JSON object")
    return payload


async def read_json(response: httpx.Response, limit: int) -> dict:
    body = bytearray()
    async for chunk in bounded_chunks(response, limit):
        body.extend(chunk)
    return json_object(body)


async def read_responses_stream(response: httpx.Response, limit: int) -> tuple[dict, str | None]:
    # The authenticated ChatGPT-plan endpoint can omit Content-Type on its
    # streamed response. Require SSE framing and a completed response in both cases.
    media_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
    if media_type and media_type != "text/event-stream":
        raise ValueError("Expected a Responses event stream")

    pending = b""
    data_lines: list[bytes] = []
    async for chunk in bounded_chunks(response, limit):
        *lines, pending = (pending + chunk).split(b"\n")
        for line in lines:
            line = line.removesuffix(b"\r")
            if line.startswith(b"data:"):
                data_lines.append(line[5:].removeprefix(b" "))
            elif not line and data_lines:
                data = b"\n".join(data_lines)
                data_lines.clear()
                if data == b"[DONE]":
                    raise ValueError("Responses stream ended without completion")
                event = json_object(data)
                kind = event.get("type")
                if kind == "response.completed":
                    return event["response"], None
                if kind in {"response.failed", "response.incomplete"}:
                    result = event["response"]
                    error = result.get("error") or {}
                    details = result.get("incomplete_details") or {}
                    return {"usage": result.get("usage")}, error.get("code") or details.get("reason")
                if kind == "error":
                    error = event.get("error") or {}
                    return {}, event.get("code") or error.get("code")
    raise ValueError("Responses stream ended without completion")


def _only(items: list) -> dict:
    [item] = items
    return item


def _text(parts: list[dict], text_type: str, ignored_types: tuple[str, ...] = ()) -> str:
    text = []
    for part in parts:
        if part["type"] == text_type and isinstance(part.get("text"), str):
            text.append(part["text"])
        elif part["type"] not in ignored_types:
            raise ValueError("Unexpected model output block")
    if not text:
        raise ValueError("Missing model text")
    return "".join(text)


def completion_text(provider: str, payload: dict) -> str:
    if payload.get("error"):
        raise ValueError("Provider reported a response error")
    if provider == "chatgpt":
        if payload.get("status") == "completed":
            items = [item for item in payload["output"] if item["type"] != "reasoning"]
            message = _only(items)
            if (message["type"], message["status"], message["role"]) == (
                "message", "completed", "assistant",
            ):
                return _text(message["content"], "output_text")
    elif provider == "anthropic":
        if payload.get("stop_reason") == "max_tokens":
            raise ResponseTruncated
        if payload.get("stop_reason") == "end_turn":
            return _text(payload["content"], "text", ("thinking", "redacted_thinking"))
    elif provider in _GEMINI:
        candidate = _only(payload.get("candidates", []))
        if candidate.get("finishReason") == "MAX_TOKENS":
            raise ResponseTruncated
        if candidate.get("finishReason") == "STOP":
            parts = candidate["content"]["parts"]
            if all(part.keys() <= {"text", "thought", "thoughtSignature"} for part in parts):
                visible = [
                    {"type": "text", "text": part.get("text")}
                    for part in parts if not part.get("thought")
                ]
                return _text(visible, "text")
    else:
        choice = _only(payload["choices"])
        if choice.get("finish_reason") == "length":
            raise ResponseTruncated
        message = choice["message"]
        if (
            choice.get("finish_reason") == "stop"
            and isinstance(message.get("content"), str)
            and not (message.get("refusal") or message.get("tool_calls") or message.get("function_call"))
        ):
            return message["content"]
    raise ValueError("Incomplete structured model response")


def _tokens(value: object) -> int | None:
    return value if type(value) is int and 0 <= value <= 10_000_000 else None


def _sum_tokens(*values: object) -> int | None:
    counts = [_tokens(value) for value in values]
    if any(count is None for count in counts):
        return None
    return sum(count for count in counts if count is not None)


def usage(provider: str, payload: dict) -> tuple[int | None, int | None, float | None]:
    metadata = payload.get("usageMetadata" if provider in _GEMINI else "usage")
    if not isinstance(metadata, dict):
        return None, None, None
    if provider in _GEMINI:
        return _tokens(metadata.get("promptTokenCount")), _sum_tokens(
            metadata.get("candidatesTokenCount"), metadata.get("thoughtsTokenCount", 0)
        ), None
    if provider == "anthropic":
        return _sum_tokens(
            metadata.get("input_tokens"),
            metadata.get("cache_creation_input_tokens", 0),
            metadata.get("cache_read_input_tokens", 0),
        ), _tokens(metadata.get("output_tokens")), None
    if provider == "chatgpt":
        return _tokens(metadata.get("input_tokens")), _tokens(metadata.get("output_tokens")), None
    cost = metadata.get("cost") if provider == "openrouter" else None
    dollars = float(cost) if type(cost) in (int, float) and 0 <= cost <= 1_000_000 else None
    return _tokens(metadata.get("prompt_tokens")), _tokens(metadata.get("completion_tokens")), dollars


def usage_details(provider: str, payload: dict) -> tuple[int | None, int | None]:
    """Return reported reasoning tokens and provider cache reads."""
    if provider in _GEMINI:
        meta = payload.get("usageMetadata") or {}
        return _tokens(meta.get("thoughtsTokenCount")), _tokens(meta.get("cachedContentTokenCount"))
    meta = payload.get("usage") or {}
    if provider == "anthropic":
        return None, _tokens(meta.get("cache_read_input_tokens"))
    if provider == "chatgpt":
        output = meta.get("output_tokens_details") or {}
        inputs = meta.get("input_tokens_details") or {}
    else:
        output = meta.get("completion_tokens_details") or {}
        inputs = meta.get("prompt_tokens_details") or {}
    reasoning = output.get("reasoning_tokens") if isinstance(output, dict) else None
    cached = inputs.get("cached_tokens") if isinstance(inputs, dict) else None
    return _tokens(reasoning), _tokens(cached)


def _catalog_row(provider: str, row: dict) -> tuple[str | None, str | None, tuple[str, ...]]:
    if provider == "chatgpt":
        if row.get("visibility") != "list":
            return None, None, ()
        model = row.get("slug")
        return model, row.get("display_name"), _openai_efforts(model)
    if provider in _GEMINI:
        model = row.get("name")
        methods = row.get("supportedGenerationMethods")
        if not isinstance(model, str) or not isinstance(methods, list) or "generateContent" not in methods:
            return None, None, ()
        model = model.removeprefix("models/")
        return model, row.get("displayName"), _GEMINI_EFFORTS.get(model, ())
    model = row.get("id")
    if provider == "anthropic":
        capabilities = row.get("capabilities") or {}
        if (capabilities.get("structured_outputs") or {}).get("supported") is False:
            return None, None, ()
        effort = capabilities.get("effort") or {}
        supported = tuple(e for e in _ANTHROPIC_EFFORTS if (effort.get(e) or {}).get("supported") is True)
        return model, row.get("display_name"), supported
    if provider == "openrouter":
        params = row.get("supported_parameters")
        if not isinstance(params, list) or "structured_outputs" not in params:
            return None, None, ()
        advertised = (row.get("reasoning") or {}).get("supported_efforts")
        efforts = ()
        if "reasoning" in params:
            efforts = _LOW_HIGH
            if isinstance(advertised, list):
                efforts = tuple(e for e in _ALL_EFFORTS if e in advertised)
        return model, row.get("name"), efforts
    if provider == "openai":
        return model, None, _openai_efforts(model)
    if provider == "groq":
        return model, None, _LOW_HIGH if model in {"openai/gpt-oss-20b", "openai/gpt-oss-120b"} else ()
    return model, row.get("name"), ()


def _openai_efforts(model: object) -> tuple[str, ...]:
    if not isinstance(model, str):
        return ()
    return _OPENAI_EFFORTS.get(re.sub(r"-\d{4}-\d{2}-\d{2}$", "", model), ())


def catalog_page(provider: str, payload: dict) -> tuple[list[dict], dict[str, str]]:
    rows = payload["models" if provider == "chatgpt" or provider in _GEMINI else "data"]
    if not isinstance(rows, list):
        raise TypeError("Invalid provider model catalog")
    models = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        model, label, effort = _catalog_row(provider, row)
        if isinstance(model, str) and model.strip():
            models.append({
                "id": model,
                "label": label if isinstance(label, str) and label.strip() else model,
                "reasoning_efforts": list(effort),
            })
    if provider in _GEMINI and payload.get("nextPageToken"):
        return models, {"pageToken": payload["nextPageToken"]}
    if provider == "anthropic" and payload.get("has_more"):
        return models, {"after_id": payload["last_id"]}
    return models, {}
