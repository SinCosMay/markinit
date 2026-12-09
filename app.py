"""Vercel ASGI entrypoint."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "backend"))
os.environ["MARKINIT_PUBLIC_DEPLOYMENT"] = "1"
os.environ["MARKINIT_SERVERLESS"] = "1"
os.environ["MARKINIT_DB"] = "postgres"
os.environ.setdefault("MARKINIT_RELEASE", "71e3480-vercel")

from markinit.api import app  # noqa: E402,F401
