"""Operator-verified Free plans and bounded public inference routing."""

import json
import os
from hashlib import sha256
from hmac import compare_digest
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

FREE_MODELS = {
    "groq": ("openai/gpt-oss-120b", "openai/gpt-oss-20b"),
    "gemini": ("gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-3.8-flash"),
}
Positive = Annotated[int, Field(strict=True, gt=0, le=10_000_000)]
Limits = tuple[Positive, Positive, Positive]


class FreeProject(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.-]{1,80}$")]
    key_sha256: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
    account_limits: Limits
    model_limits: dict[str, Limits] = Field(max_length=3)


def free_only() -> bool:
    return os.getenv("MARKINIT_FREE_INFERENCE_ONLY") == "1"


def approved_project(provider: str, key: str) -> FreeProject | None:
    raw = os.getenv("MARKINIT_FREE_INFERENCE_PROJECTS", "")
    if not key or provider not in FREE_MODELS or not raw or len(raw) > 4096:
        return None
    try:
        source = json.loads(raw)
        profile = FreeProject.model_validate(source.get(provider) if isinstance(source, dict) else None)
    except (ValidationError, ValueError, RecursionError):
        return None
    if not compare_digest(profile.key_sha256, sha256(key.encode()).hexdigest()):
        return None
    if not set(profile.model_limits) <= set(FREE_MODELS[provider]):
        return None
    return profile
