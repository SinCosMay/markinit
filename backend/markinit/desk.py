"""Coordinate source retrieval, isolated debate, and auditable revisions."""

import asyncio
import logging
import os
import re
from collections import deque
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from functools import lru_cache
from hashlib import sha256
from json import dumps
from pathlib import Path
from subprocess import SubprocessError, run
from time import monotonic

from . import connectors
from .cloud_runs import track_revision
from .compact_debate import deliberate_compact
from .contracts import (
    Company,
    CompanyResearch,
    Debate,
    Document,
    Evidence,
    EvidenceGraph,
    Forecast,
    GraphEdge,
    GraphNode,
    MarketSeries,
    Portfolio,
    RunEvent,
    RunProvenance,
    ShockRequest,
    ShockResult,
    StressResult,
    utcnow,
)
from .debate import deliberate
from .event_forecast import (
    condition_on_policy,
    observe_policy_window,
    prior_tilt_bps,
    repo_change,
    tilt_portfolio,
)
from .evidence import assess, recover_publication
from .free_inference import approved_project, free_only
from .graph import include_baseline, invalidate_graph, market_node_id, research_graph
from .inference_budget import InferenceBudget, live_inference_disabled
from .judge_recovery import RecoveryRejected, recover_judgment
from .market_input import (
    MarketInput,
    benchmark_symbol,
    expected_market_session,
    public_market_enabled,
)
from .policy_scenario import rate_move
from .policy_scenario import scenario as policy_scenario
from .quant import forecast, portfolio, validated_prices
from .settings import ProviderSettings
from .store import Store
from .universe import COMPANIES

log = logging.getLogger(__name__)
INVALID = {"contradicted", "withdrawn", "quarantined", "unverified"}
AgentEvent = Callable[[RunEvent], Awaitable[None]]


class MarketRefreshUnavailable(LookupError):
    pass


@lru_cache(maxsize=1)
def analysis_revision() -> str:
    digest = sha256()
    for path in sorted(Path(__file__).resolve().parent.glob("*.py")):
        digest.update(path.name.encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def application_commit() -> str:
    configured = os.getenv("MARKINIT_RELEASE", "").strip()
    if configured:
        return configured[:80]
    try:
        repo = Path(__file__).resolve().parents[2]
        options = {"cwd": repo, "text": True, "capture_output": True, "timeout": 2}
        identity = run(["git", "rev-parse", "HEAD"], check=True, **options).stdout.strip()
        changed = run(["git", "status", "--porcelain", "--untracked-files=no"], check=True, **options).stdout.strip()
        return identity + ("-dirty" if changed else "")
    except (OSError, SubprocessError):
        return "unrecorded"


class Desk:
    def __init__(self, store: Store, settings: ProviderSettings | None = None):
        self.store = store
        self.settings = settings
        self.release = application_commit()
        self.tasks: dict[str, asyncio.Task] = {}
        self._market_cache: dict[str, tuple[float, MarketSeries]] = {}
        self._market_tasks: dict[str, asyncio.Task] = {}
        self._workers = asyncio.Semaphore(3)
        self._lineage_lock = asyncio.Lock()
        self._market_input = MarketInput()
        self._model_runs: deque[float] = deque()

    def schedule(self, run_id: str, task: Callable[[], Awaitable[None]]):
        self.tasks[run_id] = asyncio.create_task(self._execute(run_id, task))
        self.tasks[run_id].add_done_callback(lambda _: self.tasks.pop(run_id, None))
        track_revision(self.tasks[run_id])

    @asynccontextmanager
    async def lineage_transaction(self):
        async with self._lineage_lock:
            with self.store.lineage_transaction():
                yield

    async def close(self):
        tasks = [*self.tasks.values(), *self._market_tasks.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _execute(self, run_id: str, task: Callable[[], Awaitable[None]]):
        try:
            async with self._workers:
                self.store.state(run_id, "running")
                async with asyncio.timeout(125):
                    await task()
        except asyncio.CancelledError:
            self.store.state(run_id, "failed", "Service stopped during this run.")
            raise
        except TimeoutError:
            self.store.event(run_id, RunEvent(
                stage="run", actor="desk", state="failed", message="Run exceeded its execution budget."
            ))
            self.store.state(run_id, "failed", "Run exceeded its execution budget.")
        except MarketRefreshUnavailable as exc:
            self.store.event(run_id, RunEvent(stage="market", actor="desk", state="failed", message=str(exc)))
            self.store.state(run_id, "failed", str(exc))
        except Exception:
            log.exception("Run %s failed", run_id)
            self.store.event(run_id, RunEvent(
                stage="run", actor="desk", state="failed", message="Analysis could not be completed."
            ))
            self.store.state(run_id, "failed", "Analysis could not be completed. Start a new run.")

    def event_sink(self, run_id: str) -> AgentEvent:
        async def emit(event: RunEvent):
            self.store.event(run_id, event)

        return emit

    async def _download_market(self, symbol: str) -> MarketSeries:
        async with asyncio.timeout(24):
            series = await self._market_input.get(symbol)
            if series is None:
                if os.getenv("MARKINIT_PUBLIC_DEPLOYMENT") == "1":
                    raise LookupError("No approved public market history is available")
                series = await connectors.fetch_market(symbol)
        if series.symbol != symbol or not series.bars:
            raise ValueError("Market provider returned an invalid or empty series")
        self._market_cache[symbol] = (monotonic(), series)
        return series

    async def market(self, symbol: str, refresh: bool) -> MarketSeries:
        if os.getenv("MARKINIT_PUBLIC_DEPLOYMENT") == "1" and not public_market_enabled():
            raise LookupError("No approved public market feed is configured")
        cached = self._market_cache.get(symbol)
        if cached and not refresh and monotonic() - cached[0] < 900:
            return cached[1]
        if symbol not in self._market_tasks:
            task = asyncio.create_task(self._download_market(symbol))
            self._market_tasks[symbol] = task

            def cleanup(done):
                self._market_tasks.pop(symbol, None)
                if not done.cancelled():
                    done.exception()

            task.add_done_callback(cleanup)
        try:
            return await asyncio.shield(self._market_tasks[symbol])
        except (TimeoutError, OSError, LookupError, ValueError, connectors.ConnectorUnavailable):
            if refresh:
                raise
            stored = cached[1] if cached else self.store.latest_market(symbol)
            if stored is None or (utcnow() - stored.retrieved_at).total_seconds() > 10 * 86_400:
                raise
            return stored

    async def documents(self, company: Company) -> tuple[list[Document], list[str]]:
        try:
            async with asyncio.timeout(18):
                documents, warnings = await connectors.fetch_documents(company)
            return [doc for doc in documents if doc.origin == "connector"], warnings
        except Exception as exc:  # noqa: BLE001 - an upstream connector failure must not block research.
            log.info("Source refresh failed for %s (%s)", company.symbol, type(exc).__name__)
            return [], ["Disclosure, macro and news sources could not be refreshed."]

    def portfolio_with_marks(
        self, markets: dict[str, MarketSeries], forecasts: dict[str, Forecast]
    ) -> Portfolio:
        companies = list(COMPANIES.values())
        history = self.store.paper_history()
        last = history[-1] if history else None
        benchmark = markets.get(benchmark_symbol())
        session = max(validated_prices(benchmark)[0], default=None) if benchmark else None
        equity = [mark["equity"] for mark in history]
        saved = last["allocation"] if last else None
        if session is None or (last and session.isoformat() <= last["day"]):
            return saved or portfolio(companies, forecasts, equity_history=equity)
        prices = {}
        for symbol, series in markets.items():
            if symbol in COMPANIES and (close := validated_prices(series)[0].get(session)) is not None:
                prices[symbol] = close
        held = last["weights"] if last else {}
        if any(symbol not in prices or symbol not in last["prices"] for symbol in held):
            candidate = saved or portfolio(companies, {}, equity_history=equity)
            return candidate.model_copy(update={"notes": [
                *candidate.notes, "Paper equity awaits matching closing prices for held positions."
            ]})
        next_equity = 100.0
        if last:
            # Only weights recorded on the preceding mark may earn this period's returns.
            next_equity = last["equity"] * (
                1 + sum(weight * (prices[symbol] / last["prices"][symbol] - 1)
                        for symbol, weight in held.items())
            )
        candidates = {symbol: item for symbol, item in forecasts.items()
                      if symbol in prices and item.as_of == session}
        result = portfolio(companies, candidates, equity_history=[*equity, next_equity])
        self.store.mark_paper(session.isoformat(), next_equity, prices, result)
        return result

    @staticmethod
    def used_evidence(debate: Debate, evidence: list[Evidence]) -> set[str]:
        used = set(debate.thesis.evidence_ids).union(
            evidence_id for argument in debate.arguments for evidence_id in argument.evidence_ids
        )
        by_id = {item.id: item for item in evidence}
        pending = list(used)
        while pending:
            item = by_id.get(pending.pop())
            if item:
                for dependency in item.corroborates:
                    if dependency not in used:
                        used.add(dependency)
                        pending.append(dependency)
        return used

    def graph_for(self, run_id: str) -> EvidenceGraph | None:
        graph = self.store.graph(run_id)
        return invalidate_graph(graph, self.store.invalid_graph_members(run_id)) if graph else None

    def _publish_canonical(self, run_id: str, evidence: list[Evidence]) -> set[str]:
        prior = {item.id: item for item in self.store.canonical()}
        self.store.record_evidence(run_id, evidence)
        effective = {item.id: item for item in self.store.canonical()}
        return {
            item.id for item in evidence if item.id in prior and prior[item.id].status == "verified"
            and effective.get(item.id, item).status in INVALID
        }

    def _schedule_revisions(self, invalidated: set[str], triggering_run: str):
        targets = {
            run_id for evidence_id in invalidated for run_id in self.store.affected(evidence_id)
        }
        by_symbol: dict[str, list[str]] = {}
        for run_id in targets:
            if run_id == triggering_run or not (run := self.store.get(run_id)):
                continue
            if run["kind"] not in {"research", "shock"}:
                continue
            symbols = {run["symbol"]}
            if run["kind"] == "shock" and run["result"]:
                symbols.update(run["result"]["affected_companies"])
            for symbol in symbols.intersection(COMPANIES):
                by_symbol.setdefault(symbol, []).append(run_id)
        triggering = self.store.get(triggering_run)
        if triggering and triggering["kind"] == "research":
            for original_id in by_symbol.pop(triggering["symbol"], []):
                self.store.link_revision(original_id, triggering_run, triggering_run)
        for symbol, original_ids in by_symbol.items():
            revision = self.store.create("research", symbol, triggering_run)
            for original_id in original_ids:
                self.store.link_revision(original_id, triggering_run, revision)
            self.store.event(revision, RunEvent(
                stage="lineage", actor="evidence", state="queued",
                message=f"Recomputing after evidence changed in run {triggering_run}.",
            ))
            self.schedule(revision, lambda rid=revision, ticker=symbol: self.research(rid, ticker, False))
        return len(targets)

    async def debate(
        self, company, evidence, statistical, emit, *, fresh=False, run_id=None,
        allow_macro_only=False, priority_evidence_ids: frozenset[str] = frozenset(),
    ):
        configs = ({} if live_inference_disabled() or self.settings is None else
                   await self.settings.debate_configs())
        if configs and any(configs.values()) and os.getenv("MARKINIT_PUBLIC_DEPLOYMENT") == "1":
            now = monotonic()
            while self._model_runs and now - self._model_runs[0] >= 3600:
                self._model_runs.popleft()
            configured = os.getenv("MARKINIT_MAX_MODEL_RUNS_PER_HOUR", "12")
            limit = min(120, int(configured)) if configured.isascii() and configured.isdigit() and len(configured) < 5 else 12
            if len(self._model_runs) >= limit:
                configs = {}
                await emit(RunEvent(
                    stage="inference", actor="desk", state="degraded",
                    message="Hourly deployment inference budget reached. Using deterministic debate.",
                ))
            else:
                self._model_runs.append(now)
        budget = InferenceBudget.from_env(self.store.path, run_id=run_id)
        if configs:
            if fresh:
                configs = {role: replace(config, cache_size=0) if config else None for role, config in configs.items()}
            return await deliberate_compact(
                company, evidence, statistical, emit, configurations=configs, budget=budget,
                require_company_evidence=not (
                    allow_macro_only or os.getenv("MARKINIT_PUBLIC_MACRO_DEBATE") == "1"
                ), priority_evidence_ids=priority_evidence_ids,
                hold_panel=self.store.postgres,
            )
        return await deliberate(
            company, evidence, statistical, emit, configurations=configs, fresh=fresh,
            budget=budget, priority_evidence_ids=priority_evidence_ids,
        )

    def provenance(self, run_id: str, evidence: list[Evidence]) -> RunProvenance:
        rows = [item.model_dump(mode="json") for item in sorted(evidence, key=lambda item: item.id)]
        return RunProvenance(
            application_commit=self.release,
            evidence_snapshot_sha256=sha256(dumps(rows, sort_keys=True).encode()).hexdigest(),
            created_at=self.store.get(run_id)["created_at"],
        )

    def research_fingerprint(self, symbol, evidence, markets):
        profiles = self.settings.view(allow_local=False)
        active_free_models = {
            entry["id"]: profile.model_dump(mode="json", exclude={"key_sha256"})
            for entry in profiles["providers"] if entry["connected"]
            and (profile := approved_project(entry["id"], self.settings.key(entry["id"])))
        } if free_only() else {}
        return sha256(dumps({
            "symbol": symbol, "analysis": analysis_revision(),
            "default_model": profiles["default"], "roles": profiles["roles"],
            "connected": sorted(entry["id"] for entry in profiles["providers"] if entry["connected"]),
            "free_inference": active_free_models,
            "gemini_projects": [
                os.getenv("MARKINIT_GEMINI_PROJECT"), os.getenv("MARKINIT_GEMINI_FALLBACK_PROJECT"),
                bool(os.getenv("MARKINIT_GEMINI_FALLBACK_API_KEY")),
            ],
            "evidence": sorted(
                (item.id, item.content_hash, item.credibility, tuple(sorted(item.corroborates)))
                for item in evidence if item.status == "verified" and item.kind != "submission"
            ),
            "market": {key: series.model_dump(mode="json", exclude={"retrieved_at"})
                       for key, series in markets.items()},
        }, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    async def research(self, run_id: str, symbol: str, refresh: bool):
        company = COMPANIES[symbol]
        emit = self.event_sink(run_id)
        await emit(RunEvent(
            stage="ingestion", actor="evidence", state="running",
            message="Retrieving exchange disclosures, RBI updates, financial headlines and market series.",
        ))
        benchmark = benchmark_symbol()
        symbols = [*COMPANIES, benchmark]
        expected = expected_market_session(utcnow()) if refresh and os.getenv("MARKINIT_PUBLIC_DEPLOYMENT") == "1" else None
        if expected is not None:
            market, session = await self._market_input.approved_bundle(expected)
            if session != expected:
                raise MarketRefreshUnavailable(
                    f"Fresh research requires a complete approved market bundle for {expected.isoformat()}. "
                    "Those closing prices are unavailable. Saved research remains available."
                )
        else:
            (documents, warnings), market_results = await asyncio.gather(
                self.documents(company),
                asyncio.gather(*(self.market(ticker, refresh) for ticker in symbols), return_exceptions=True),
            )
            market = {
                ticker: result for ticker, result in zip(symbols, market_results, strict=True)
                if isinstance(result, MarketSeries)
            }
            for ticker in (symbol, benchmark):
                if (series := market.get(ticker)) is None:
                    warnings.append(f"{ticker} market history is unavailable from the configured source.")
                    continue
                age = (utcnow().date() - max(bar.date for bar in series.bars)).days
                if age > 4:
                    warnings.append(f"{ticker} last available close is {age} calendar days old.")
                if (utcnow() - series.retrieved_at).total_seconds() > 1800:
                    warnings.append(f"{ticker} uses a market snapshot retrieved {series.retrieved_at.isoformat()}.")
        forecasts = {
            ticker: forecast(ticker, market.get(ticker), market.get(benchmark))
            for ticker in COMPANIES
        }
        current = forecasts[symbol]
        if expected is not None:
            if current.probability is None:
                raise MarketRefreshUnavailable(
                    f"The approved close for {expected.isoformat()} has insufficient price history "
                    f"for a {symbol} forecast. Saved research remains available."
                )
            documents, warnings = await self.documents(company)
        async with self.lineage_transaction():
            batch = assess(documents, self.store.canonical())
            invalidated = self._publish_canonical(run_id, [*batch.evidence, *batch.changed])
            self._schedule_revisions(invalidated, run_id)
        warnings.extend(batch.warnings)
        admitted = self.store.canonical(symbol)
        if not any(item.status == "verified" and symbol in item.symbols for item in admitted):
            warnings.append("No independently verified company-specific disclosure; "
                            "price history and available macro sources do not establish an issuer-specific thesis.")
        await emit(RunEvent(
            stage="evidence", actor="evidence", state="complete" if admitted else "degraded",
            message=f"{sum(item.status == 'verified' for item in admitted)} verified passages, "
                    f"{sum(item.status != 'verified' for item in admitted)} held for review.",
        ))
        reuse = bool(self.store.postgres and self.settings and not self.settings.editable)
        await emit(RunEvent(
            stage="forecast", actor="quant", state="complete" if current.probability is not None else "degraded",
            message="Walk-forward baseline evaluated." if current.probability is not None
                    else "A statistical forecast could not be issued with the available market history.",
        ))
        for attempt in range(2):
            fingerprint = self.research_fingerprint(symbol, admitted, market) if reuse else None
            # A refresh skips retained inputs and stage caches. An identical
            # completed analysis can still be reused after validating inputs.
            if fingerprint and (previous := self.store.cached_research(fingerprint)):
                self.store.remember_replay(run_id, previous)
                await emit(RunEvent(
                    stage="replay", actor="desk", state="complete",
                    message="Reused a completed analysis with the same sources, prices and model configuration.",
                ))
                return
            debate = await self.debate(company, admitted, current, emit, fresh=refresh, run_id=run_id)
            async with self.lineage_transaction():
                latest = self.store.canonical(symbol)
                if self.used_evidence(debate, admitted) - {item.id for item in latest if item.status == "verified"}:
                    if attempt == 0:
                        admitted = latest
                        await emit(RunEvent(
                            stage="lineage", actor="evidence", state="running",
                            message="Evidence changed during debate. Repeating analysis against the latest sources.",
                        ))
                        continue
                    raise RuntimeError("Evidence changed twice during debate")
                paper = self.portfolio_with_marks(market, forecasts)
                history = self.store.forecast_history(symbol)
                if current.probability is not None and current.id not in {item.id for item in history}:
                    history = [current, *history][:24]
                payload = CompanyResearch(
                    run_id=run_id, company=company, market=market.get(symbol), evidence=latest,
                    forecast=current, forecast_history=history, portfolio=paper, debate=debate, warnings=warnings,
                    provenance=self.provenance(run_id, latest),
                )
                graph = research_graph(run_id, latest, debate, forecasts, market, paper, symbol)
                await emit(RunEvent(
                    stage="run", actor="desk", state="complete",
                    message="Research, forecast, paper risk and provenance are recorded.",
                ))
                self.store.complete(
                    run_id, payload, graph, current, self.used_evidence(debate, latest),
                    {market_node_id(series): series for series in market.values()},
                    fingerprint=fingerprint,
                )
                return

    async def recover_judge(self, run_id: str, source_id: str):
        emit = self.event_sink(run_id)
        try:
            source = self.store.get(source_id)
            graph = self.store.graph(source_id)
            if not (source and source["kind"] == "research" and source["state"] == "complete"
                    and source["result"] and graph and not self.store.replay_source(source_id)):
                raise RecoveryRejected("A complete original research record is required.")
            archive = CompanyResearch.model_validate(source["result"])
            symbol = archive.company.symbol
            benchmark = benchmark_symbol()
            if (archive.run_id != source_id or source["symbol"] != symbol or COMPANIES.get(symbol) != archive.company
                    or not archive.market or archive.forecast.probability is None or archive.forecast.benchmark != benchmark):
                raise RecoveryRejected("The original company or forecast inputs are incomplete.")
            tickers = (*COMPANIES, benchmark)
            approved = await asyncio.gather(*(self._market_input.get(ticker) for ticker in tickers))
            sources = {ticker: item for ticker, item in zip(tickers, approved, strict=True) if item}
            market_nodes = {}
            for node in graph.nodes:
                if node.id.startswith("market:"):
                    series = self.store.market_input(source_id, node.id)
                    approved_source = sources.get(series.symbol) if series else None
                    if (not series or not approved_source or market_node_id(series) != node.id
                            or series.source_url != approved_source.source_url
                            or series.price_type != approved_source.price_type):
                        raise RecoveryRejected("An archived market input does not match its lineage or approved source.")
                    market_nodes[node.id] = series
            markets = {series.symbol: series for series in market_nodes.values()}
            if (set(markets) != set(tickers) or len(market_nodes) != len(tickers)
                    or markets.get(symbol) != archive.market):
                raise RecoveryRejected("The original approved market snapshots are incomplete.")
            forecasts = {ticker: forecast(ticker, markets[ticker], markets[benchmark]) for ticker in COMPANIES}
            if (
                forecasts[symbol].model_dump(exclude={"created_at"}) !=
                archive.forecast.model_dump(exclude={"created_at"})
                or {value.id for value in forecasts.values()} != {node.id for node in graph.nodes if node.kind == "forecast"}
            ):
                raise RecoveryRejected("The statistical forecasts changed since the original run.")
            forecasts[symbol] = archive.forecast

            def verified(items):
                return {item.id: item.model_dump(exclude={"retrieved_at"}) for item in items if item.status == "verified"}

            configs = {} if live_inference_disabled() or not self.settings else await self.settings.debate_configs()
            config = configs.get("judge", configs.get("default"))
            if not config:
                raise RecoveryRejected("A live judge connection is unavailable.")
            evidence = archive.evidence
            original = verified(evidence)

            def still_verified():
                current = verified(self.store.canonical(symbol))
                return original and all(current.get(key) == value for key, value in original.items())

            if not still_verified():
                raise RecoveryRejected("The original verified evidence is no longer current.")
            debate = await recover_judgment(
                archive, self.store.events(source_id), evidence, config,
                InferenceBudget.from_env(self.store.path, run_id=run_id), emit,
            )
            async with self.lineage_transaction():
                if not still_verified():
                    raise RecoveryRejected("The original evidence changed during judgment.")
                payload = archive.model_copy(update={
                    "run_id": run_id, "evidence": evidence, "debate": debate,
                    "provenance": self.provenance(run_id, evidence),
                    "warnings": [*archive.warnings, (
                        f"Six analyst responses are archived from {source_id}. "
                        "The judge ran once on the matched inputs. The Hindi stance is generated by a rule."
                    )],
                })
                graph = research_graph(run_id, evidence, debate, forecasts, markets, archive.portfolio, symbol)
                await emit(RunEvent(actor="desk", stage="run", state="complete",
                                    message="Archived analyst responses and a fresh judge are recorded."))
                self.store.complete(run_id, payload, graph, evidence_used=set(original), market_inputs=market_nodes)
        except (ValueError, LookupError, OSError) as exc:
            reason = str(exc) if isinstance(exc, RecoveryRejected) else "The original audit or approved inputs could not be verified."
            await emit(RunEvent(actor="desk", stage="run", state="failed", message=reason))
            self.store.state(run_id, "failed", reason)

    @staticmethod
    def shock_companies(shock: ShockRequest, focus: Company) -> list[Company]:
        body = f"{shock.title} {shock.text}"
        matched = [
            company for company in COMPANIES.values()
            if re.search(rf"(?<!\w)(?:{re.escape(company.symbol)}|{re.escape(company.name)})(?!\w)", body, re.IGNORECASE)
        ]
        return matched or [focus]

    async def _refresh_shock_market(
        self, baseline: CompanyResearch,
    ) -> tuple[dict[str, MarketSeries], dict[str, Forecast]] | None:
        """Use comparable, independently retrieved, newer closing prices only."""
        benchmark = benchmark_symbol()
        if benchmark != baseline.forecast.benchmark:
            return None
        tickers = [*COMPANIES, benchmark]
        retrieved = await asyncio.gather(
            *(self.market(ticker, True) for ticker in tickers), return_exceptions=True,
        )
        markets = {
            ticker: series for ticker, series in zip(tickers, retrieved, strict=True)
            if isinstance(series, MarketSeries)
        }
        focus = baseline.company.symbol
        if focus not in markets or benchmark not in markets:
            return None
        if baseline.market and baseline.market.price_type != markets[focus].price_type:
            return None
        forecasts = {
            ticker: forecast(
                ticker, markets[ticker], markets[benchmark], horizon=baseline.forecast.horizon_sessions,
            )
            for ticker in COMPANIES if ticker in markets
        }
        current = forecasts[focus]
        if current.as_of <= baseline.forecast.as_of or current.probability is None:
            return None
        # One unrelated ticker must not prevent a valid focus forecast.
        # Retain only comparable, usable forecasts from the same closing session.
        forecasts = {
            ticker: value for ticker, value in forecasts.items()
            if value.as_of == current.as_of and value.probability is not None
        }
        return {ticker: markets[ticker] for ticker in (*forecasts, benchmark)}, forecasts

    @staticmethod
    def _allocation_ready(markets: dict[str, MarketSeries], forecasts: dict[str, Forecast],
                          current: Forecast) -> bool:
        """A full portfolio rebalance needs a complete common closing session."""
        if set(forecasts) != set(COMPANIES) or current.benchmark not in markets:
            return False
        return all(
            current.as_of == max(validated_prices(series)[0], default=None)
            for series in markets.values()
        )

    async def _prime_policy_history(
        self, run_id: str, statistical: Forecast, evidence: list[Evidence], current: list[Evidence],
    ) -> None:
        if (os.environ.get("MARKINIT_RBI_POLICY_RESOLUTIONS") != "1"
                or os.environ.get("MARKINIT_EVIDENCE_MODE") == "off"
                or statistical.probability is None or statistical.horizon_sessions != 20):
            return
        supporting = {source for item in evidence for source in item.corroborates}
        decisions = {move for item in current if item.id in supporting and (move := repo_change(item))}
        if len(decisions) != 1:
            return
        day, _ = decisions.pop()
        if not 0 < (day - statistical.as_of).days <= 7:
            return
        documents = await connectors.fetch_rbi_policy_history(day, {str(item.source_url) for item in current})
        if documents:
            async with self.lineage_transaction():
                assessed = assess(documents, self.store.canonical())
                invalidated = self._publish_canonical(run_id, [*assessed.evidence, *assessed.changed])
                self._schedule_revisions(invalidated, run_id)

    async def shock(self, run_id: str, baseline: CompanyResearch, shock: ShockRequest):
        emit = self.event_sink(run_id)
        affected = self.shock_companies(shock, baseline.company)
        targets = [baseline.company, *(company for company in affected if company != baseline.company)]
        sectors = sorted({company.sector for company in affected})
        submission = Document(
            source_url=shock.source_url, title=shock.title, text=shock.text, published_at=shock.published_at,
            symbols=[company.symbol for company in affected], hypothetical=shock.hypothetical,
        )
        await emit(RunEvent(
            stage="shock", actor="evidence", state="running",
            message="Checking the submission against stored evidence and independently retrieved disclosures.",
        ))
        warnings: list[str] = []
        invalidated = set()
        if not shock.hypothetical:
            sources = await asyncio.gather(*(self.documents(company) for company in targets[:3]))
            docs = [doc for items, notes in sources for doc in items]
            if submission.source_url:
                docs.extend(await connectors.fetch_matching_filing(docs, str(submission.source_url)))
                if connectors.trusted_publisher(str(submission.source_url)):
                    try:
                        async with asyncio.timeout(10):
                            docs.extend(await connectors.fetch_publisher_article(
                                str(submission.source_url), submission.symbols,
                            ))
                    except (TimeoutError, connectors.ConnectorUnavailable):
                        warnings.append("The linked publisher headline could not be independently retrieved.")
            async with self.lineage_transaction():
                warnings.extend(dict.fromkeys(note for _, notes in sources for note in notes))
                refresh = assess(docs, self.store.canonical())
                invalidated = self._publish_canonical(run_id, [*refresh.evidence, *refresh.changed])
                warnings.extend(refresh.warnings)
                revised_count = self._schedule_revisions(invalidated, run_id)
        else:
            revised_count = 0
        canonical = self.store.canonical(baseline.company.symbol)
        all_evidence = self.store.canonical()
        submission = recover_publication(submission, all_evidence)
        assessed = assess([submission], all_evidence)
        evidence = assessed.evidence
        statuses = {item.status for item in evidence}
        if shock.hypothetical and "quarantined" not in statuses:
            status = "hypothetical"
        elif statuses.intersection({"quarantined", "contradicted", "withdrawn"}):
            status = next(value for value in ("quarantined", "contradicted", "withdrawn") if value in statuses)
        elif statuses == {"verified"}:
            status = "verified"
        else:
            status = "unverified"
        # A confirmed submission is represented by its connector passages in deliberation.
        # Use the same admitted material as the baseline unless the source refresh changed it.
        def trust_snapshot(items):
            return {item.id: (item.content_hash, item.credibility, tuple(item.corroborates))
                    for item in items if item.status == "verified" and item.kind != "submission"}

        changed = status == "verified" and trust_snapshot(baseline.evidence) != trust_snapshot(canonical)
        statistical = baseline.forecast
        paper = baseline.portfolio
        market_revision = None
        scenario_impact = None
        reasons = []
        if shock.hypothetical:
            if status == "quarantined":
                reasons.append("The submitted scenario contains detected instructions and is quarantined.")
            reasons.append("The scenario is hypothetical. The issued forecast and paper portfolio remain as recorded.")
            if shock.return_shock_pct is not None and status == "hypothetical":
                tickers = {company.symbol for company in affected}
                scenario_impact = sum(
                    position.weight * shock.return_shock_pct for position in paper.positions
                    if position.symbol in tickers
                )
                paper = paper.model_copy(update={
                    "id": f"scenario:{run_id}", "stress": [
                        *paper.stress, StressResult(name="Submitted hypothetical", return_pct=scenario_impact)
                    ]
                })
        elif status == "verified":
            if any("trusted_publisher" in item.flags for item in evidence):
                reasons.append("The named newsroom independently published the matching headline. "
                               "This corroborates the report, not a primary finding or the event's ultimate truth.")
            else:
                reasons.append("Independently retrieved passages corroborated the submitted event.")
        else:
            reasons.append("The submission did not satisfy the evidence policy. It is held outside the factual thesis.")
        if invalidated:
            reasons.append(f"Source validation changed {len(invalidated)} passage(s) across {revised_count} earlier run(s).")
        await emit(RunEvent(
            stage="verification", actor="evidence", state="complete", message=f"Submission classified as {status}.",
        ))
        priority_evidence_ids = frozenset(
            key for item in evidence if status == "verified" for key in item.corroborates
        )
        new_support = priority_evidence_ids - {item.id for item in baseline.evidence}
        if status == "verified" and (changed or new_support):
            await emit(RunEvent(
                stage="forecast", actor="quant", state="running",
                message="Checking for independently observed newer market closes.",
            ))
            market_revision = await self._refresh_shock_market(baseline)
        if market_revision is not None:
            _, refreshed_forecasts = market_revision
            statistical = refreshed_forecasts[baseline.company.symbol]
            reasons.append(
                "The forecast was recomputed from newer independently retrieved closing prices. "
                "This is an observed-market update, not an estimate of the event's causal impact."
            )
        else:
            reasons.append("No newer comparable market snapshot was established. "
                           "The statistical forecast and recorded holdings retain the baseline inputs.")
        if status == "verified":
            await self._prime_policy_history(run_id, statistical, evidence, all_evidence)
        hypothetical_result = None
        scenario_sources = []
        scenario_markets = {}
        requested_move = rate_move(shock.text)
        if status in {"hypothetical", "unverified"} and requested_move is not None:
            # This branch does not publish the submission, issue forecasts, or rebalance.
            archived_benchmark = None
            if graph := self.store.graph(baseline.run_id):
                for edge in graph.edges:
                    if edge.target == baseline.forecast.id and edge.relation == "market input":
                        item = self.store.market_input(baseline.run_id, edge.source)
                        if item and item.symbol == baseline.forecast.benchmark:
                            archived_benchmark = item
                            break
            if archived_benchmark and baseline.market:
                scenario_markets = {archived_benchmark.symbol: archived_benchmark,
                                    baseline.company.symbol: baseline.market}
                if graph:
                    wanted = {p.symbol for p in baseline.portfolio.positions} - scenario_markets.keys()
                    for node in graph.nodes:
                        if node.id.startswith("market:") and wanted:
                            series = self.store.market_input(baseline.run_id, node.id)
                            if series and series.symbol in wanted:
                                scenario_markets[series.symbol] = series
                                wanted.remove(series.symbol)
            history = [item for item in all_evidence if repo_change(item)]
            if (os.getenv("MARKINIT_RBI_POLICY_RESOLUTIONS") == "1"
                    and os.getenv("MARKINIT_EVIDENCE_MODE") != "off"):
                try:
                    async with asyncio.timeout(20):
                        docs = await connectors.fetch_rbi_policy_history(
                            baseline.forecast.as_of, {str(item.source_url) for item in history},
                        )
                    history = [*history, *assess(docs, []).evidence]
                except (TimeoutError, connectors.ConnectorUnavailable):
                    reasons.append("Some historical policy sources could not be refreshed.")
            hypothetical_result, note = policy_scenario(
                baseline, archived_benchmark, history, requested_move, portfolio_markets=scenario_markets,
            )
            reasons.append(note)
            if hypothetical_result:
                scenario_sources = [item for item in history if item.id in hypothetical_result.evidence_ids]
        elif status in {"unverified", "contradicted"}:
            reasons.append("To explore this claim without asserting it as fact, resubmit as a hypothetical scenario with an assumed price move.")
        changed = changed or market_revision is not None
        debate = baseline.debate
        if changed:
            debate = await self.debate(
                baseline.company, canonical, statistical, emit, run_id=run_id,
                allow_macro_only=status == "verified",
                priority_evidence_ids=priority_evidence_ids,
            )
            if debate.thesis == baseline.debate.thesis:
                reasons.append("The rerun retained the same thesis and reviewed evidence.")
            else:
                reasons.append("The judge's revised assessment reflects the refreshed admitted passages.")
        else:
            await emit(RunEvent(
                stage="deliberation", actor="judge", state="complete",
                message="The admitted evidence set did not change. The recorded debate is retained.",
            ))
        reasons.extend(dict.fromkeys([*warnings, *assessed.warnings]))
        async with self.lineage_transaction():
            all_current = self.store.canonical()
            current_ids = {item.id for item in all_current if item.status == "verified"}
            supporting_ids = {key for item in evidence if status == "verified" for key in item.corroborates}
            if status == "verified" and (self.used_evidence(debate, canonical) | supporting_ids) - current_ids:
                raise RuntimeError("Evidence changed during shock validation. Submit the shock again.")
            allocation_recomputed = False
            if market_revision is not None:
                refreshed_market, refreshed_forecasts = market_revision
                history = self.store.paper_history()
                if not self._allocation_ready(refreshed_market, refreshed_forecasts, statistical):
                    reasons.append("The focus forecast was updated, but incomplete common-session market data "
                                   "prevents a safe portfolio rebalance. Recorded holdings are retained.")
                elif not history or history[-1]["day"] < statistical.as_of.isoformat():
                    paper = self.portfolio_with_marks(refreshed_market, refreshed_forecasts)
                    updated_history = self.store.paper_history()
                    allocation_recomputed = bool(
                        updated_history and updated_history[-1]["day"] == statistical.as_of.isoformat()
                    )
                    if allocation_recomputed:
                        reasons.append("Paper allocation uses the independently refreshed closing session and risk limits.")
                    else:
                        reasons.append("Required preceding holdings prices are missing. The ledger was not advanced.")
                else:
                    reasons.append("The paper ledger already has this or a later session. Historical holdings are not overwritten.")
            conditioned = observation = None
            observation_inputs = {}
            rbi_proof = [item for item in all_current if item.id in supporting_ids and repo_change(item)]
            decisions = {repo_change(item) for item in rbi_proof}
            if len(decisions) == 1:
                baseline_graph = self.store.graph(baseline.run_id)
                benchmark = None
                if baseline_graph:
                    for edge in baseline_graph.edges:
                        if edge.target == baseline.forecast.id and edge.relation == "market input":
                            series = self.store.market_input(baseline.run_id, edge.source)
                            if series and series.symbol == statistical.benchmark:
                                benchmark = series
                                break
                observed_stock = baseline.market
                observed_benchmark = benchmark
                if market_revision:
                    observed_stock = market_revision[0].get(baseline.company.symbol)
                    observed_benchmark = market_revision[0].get(statistical.benchmark)
                conditioned, method_note = condition_on_policy(
                    baseline.company, statistical, observed_stock, observed_benchmark, rbi_proof[0], all_current, paper,
                )
                reasons.append(method_note)
                tilt_bps = prior_tilt_bps(statistical, rbi_proof[0])
                if market_revision is None and conditioned and conditioned.method == "sector_prior" and tilt_bps is not None:
                    paper, tilts = tilt_portfolio(paper, tilt_bps, rbi_proof[0].id)
                    if tilts:
                        reasons.append(paper.notes[-1])
                observation = observe_policy_window(observed_stock, observed_benchmark, rbi_proof[0])
                if observation and observed_stock and observed_benchmark:
                    observation_inputs = {series.symbol: series for series in (observed_stock, observed_benchmark)}
                elif statistical.as_of < next(iter(decisions))[0]:
                    reasons.append("A completed common close on or after the policy date is still pending.")
            self.commit_shock(
                run_id, baseline, shock, affected, sectors, evidence, status, canonical, debate,
                statistical, paper, scenario_impact, reasons, changed,
                [item for item in all_current if item.id in supporting_ids],
                market_revision=market_revision, allocation_recomputed=allocation_recomputed, conditioned=conditioned,
                historical_support=[item for item in all_current if conditioned and item.id in conditioned.evidence_ids],
                observation=observation, observation_inputs=observation_inputs,
                hypothetical_result=hypothetical_result, scenario_sources=scenario_sources,
                scenario_markets=scenario_markets,
            )
        await emit(RunEvent(
            stage="shock", actor="desk", state="complete", message="Comparison and evidence trail recorded.",
        ))

    def commit_shock(
        self, run_id, baseline, shock, affected, sectors, evidence, status, canonical, debate,
        statistical, paper, scenario_impact, reasons, deliberation_rerun, supporting_evidence,
        *, market_revision=None, allocation_recomputed=False, conditioned=None, historical_support=(),
        observation=None, observation_inputs=None, hypothetical_result=None, scenario_sources=(),
        scenario_markets=None,
    ):
        graph_inputs = [*canonical, *supporting_evidence, *historical_support] if status == "verified" else baseline.evidence
        graph_inputs = [*graph_inputs, *scenario_sources]
        source_evidence = list({item.id: item for item in graph_inputs}.values())
        payload = ShockResult(
            id=run_id, baseline_run_id=baseline.run_id, title=shock.title, status=status,
            affected_companies=[company.symbol for company in affected], affected_sectors=sectors,
            evidence=evidence, source_evidence=source_evidence, previous_forecast=baseline.forecast, revised_forecast=statistical,
            event_conditioned_forecast=conditioned, policy_market_observation=observation,
            hypothetical_policy_forecast=hypothetical_result,
            previous_thesis=baseline.debate.thesis, revised_thesis=debate.thesis,
            deliberation_rerun=deliberation_rerun,
            previous_portfolio=baseline.portfolio, revised_portfolio=paper,
            scenario_impact_pct=scenario_impact, reasons=reasons,
            provenance=self.provenance(run_id, [*source_evidence, *evidence]),
        )
        unique = {item.id: item for item in [*graph_inputs, *evidence]}
        markets, forecasts = market_revision or (
            {baseline.company.symbol: baseline.market} if baseline.market else {},
            {baseline.company.symbol: statistical},
        )
        if observation_inputs:
            markets = {**markets, **observation_inputs}
        if hypothetical_result and scenario_markets:
            markets = {**markets, **scenario_markets}
        graph = research_graph(
            run_id, list(unique.values()), debate, forecasts, markets, paper, baseline.company.symbol,
            link_allocation=not paper.id.startswith("event-tilt:") and (market_revision is None or allocation_recomputed),
        )
        if baseline_graph := self.store.graph(baseline.run_id):
            graph = include_baseline(graph, baseline_graph, baseline.portfolio.id, paper.id)
        proof = {key for item in evidence if item.status == "verified" for key in item.corroborates}
        if conditioned:
            proof.update(conditioned.evidence_ids)
            graph.nodes.append(GraphNode(
                id=conditioned.id, kind="forecast", label="RBI decision conditional comparison",
            ))
            graph.edges.extend(
                GraphEdge(source=key, target=conditioned.id, relation="policy evidence")
                for key in conditioned.evidence_ids
            )
            graph.edges.append(GraphEdge(
                source=conditioned.baseline_id, target=conditioned.id, relation="statistical baseline",
            ))
        if paper.id.startswith("event-tilt:"):
            graph.edges.extend(
                GraphEdge(source=item.id, target=paper.id, relation="policy evidence")
                for item in supporting_evidence if repo_change(item)
            )
        if hypothetical_result:
            graph.nodes.append(GraphNode(id=hypothetical_result.id, kind="forecast",
                                         label="Hypothetical rate sensitivity (not issued)"))
            graph.edges.extend(GraphEdge(source=key, target=hypothetical_result.id, relation="scenario evidence")
                               for key in hypothetical_result.evidence_ids)
            graph.edges.append(GraphEdge(source=hypothetical_result.baseline_id, target=hypothetical_result.id,
                                         relation="statistical baseline"))
            graph.edges.extend(
                GraphEdge(source=market_node_id(series), target=hypothetical_result.id,
                          relation="scenario market input")
                for series in (scenario_markets or {}).values()
            )
        if observation:
            observation_id = f"policy-observed:{run_id}"
            graph.nodes.append(GraphNode(id=observation_id, kind="claim", label="Observed policy-date market window"))
            graph.edges.append(GraphEdge(source=observation.evidence_id, target=observation_id, relation="policy evidence"))
            graph.edges.extend(
                GraphEdge(source=market_node_id(series), target=observation_id, relation="observed closing inputs")
                for series in observation_inputs.values()
            )
        self.store.complete(
            run_id, payload, graph, forecast=statistical if market_revision is not None else None,
            evidence_used=self.used_evidence(debate, graph_inputs) | proof,
            market_inputs={market_node_id(series): series for series in markets.values()},
        )

    async def withdraw(self, evidence_id: str, reason: str) -> tuple[str, list[str]]:
        async with self.lineage_transaction():
            item = next((item for item in self.store.canonical() if item.id == evidence_id), None)
            if item is None:
                raise KeyError(evidence_id)
            revision_id = self.store.create("withdrawal", item.symbols[0] if item.symbols else "*")
            revised = item.model_copy(update={"status": "withdrawn", "flags": [*item.flags, reason]})
            self.store.record_evidence(revision_id, [revised])
            affected = self.store.affected(evidence_id)
            self.store.event(revision_id, RunEvent(
                stage="lineage", actor="evidence", state="complete",
                message=f"Withdrew {evidence_id}. Found {len(affected)} dependent run(s).",
            ))
            self.store.state(revision_id, "complete")
            self._schedule_revisions({evidence_id}, revision_id)
            return revision_id, affected
