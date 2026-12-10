"""Bounded cloud execution and database-backed admission."""
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
from uuid import uuid4

from fastapi import HTTPException, Request

from .postgres import connection
from .rate_limit import run_limits

_revisions: ContextVar[set[asyncio.Task] | None] = ContextVar("cloud_revisions", default=None)


def track_revision(task: asyncio.Task):
    revisions = _revisions.get()
    if revisions is not None:
        revisions.add(task)
        task.add_done_callback(revisions.discard)


@contextmanager
def run_slot(request: Request, scope: str, run_id: str, *, coalesce=False):
    """Admit distinct research scopes concurrently, bounded across instances."""
    # Vercel supplies the transport IP through its platform-controlled header.
    visitor = request.headers.get("x-vercel-forwarded-for") or (
        request.client.host if request.client else "unknown"
    )
    visitor = sha256(visitor[:128].encode()).hexdigest()
    owner = uuid4().hex
    with connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM run_admissions WHERE admitted_at < NOW() - INTERVAL '1 minute'")
        conn.execute("""
            UPDATE runs SET state='failed', error=?
            WHERE state IN ('queued','running') AND id IN
                (SELECT run_id FROM run_lease WHERE expires_at < NOW())
        """, ("Previous cloud run was interrupted. Start a new run.",))
        conn.execute("DELETE FROM run_lease WHERE expires_at < NOW()")
        counts = conn.execute(
            "SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE visitor=?) AS visitor FROM run_admissions",
            (visitor,),
        ).fetchone()
        per_client, global_limit = run_limits()
        if counts["total"] >= global_limit or counts["visitor"] >= per_client:
            raise HTTPException(429, "Run quota reached.", headers={"Retry-After": "60"})
        active = conn.execute("""
            SELECT r.id FROM run_lease l JOIN runs r ON r.id=l.run_id
            WHERE l.name=? AND r.kind='research' AND r.state IN ('queued','running','complete')
        """, (scope,)).fetchone() if coalesce else None
        if active:
            yield active[0]
            return
        if conn.execute("SELECT COUNT(*) FROM run_lease").fetchone()[0] >= 3:
            raise HTTPException(503, "The research desk is at capacity. Try again shortly.",
                                headers={"Retry-After": "10"})
        lease = conn.execute("""
            INSERT INTO run_lease(name, owner, expires_at, run_id)
            VALUES (?, ?, NOW() + INTERVAL '280 seconds', ?)
            ON CONFLICT (name) DO NOTHING RETURNING owner
        """, (scope, owner, run_id)).fetchone()
        if lease is None:
            raise HTTPException(503, "Another research run is active. Try again shortly.",
                                headers={"Retry-After": "10"})
        conn.execute("INSERT INTO run_admissions(visitor) VALUES (?)", (visitor,))
    try:
        yield None
    finally:
        with connection() as conn:
            conn.execute("DELETE FROM run_lease WHERE name=? AND owner=?", (scope, owner))


async def execute(engine, run_id, task):
    """Finish the primary task and bounded dependent revisions before returning."""
    revisions: set[asyncio.Task] = set()
    token = _revisions.set(revisions)
    try:
        async with asyncio.timeout(230):
            await engine._execute(run_id, task)
            while revisions:
                await asyncio.gather(*revisions, return_exceptions=True)
    except TimeoutError:
        if engine.store.get(run_id)["state"] in {"queued", "running"}:
            engine.store.state(run_id, "failed", "Cloud invocation budget expired.")
    finally:
        _revisions.reset(token)
        for pending in revisions:
            pending.cancel()
        await asyncio.gather(*revisions, return_exceptions=True)
