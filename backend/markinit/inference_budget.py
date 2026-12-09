"""Durable admission and usage accounting for outbound inference requests."""

import os
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import psycopg

from .postgres import connection as postgres_connection

INFERENCE_PAUSED = "Live inference is paused by MARKINIT_DISABLE_LIVE_INFERENCE"
INFERENCE_LEDGER_REQUIRED = "Live inference requires a shared inference budget"
INFERENCE_LEDGER_UNAVAILABLE = "Inference budget ledger is unavailable"
INFERENCE_USAGE_OVERRUN = "Provider token usage exceeded its inference reservation"


def live_inference_disabled() -> bool:
    return os.getenv("MARKINIT_DISABLE_LIVE_INFERENCE") == "1"


class BudgetDenied(ValueError):
    """A safe explanation of why inference cannot proceed."""


@dataclass(frozen=True)
class InferenceLimits:
    max_requests_per_run: int = 20
    max_input_tokens_per_run: int = 10_000
    max_output_tokens_per_run: int = 3_000
    max_total_tokens_per_run: int = 10_000
    max_requests_per_day: int = 100
    max_input_tokens_per_day: int = 60_000
    max_output_tokens_per_day: int = 12_000
    max_total_tokens_per_day: int = 60_000

    def __post_init__(self):
        if any(
            type(value) is not int or not 0 <= value <= 1_000_000_000
            for value in (getattr(self, item.name) for item in fields(self))
        ):
            raise ValueError("Inference limits must be integers between 0 and 1000000000")
        if self.max_total_tokens_per_run > 10_000:
            raise ValueError("The research token ceiling is 10000 per run")


def initialize_inference_ledger(conn: sqlite3.Connection) -> None:
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS inference_reservations (
            id INTEGER PRIMARY KEY,
            day TEXT NOT NULL,
            run_id TEXT NOT NULL,
            reserved_input INTEGER NOT NULL CHECK (reserved_input >= 0),
            reserved_output INTEGER NOT NULL CHECK (reserved_output >= 0),
            actual_input INTEGER CHECK (actual_input >= 0),
            actual_output INTEGER CHECK (actual_output >= 0),
            overrun INTEGER NOT NULL DEFAULT 0 CHECK (overrun IN (0, 1))
        );
        CREATE INDEX IF NOT EXISTS inference_reservations_day ON inference_reservations(day);
        CREATE INDEX IF NOT EXISTS inference_reservations_run ON inference_reservations(run_id);
        CREATE TABLE IF NOT EXISTS inference_cooldowns (scope TEXT PRIMARY KEY, expires DOUBLE PRECISION NOT NULL);
    """)


# A partially metered response can increase the charge but never release a
# reservation. Both token counts are required to reconcile unused capacity.
_TOTALS = """
    SELECT COUNT(*),
           COALESCE(SUM(CASE
               WHEN actual_input IS NOT NULL AND actual_output IS NOT NULL THEN actual_input
               ELSE MAX(reserved_input, COALESCE(actual_input, 0))
           END), 0),
           COALESCE(SUM(CASE
               WHEN actual_input IS NOT NULL AND actual_output IS NOT NULL THEN actual_output
               ELSE MAX(reserved_output, COALESCE(actual_output, 0))
           END), 0),
           COALESCE(MAX(overrun), 0)
    FROM inference_reservations
"""


@dataclass(frozen=True)
class InferenceReservation:
    id: int
    input_tokens: int
    output_tokens: int


class InferenceBudget:
    """One logical run backed by a daily ledger shared by all SQLite clients."""

    def __init__(
        self, database_path: str | Path, limits: InferenceLimits, *, run_id: str | None = None,
    ):
        self._postgres = str(database_path) == "postgres"
        self._database = None if self._postgres else Path(database_path).absolute().as_uri() + "?mode=rw"
        self._limits = limits
        self._run_id = run_id or uuid4().hex
        self._failure: str | None = None

    @classmethod
    def from_env(cls, database_path: str | Path, *, run_id: str | None = None) -> "InferenceBudget":
        budget = cls(database_path, InferenceLimits(), run_id=run_id)
        try:
            configured = {
                item.name: int(value)
                for item in fields(InferenceLimits)
                if (value := os.getenv(f"MARKINIT_INFERENCE_{item.name.upper()}")) is not None
            }
            budget._limits = InferenceLimits(**configured)
        except ValueError:
            budget._failure = "Invalid MARKINIT_INFERENCE budget configuration"
        return budget

    @contextmanager
    def _transaction(self):
        if self._failure:
            raise BudgetDenied(self._failure)
        try:
            # The store initializes the schema. Never recreate a missing ledger
            # during admission, since that would reset the day's accounting.
            if self._postgres:
                with postgres_connection(named_rows=False) as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    yield conn
            else:
                with closing(sqlite3.connect(self._database, uri=True, timeout=0.25)) as conn, conn:
                    conn.execute("BEGIN IMMEDIATE")
                    yield conn
        except (sqlite3.Error, psycopg.Error):
            self._failure = INFERENCE_LEDGER_UNAVAILABLE
            raise BudgetDenied(self._failure) from None

    @staticmethod
    def _check(totals: tuple[int, int, int, int], limits: tuple[int, int, int, int],
               request: tuple[int, int, int], period: str) -> None:
        requests, input_tokens, output_tokens, overrun = totals
        if overrun:
            raise BudgetDenied(INFERENCE_USAGE_OVERRUN)
        for used, additional, cap, dimension in zip(
            (requests, input_tokens, output_tokens, input_tokens + output_tokens),
            (*request, request[1] + request[2]), limits,
            ("request", "input token", "output token", "total token"), strict=True,
        ):
            if used + additional > cap:
                raise BudgetDenied(f"Inference {dimension} budget exhausted for this {period}")

    def defer_provider(self, scope: str, seconds: float) -> None:
        now = datetime.now(UTC).timestamp()
        with self._transaction() as conn:
            conn.execute("DELETE FROM inference_cooldowns WHERE expires <= ?", (now,))
            conn.execute("""
                INSERT INTO inference_cooldowns(scope, expires) VALUES (?, ?)
                ON CONFLICT(scope) DO UPDATE SET expires=excluded.expires
                WHERE excluded.expires > inference_cooldowns.expires
            """, (scope, now + min(86_400, max(60, seconds))))

    def reserve(self, input_tokens: int, output_tokens: int, *, provider_scope: str | None = None) -> InferenceReservation:
        if live_inference_disabled():
            raise BudgetDenied(INFERENCE_PAUSED)
        if type(input_tokens) is not int or type(output_tokens) is not int or min(input_tokens, output_tokens) < 1:
            raise BudgetDenied("Inference requires positive input and output token reservations")
        limits = self._limits
        request = (1, input_tokens, output_tokens)
        with self._transaction() as conn:
            if provider_scope and conn.execute(
                "SELECT 1 FROM inference_cooldowns WHERE scope=? AND expires>?",
                (provider_scope, datetime.now(UTC).timestamp()),
            ).fetchone():
                raise BudgetDenied("Provider is in a shared rate-limit cooldown")
            day = datetime.now(UTC).date().isoformat()
            self._check(
                conn.execute(_TOTALS + " WHERE run_id = ?", (self._run_id,)).fetchone(),
                (limits.max_requests_per_run, limits.max_input_tokens_per_run, limits.max_output_tokens_per_run,
                 limits.max_total_tokens_per_run),
                request, "run",
            )
            self._check(
                conn.execute(_TOTALS + " WHERE day = ?", (day,)).fetchone(),
                (limits.max_requests_per_day, limits.max_input_tokens_per_day, limits.max_output_tokens_per_day,
                 limits.max_total_tokens_per_day),
                request, "UTC day",
            )
            sql = """INSERT INTO inference_reservations (day, run_id, reserved_input, reserved_output)
                     VALUES (?, ?, ?, ?)"""
            row = conn.execute(
                sql + (" RETURNING id" if self._postgres else ""),
                (day, self._run_id, input_tokens, output_tokens),
            )
            identifier = row.fetchone()[0] if self._postgres else row.lastrowid
            return InferenceReservation(identifier, input_tokens, output_tokens)

    def settle(
        self, reservation: InferenceReservation, input_tokens: int | None, output_tokens: int | None,
    ) -> None:
        if input_tokens is None and output_tokens is None:
            return
        overrun = (
            (input_tokens is not None and input_tokens > reservation.input_tokens)
            or (output_tokens is not None and output_tokens > reservation.output_tokens)
        )
        with self._transaction() as conn:
            row = conn.execute(
                """UPDATE inference_reservations SET actual_input = ?, actual_output = ?, overrun = ?
                   WHERE id = ? AND run_id = ? AND actual_input IS NULL AND actual_output IS NULL""",
                (input_tokens, output_tokens, int(overrun), reservation.id, self._run_id),
            )
            if row.rowcount != 1:
                self._failure = INFERENCE_LEDGER_UNAVAILABLE
                raise BudgetDenied(self._failure)
        if overrun:
            raise BudgetDenied(INFERENCE_USAGE_OVERRUN)
