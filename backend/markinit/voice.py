"""Bounded, on-demand Flux speech for explanations already in the public archive."""

import os
from datetime import timedelta
from hashlib import sha256
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Path, Request, Response

from .contracts import utcnow
from .free_inference import free_only
from .research_api import desk, row_for

router = APIRouter()
VOICES = {"en": "flux-deepak-en", "hi": "flux-anjali-hi"}
MAX_BYTES = 768_000


@router.get("/api/voice/languages")
def languages():
    enabled = os.getenv("MARKINIT_PUBLIC_DEPLOYMENT") == "1" and os.getenv("MARKINIT_DEEPGRAM_API_KEY")
    # The operator enables only voices they have auditioned with their account.
    return [lang for lang in VOICES if enabled and lang in os.getenv("MARKINIT_DEEPGRAM_VERIFIED_LANGUAGES", "").split(",")]


async def synthesize(text: str, voice: str, key: str) -> bytes:
    async with (
        httpx.AsyncClient(timeout=12, follow_redirects=False, trust_env=False) as client,
        client.stream("POST", "https://api.deepgram.com/v2/speak",
                      headers={"Authorization": f"Token {key}", "Accept": "audio/mpeg"},
                      params={"model": voice, "encoding": "mp3"}, json={"text": text}) as response,
    ):
        response.raise_for_status()
        if response.headers.get("content-type", "").split(";")[0] not in {"audio/mpeg", "audio/mp3"}:
            raise ValueError("Invalid synthesis response format")
        audio = bytearray()
        async for chunk in response.aiter_bytes(chunk_size=32_768):
            audio.extend(chunk)
            if len(audio) > MAX_BYTES:
                raise ValueError("Speech response exceeds byte budget")
        if not audio:
            raise ValueError("Empty speech response")
        return bytes(audio)


@router.post("/api/voice/{kind}/{run_id}/{language}")
async def voice(request: Request, kind: Literal["research", "shock"],
                run_id: str = Path(pattern=r"^[a-f0-9]{32}$"), language: Literal["en", "hi"] = "en"):
    if language not in languages():
        raise HTTPException(503, "Server narration is unavailable for this language.")
    engine = desk(request)
    run = row_for(engine, run_id, kind)
    row = run["result"]
    if not row or (kind == "shock" and row.get("status") != "verified"):
        raise HTTPException(404, "A publishable completed explanation is required.")
    if engine.store.invalid_graph_members(run["id"]).intersection(
        engine.store.used_members(run["id"])
    ):
        raise HTTPException(409, "This explanation relies on evidence that changed. Open a current run.")
    thesis = row["debate"]["thesis"] if kind == "research" else row["revised_thesis"]
    text = thesis.get(f"explanation_{language}", "").strip()
    if not text or len(text) > 1_500:
        raise HTTPException(422, "This explanation is empty or too long for narration.")
    selected = VOICES[language]
    key = sha256(f"flux-v2-mp3\0{selected}\0{text}".encode()).hexdigest()
    now = utcnow()
    with engine.store.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        saved = conn.execute("SELECT audio FROM voice_cache WHERE key=?", (key,)).fetchone()
        if saved:
            return Response(bytes(saved[0]), media_type="audio/mpeg")
        if free_only():
            raise HTTPException(503, "This recording is not in the narration cache.")
        conn.execute("DELETE FROM voice_requests WHERE day<?", ((now - timedelta(days=1)).date().isoformat(),))
        conn.execute("DELETE FROM voice_leases WHERE expires<=?", (now.isoformat(),))
        conn.execute("DELETE FROM voice_cache WHERE created_at<?", ((now - timedelta(days=7)).isoformat(),))
        if conn.execute("SELECT 1 FROM voice_leases WHERE key=?", (key,)).fetchone():
            raise HTTPException(409, "This narration is being generated. Try again shortly.")
        day = now.date().isoformat()
        if conn.execute("SELECT COUNT(*) FROM voice_requests WHERE day=?", (day,)).fetchone()[0] >= 12:
            raise HTTPException(429, "Today's narration budget has been reached.")
        conn.execute("INSERT INTO voice_leases VALUES (?, ?)", (key, (now + timedelta(seconds=45)).isoformat()))
        conn.execute("INSERT INTO voice_requests VALUES (?)", (day,))
    try:
        audio = await synthesize(text, selected, os.environ["MARKINIT_DEEPGRAM_API_KEY"])
        with engine.store.connect() as conn:
            conn.execute("INSERT OR IGNORE INTO voice_cache (key, created_at, audio) VALUES (?, ?, ?)",
                         (key, now.isoformat(), audio))
        return Response(audio, media_type="audio/mpeg")
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "Narration could not be generated.") from None
    finally:
        with engine.store.connect() as conn:
            conn.execute("DELETE FROM voice_leases WHERE key=?", (key,))
