"""Vercel ASGI entrypoint."""
import os
import sys
from pathlib import Path

backend = Path(__file__).resolve().parent / "backend"
sys.path.insert(0, str(backend))
os.environ["MARKINIT_PUBLIC_DEPLOYMENT"] = "1"
os.environ["MARKINIT_SERVERLESS"] = "1"
os.environ["MARKINIT_FREE_INFERENCE_ONLY"] = "1"
os.environ["MARKINIT_DB"] = "postgres"
os.environ["TIKTOKEN_CACHE_DIR"] = str(backend / "markinit" / "_tokenizer_cache")
os.environ.setdefault("MARKINIT_RELEASE", os.getenv("VERCEL_GIT_COMMIT_SHA") or "unrecorded")

from markinit.api import app  # noqa: E402,F401
