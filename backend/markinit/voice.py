"""Bounded, cached speech for explanations already in the public archive."""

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
GNANI_VOICES = {"en": ("Kaveri", "en-IN"), "hi": ("Nalini", "hi-IN")}
GNANI_MODEL = "timbre-v2.5"
GNANI_MAX_ATTEMPTS = 24


@router.get("/api/voice/languages")
def languages():
    if os.getenv("MARKINIT_PUBLIC_DEPLOYMENT") == "1" and os.getenv("GNANI_API_KEY"):
        return list(GNANI_VOICES)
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


async def synthesize_gnani(text: str, language: str, key: str) -> bytes:
    speaker, locale = GNANI_VOICES[language]
    async with (
        httpx.AsyncClient(timeout=20, follow_redirects=False, trust_env=False) as client,
        client.stream(
            "POST", "https://api.vachana.ai/api/v1/tts/inference",
            headers={"X-API-Key-ID": key, "Accept": "audio/mpeg"},
            json={
                "text": text, "model": GNANI_MODEL, "voice": speaker, "language": locale,
                "speed": 1.0,
                "audio_config": {"container": "mp3", "bitrate": "32k", "sample_rate": 24000,
                                 "encoding": "linear_pcm"},
            },
        ) as response,
    ):
        response.raise_for_status()
        if response.headers.get("content-type", "").split(";")[0] not in {"audio/mpeg", "audio/mp3"}:
            raise ValueError("Invalid synthesis response format")
        audio = bytearray()
        async for chunk in response.aiter_bytes(chunk_size=32_768):
            audio.extend(chunk)
            if len(audio) > MAX_BYTES:
                raise ValueError("Speech response exceeds byte budget")
        if not audio or not (audio.startswith(b"ID3") or
                             (len(audio) > 2 and audio[0] == 255 and audio[1] & 224 == 224)):
            raise ValueError("Invalid MP3 response")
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
    gnani_key = os.getenv("GNANI_API_KEY")
    selected = GNANI_VOICES[language][0] if gnani_key else VOICES[language]
    profile = f"gnani-{GNANI_MODEL}-mp3-32k-24000-{language}" if gnani_key else "flux-v2-mp3"
    key = sha256(f"{profile}\0{selected}\0{text}".encode()).hexdigest()
    now = utcnow()
    with engine.store.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        saved = conn.execute("SELECT audio FROM voice_cache WHERE key=?", (key,)).fetchone()
        if saved:
            return Response(bytes(saved[0]), media_type="audio/mpeg")
        if free_only() and not gnani_key:
            raise HTTPException(503, "This recording is not in the narration cache.")
        conn.execute("DELETE FROM voice_requests WHERE day<?", ((now - timedelta(days=1)).date().isoformat(),))
        conn.execute("DELETE FROM voice_leases WHERE expires<=?", (now.isoformat(),))
        conn.execute("DELETE FROM voice_cache WHERE created_at<?", ((now - timedelta(days=7)).isoformat(),))
        if conn.execute("SELECT 1 FROM voice_leases WHERE key=?", (key,)).fetchone():
            raise HTTPException(409, "This narration is being generated. Try again shortly.")
        day = now.date().isoformat()
        if conn.execute("SELECT COUNT(*) FROM voice_requests WHERE day=?", (day,)).fetchone()[0] >= 12:
            raise HTTPException(429, "Today's narration budget has been reached.")
        if gnani_key:
            # Separate finite allowance for the operator's existing speech credits.
            # Count reservations (including failures), never retry automatically.
            conn.execute("INSERT OR IGNORE INTO voice_credit_usage VALUES (?, 0)", ("gnani",))
            used = conn.execute("SELECT attempts FROM voice_credit_usage WHERE provider=?", ("gnani",)).fetchone()[0]
            if used >= GNANI_MAX_ATTEMPTS:
                raise HTTPException(429, "The narration credit allowance has been reached.")
            conn.execute("UPDATE voice_credit_usage SET attempts=attempts+1 WHERE provider=?", ("gnani",))
        conn.execute("INSERT INTO voice_leases VALUES (?, ?)", (key, (now + timedelta(seconds=45)).isoformat()))
        conn.execute("INSERT INTO voice_requests VALUES (?)", (day,))
    try:
        audio = (await synthesize_gnani(text, language, gnani_key) if gnani_key else
                 await synthesize(text, selected, os.environ["MARKINIT_DEEPGRAM_API_KEY"]))
        with engine.store.connect() as conn:
            conn.execute("INSERT OR IGNORE INTO voice_cache (key, created_at, audio) VALUES (?, ?, ?)",
                         (key, now.isoformat(), audio))
        return Response(audio, media_type="audio/mpeg")
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, "Narration could not be generated.") from None
    finally:
        with engine.store.connect() as conn:
            conn.execute("DELETE FROM voice_leases WHERE key=?", (key,))
