import json
from datetime import datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from markinit import voice
from markinit.api import create_app
from markinit.contracts import InferenceTrace, RunEvent
from markinit.inference_budget import BudgetDenied, InferenceBudget, InferenceLimits
from markinit.store import Store

from scripts import yahoo_snapshots


class DailyFrame:
    def __init__(self, last, *, count=1_820):
        self.last = last
        self.count = count

    def iterrows(self):
        for index in range(self.count):
            day = self.last - timedelta(days=self.count - index - 1)
            if day.weekday() < 5:
                yield day, {"Adj Close": 100.0 + index / 100, "Volume": 20}


def test_yahoo_snapshot_batch_keeps_every_previous_file_on_failure(monkeypatch, tmp_path):
    now = datetime(2026, 12, 9, 17, 45, tzinfo=yahoo_snapshots.IST)
    monkeypatch.setattr(yahoo_snapshots, "utcnow", lambda: now)

    def fetch(symbol):
        ticker = "^NSEI" if symbol == "^NSEI" else symbol + ".NS"
        return DailyFrame(now), {"symbol": ticker, "currency": "INR", "exchangeTimezoneName": "Asia/Kolkata"}

    generated = yahoo_snapshots.generate(tmp_path, fetch)
    assert (generated["changed"], generated["session"], generated["symbols"]) == (True, "2026-12-09", 7)
    first = {file.name: file.read_bytes() for file in tmp_path.glob("*.json")}
    assert set(first) == {f"{symbol}.json" for symbol in yahoo_snapshots.SYMBOLS}
    repeated = yahoo_snapshots.generate(tmp_path, fetch)
    assert not repeated["changed"] and repeated["version"] == generated["version"]
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    monkeypatch.setenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_DIR", str(tmp_path))
    with TestClient(create_app(str(tmp_path / "fixture.sqlite"))) as client:
        assert client.get("/api/market/version").json()["version"] == generated["version"]
    sample = json.loads(first["RELIANCE.json"])
    assert len(sample["bars"]) >= 1_000 and sample["price_type"] == "adjusted_close"
    assert sample["bars"][-1]["date"] == "2026-12-09"

    def damaged(symbol):
        frame, meta = fetch(symbol)
        return (DailyFrame(now, count=30) if symbol == "TCS" else frame), meta

    with pytest.raises(ValueError, match="incomplete"):
        yahoo_snapshots.generate(tmp_path, damaged)
    assert {path.name: path.read_bytes() for path in tmp_path.glob("*.json")} == first

    with pytest.raises(ValueError, match="instrument"):
        yahoo_snapshots.convert("TCS", DailyFrame(now), {"currency": "USD"}, now)
    preclose = now.replace(hour=14)
    frame, meta = fetch("TCS")
    series = yahoo_snapshots.convert("TCS", frame, meta, preclose)
    assert series.bars[-1].date.isoformat() == "2026-12-08"


def test_panel_holds_judge_capacity_across_independent_ledgers(tmp_path):
    store = Store(str(tmp_path / "desk.sqlite"))
    caps = InferenceLimits(max_requests_per_day=8, max_total_tokens_per_day=12_000)
    first = InferenceBudget(store.path, caps, run_id="selected")
    second = InferenceBudget(store.path, caps, run_id="other")
    with first.panel():
        for _ in range(6):
            reservation = first.reserve(300, 100)
            first.settle(reservation, 200, 50)
        with pytest.raises(BudgetDenied, match="request"), second.panel():
            pytest.fail("second panel should have been held")
        second.reserve(100, 100)
        with pytest.raises(BudgetDenied, match="request"):
            second.reserve(100, 100)
        judge = first.reserve(300, 100)
        first.settle(judge, 200, 50)
    with pytest.raises(BudgetDenied, match="already been attempted"), first.panel():
        pytest.fail("restarted panel should have been held")


def test_project_admission_circuit_and_spending_are_shared(monkeypatch, tmp_path):
    store = Store(str(tmp_path / "desk.sqlite"))
    left = InferenceBudget.from_env(store.path, run_id="gemini-a")
    right = InferenceBudget.from_env(store.path, run_id="gemini-b")
    left.reserve(10, 10, provider_scope="same-project", project_limits=(1, 100, 3))
    with pytest.raises(BudgetDenied, match="project"):
        right.reserve(10, 10, provider_scope="same-project", project_limits=(1, 100, 3))
    for _ in range(3):
        left.record_transient_failure("primary")
    with pytest.raises(BudgetDenied, match="cooldown"):
        right.reserve(10, 10, provider_scope="primary")
    assert right.reserve(10, 10, provider_scope="distinct").output_tokens == 10
    monkeypatch.setenv("MARKINIT_INFERENCE_DAILY_MICROUSD", "100")
    monkeypatch.setenv("MARKINIT_INFERENCE_MICROUSD_PER_TOKEN_CEILING", "2")
    priced = InferenceBudget.from_env(store.path)
    with pytest.raises(BudgetDenied, match="pricing"):
        priced.reserve(1, 1, prices=(0.1, 3))
    with pytest.raises(BudgetDenied, match="total token"):
        priced.reserve(10, 10, prices=(0.1, 1))


def archive_run(store, mode="frontier"):
    identifier = store.create("research", "TCS")
    with store.connect() as conn:
        conn.execute("UPDATE runs SET state='complete', result=? WHERE id=?", (json.dumps({
            "debate": {"thesis": {"mode": mode, "explanation_en": "Recorded English explanation.",
                                  "explanation_hi": "रिकॉर्ड किया गया विवरण।"}},
        }), identifier))
    store.event(identifier, RunEvent(stage="judge", actor="judge", state="complete", message="Fixture",
                                     inference=InferenceTrace(source="live", model="fixture-model")))
    return identifier


def test_homepage_prefers_price_backed_tcs_and_falls_back_when_unavailable(monkeypatch, tmp_path):
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    monkeypatch.setenv("MARKINIT_PUBLIC_MARKET_SNAPSHOT_DIR", str(tmp_path))
    monkeypatch.setenv("MARKINIT_DISABLE_LIVE_INFERENCE", "1")
    with TestClient(create_app(str(tmp_path / "desk.sqlite"))) as client:
        store = client.app.state.desk.store
        tcs = archive_run(store)
        newer = store.create("research", "BHARTIARTL")

        def price_archive(identifier, symbol, mode="frontier"):
            payload = {"market": {"symbol": symbol}, "forecast": {"probability": 0.5},
                       "debate": {"thesis": {"mode": mode}}}
            with store.connect() as conn:
                conn.execute("UPDATE runs SET state='complete', result=? WHERE id=?",
                             (json.dumps(payload), identifier))

        price_archive(newer, "BHARTIARTL")
        assert client.get("/api/recorded").json()["run_id"] == newer

        price_archive(tcs, "TCS")
        assert client.get("/api/recorded").json()["run_id"] == tcs
        assert client.get("/api/recorded?symbol=BHARTIARTL").json()["run_id"] == newer

        price_archive(tcs, "TCS", "deterministic")
        assert client.get("/api/recorded").json()["run_id"] == newer


def test_recorded_opening_and_voice_are_independent_of_inference(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    monkeypatch.delenv("MARKINIT_DEEPGRAM_API_KEY", raising=False)
    calls = []

    async def speech(text, selected, key):
        assert key == "synthetic-test-key"
        calls.append((text, selected))
        return b"mock audio"

    monkeypatch.setattr(voice, "synthesize", speech)
    with TestClient(create_app(str(tmp_path / "desk.sqlite"))) as client:
        assert client.get("/api/recorded").json() is None
        store = client.app.state.desk.store
        identifier = archive_run(store)
        archive_run(store, "mixed")
        endpoint = f"/api/voice/research/{identifier}/en"
        assert client.get("/api/recorded").json()["run_id"] == identifier
        assert client.get("/api/recorded?symbol=INFY").json() is None
        assert client.get("/api/recorded").json()["models"] == ["fixture-model"]
        assert client.get("/api/voice/languages").json() == []
        assert client.post(endpoint, json={}).status_code == 503
        monkeypatch.setenv("MARKINIT_DEEPGRAM_API_KEY", "synthetic-test-key")
        monkeypatch.setenv("MARKINIT_DEEPGRAM_VERIFIED_LANGUAGES", "en")
        assert client.get("/api/voice/languages").json() == ["en"]
        first = client.post(endpoint, json={})
        second = client.post(endpoint, json={})
        assert first.headers["content-type"] == "audio/mpeg"
        assert first.content == second.content == b"mock audio"
        assert calls == [("Recorded English explanation.", "flux-deepak-en")]
        assert client.post(f"/api/voice/research/{identifier}/hi", json={}).status_code == 503
        example = client.get("/api/synthetic-demo").json()
        assert example["input"] == "synthetic"
        assert example["forecast"]["probability"] is not None
        assert example["portfolio"]["positions"] and example["portfolio"]["stress"]
        assert store.latest_market("DEMOA") is None


def test_yahoo_reports_incomplete_latest_session_without_using_it():
    now = datetime(2026, 12, 9, 17, 45, tzinfo=yahoo_snapshots.IST)

    class MissingClose(DailyFrame):
        def iterrows(self):
            for day, row in super().iterrows():
                if day == self.last:
                    row["Adj Close"] = float("nan")
                yield day, row
            yield self.last + timedelta(days=1), {"Adj Close": 9999.0}

    series = yahoo_snapshots.convert(
        "TCS", MissingClose(now),
        {"currency": "INR", "exchangeTimezoneName": "Asia/Kolkata", "symbol": "TCS.NS"}, now,
    )
    assert series.bars[-1].date == now.date() - timedelta(days=1)
    assert series.incomplete_sessions == [now.date()]
    assert all(bar.close < 9999 for bar in series.bars)


@pytest.mark.parametrize(("status", "mime", "content", "failure"), [
    (200, "audio/mpeg; charset=binary", b"mock MP3", None),
    (401, "application/json", b"{}", httpx.HTTPStatusError),
    (200, "application/json", b"{}", ValueError),
    (200, "audio/mpeg", b"", ValueError),
    (200, "audio/mpeg", b"0" * 40, ValueError),
])
def test_speech_validates_deepgram_http_status_and_stream(monkeypatch, status, mime, content, failure):
    import asyncio

    factory = httpx.AsyncClient

    def deepgram(request):
        assert request.url.host == "api.deepgram.com"
        assert request.url.path == "/v2/speak"
        assert request.url.params["model"] == "flux-deepak-en"
        assert request.headers["Authorization"] == "Token example-credential"
        assert json.loads(request.content) == {"text": "Fixture explanation."}
        return httpx.Response(status, headers={"content-type": mime}, content=content)

    monkeypatch.setattr(voice.httpx, "AsyncClient", lambda **kwargs: factory(
        transport=httpx.MockTransport(deepgram), **kwargs,
    ))
    monkeypatch.setattr(voice, "MAX_BYTES", 32)
    call = voice.synthesize("Fixture explanation.", "flux-deepak-en", "example-credential")
    if failure:
        with pytest.raises(failure):
            asyncio.run(call)
    else:
        assert asyncio.run(call) == content


def test_voice_provider_failure_releases_generation_lease_and_charges_budget(monkeypatch, tmp_path):
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    monkeypatch.setenv("MARKINIT_DEEPGRAM_API_KEY", "synthetic-example-key")
    monkeypatch.setenv("MARKINIT_DEEPGRAM_VERIFIED_LANGUAGES", "en")
    path = str(tmp_path / "voice.sqlite")
    with TestClient(create_app(path)) as client:
        store = Store(path)
        identifier = archive_run(store)
        endpoint = f"/api/voice/research/{identifier}/en"

        async def unavailable(*args):
            raise ValueError("Private provider failure")

        monkeypatch.setattr(voice, "synthesize", unavailable)
        failed = client.post(endpoint, json={})
        assert failed.status_code == 502 and "Private" not in failed.text
        with store.connect() as conn:
            assert conn.execute("SELECT COUNT(*) FROM voice_leases").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM voice_requests").fetchone()[0] == 1
            day = conn.execute("SELECT day FROM voice_requests").fetchone()[0]
            conn.executemany("INSERT INTO voice_requests VALUES (?)", [(day,)] * 11)
        assert client.post(endpoint, json={}).status_code == 429
        assert client.post("/api/voice/research/" + ("0" * 32) + "/en", json={}).status_code == 404


def test_public_compact_openings_settle_byte_reservations_without_sharing_messages(tmp_path):
    import asyncio

    from markinit.compact_debate import deliberate_compact
    from markinit.connectors import _attest
    from markinit.contracts import utcnow
    from markinit.evidence import assess
    from markinit.provider import ProviderConfig, StructuredProvider
    from markinit.quant import forecast
    from markinit.universe import COMPANIES

    store = Store(str(tmp_path / "compact.sqlite"))
    budget = InferenceBudget(store.path, InferenceLimits(max_total_tokens_per_run=6_500))
    official = _attest(
        "rbi", source_url="https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid=10126",
        title="Synthetic fixture policy release", text="RBI lowered the repo rate by 25 basis points.",
        kind="regulator", published_at=utcnow(),
    )
    evidence = assess([official], []).evidence
    captured = []
    inflight = 0

    async def outbound(request):
        nonlocal inflight
        inflight += 1
        content = json.loads(request.content)
        name = content["response_format"]["json_schema"]["name"]
        data = json.loads(content["messages"][1]["content"])
        ids = list(data["facts"])
        if name == "CompactOpening":
            assert inflight == 1
            assert "peer" not in data and "own" not in data
            captured.append(name)
            answer = {"view": "neutral", "text": "Could financing pressure affect this sector?", "facts": ids}
        elif name == "CompactChallenge":
            captured.append(name)
            answer = {"text": "Do the figures address issuer cash flow or merely report the policy decision?",
                      "facts": ids, "change": None}
        else:
            captured.append(name)
            answer = {"view": "neutral", "english": "Company impacts are uncertain.",
                      "hindi": "असर अभी अनिश्चित है।", "facts": ids}
        await asyncio.sleep(0)
        inflight -= 1
        return httpx.Response(200, json={
            "choices": [{"message": {"content": json.dumps(answer)}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 200, "completion_tokens": 50},
        })

    def provider(config, **kwargs):
        return StructuredProvider(config, transport=httpx.MockTransport(outbound), **kwargs)

    async def emit(event):
        pass

    result = asyncio.run(deliberate_compact(
        COMPANIES["TCS"], evidence, forecast("TCS", None, None), emit,
        configurations={"default": ProviderConfig("fixture-key", "fixture-model", cache_size=0)},
        provider_factory=provider, hold_panel=True, budget=budget,
    ))
    assert captured == ["CompactOpening"] * 3 + ["CompactChallenge"] * 3 + ["CompactJudgment"]
    assert result.thesis.mode == "frontier"
    assert result.metrics.input_tokens == 1_400



def test_recorded_recovers_from_disconnected_database(monkeypatch, tmp_path):
    from psycopg import OperationalError

    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    with TestClient(create_app(str(tmp_path / "retry.sqlite"))) as client:
        store = client.app.state.desk.store
        identifier = archive_run(store)
        latest = store.latest
        calls = []

        def flaky(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise OperationalError("SSL connection closed")
            return latest(*args, **kwargs)

        monkeypatch.setattr(store, "latest", flaky)
        result = client.get("/api/recorded")
        assert result.status_code == 200 and result.json()["run_id"] == identifier
        assert len(calls) == 2

        def unavailable(*args, **kwargs):
            calls.append(1)
            raise OperationalError("SSL connection closed")

        monkeypatch.setattr(store, "latest", unavailable)
        result = client.get("/api/recorded")
        assert result.status_code == 503 and result.headers["Retry-After"] == "2"
        assert len(calls) == 4



def test_gnani_narration_cache_and_credit_cap(monkeypatch, tmp_path):
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", "1")
    monkeypatch.setenv("MARKINIT_FREE_INFERENCE_ONLY", "1")
    monkeypatch.setenv("GNANI_API_KEY", "fixture-key")
    calls = []

    async def speech(text, language, key):
        assert key == "fixture-key"
        calls.append(language)
        return b"ID3fixture"

    monkeypatch.setattr(voice, "synthesize_gnani", speech)
    with TestClient(create_app(str(tmp_path / "gnani.sqlite"))) as client:
        store = client.app.state.desk.store
        identifier = archive_run(store)
        assert client.get("/api/voice/languages").json() == ["en", "hi"]
        endpoint = f"/api/voice/research/{identifier}/en"
        first = client.post(endpoint, json={})
        second = client.post(endpoint, json={})
        assert first.status_code == second.status_code == 200
        assert first.content == second.content == b"ID3fixture"
        assert calls == ["en"]
        with store.connect() as conn:
            assert conn.execute("SELECT attempts FROM voice_credit_usage").fetchone()[0] == 1
            conn.execute("UPDATE voice_credit_usage SET attempts=24")
        assert client.post(endpoint, json={}).status_code == 200
        assert client.post(f"/api/voice/research/{identifier}/hi", json={}).status_code == 429
        assert calls == ["en"]
