import asyncio

import httpx
import pytest
from markinit import connectors
from markinit.claims import citation_entailment
from markinit.contracts import utcnow
from markinit.evidence import headline_matches

from evaluation.news_recall import run


def test_typed_headline_admission_keeps_precision_and_recovers_recall():
    result = run()
    misses = [row for row in result["rows"] if row[1] != row[2]]
    assert result["false_positives"] == 0, misses
    assert result["recall"] >= 0.9, misses


@pytest.mark.parametrize(("claim", "expected"), [
    ("RBI hikes repo rate by 25 bps to 5.75%", "entailed"),
    ("(Reuters) - RBI raises key rate by 25 bps", "entailed"),
    ("RBI hikes repo rate by 25 bps to 6%", "contradicted"),
    ("RBI cuts repo rate by 25 bps", "contradicted"),
])
def test_rbi_headline_forms(claim, expected):
    decision = ("the MPC voted to increase the policy repo rate under the liquidity adjustment facility (LAF) "
                "by 25 basis points to 5.75 per cent.")
    assert citation_entailment(decision, claim) == expected


@pytest.mark.parametrize("altered", [
    "Infosys loses $1.5 billion deal from Liberty Global",
    "Liberty Global wins $1.5 billion deal from Infosys",
    "Infosys wins ₹1.5 billion deal from Liberty Global",
    "Infosys may win $1.5 billion deal from Liberty Global",
    "Infosys wins $1.5 million deal from Liberty Global",
])
def test_headline_matching_preserves_material_meaning(altered):
    assert not headline_matches(altered, "Infosys wins $1.5 billion deal from Liberty Global")


def test_publisher_fetch_independently_binds_headline_issuer_and_time(monkeypatch):
    published = utcnow().isoformat()
    page = ('<html><head><meta property="og:title" content="Infosys wins $1.5 billion deal from Liberty Global">'
            f'<meta content="{published}" property="article:published_time">'
            '<meta name="description" content="Ten-year engagement."></head></html>').encode()
    seen = []
    body = [page]

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, content=body[0], headers={"content-type": "text/html"})

    monkeypatch.delenv("MARKINIT_EVIDENCE_MODE", raising=False)
    monkeypatch.setattr(connectors, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    url = "https://economictimes.indiatimes.com/tech/story/articleshow/1.cms"
    document, = asyncio.run(connectors.fetch_publisher_article(url, ["INFY"]))
    assert document.title.startswith("Infosys wins") and document.symbols == ["INFY"]
    assert document.kind == "news" and connectors.connector_name(document) == "publisher"
    assert document.published_at.isoformat() == published
    assert asyncio.run(connectors.fetch_publisher_article(url, ["TCS"])) == []
    body[0] = page.replace(b"article:published_time", b"article:modified_time")
    assert asyncio.run(connectors.fetch_publisher_article(url, ["INFY"])) == []
    for blocked in ("https://economictimes.indiatimes.com.evil.example/x", "http://economictimes.indiatimes.com/x",
                    "https://stocktips.example.com/x", "https://www.rbi.org.in/x"):
        assert asyncio.run(connectors.fetch_publisher_article(blocked, ["INFY"])) == []
    assert seen == [url, url, url]


def test_corrected_publisher_page_invalidates_old_headline():
    from datetime import timedelta

    from markinit.connectors import _attest
    from markinit.contracts import Document
    from markinit.evidence import assess, recover_publication

    now = utcnow()
    url = "https://www.reuters.com/world/india/example-story/"
    first = "Infosys wins $1.5 billion deal from Liberty Global"
    corrected = "Infosys wins $1.2 billion deal from Liberty Global"

    def article(text, retrieved):
        return _attest("publisher", source_url=url, title=text, text=text, kind="news",
                       publisher="Reuters", published_at=now - timedelta(hours=1),
                       retrieved_at=retrieved, symbols=["INFY"])

    old = assess([article(first, now - timedelta(minutes=1))], []).evidence
    submission = Document(title="Submitted headline", text=first, source_url=url, symbols=["INFY"])
    assert assess([recover_publication(submission, old)], old).evidence[0].status == "verified"
    refresh = assess([article(corrected, now)], old)
    assert any(item.id == old[0].id and item.status == "withdrawn" for item in refresh.changed)
    canonical = [*refresh.changed, *refresh.evidence]
    assert assess([recover_publication(submission, canonical)], canonical).evidence[0].status != "verified"
