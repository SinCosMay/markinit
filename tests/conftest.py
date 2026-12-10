from datetime import UTC, datetime, timedelta

import pytest
from markinit import desk, market_input, research_api
from markinit.contracts import Bar, MarketSeries
from markinit.universe import BENCHMARK, COMPANIES


@pytest.fixture
def approved_market(monkeypatch, tmp_path):
    now = datetime(2026, 12, 10, 13, tzinfo=UTC)
    directory = tmp_path / "approved"
    directory.mkdir()
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    monkeypatch.setenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_DIR", str(directory))
    monkeypatch.delenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_BASE_URL", raising=False)
    for module in (desk, market_input, research_api):
        monkeypatch.setattr(module, "utcnow", lambda: now)

    def publish(through=None):
        through = through or now.date()
        for index, symbol in enumerate((*COMPANIES, BENCHMARK)):
            bars = [
                Bar(date=day, close=100 + (360 - offset) * (index + 1) / 20)
                for offset in range(360, -1, -1)
                if (day := through - timedelta(days=offset)).weekday() < 5
            ]
            series = MarketSeries(
                symbol=symbol, source_url="https://fixtures.example/approved", retrieved_at=now,
                price_type="adjusted_close", bars=bars,
            )
            (directory / f"{symbol}.json").write_text(series.model_dump_json())

    return directory, publish
