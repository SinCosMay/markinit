"""Durable admission and usage accounting for outbound inference requests."""

import os
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from math import isfinite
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
        CREATE TABLE IF NOT EXISTS inference_panels (
            run_id TEXT PRIMARY KEY, day TEXT NOT NULL, requests INTEGER NOT NULL,
            input_tokens INTEGER NOT NULL, output_tokens INTEGER NOT NULL, expires DOUBLE PRECISION NOT NULL
        );
        CREATE TABLE IF NOT EXISTS inference_project_usage (
            reservation_id BIGINT PRIMARY KEY, scope TEXT NOT NULL, at DOUBLE PRECISION NOT NULL
        );
        CREATE INDEX IF NOT EXISTS inference_project_scope ON inference_project_usage(scope, at);
        CREATE TABLE IF NOT EXISTS inference_quota_usage (
            reservation_id BIGINT NOT NULL, scope TEXT NOT NULL, at DOUBLE PRECISION NOT NULL,
            PRIMARY KEY (reservation_id, scope)
        );
        CREATE INDEX IF NOT EXISTS inference_quota_scope ON inference_quota_usage(scope, at);
        INSERT OR IGNORE INTO inference_quota_usage SELECT reservation_id, scope, at
            FROM inference_project_usage;
        DELETE FROM inference_project_usage;
        CREATE TABLE IF NOT EXISTS inference_breaker (scope TEXT NOT NULL, at DOUBLE PRECISION NOT NULL);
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
        self._has_panel = False
        self._price_ceiling: float | None = None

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
            if cost := os.getenv("MARKINIT_INFERENCE_DAILY_MICROUSD"):
                ceiling = float(os.getenv("MARKINIT_INFERENCE_MICROUSD_PER_TOKEN_CEILING", "0"))
                if not isfinite(ceiling) or ceiling <= 0 or int(cost) < 0:
                    raise ValueError("Invalid spending budget")
                budget._price_ceiling = ceiling
                available = min(budget._limits.max_total_tokens_per_day, int(int(cost) / ceiling))
                budget._limits = InferenceLimits(**(configured | {"max_total_tokens_per_day": available}))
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
                with closing(sqlite3.connect(self._database, uri=True, timeout=1.5)) as conn, conn:
                    conn.execute("BEGIN IMMEDIATE")
                    yield conn
        except (sqlite3.Error, psycopg.Error):
            self._failure = INFERENCE_LEDGER_UNAVAILABLE
            raise BudgetDenied(self._failure) from None

    @staticmethod
    def _check(totals: tuple[int, int, int, int], limits: tuple[int, int, int, int],
               request: tuple[int, int, int], period: str, *, combined: int | None = None) -> None:
        requests, input_tokens, output_tokens, overrun = totals
        if overrun:
            raise BudgetDenied(INFERENCE_USAGE_OVERRUN)
        for used, additional, cap, dimension in zip(
            (requests, input_tokens, output_tokens, input_tokens + output_tokens if combined is None else combined),
            (*request, request[1] + request[2]), limits,
            ("request", "input token", "output token", "total token"), strict=True,
        ):
            if used + additional > cap:
                raise BudgetDenied(f"Inference {dimension} budget exhausted for this {period}")

    @staticmethod
    def _cooldown_provider(conn, scope, now, seconds):
        conn.execute("DELETE FROM inference_cooldowns WHERE expires <= ?", (now,))
        conn.execute("""
            INSERT INTO inference_cooldowns(scope, expires) VALUES (?, ?)
            ON CONFLICT(scope) DO UPDATE SET expires=excluded.expires
            WHERE excluded.expires > inference_cooldowns.expires
        """, (scope, now + min(86_400, max(60, seconds))))

    def defer_provider(self, scope: str, seconds: float) -> None:
        now = datetime.now(UTC).timestamp()
        with self._transaction() as conn:
            self._cooldown_provider(conn, scope, now, seconds)

    def record_transient_failure(self, scope: str):
        with self._transaction() as conn:
            now = datetime.now(UTC).timestamp()
            conn.execute("DELETE FROM inference_breaker WHERE at<?", (now - 60,))
            conn.execute("INSERT INTO inference_breaker VALUES (?, ?)", (scope, now))
            if conn.execute("SELECT COUNT(*) FROM inference_breaker WHERE scope=?", (scope,)).fetchone()[0] >= 3:
                self._cooldown_provider(conn, scope, now, 60)

    def _check_daily(self, conn, day: str, request: tuple[int, int, int]) -> None:
        requests, inputs, outputs, overrun = conn.execute(_TOTALS + " WHERE day=?", (day,)).fetchone()
        combined = inputs + outputs
        for run_id, want_requests, want_input, want_output in conn.execute("""
            SELECT run_id, requests, input_tokens, output_tokens FROM inference_panels
            WHERE day=? AND run_id!=? AND expires>?
        """, (day, self._run_id, datetime.now(UTC).timestamp())).fetchall():
            have_requests, have_input, have_output, _ = conn.execute(
                _TOTALS + " WHERE day=? AND run_id=?", (day, run_id),
            ).fetchone()
            remaining = max(0, want_input + want_output - have_input - have_output)
            requests += max(0, want_requests - have_requests)
            inputs += min(remaining, max(0, want_input - have_input))
            outputs += min(remaining, max(0, want_output - have_output))
            combined += remaining
        limits = self._limits
        caps = (limits.max_requests_per_day, limits.max_input_tokens_per_day,
                limits.max_output_tokens_per_day, limits.max_total_tokens_per_day)
        self._check((requests, inputs, outputs, overrun), caps, request, "UTC day", combined=combined)

    @contextmanager
    def panel(self, requests: int = 7, output_cap: int = 256, *, output_tokens: int | None = None,
              retry_output_tokens: int = 0):
        """Hold the whole public debate against the shared daily budget."""
        if live_inference_disabled():
            raise BudgetDenied(INFERENCE_PAUSED)
        limits = self._limits
        output = requests * output_cap if output_tokens is None else output_tokens
        input_tokens = min(limits.max_input_tokens_per_run, limits.max_total_tokens_per_run - output)
        if (not 1 <= requests <= limits.max_requests_per_run
                or not 1 <= output <= limits.max_output_tokens_per_run or input_tokens <= 0):
            raise BudgetDenied("Run budget cannot fit a full research panel")
        with self._transaction() as conn:
            now = datetime.now(UTC)
            day = now.date().isoformat()
            conn.execute("DELETE FROM inference_panels WHERE expires<=?", (now.timestamp(),))
            if conn.execute(_TOTALS + " WHERE run_id=?", (self._run_id,)).fetchone()[0]:
                raise BudgetDenied("A full panel has already been attempted for this research run")
            self._check_daily(conn, day, (requests, input_tokens, output))
            retry = False
            if retry_output_tokens and requests < limits.max_requests_per_run:
                retry_output = min(output + retry_output_tokens, limits.max_output_tokens_per_run,
                                   limits.max_total_tokens_per_run - 1)
                retry_input = min(input_tokens, limits.max_total_tokens_per_run - retry_output)
                try:
                    self._check_daily(conn, day, (requests + 1, retry_input, retry_output))
                except BudgetDenied:
                    pass
                else:
                    requests, input_tokens, output = requests + 1, retry_input, retry_output
                    retry = True
            conn.execute("INSERT INTO inference_panels VALUES (?, ?, ?, ?, ?, ?)",
                         (self._run_id, day, requests, input_tokens, output, now.timestamp() + 140))
        try:
            self._has_panel = True
            yield retry
        finally:
            self._has_panel = False
            with self._transaction() as conn:
                conn.execute("DELETE FROM inference_panels WHERE run_id=?", (self._run_id,))

    def reserve(self, input_tokens: int, output_tokens: int, *, provider_scope: str | None = None,
                project_limits: tuple[int, int, int] | None = None, model_scope: str | None = None,
                model_limits: tuple[int, int, int] | None = None, prices: tuple[float | None, float | None] = (None, None)) -> InferenceReservation:
        if live_inference_disabled():
            raise BudgetDenied(INFERENCE_PAUSED)
        if type(input_tokens) is not int or type(output_tokens) is not int or min(input_tokens, output_tokens) < 1:
            raise BudgetDenied("Inference requires positive input and output token reservations")
        if self._price_ceiling is not None and any(price is None or price > self._price_ceiling for price in prices):
            raise BudgetDenied("Model pricing is outside the configured spending ceiling")
        limits = self._limits
        request = (1, input_tokens, output_tokens)
        with self._transaction() as conn:
            now = datetime.now(UTC)
            tick = now.timestamp()
            day = now.date().isoformat()
            scopes = []
            for scope, rule, layer in ((provider_scope, project_limits, "project"), (model_scope, model_limits, "model")):
                if not scope:
                    continue
                if conn.execute("SELECT 1 FROM inference_cooldowns WHERE scope=? AND expires>?", (scope, tick)).fetchone():
                    raise BudgetDenied("Provider is in a shared rate-limit cooldown")
                if rule:
                    self._check_quota(conn, scope, rule, layer, tick, input_tokens + output_tokens)
                    scopes.append(scope)
            panel = conn.execute("""
                SELECT day, requests, input_tokens, output_tokens, expires FROM inference_panels WHERE run_id=?
            """, (self._run_id,)).fetchone()
            caps = (limits.max_requests_per_run, limits.max_input_tokens_per_run,
                    limits.max_output_tokens_per_run, limits.max_total_tokens_per_run)
            if self._has_panel and not panel:
                raise BudgetDenied("Panel reservation has expired")
            if panel:
                if panel[0] != day or panel[4] <= datetime.now(UTC).timestamp():
                    raise BudgetDenied("Panel reservation has expired")
                # Unused output capacity can admit input while both run limits and the combined hold still apply.
                caps = (panel[1], limits.max_input_tokens_per_run, panel[3], panel[2] + panel[3])
            self._check(conn.execute(_TOTALS + " WHERE run_id=?", (self._run_id,)).fetchone(), caps, request, "run")
            self._check_daily(conn, day, request)
            sql = """INSERT INTO inference_reservations (day, run_id, reserved_input, reserved_output)
                     VALUES (?, ?, ?, ?)"""
            row = conn.execute(
                sql + (" RETURNING id" if self._postgres else ""),
                (day, self._run_id, input_tokens, output_tokens),
            )
            identifier = row.fetchone()[0] if self._postgres else row.lastrowid
            if scopes:
                conn.execute("DELETE FROM inference_quota_usage WHERE at<?", (tick - 86_400,))
                conn.executemany("INSERT INTO inference_quota_usage VALUES (?, ?, ?)",
                                 [(identifier, scope, tick) for scope in dict.fromkeys(scopes)])
            return InferenceReservation(identifier, input_tokens, output_tokens)

    @staticmethod
    def _check_quota(conn, scope, rule, layer, tick, tokens):
        rpm, tpm, rpd = rule
        recent = conn.execute("""
            SELECT COUNT(*), COALESCE(SUM(CASE
                WHEN actual_input IS NOT NULL AND actual_output IS NOT NULL THEN actual_input + actual_output
                ELSE MAX(reserved_input, COALESCE(actual_input, 0)) + MAX(reserved_output, COALESCE(actual_output, 0))
            END), 0)
            FROM inference_quota_usage p JOIN inference_reservations r ON p.reservation_id=r.id
            WHERE p.scope=? AND p.at>?
        """, (scope, tick - 60)).fetchone()
        daily = conn.execute("SELECT COUNT(*) FROM inference_quota_usage WHERE scope=? AND at>?",
                             (scope, tick - 86_400)).fetchone()[0]
        if recent[0] >= rpm or recent[1] + tokens > tpm or daily >= rpd:
            raise BudgetDenied(f"Provider {layer} admission limit reached")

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
