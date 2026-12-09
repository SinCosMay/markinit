"""SQLite run journal and immutable provenance snapshots."""

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from uuid import uuid4

from .contracts import (
    Evidence,
    EvidenceGraph,
    Forecast,
    MarketSeries,
    Portfolio,
    RunEvent,
    utcnow,
)
from .inference_budget import initialize_inference_ledger


class Store:
    def __init__(self, path: str):
        self.path = path
        Path(path).resolve().parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS desk_metadata (name TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL, symbol TEXT NOT NULL,
                    state TEXT NOT NULL, created_at TEXT NOT NULL,
                    baseline_id TEXT, result TEXT, error TEXT
                );
                CREATE INDEX IF NOT EXISTS runs_lookup ON runs(kind, symbol, created_at DESC);
                CREATE TABLE IF NOT EXISTS events (
                    run_id TEXT NOT NULL, seq INTEGER NOT NULL, payload TEXT NOT NULL,
                    PRIMARY KEY(run_id, seq), FOREIGN KEY(run_id) REFERENCES runs(id)
                );
                CREATE TABLE IF NOT EXISTS evidence_log (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL,
                    state TEXT NOT NULL, run_id TEXT NOT NULL, payload TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS evidence_lookup ON evidence_log(id, seq DESC);
                CREATE TABLE IF NOT EXISTS graphs (run_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS graph_members (
                    node_id TEXT NOT NULL, run_id TEXT NOT NULL,
                    PRIMARY KEY(node_id, run_id)
                );
                CREATE TABLE IF NOT EXISTS issued_forecasts (
                    id TEXT PRIMARY KEY, symbol TEXT NOT NULL, issued_at TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS forecast_lookup ON issued_forecasts(symbol, issued_at DESC);
                CREATE TABLE IF NOT EXISTS revision_links (
                    original_id TEXT NOT NULL, trigger_id TEXT NOT NULL, revision_id TEXT NOT NULL,
                    PRIMARY KEY(original_id, revision_id)
                );
                CREATE TABLE IF NOT EXISTS market_inputs (
                    node_id TEXT PRIMARY KEY, payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS paper_marks (
                    day TEXT PRIMARY KEY, equity REAL NOT NULL,
                    weights TEXT NOT NULL, prices TEXT NOT NULL, allocation TEXT
                );
            """)
            initialize_inference_ledger(conn)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(paper_marks)")}
            if "allocation" not in columns:
                conn.execute("ALTER TABLE paper_marks ADD COLUMN allocation TEXT")

    @contextmanager
    def connect(self):
        with sqlite3.connect(self.path, timeout=8) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            yield conn

    def bind_profile(self, profile: str):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT value FROM desk_metadata WHERE name='profile'").fetchone()
            if row:
                if row["value"] != profile:
                    raise RuntimeError("Use a separate database for public and private Markinit deployments.")
                return
            if profile == "public" and any(
                conn.execute(query).fetchone()
                for query in (
                    "SELECT 1 FROM runs LIMIT 1", "SELECT 1 FROM events LIMIT 1",
                    "SELECT 1 FROM evidence_log LIMIT 1", "SELECT 1 FROM graphs LIMIT 1",
                    "SELECT 1 FROM graph_members LIMIT 1", "SELECT 1 FROM issued_forecasts LIMIT 1",
                    "SELECT 1 FROM revision_links LIMIT 1", "SELECT 1 FROM market_inputs LIMIT 1",
                    "SELECT 1 FROM paper_marks LIMIT 1",
                )
            ):
                raise RuntimeError("Existing unclassified research data cannot be served by the public profile.")
            conn.execute("INSERT INTO desk_metadata VALUES ('profile', ?)", (profile,))

    def fail_abandoned(self):
        with self.connect() as conn:
            conn.execute(
                "UPDATE runs SET state='failed', error=? WHERE state IN ('queued','running')",
                ("This run was interrupted by a service restart. Start a new run.",),
            )

    def create(self, kind: str, symbol: str, baseline_id: str | None = None) -> str:
        run_id = uuid4().hex
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO runs VALUES (?, ?, ?, 'queued', ?, ?, NULL, NULL)",
                (run_id, kind, symbol, utcnow().isoformat(), baseline_id),
            )
        return run_id

    def get(self, run_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            return None
        result = dict(row)
        if result["result"]:
            result["result"] = json.loads(result["result"])
        return result

    def latest(self, symbol: str) -> dict | None:
        with self.connect() as conn:
            row = conn.execute(
                """SELECT id FROM runs
                   WHERE kind='research' AND symbol=? AND state='complete'
                     AND NOT EXISTS (
                        SELECT 1 FROM graph_members AS m JOIN evidence_log AS e ON e.id=m.node_id
                        WHERE m.run_id=runs.id AND e.state != 'verified'
                        AND e.seq=(SELECT MAX(l.seq) FROM evidence_log AS l WHERE l.id=e.id)
                        AND EXISTS (SELECT 1 FROM graph_members AS used
                          WHERE used.run_id=runs.id AND used.node_id='used:' || e.id)
                     )
                   ORDER BY created_at DESC LIMIT 1""",
                (symbol,),
            ).fetchone()
        return self.get(row["id"]) if row else None

    def state(self, run_id: str, state: str, error: str | None = None):
        with self.connect() as conn:
            conn.execute("UPDATE runs SET state=?, error=? WHERE id=?", (state, error, run_id))

    def event(self, run_id: str, event: RunEvent):
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 FROM events WHERE run_id=?", (run_id,)
            ).fetchone()
            event = event.model_copy(update={"seq": row[0]})
            conn.execute(
                "INSERT INTO events VALUES (?, ?, ?)", (run_id, event.seq, event.model_dump_json())
            )

    def events(self, run_id: str, after: int = 0) -> list[RunEvent]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT payload FROM events WHERE run_id=? AND seq>? ORDER BY seq", (run_id, after)
            ).fetchall()
        return [RunEvent.model_validate_json(row[0]) for row in rows]

    def canonical(self, symbol: str | None = None) -> list[Evidence]:
        with self.connect() as conn:
            rows = conn.execute("""
                SELECT payload FROM evidence_log AS e
                WHERE seq = (SELECT MAX(l.seq) FROM evidence_log AS l WHERE l.id=e.id)
                ORDER BY seq DESC LIMIT 2000
            """).fetchall()
        evidence = [Evidence.model_validate_json(row[0]) for row in rows]
        return [item for item in evidence if symbol is None or not item.symbols or symbol in item.symbols]

    def affected(self, evidence_id: str) -> list[str]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT run_id FROM graph_members WHERE node_id=? ORDER BY run_id",
                (f"used:{evidence_id}",),
            ).fetchall()
        return [row[0] for row in rows]

    def record_evidence(self, run_id: str, evidence: list[Evidence]):
        with self.connect() as conn:
            self._write_evidence(conn, run_id, evidence)

    @staticmethod
    def _write_evidence(conn, run_id: str, evidence: list[Evidence]):
        for item in evidence:
            record = item.model_dump_json()
            old = conn.execute(
                "SELECT state, payload FROM evidence_log WHERE id=? ORDER BY seq DESC LIMIT 1",
                (item.id,),
            ).fetchone()
            if old and (old["state"] == "withdrawn" or old["payload"] == record):
                continue
            conn.execute(
                "INSERT INTO evidence_log(id, state, run_id, payload) VALUES (?, ?, ?, ?)",
                (item.id, item.status, run_id, record),
            )

    def forecast_history(self, symbol: str, limit: int = 24) -> list[Forecast]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT payload FROM issued_forecasts WHERE symbol=?
                   ORDER BY issued_at DESC LIMIT ?""",
                (symbol, limit),
            ).fetchall()
        return [Forecast.model_validate_json(row[0]) for row in rows]

    def complete(
        self, run_id: str, payload, graph: EvidenceGraph, forecast: Forecast | None = None,
        evidence_used: set[str] | None = None, market_inputs: dict[str, MarketSeries] | None = None,
    ):
        members = {node.id for node in graph.nodes}
        members.update(f"used:{value}" for value in evidence_used or ())
        with self.connect() as conn:
            if forecast is not None and forecast.probability is not None:
                conn.execute(
                    "INSERT OR IGNORE INTO issued_forecasts VALUES (?, ?, ?, ?)",
                    (forecast.id, forecast.symbol, forecast.created_at.isoformat(), forecast.model_dump_json()),
                )
            conn.executemany(
                "INSERT OR IGNORE INTO market_inputs VALUES (?, ?)",
                ((node_id, series.model_dump_json()) for node_id, series in (market_inputs or {}).items()),
            )
            conn.execute("INSERT INTO graphs VALUES (?, ?)", (run_id, graph.model_dump_json()))
            conn.executemany(
                "INSERT INTO graph_members VALUES (?, ?)", ((member, run_id) for member in members),
            )
            conn.execute(
                "UPDATE runs SET state='complete', result=? WHERE id=?",
                (payload.model_dump_json(), run_id),
            )

    def invalid_graph_members(self, run_id: str) -> set[str]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT e.id FROM graph_members AS member JOIN evidence_log AS e ON e.id=member.node_id
                   WHERE member.run_id=? AND e.state != 'verified'
                   AND e.seq=(SELECT MAX(l.seq) FROM evidence_log AS l WHERE l.id=e.id)""",
                (run_id,),
            ).fetchall()
        return {row["id"] for row in rows}

    def graph(self, run_id: str) -> EvidenceGraph | None:
        with self.connect() as conn:
            row = conn.execute("SELECT payload FROM graphs WHERE run_id=?", (run_id,)).fetchone()
        return EvidenceGraph.model_validate_json(row[0]) if row else None

    def latest_market(self, symbol: str) -> MarketSeries | None:
        with self.connect() as conn:
            row = conn.execute(
                """SELECT payload FROM market_inputs WHERE json_extract(payload, '$.symbol')=?
                   ORDER BY rowid DESC LIMIT 1""", (symbol,),
            ).fetchone()
        return MarketSeries.model_validate_json(row[0]) if row else None

    def market_input(self, run_id: str, node_id: str) -> MarketSeries | None:
        with self.connect() as conn:
            row = conn.execute(
                """SELECT input.payload FROM market_inputs AS input
                   JOIN graph_members AS member ON member.node_id=input.node_id
                   WHERE member.run_id=? AND input.node_id=?""",
                (run_id, node_id),
            ).fetchone()
        return MarketSeries.model_validate_json(row[0]) if row else None

    def link_revision(self, original_id: str, trigger_id: str, revision_id: str):
        with self.connect() as conn:
            conn.execute("INSERT OR IGNORE INTO revision_links VALUES (?, ?, ?)", (
                original_id, trigger_id, revision_id,
            ))

    def revisions(self, run_id: str) -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT original_id, trigger_id, revision_id, r.symbol, r.state
                   FROM revision_links JOIN runs AS r ON r.id=revision_id
                   WHERE original_id=? OR trigger_id=? ORDER BY r.created_at DESC""",
                (run_id, run_id),
            ).fetchall()
        return [dict(row) for row in rows]

    def paper_history(self) -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM paper_marks ORDER BY day").fetchall()
        return [
            {"day": row["day"], "equity": row["equity"], "weights": json.loads(row["weights"]),
             "prices": json.loads(row["prices"]), "allocation": (
                 Portfolio.model_validate_json(row["allocation"]) if row["allocation"] else None
             )}
            for row in rows
        ]

    def mark_paper(self, day: str, equity: float, prices: dict, allocation: Portfolio):
        weights = {position.symbol: position.weight for position in allocation.positions}
        with self.connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO paper_marks VALUES (?, ?, ?, ?, ?)",
                (day, equity, json.dumps(weights), json.dumps(prices), allocation.model_dump_json()),
            )
