"""Bounded text extraction for attachments discovered by exchange connectors."""

import asyncio
import json
import re
import sys
from contextlib import suppress
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from threading import BoundedSemaphore

import httpx

MAX_ATTACHMENTS = 2
_MAX_BYTES = 5 * 1024 * 1024
_MAX_PAGES = 8
_MAX_EXCERPT = 4_000  # Fits the evidence passage without pipeline truncation.
_DOWNLOAD_SECONDS = 4
_PARSE_SECONDS = 3
_SLOTS = BoundedSemaphore(MAX_ATTACHMENTS)
_ATTACHMENT_URLS = {
    "NSE": re.compile(
        r"https://(?:archives\.nseindia\.com|nsearchives\.nseindia\.(?:com|in))"
        r"/corporate/[A-Za-z0-9][A-Za-z0-9_.()&+-]{0,239}\.(?i:pdf)"
    ),
    "BSE": re.compile(
        r"https://www\.bseindia\.com/xml-data/corpfiling/AttachLive/[A-Za-z0-9_-]{1,240}\.(?i:pdf)"
    ),
}
_METRIC = re.compile(
    r"\b(?:revenue from operations|total income|net profit|profit (?:before|after) tax|"
    r"earnings per share|ebitda)\b", re.IGNORECASE,
)


@dataclass(frozen=True)
class PageExcerpt:
    page: int
    text: str


def is_attachment(publisher: str, url: str) -> bool:
    pattern = _ATTACHMENT_URLS.get(publisher)
    return pattern is not None and pattern.fullmatch(url) is not None


def _client() -> httpx.AsyncClient:
    # A new client for each attachment keeps feed cookies and credentials out.
    return httpx.AsyncClient(
        trust_env=False, follow_redirects=False,
        timeout=httpx.Timeout(_DOWNLOAD_SECONDS, connect=2.0),
        headers={"User-Agent": "Markinit/0.1 (financial research)", "Accept-Encoding": "identity"},
    )


async def _download(url: str) -> bytearray | None:
    async with asyncio.timeout(_DOWNLOAD_SECONDS), _client() as client, client.stream("GET", url) as response:
        media = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if (response.status_code != 200 or media not in {"", "application/pdf", "application/octet-stream"}
                or response.headers.get("content-encoding", "identity").lower() != "identity"
                or int(response.headers.get("content-length", "0")) > _MAX_BYTES):
            return None
        body = bytearray()
        async for chunk in response.aiter_bytes(chunk_size=32_768):
            if len(body) + len(chunk) > _MAX_BYTES:
                return None
            body.extend(chunk)
        return body if body.startswith(b"%PDF-") else None


async def _parse(body: bytearray) -> PageExcerpt | None:
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-I", "-B", str(Path(__file__).resolve()),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, env={},
    )
    try:
        async with asyncio.timeout(_PARSE_SECONDS):
            output, _ = await process.communicate(body)
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()
    if process.returncode != 0 or not output:
        return None
    page, text = json.loads(output)
    if type(page) is int and 1 <= page <= _MAX_PAGES and isinstance(text, str) and 0 < len(text) <= _MAX_EXCERPT:
        return PageExcerpt(page, text)
    return None


async def fetch_excerpt(publisher: str, url: str) -> PageExcerpt | None:
    """Fetch a connector-discovered PDF, returning at most one exact page excerpt."""
    if sys.platform != "linux" or not is_attachment(publisher, url) or not _SLOTS.acquire(blocking=False):
        return None
    try:
        body = await _download(url)
        return await _parse(body) if body is not None else None
    except (httpx.HTTPError, OSError, TimeoutError, ValueError):
        return None
    finally:
        _SLOTS.release()


def _worker() -> None:
    import resource
    from io import BytesIO

    memory = 256 * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    resource.setrlimit(resource.RLIMIT_CPU, (2, 2))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))

    from pypdf import PdfReader

    body = sys.stdin.buffer.read(_MAX_BYTES + 1)
    if len(body) > _MAX_BYTES or not body.startswith(b"%PDF-"):
        return
    reader = PdfReader(BytesIO(body), strict=True)
    if reader.is_encrypted:
        return

    # Prefer a page with financial figures to a cover page. The selected text
    # is a contiguous prefix of the page's extracted text after leading whitespace.
    excerpt = None
    for page_number, page in enumerate(islice(reader.pages, _MAX_PAGES), start=1):
        text = page.extract_text().lstrip()[:_MAX_EXCERPT].rstrip()
        if _METRIC.search(text):
            excerpt = (page_number, text)
            break
        if excerpt is None and any(character.isalnum() for character in text):
            excerpt = (page_number, text)
    if excerpt is not None:
        sys.stdout.buffer.write(json.dumps(excerpt, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    _worker()
