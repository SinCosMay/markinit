"""Build complete, validated Yahoo Finance snapshots outside the web server."""

import argparse
import json
import os
import tempfile
from datetime import date, datetime, time, timedelta
from math import isfinite
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

from markinit.contracts import Bar, MarketSeries, utcnow
from markinit.market_input import _load_snapshot, bundle_version
from markinit.universe import BENCHMARK, COMPANIES

IST = ZoneInfo("Asia/Kolkata")
MIN_BARS = 1_000
SYMBOLS = (*COMPANIES, BENCHMARK)


def completed_on(now: datetime) -> date:
    local = now.astimezone(IST)
    return local.date() - timedelta(days=local.time() < time(17, 30))


def convert(symbol, frame, metadata, now) -> MarketSeries:
    ticker = BENCHMARK if symbol == BENCHMARK else f"{symbol}.NS"
    if (metadata.get("currency"), metadata.get("exchangeTimezoneName"), metadata.get("symbol")) != (
        "INR", "Asia/Kolkata", ticker,
    ):
        raise ValueError(f"{ticker}: unexpected source instrument, currency, or exchange time zone")
    by_date = {}
    missing_close = set()
    cutoff = completed_on(now)
    for instant, row in frame.iterrows():
        if instant.tzinfo is None:
            raise ValueError(f"{ticker}: missing exchange time zone in daily observations")
        day = instant.astimezone(IST).date()
        value = float(row["Adj Close"])
        if day > cutoff:
            continue
        if not isfinite(value) or value <= 0:
            missing_close.add(day)
            continue
        volume = float(row.get("Volume", float("nan")))
        bar = Bar(date=day, close=value, volume=int(volume) if isfinite(volume) and volume >= 0 else None)
        if day in by_date and bar != by_date[day]:
            raise ValueError(f"{ticker}: conflicting completed daily observations")
        by_date[day] = bar
    days = sorted(by_date)
    if len(days) < MIN_BARS or (days[-1] - days[0]).days < 1_650:
        raise ValueError(f"{ticker}: incomplete adjusted history")
    if (cutoff - days[-1]).days > 7:
        raise ValueError(f"{ticker}: latest completed observation is stale")
    return MarketSeries(
        symbol=symbol, source_url=f"https://finance.yahoo.com/quote/{quote(ticker, safe='')}/history/",
        retrieved_at=now, price_type="adjusted_close", bars=[by_date[day] for day in days],
        incomplete_sessions=sorted(day for day in missing_close if day > days[-1])[-7:],
    )


def generate(directory: Path, fetch) -> dict:
    now = utcnow()
    series = {symbol: convert(symbol, *fetch(symbol), now) for symbol in SYMBOLS}
    session = series[BENCHMARK].bars[-1].date
    if any(item.bars[-1].date != session for item in series.values()):
        raise ValueError("The six equities and benchmark do not share the latest completed session")
    directory.mkdir(parents=True, exist_ok=True)
    previous = {symbol: _load_snapshot(str(directory), symbol) for symbol in SYMBOLS}
    for symbol, before in previous.items():
        if before and before.bars and session < before.bars[-1].date:
            raise ValueError(f"{symbol}: refusing to replace a newer snapshot")
    contents = {symbol: item.model_dump_json() for symbol, item in series.items()}
    result = {"session": session.isoformat(), "symbols": len(series), "version": bundle_version(series)}
    if all(previous.values()) and bundle_version(previous) == result["version"]:
        return result | {"changed": False}
    # No output changes until every ticker, common session and payload pass.
    with tempfile.TemporaryDirectory(dir=directory) as staging:
        for symbol, payload in contents.items():
            path = Path(staging) / f"{symbol}.json"
            path.write_text(payload, encoding="utf-8")
            _load_snapshot(staging, symbol)
        for symbol in contents:
            filename = f"{symbol}.json"
            os.replace(Path(staging) / filename, directory / filename)
    return result | {"changed": True}


def fetch_yahoo(symbol):
    import yfinance

    yfinance.config.debug.hide_exceptions = False
    ticker = yfinance.Ticker(BENCHMARK if symbol == BENCHMARK else f"{symbol}.NS")
    through = completed_on(utcnow())
    start = through - timedelta(days=1_827)
    # Yahoo range results can lag the explicit historical endpoint. Use the
    # exchange date and yfinance's exclusive end to include the completed bar.
    frame = ticker.history(start=start.isoformat(), end=(through + timedelta(days=1)).isoformat(),
                           interval="1d", auto_adjust=False, actions=True, timeout=15)
    return frame, ticker.history_metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--authorized", action="store_true",
                        help="Affirm written permission for automated Yahoo collection for this use.")
    args = parser.parse_args()
    if not args.authorized:
        parser.error("Automated Yahoo data collection requires permission. No Yahoo request was made.")
    try:
        print(json.dumps(generate(args.output, fetch_yahoo)))
    except Exception as exc:  # noqa: BLE001 - Fail the batch without dumping upstream details.
        raise SystemExit(f"Snapshot refresh failed ({type(exc).__name__}). Last deployed snapshots are retained.") from None


if __name__ == "__main__":
    main()
