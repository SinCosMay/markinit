"""Optional, operator-approved market data inputs."""

import asyncio
import json
import os
from datetime import timedelta
from pathlib import Path
from time import monotonic
from urllib.parse import parse_qsl

import httpx

from .contracts import Bar, MarketSeries, utcnow
from .universe import BENCHMARK, COMPANIES

PRIVATE_PROXY = "NIFTYBEES"
MAX_SNAPSHOT_BYTES = 2_000_000
_AUTH_QUERY_KEYS = {
    "key", "api_key", "apikey", "token", "access_token", "signature", "sig", "secret",
    "x_amz_signature", "x_amz_credential", "auth", "password",
}


def _load_snapshot(directory: str, symbol: str) -> MarketSeries | None:
    """Read at most one bounded, authorized market snapshot."""
    root = Path(directory).resolve()
    path = (root / f"{symbol}.json").resolve()
    if path.parent != root:
        raise ValueError("Market snapshot must remain inside the approved directory")
    if not path.is_file():
        return None
    with path.open("rb") as stream:
        payload = stream.read(MAX_SNAPSHOT_BYTES + 1)
    if len(payload) > MAX_SNAPSHOT_BYTES:
        raise ValueError("Market snapshot exceeds the configured input limit")
    series = MarketSeries.model_validate_json(payload)
    if series.symbol != symbol:
        raise ValueError("Market snapshot symbol does not match its filename")
    source = series.source_url
    query = {key.lower().replace("-", "_") for key, _ in parse_qsl(source.query or "", keep_blank_values=True)}
    if source.username or source.password or query.intersection(_AUTH_QUERY_KEYS):
        raise ValueError("Market snapshot source URL must be free of authorization material")
    return series


def benchmark_symbol() -> str:
    if os.getenv("MARKINIT_PUBLIC_DEPLOYMENT") != "1" and os.getenv("MARKINIT_MARKET_MODE") == "tejhq-private":
        return PRIVATE_PROXY
    return BENCHMARK


class MarketInput:
    def __init__(self):
        self._requests = asyncio.Lock()
        self._last_request = 0.0

    async def get(self, symbol: str) -> MarketSeries | None:
        if symbol not in COMPANIES and symbol not in {BENCHMARK, PRIVATE_PROXY}:
            raise ValueError("Market symbol is outside the supported research universe")
        public = os.getenv("MARKINIT_PUBLIC_DEPLOYMENT") == "1"
        snapshot_dir = os.getenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_DIR" if public else "MARKINIT_MARKET_SNAPSHOT_DIR")
        if snapshot_dir:
            series = _load_snapshot(snapshot_dir, symbol)
            if series is not None:
                return series
        mode = os.getenv("MARKINIT_MARKET_MODE", "connector")
        if public or mode == "snapshot-only":
            raise LookupError("No licensed market snapshot has been loaded")
        if mode != "tejhq-private":
            return None
        return await self._tejhq(symbol)

    async def _tejhq(self, symbol: str) -> MarketSeries:
        now = utcnow()
        to = now.date()
        params = {"from": (to - timedelta(days=364)).isoformat(), "to": to.isoformat()}
        url = f"https://api.tejhq.dev/v1/ohlcv/nse/{symbol}"
        async with self._requests:
            await asyncio.sleep(max(0, 2.1 - (monotonic() - self._last_request)))
            self._last_request = monotonic()
        async with (
            httpx.AsyncClient(timeout=6, follow_redirects=False) as client,
            client.stream("GET", url, params=params) as response,
        ):
            response.raise_for_status()
            if response.headers.get("content-type", "").split(";")[0] != "application/json":
                raise ValueError("Unexpected market content type")
            payload = bytearray()
            async for chunk in response.aiter_bytes():
                payload.extend(chunk)
                if len(payload) > 1_000_000:
                    raise ValueError("Market response exceeds limit")
            rows = json.loads(payload)["data"]
            request_url = str(response.url)
        bars = sorted(
            (Bar(date=row["date"], close=row["close"], volume=row.get("volume")) for row in rows),
            key=lambda bar: bar.date,
        )
        return MarketSeries(
            symbol=symbol, source_url=request_url, retrieved_at=utcnow(), bars=bars, price_type="close"
        )
