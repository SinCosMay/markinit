"""Optional, operator-approved market data inputs."""

import asyncio
import json
import os
from datetime import date, datetime, time, timedelta
from hashlib import sha256
from pathlib import Path
from time import monotonic
from urllib.parse import parse_qsl
from zoneinfo import ZoneInfo

import httpx

from .contracts import Bar, MarketSeries, utcnow
from .quant import validated_prices
from .universe import BENCHMARK, COMPANIES

PRIVATE_PROXY = "NIFTYBEES"
MAX_SNAPSHOT_BYTES = 2_000_000
_AUTH_QUERY_KEYS = {
    "key", "api_key", "apikey", "token", "access_token", "signature", "sig", "secret",
    "x_amz_signature", "x_amz_credential", "auth", "password",
}


def snapshot_dir(*, public: bool) -> str | None:
    directory = os.getenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_DIR" if public else "MARKINIT_MARKET_SNAPSHOT_DIR")
    if public and directory and not Path(directory).is_absolute():
        return str(Path(__file__).resolve().parents[2] / directory)
    return directory


def bundle_version(series: dict[str, MarketSeries]) -> str:
    payload = {symbol: value.model_dump(mode="json", exclude={"retrieved_at"}) for symbol, value in series.items()}
    return sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def public_snapshot_bundle() -> dict[str, MarketSeries] | None:
    if os.getenv("MARKINIT_PUBLIC_DEPLOYMENT") != "1" or not (directory := snapshot_dir(public=True)):
        return None
    market = {}
    try:
        for symbol in (*COMPANIES, BENCHMARK):
            series = _load_snapshot(directory, symbol)
            if not series:
                return None
            market[symbol] = series
    except (OSError, ValueError):
        return None
    return market


def snapshot_bundle_info(market: dict[str, MarketSeries]) -> dict:
    return {"session": min(max(bar.date for bar in series.bars) for series in market.values()),
            "version": bundle_version(market), "symbols": len(market)}


def expected_market_session(now: datetime) -> date:
    # Match the snapshot publisher's 17:30 IST cutoff. Without an exchange
    # calendar, require an approved close on weekdays, including holidays.
    local = now.astimezone(ZoneInfo("Asia/Kolkata"))
    session = local.date() - timedelta(days=local.time() < time(17, 30))
    while session.weekday() >= 5:
        session -= timedelta(days=1)
    return session


def complete_bundle_session(market: dict[str, MarketSeries]) -> date | None:
    if market.keys() != {*COMPANIES, BENCHMARK}:
        return None
    sessions = set()
    for series in market.values():
        prices, conflicts = validated_prices(series)
        if not prices or conflicts:
            return None
        last = max(prices)
        if any(bar.date > last for bar in series.bars) or any(day >= last for day in series.incomplete_sessions):
            return None
        sessions.add(last)
    return sessions.pop() if len(sessions) == 1 else None


def public_market_enabled() -> bool:
    return bool(snapshot_dir(public=True) or os.getenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_BASE_URL"))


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
    return _validated_snapshot(payload, symbol)


def _validated_snapshot(payload: bytes | bytearray, symbol: str) -> MarketSeries:
    if len(payload) > MAX_SNAPSHOT_BYTES:
        raise ValueError("Market snapshot exceeds the configured input limit")
    series = MarketSeries.model_validate_json(payload)
    if series.symbol != symbol:
        raise ValueError("Market snapshot symbol does not match its filename")
    if not series.bars or series.retrieved_at > utcnow() + timedelta(minutes=2):
        raise ValueError("Market snapshot is empty or has a future retrieval timestamp")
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

    async def approved_bundle(self, expected: date) -> tuple[dict[str, MarketSeries], date | None]:
        """Load one complete approved bundle without mixing local and remote files."""
        local = public_snapshot_bundle() or {}
        local_session = complete_bundle_session(local)
        origin = os.getenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_BASE_URL")
        if origin and (local_session is None or local_session < expected):
            symbols = (*COMPANIES, BENCHMARK)
            results = await asyncio.gather(
                *(self._approved_remote(origin, symbol) for symbol in symbols), return_exceptions=True,
            )
            remote = {symbol: series for symbol, series in zip(symbols, results, strict=True)
                      if isinstance(series, MarketSeries)}
            remote_session = complete_bundle_session(remote)
            if remote_session and (local_session is None or remote_session > local_session):
                return remote, remote_session
        return local, local_session

    async def get(self, symbol: str) -> MarketSeries | None:
        if symbol not in COMPANIES and symbol not in {BENCHMARK, PRIVATE_PROXY}:
            raise ValueError("Market symbol is outside the supported research universe")
        public = os.getenv("MARKINIT_PUBLIC_DEPLOYMENT") == "1"
        if directory := snapshot_dir(public=public):
            series = _load_snapshot(directory, symbol)
            if series is not None:
                return series
        if public and (approved_origin := os.getenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_BASE_URL")):
            return await self._approved_remote(approved_origin, symbol)
        mode = os.getenv("MARKINIT_MARKET_MODE", "connector")
        if public or mode == "snapshot-only":
            raise LookupError("No licensed market snapshot has been loaded")
        if mode != "tejhq-private":
            return None
        return await self._tejhq(symbol)

    async def _approved_remote(self, origin: str, symbol: str) -> MarketSeries:
        """Fetch a normalized daily file from the operator's approved public-data origin."""
        base = httpx.URL(origin)
        if base.scheme != "https" or not base.host or base.userinfo or base.query or base.fragment:
            raise ValueError("The approved market origin must be an HTTPS URL without credentials or query")
        url = base.copy_with(path=f"{base.path.rstrip('/')}/{symbol}.json")
        try:
            async with (
                httpx.AsyncClient(timeout=6, follow_redirects=False) as client,
                client.stream("GET", url, headers={"Accept": "application/json"}) as response,
            ):
                response.raise_for_status()
                if response.headers.get("content-type", "").split(";")[0] != "application/json":
                    raise ValueError("Approved market origin did not return JSON")
                payload = bytearray()
                async for chunk in response.aiter_bytes(chunk_size=32_768):
                    payload.extend(chunk)
                    if len(payload) > MAX_SNAPSHOT_BYTES:
                        raise ValueError("Approved market snapshot exceeds the input limit")
        except httpx.HTTPError as exc:
            raise LookupError("Approved market history could not be retrieved") from exc
        return _validated_snapshot(payload, symbol)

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
