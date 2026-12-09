"""Bounded cloud execution and database-backed admission."""
import asyncio
from contextlib import contextmanager
from hashlib import sha256
from uuid import uuid4

from fastapi import HTTPException, Request

from .postgres import connection


@contextmanager
def run_slot(request: Request):
    """Reserve one deployment-wide writer for at most the invocation lifetime."""
    # Vercel supplies the transport IP through its platform-controlled header.
    visitor = request.headers.get("x-vercel-forwarded-for") or (
        request.client.host if request.client else "unknown"
    )
    visitor = sha256(visitor[:128].encode()).hexdigest()
    owner = uuid4().hex
    with connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM run_admissions WHERE admitted_at < NOW() - INTERVAL '1 minute'")
        counts = conn.execute(
            "SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE visitor=?) AS visitor FROM run_admissions",
            (visitor,),
        ).fetchone()
        if counts["total"] >= 120 or counts["visitor"] >= 12:
            raise HTTPException(429, "Run quota reached.", headers={"Retry-After": "60"})
        lease = conn.execute("""
            INSERT INTO run_lease(name, owner, expires_at)
            VALUES ('writer', ?, NOW() + INTERVAL '280 seconds')
            ON CONFLICT (name) DO UPDATE SET owner=excluded.owner, expires_at=excluded.expires_at
            WHERE run_lease.expires_at < NOW() RETURNING owner
        """, (owner,)).fetchone()
        if lease is None:
            raise HTTPException(503, "Another research run is active. Try again shortly.",
                                headers={"Retry-After": "10"})
        conn.execute("INSERT INTO run_admissions(visitor) VALUES (?)", (visitor,))
        conn.execute(
            "UPDATE runs SET state='failed', error=? WHERE state IN ('queued','running')",
            ("Previous cloud run was interrupted. Start a new run.",),
        )
    try:
        yield
    finally:
        with connection() as conn:
            conn.execute("DELETE FROM run_lease WHERE name='writer' AND owner=?", (owner,))


async def execute(engine, run_id, task):
    """Finish the primary task and bounded dependent revisions before returning."""
    try:
        async with asyncio.timeout(230):
            await engine._execute(run_id, task)
            while engine.tasks:
                await asyncio.gather(*list(engine.tasks.values()), return_exceptions=True)
    except TimeoutError:
        await engine.close()
        engine.store.state(run_id, "failed", "Cloud invocation budget expired.")
