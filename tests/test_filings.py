import asyncio
import hashlib
import sys
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from io import BytesIO
from xml.sax.saxutils import escape

import httpx
import pytest
from markinit import connectors, evidence, filings
from markinit.universe import COMPANIES
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    TextStringObject,
)

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="PDF extraction uses Linux resource limits")

NOW = datetime(2026, 12, 9, 13, 30, tzinfo=UTC)
PUBLISHED = NOW - timedelta(days=1)
COMPANY = COMPANIES["RELIANCE"]
NSE = "https://nsearchives.nseindia.com/corporate/reliance-results.pdf"
BSE = "https://www.bseindia.com/xml-data/corpfiling/AttachLive/reliance-results.pdf"
SUMMARY = "Quarterly financial results are attached."
PASSAGE = "Reliance Industries consolidated net profit for Q2 FY2026 was INR 500 crore."


@pytest.fixture(autouse=True)
def configure(monkeypatch):
    monkeypatch.setenv("MARKINIT_FILING_PDFS", "1")
    monkeypatch.delenv("MARKINIT_PUBLIC_DEPLOYMENT", raising=False)
    monkeypatch.delenv("MARKINIT_PUBLIC_LICENSED_FEEDS", raising=False)
    monkeypatch.delenv("MARKINIT_NSE_WEB_API", raising=False)
    monkeypatch.setattr(connectors, "utcnow", lambda: NOW)
    monkeypatch.setattr(evidence, "utcnow", lambda: NOW)


def pdf(*pages: str, encrypted: bool = False) -> bytes:
    writer = PdfWriter()
    for text in pages:
        page = writer.add_blank_page(612, 792)
        if text:
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/Font"): DictionaryObject({
                    NameObject("/F1"): DictionaryObject({
                        NameObject("/Type"): NameObject("/Font"),
                        NameObject("/Subtype"): NameObject("/Type1"),
                        NameObject("/BaseFont"): NameObject("/Helvetica"),
                    }),
                }),
            })
            literal = BytesIO()
            TextStringObject(text).write_to_stream(literal)
            content = DecodedStreamObject()
            content.set_data(b"BT /F1 12 Tf 30 700 Td " + literal.getvalue() + b" Tj ET")
            page.replace_contents(content)
    if encrypted:
        writer.encrypt("fixture")
    body = BytesIO()
    writer.write(body)
    return body.getvalue()


def item(url=NSE, *, title="Reliance Industries Limited", summary=SUMMARY, published=PUBLISHED):
    return (
        f"<item><title>{escape(title)}</title><description>{escape(summary)}</description>"
        f"<link>{escape(url)}</link><pubDate>{format_datetime(published)}</pubDate></item>"
    )


def rss(*items):
    return httpx.Response(200, text="<rss><channel>" + "".join(items) + "</channel></rss>")


def mock_sources(monkeypatch, sources, attachments):
    feed_requests, pdf_requests = [], []

    def feed(request):
        feed_requests.append(request)
        respond = sources.get(request.url.path.rsplit("/", 1)[-1])
        return respond() if respond else rss()

    async def attachment(_, request):
        pdf_requests.append(request)
        assert "cookie" not in request.headers
        assert "authorization" not in request.headers
        assert "proxy-authorization" not in request.headers
        assert request.headers["accept-encoding"] == "identity"
        return attachments[str(request.url)]()

    monkeypatch.setattr(
        connectors, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(feed)),
    )
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", attachment)
    return feed_requests, pdf_requests


def test_pdf_excerpt_keeps_exact_text_page_and_exchange_dates(monkeypatch):
    payload = pdf("Cover letter", f"  {PASSAGE}  ", "Other information")
    _, requests = mock_sources(monkeypatch, {
        "Financial_Results.xml": lambda: rss(item()),
    }, {NSE: lambda: httpx.Response(200, content=payload, headers={"Content-Type": "application/pdf"})})
    retrieved = NOW + timedelta(seconds=30)
    monkeypatch.setattr(connectors, "utcnow", lambda: retrieved if requests else NOW)
    monkeypatch.setattr(evidence, "utcnow", lambda: retrieved)

    documents, _ = asyncio.run(connectors.fetch_documents(COMPANY))
    summary, filing = documents
    assert [str(request.url) for request in requests] == [NSE]
    assert summary.text == SUMMARY
    assert summary.retrieved_at == NOW
    assert filing.text == PASSAGE
    assert filing.text in PdfReader(BytesIO(payload)).pages[1].extract_text()
    assert filing.published_at == PUBLISHED
    assert filing.retrieved_at == retrieved
    assert filing.publisher == "NSE"
    assert filing.symbols == [COMPANY.symbol]
    assert connectors.connector_name(filing) == "nse-pdf"
    assert connectors.connector_name(filing.model_copy(update={"text": "Changed"})) is None

    rows = evidence.assess(documents, []).evidence
    assert [row.status for row in rows] == ["verified", "verified"]
    assert rows[0].document_id != rows[1].document_id
    assert str(rows[1].source_url) == NSE + "#page=2"
    assert rows[1].content_hash == hashlib.sha256(PASSAGE.encode()).hexdigest()


def test_only_two_distinct_recent_financial_attachments_are_requested(monkeypatch):
    older = NSE.replace("reliance-results", "older-results")
    payload = pdf(PASSAGE)
    _, requests = mock_sources(monkeypatch, {
        "Financial_Results.xml": lambda: rss(item()),
        "Integrated_Filing_Financials.xml": lambda: rss(item(), item(older, published=PUBLISHED - timedelta(days=1))),
        "Online_announcements.xml": lambda: rss(
            item(NSE.replace("reliance-results", "wrong-issuer"), title="Reliance Power Limited"),
            item(NSE.replace("reliance-results", "meeting"), summary="Board meeting update."),
            item(NSE + "?token=fixture"),
            item(NSE.replace("/corporate/", "/reports/")),
            item(NSE.replace("nsearchives.nseindia.com", "other.example")),
        ),
        "w": lambda: httpx.Response(200, json={"Table": [{
            "SCRIP_CD": COMPANY.bse_code, "NEWSSUB": "Financial Results", "HEADLINE": SUMMARY,
            "ATTACHMENTNAME": "reliance-results.pdf", "DissemDT": (PUBLISHED + timedelta(hours=1)).isoformat(),
        }]}),
    }, {url: lambda: httpx.Response(200, content=payload) for url in (NSE, BSE)})

    documents, _ = asyncio.run(connectors.fetch_documents(COMPANY))
    assert sorted(str(request.url) for request in requests) == sorted([NSE, BSE])
    enriched = documents[-2:]
    assert [connectors.connector_name(doc) for doc in enriched] == ["bse-pdf", "nse-pdf"]
    assert [str(doc.source_url) for doc in enriched] == [BSE + "#page=1", NSE + "#page=1"]


@pytest.mark.parametrize("public,approved,enabled,expected", [
    (False, False, False, False),
    (True, False, True, False),
    (True, True, False, False),
    (True, True, True, True),
])
def test_attachment_opt_in_respects_public_feed_approval(monkeypatch, public, approved, enabled, expected):
    monkeypatch.setenv("MARKINIT_PUBLIC_DEPLOYMENT", str(int(public)))
    monkeypatch.setenv("MARKINIT_PUBLIC_LICENSED_FEEDS", str(int(approved)))
    monkeypatch.setenv("MARKINIT_FILING_PDFS", str(int(enabled)))
    feeds, requests = mock_sources(monkeypatch, {
        "Financial_Results.xml": lambda: rss(item()),
    }, {NSE: lambda: httpx.Response(200, content=pdf(PASSAGE))})

    documents, _ = asyncio.run(connectors.fetch_documents(COMPANY))
    assert bool(requests) is expected
    if public and not approved:
        assert not documents
        assert [request.url.host for request in feeds] == ["www.rbi.org.in"]
    else:
        assert documents[0].text == SUMMARY


@pytest.mark.parametrize("attachment", [
    lambda: httpx.Response(302, headers={"Location": "https://other.example/redirect.pdf"}),
    lambda: httpx.Response(403),
    lambda: httpx.Response(200, text="<html>Unavailable</html>"),
    lambda: httpx.Response(200, content=b"%PDF-not-a-document"),
    lambda: httpx.Response(200, content=pdf("")),
    lambda: httpx.Response(200, content=pdf(PASSAGE, encrypted=True)),
])
def test_unusable_attachments_keep_original_rss_evidence(monkeypatch, attachment):
    _, requests = mock_sources(monkeypatch, {
        "Financial_Results.xml": lambda: rss(item()),
    }, {NSE: attachment})

    documents, _ = asyncio.run(connectors.fetch_documents(COMPANY))
    assert [str(request.url) for request in requests] == [NSE]
    assert [document.text for document in documents] == [SUMMARY]
    assert connectors.connector_name(documents[0]) == "nse-results"


@pytest.mark.parametrize("headers", [{}, {"Content-Encoding": "gzip"}, {"Content-Length": "65"}])
def test_response_bounds_apply_before_starting_worker(monkeypatch, headers):
    class Chunks(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"%PDF-" + b"x" * 60

    monkeypatch.setattr(filings, "_MAX_BYTES", 64)
    monkeypatch.setattr(filings, "_parse", lambda _: pytest.fail("Worker started for unsupported response"))
    mock_sources(monkeypatch, {}, {NSE: lambda: httpx.Response(200, headers=headers, stream=Chunks())})
    assert asyncio.run(filings.fetch_excerpt("NSE", NSE)) is None


def test_page_and_excerpt_limits(monkeypatch):
    passage = "Financial statements. " + "The company declared its results. " * 180
    payload = pdf(passage, *([""] * 7), PASSAGE)
    mock_sources(monkeypatch, {}, {NSE: lambda: httpx.Response(200, content=payload)})

    excerpt = asyncio.run(filings.fetch_excerpt("NSE", NSE))
    assert excerpt.page == 1
    assert excerpt.text == passage[:4_000].rstrip()


def test_worker_timeout_preserves_summary(monkeypatch):
    monkeypatch.setattr(filings, "_PARSE_SECONDS", 0)
    mock_sources(monkeypatch, {
        "Financial_Results.xml": lambda: rss(item()),
    }, {NSE: lambda: httpx.Response(200, content=pdf(PASSAGE))})

    documents, _ = asyncio.run(connectors.fetch_documents(COMPANY))
    assert [document.text for document in documents] == [SUMMARY]


@pytest.mark.parametrize("enabled", [False, True])
def test_corporate_disclosure_enrichment_requires_opt_in(monkeypatch, enabled):
    monkeypatch.setenv("MARKINIT_CORPORATE_PDFS", str(int(enabled)))
    url = NSE.replace("reliance-results", "corporate-update")
    _, requests = mock_sources(monkeypatch, {
        "Online_announcements.xml": lambda: rss(item(url, summary="Disclosure of an order received by the issuer.")),
    }, {url: lambda: httpx.Response(200, content=pdf(PASSAGE))})
    documents, warnings = asyncio.run(connectors.fetch_documents(COMPANY))
    assert [str(request.url) for request in requests] == ([url] if enabled else [])
    assert len(documents) == (2 if enabled else 1)
    if enabled:
        assert str(documents[-1].source_url) == url + "#page=1"
        assert connectors.connector_name(documents[-1]) == "nse-pdf"
    else:
        assert any("no eligible attachment text" in warning for warning in warnings)


def test_matching_ordinary_disclosure_uses_only_attested_attachment(monkeypatch):
    monkeypatch.setenv("MARKINIT_CORPORATE_PDFS", "0")
    url = NSE.replace("reliance-results", "corporate-update")
    _, requests = mock_sources(monkeypatch, {
        "Online_announcements.xml": lambda: rss(item(url, summary="Disclosure of an order received by the issuer.")),
    }, {url: lambda: httpx.Response(200, content=pdf(PASSAGE))})
    documents, _ = asyncio.run(connectors.fetch_documents(COMPANY))
    assert not requests
    assert not asyncio.run(connectors.fetch_matching_filing(documents, NSE))
    assert not requests
    enriched = asyncio.run(connectors.fetch_matching_filing(documents, url))
    assert [str(request.url) for request in requests] == [url]
    assert str(enriched[0].source_url) == url + "#page=1"


@pytest.mark.parametrize(("payload", "expected"), [
    (lambda: pdf("Cover", "Ordinary release", PASSAGE, "Later numbers"), (3, PASSAGE)),
    (lambda: pdf("", "Only general disclosures", ""), (2, "Only general disclosures")),
    (lambda: pdf("", ""), None),
    (lambda: pdf("Private finance", encrypted=True), None),
    (lambda: b"Not an attachment", None),
])
def test_bounded_pdf_worker_chooses_the_actual_page_and_enforces_limits(monkeypatch, payload, expected):
    import json
    import resource
    from types import SimpleNamespace

    limits = {}
    output = BytesIO()
    document = payload()
    monkeypatch.setattr(resource, "setrlimit", lambda key, values: limits.update({key: values}))
    monkeypatch.setattr(filings.sys, "stdin", SimpleNamespace(buffer=BytesIO(document)))
    monkeypatch.setattr(filings.sys, "stdout", SimpleNamespace(buffer=output))
    filings._worker()
    assert limits == {
        resource.RLIMIT_AS: (256 * 1024 * 1024,) * 2, resource.RLIMIT_CPU: (2, 2),
        resource.RLIMIT_CORE: (0, 0), resource.RLIMIT_FSIZE: (0, 0),
    }
    if expected is None:
        assert output.getvalue() == b""
    else:
        assert tuple(json.loads(output.getvalue())) == expected
