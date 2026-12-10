"""Bounded fetches from named providers. Document origin is attested in process."""

import asyncio
import contextlib
import hashlib
import hmac
import json
import math
import os
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from itertools import islice
from urllib.parse import quote, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import httpx
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from pydantic import PrivateAttr

from . import filings
from .claims import RBI_DECISION_SENTENCE
from .contracts import Bar, Company, Document, MarketSeries, utcnow

_IST = ZoneInfo("Asia/Kolkata")
_MAX_BYTES = 2_000_000
_MAX_ITEMS = 2_000
_MAX_DOCUMENTS = 8
_MAX_DOCUMENT_TEXT = 100_000
_ATTESTATION_KEY = secrets.token_bytes(32)
_MARKET = "https://query1.finance.yahoo.com/v8/finance/chart/"
_NSE_WEB = "https://www.nseindia.in/api/corporate-announcements"
_BSE = "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
_RBI_POLICY = "https://www.rbi.org.in/Scripts/AnnualPolicy.aspx"
_RBI_RESOLUTION = re.compile(
    r"Resolution of the Monetary Policy Committee \(MPC\)[^<]{1,160}<br\s*/?>\s*<dir>\s*<li>\s*"
    r'<a\s+href="https://www\.rbi\.org\.in/scripts/BS_PressReleaseDisplay\.aspx\?prid=(\d{1,8})"',
    re.IGNORECASE,
)
_RBI_RELEASE = "https://www.rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx?prid="
_RBI_DATED_HEADING = re.compile(r"(?m)^\s*Date\s*:\s*([A-Za-z]{3} \d{1,2}, 20\d\d)\s*$")
# Official primary publications for every signed BIS move in the original
# five-year study before the December 2026 event. Only URLs and dates are pinned.
_RBI_ARCHIVE = {
    "https://www.rbi.org.in/Commonperson/english/scripts/PressReleases.aspx?Id=3356": date(2022, 5, 4),
    _RBI_RELEASE + "53832": date(2022, 6, 8),
    _RBI_RELEASE + "54148": date(2022, 8, 5),
    _RBI_RELEASE + "54465": date(2022, 9, 30),
    _RBI_RELEASE + "54818": date(2022, 12, 7),
    _RBI_RELEASE + "55178": date(2023, 2, 8),
    _RBI_RELEASE + "59692": date(2025, 2, 7),
    _RBI_RELEASE + "60176": date(2025, 4, 9),
    _RBI_RELEASE + "60604": date(2025, 6, 6),
    "https://www.rbi.org.in/scripts/FS_Notification.aspx?Id=13206": date(2025, 12, 5),
    _RBI_RELEASE + "63742": date(2026, 10, 7),
}
_RBI_ARCHIVED_DELTA = re.compile(
    r"\b(?P<action>increase|raise|reduce|cut)\s+the\s+policy\s+repo\s+rate\s+"
    r"(?:under\s+the\s+liquidity\s+adjustment\s+facility\s+\(laf\)\s+)?by\s+"
    r"(?P<delta>\d{1,3}(?:\.\d+)?)\s+(?:bps|basis\s+points)(?:\s+\(bps\))?"
    r"(?:\s+from\s+\d{1,2}(?:\.\d+)?\s+per\s+cent)?\s+to\s+\d{1,2}(?:\.\d+)?\s+per\s+cent"
    r"(?:[,]?\s+with\s+immediate\s+effect)?[.;]",
    re.IGNORECASE,
)
_FILING_FEEDS = frozenset({"nse", "nse-results", "nse-integrated", "nse-company", "bse"})


@dataclass(frozen=True)
class _Feed:
    name: str
    publisher: str
    url: str
    hosts: frozenset[str]
    kind: str
    max_age: timedelta = timedelta(days=45)


_NSE_ARCHIVES = frozenset({
    "archives.nseindia.com", "nsearchives.nseindia.com", "nsearchives.nseindia.in",
    "www.nseindia.com", "www.nseindia.in",
})
_FEEDS = (
    _Feed("nse", "NSE", "https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml",
          _NSE_ARCHIVES, "exchange"),
    _Feed("nse-results", "NSE", "https://nsearchives.nseindia.com/content/RSS/Financial_Results.xml",
          _NSE_ARCHIVES, "filing"),
    _Feed("nse-integrated", "NSE",
          "https://nsearchives.nseindia.com/content/RSS/Integrated_Filing_Financials.xml",
          _NSE_ARCHIVES, "filing"),
    _Feed("rbi", "Reserve Bank of India", "https://www.rbi.org.in/pressreleases_rss.xml",
          frozenset({"www.rbi.org.in", "rbi.org.in", "website.rbi.org.in"}), "regulator"),
    _Feed("economic-times", "The Economic Times",
          "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms",
          frozenset({"economictimes.indiatimes.com", "m.economictimes.com"}), "news",
          timedelta(days=14)),
    _Feed("moneycontrol", "Moneycontrol", "https://www.moneycontrol.com/rss/business.xml",
          frozenset({"www.moneycontrol.com", "moneycontrol.com"}), "news", timedelta(days=14)),
)


class ConnectorUnavailable(RuntimeError):
    """No usable response from a configured provider."""


class _ConnectorDocument(Document):
    _connector: str = PrivateAttr()
    _digest: bytes = PrivateAttr()


def _digest(document: Document, connector: str) -> bytes:
    signed = connector + "\n" + document.model_dump_json()
    return hmac.digest(_ATTESTATION_KEY, signed.encode(), hashlib.sha256)


def _attest(connector: str, **fields: object) -> Document:
    document = _ConnectorDocument(origin="connector", **fields)
    document._connector = connector
    document._digest = _digest(document, connector)
    return document


def connector_name(document: Document) -> str | None:
    """Recognize authentic, unchanged objects from this process's connector."""
    if not isinstance(document, _ConnectorDocument):
        return None
    connector = getattr(document, "_connector", None)
    digest = getattr(document, "_digest", None)
    if connector and digest and hmac.compare_digest(digest, _digest(document, connector)):
        return connector
    return None


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(6.0, connect=3.0),
        follow_redirects=False,
        headers={"User-Agent": "Markinit/0.1 (financial research)", "Accept-Encoding": "identity"},
        limits=httpx.Limits(max_connections=6, max_keepalive_connections=4),
    )


async def _get(client: httpx.AsyncClient, url: str, **kwargs: object) -> tuple[str, bytes]:
    try:
        async with asyncio.timeout(8), client.stream("GET", url, **kwargs) as response:
            response.raise_for_status()
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise ConnectorUnavailable("unexpected response encoding")
            body = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=32_768):
                body.extend(chunk)
                if len(body) > _MAX_BYTES:
                    raise ConnectorUnavailable("response exceeded size limit")
            return str(response.url), bytes(body)
    except httpx.HTTPStatusError as exc:
        raise ConnectorUnavailable(f"HTTP {exc.response.status_code}") from exc
    except (TimeoutError, httpx.TimeoutException) as exc:
        raise ConnectorUnavailable("request timed out") from exc
    except httpx.HTTPError as exc:
        raise ConnectorUnavailable("network or response error") from exc


def _published(value: str) -> datetime | None:
    value = value.strip()
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, OverflowError):
        parsed = None
    if parsed is None:
        with contextlib.suppress(ValueError):
            parsed = datetime.fromisoformat(value) if "T" in value or ":" in value else None
    if parsed is None:
        for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%m-%Y %H:%M:%S"):
            try:
                parsed = datetime.strptime(value, fmt)
                break
            except ValueError:
                continue
    if parsed is None:
        return None
    try:
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=_IST)).astimezone(UTC)
    except (OverflowError, ValueError):
        return None


class _VisibleText(HTMLParser):
    _blocks = frozenset({"br", "div", "h1", "h2", "h3", "li", "p", "td", "tr"})
    _hidden = frozenset({"script", "style", "template"})
    _role_tags = frozenset({"system", "assistant", "developer", "tool_call"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._hidden:
            self.hidden.append(tag)
        if tag in self._blocks and not self.hidden:
            self.parts.append("\n")
        if tag in self._role_tags and not self.hidden:
            self.parts.append(self.get_starttag_text())

    def handle_endtag(self, tag: str) -> None:
        if self.hidden and self.hidden[-1] == tag:
            self.hidden.pop()
        if tag in self._blocks and not self.hidden:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def _plain(text: str) -> str:
    parser = _VisibleText()
    try:
        parser.feed(text)
        parser.close()
    except (AssertionError, ValueError):
        return text.strip()
    visible = "".join(parser.parts)
    return re.sub(r"\n[\t \r]*\n+", "\n", visible).strip()


def _source_link(value: str, hosts: frozenset[str]) -> str | None:
    if len(value) > 2083 or any(c in value for c in "\\<>\r\n\t"):
        return None
    try:
        url = urlsplit(value.strip())
        if (url.scheme not in {"http", "https"} or url.hostname not in hosts
                or url.username is not None or url.password is not None or url.port is not None
                or not url.path or url.path == "/"):
            return None
    except ValueError:
        return None
    # These named publisher hosts support HTTPS.
    return urlunsplit(("https", url.netloc, url.path, url.query, ""))


def _company_matches(company: Company, text: str, *, issuer_title: bool = False) -> bool:
    def normalize(value: str) -> str:
        return re.sub(r"[^\w]+", " ", value.casefold()).strip()

    company_name = normalize(company.name)
    normalized = normalize(text)
    if issuer_title:
        return re.sub(r" (?:limited|ltd)$", "", normalized) == company_name
    return (f" {company_name} " in f" {normalized} "
            or re.search(rf"(?<!\w){re.escape(company.symbol)}(?!\w)", text) is not None)


def _filing(text: str) -> bool:
    return re.search(
        r"\b(?:financial results|financial statements|annual report|integrated filing|xbrl)\b",
        text, re.IGNORECASE,
    ) is not None


async def _rss(client: httpx.AsyncClient, feed: _Feed, company: Company) -> list[Document]:
    retrieval_url, body = await _get(client, feed.url)
    # This subset accepts the providers' UTF-8 and Latin-1 RSS. Reject DTDs and
    # UTF-16/32 NUL bytes before parsing to rule out entity expansion.
    if b"\x00" in body or re.search(rb"<!\s*(?:DOCTYPE|ENTITY)", body, re.IGNORECASE):
        raise ConnectorUnavailable("unexpected XML declaration")
    try:
        root = ElementTree.fromstring(body, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except (ElementTree.ParseError, LookupError, DefusedXmlException) as exc:
        raise ConnectorUnavailable("invalid RSS response") from exc
    channel = root.find("channel")
    if root.tag != "rss" or channel is None:
        raise ConnectorUnavailable("invalid RSS response")

    retrieved = utcnow()
    documents: list[Document] = []
    for item in islice(channel.iterfind("item"), _MAX_ITEMS):
        if len(documents) == _MAX_DOCUMENTS:
            break
        title = _plain(item.findtext("title", ""))
        text = _plain(item.findtext("description", ""))
        if not 0 < len(title) <= 500:
            continue
        if feed.kind in {"exchange", "filing"} and not _company_matches(
            company, title, issuer_title=True,
        ):
            continue
        if feed.kind == "news" and not _company_matches(company, title + " " + text):
            continue
        published = _published(item.findtext("pubDate", ""))
        if published is not None and published < retrieved - feed.max_age:
            continue
        link = _source_link(item.findtext("link", ""), feed.hosts)
        if link is None:
            continue
        kind = "filing" if feed.kind == "exchange" and _filing(text) else feed.kind
        documents.append(_attest(
            feed.name, source_url=link, retrieval_url=retrieval_url, title=title,
            attachment_url=link if kind in {"exchange", "filing"} and ".pdf" in link.lower() else None,
            text=(text or title)[:_MAX_DOCUMENT_TEXT], published_at=published,
            retrieved_at=retrieved, publisher=feed.publisher, kind=kind,
            symbols=[] if feed.kind == "regulator" else [company.symbol],
        ))
    return documents


async def fetch_rbi_policy_decisions(
    client: httpx.AsyncClient, *, limit: int = 2, release_id: str | None = None,
) -> list[Document]:
    """Retrieve dated repo changes through links on the fixed RBI policy index."""
    from .evidence import contains_instruction

    _, index = await _get(client, _RBI_POLICY)
    indexed = dict.fromkeys(_RBI_RESOLUTION.findall(index.decode("utf-8", errors="replace")))
    if release_id is not None and release_id not in indexed:
        return []
    identifiers = [release_id] if release_id is not None else list(indexed)[:limit]

    async def decision(identifier: str) -> Document | None:
        url = _RBI_RELEASE + identifier
        try:
            source, body = await _get(client, url)
        except ConnectorUnavailable:
            return None
        if source != url:
            return None
        visible = _plain(body.decode("utf-8", errors="replace"))
        heading = _RBI_DATED_HEADING.search(visible)
        if not heading:
            return None
        published = _rbi_published(heading[1])
        if published is None:
            return None
        if contains_instruction(visible):
            text = visible[:_MAX_DOCUMENT_TEXT]
        elif (paragraph := re.search(r"(?im)^\s*2\.\s+([^\n]{1,1600})$", visible[heading.end():])) and (
            sentence := RBI_DECISION_SENTENCE.search(paragraph[1])
        ):
            text = sentence[0]
        else:
            return None
        return _attest(
            "rbi-policy", source_url=source, retrieval_url=source, title="RBI monetary policy resolution",
            text=text, published_at=published, retrieved_at=utcnow(),
            publisher="Reserve Bank of India", kind="regulator", symbols=[],
        )

    return [item for item in await asyncio.gather(*(decision(key) for key in identifiers)) if item is not None]


def _rbi_published(value: str, fmt: str = "%b %d, %Y") -> datetime | None:
    with contextlib.suppress(ValueError):
        return datetime.strptime(value, fmt).replace(tzinfo=_IST).astimezone(UTC)
    return None


def archived_policy_change(url: str, day: date, passage: str) -> float | None:
    if _RBI_ARCHIVE.get(url) != day:
        return None
    match = _RBI_ARCHIVED_DELTA.fullmatch(passage)
    if match is None or not 0 < (delta := float(match["delta"])) <= 150:
        return None
    return delta if match["action"].lower() in {"increase", "raise"} else -delta


async def fetch_rbi_policy_history(before: date, known_urls: set[str]) -> list[Document]:
    """Retrieve the fixed official archive for a corroborated pre-close policy shock."""
    from .evidence import contains_instruction

    async def decision(client: httpx.AsyncClient, url: str, day: date) -> Document | None:
        try:
            source, body = await _get(client, url)
        except ConnectorUnavailable:
            return None
        visible = _plain(body.decode("utf-8", errors="replace"))
        heading = _RBI_DATED_HEADING.search(visible)
        published = _rbi_published(heading[1]) if heading else None
        if not heading and url.endswith("?Id=3356"):
            heading = re.search(r"(?m)^\s*Date\s*:\s*(\d{2}/\d{2}/\d{4})\s*$", visible)
            published = _rbi_published(heading[1], "%d/%m/%Y") if heading else None
        if source != url or not heading or not published or published.astimezone(_IST).date() != day:
            return None
        # The actual decision precedes the analytical assessment and votes.
        publication = visible[heading.end():].lstrip()
        lead = re.split(r"(?im)^\s*(?:growth and inflation outlook|assessment|consequently)\b", publication, maxsplit=1)[0]
        matches = list(_RBI_ARCHIVED_DELTA.finditer(lead[:1600]))
        if len(matches) != 1 or contains_instruction(visible):
            return None
        return _attest(
            "rbi-policy-history", source_url=source, retrieval_url=source, title="RBI archived monetary policy decision",
            text=matches[0][0], published_at=published, retrieved_at=utcnow(),
            publisher="Reserve Bank of India", kind="regulator", symbols=[],
        )

    sources = [(url, day) for url, day in _RBI_ARCHIVE.items() if day < before and url not in known_urls]
    if not sources:
        return []
    async with _client() as client:
        results = await asyncio.gather(*(decision(client, url, day) for url, day in sources))
    return [item for item in results if item is not None]



async def _nse_company(client: httpx.AsyncClient, company: Company) -> list[Document]:
    """Optional company-specific website feed for deployments with NSE permission."""
    today = utcnow().astimezone(_IST).date()
    retrieval_url, body = await _get(client, _NSE_WEB, params={
        "index": "equities", "symbol": company.symbol,
        "from_date": (today - timedelta(days=30)).strftime("%d-%m-%Y"),
        "to_date": today.strftime("%d-%m-%Y"),
    })
    try:
        rows = json.loads(body)
        if not isinstance(rows, list):
            raise TypeError("expected a list")
    except (TypeError, ValueError, RecursionError) as exc:
        raise ConnectorUnavailable("invalid announcements response") from exc
    retrieved = utcnow()
    documents: list[Document] = []
    for row in rows[:_MAX_ITEMS]:
        if len(documents) == _MAX_DOCUMENTS:
            break
        if not isinstance(row, dict) or row.get("symbol") != company.symbol:
            continue
        title = _plain(str(row.get("desc") or ""))
        text = _plain(str(row.get("attchmntText") or ""))
        link = _source_link(str(row.get("attchmntFile") or ""), _NSE_ARCHIVES)
        if link is None or not 0 < len(title) <= 500:
            continue
        published = _published(str(row.get("exchdisstime") or row.get("an_dt") or ""))
        if published is not None and published < retrieved - timedelta(days=30):
            continue
        documents.append(_attest(
            "nse-company", source_url=link, retrieval_url=retrieval_url, attachment_url=link,
            title=title, text=(text or title)[:_MAX_DOCUMENT_TEXT],
            published_at=published, retrieved_at=retrieved, publisher="NSE",
            kind="filing" if _filing(title + " " + text) else "exchange",
            symbols=[company.symbol],
        ))
    return documents


async def _bse(client: httpx.AsyncClient, company: Company) -> list[Document]:
    if not company.bse_code or re.fullmatch(r"[0-9]{6}", company.bse_code) is None:
        return []
    today = utcnow().astimezone(_IST).date()
    retrieval_url, body = await _get(client, _BSE, params={
        "pageno": "1", "strScrip": company.bse_code, "strCat": "-1",
        "strPrevDate": (today - timedelta(days=30)).strftime("%Y%m%d"),
        "strToDate": today.strftime("%Y%m%d"), "strSearch": "P", "strType": "C",
    }, headers={"Referer": "https://www.bseindia.com/"})
    try:
        rows = json.loads(body)["Table"]
        if not isinstance(rows, list):
            raise TypeError("expected a table")
    except (KeyError, TypeError, ValueError, RecursionError) as exc:
        raise ConnectorUnavailable("invalid announcements response") from exc
    documents: list[Document] = []
    retrieved = utcnow()
    for row in rows[:_MAX_ITEMS]:
        if len(documents) == _MAX_DOCUMENTS:
            break
        if not isinstance(row, dict) or str(row.get("SCRIP_CD")) != company.bse_code:
            continue
        attachment = str(row.get("ATTACHMENTNAME", ""))
        if re.fullmatch(r"[A-Za-z0-9_-]+\.pdf", attachment, re.IGNORECASE) is None:
            continue
        title = _plain(str(row.get("NEWSSUB") or ""))
        text = _plain(str(row.get("HEADLINE") or ""))
        if not 0 < len(title) <= 500:
            continue
        published = _published(str(row.get("DissemDT") or row.get("NEWS_DT") or ""))
        if published is not None and published < retrieved - timedelta(days=30):
            continue
        attachment_url = f"https://www.bseindia.com/xml-data/corpfiling/AttachLive/{attachment}"
        documents.append(_attest(
            "bse", source_url=attachment_url, retrieval_url=retrieval_url, attachment_url=attachment_url,
            title=title, text=(text or title)[:_MAX_DOCUMENT_TEXT], published_at=published,
            retrieved_at=retrieved, publisher="BSE",
            kind="filing" if _filing(title + " " + text) else "exchange",
            symbols=[company.symbol],
        ))
    return documents


async def _filing_pdfs(documents: list[Document], preferred: str | None = None) -> list[Document]:
    filings_by_url: dict[str, Document] = {}
    include_events = preferred is not None or os.environ.get("MARKINIT_CORPORATE_PDFS") == "1"
    dated_filings = (
        doc for doc in documents if doc.published_at is not None
        and (doc.kind == "filing" or (include_events and doc.kind == "exchange"))
    )
    for document in sorted(dated_filings, key=lambda doc: doc.published_at, reverse=True):
        url = str(document.attachment_url or document.source_url)
        if preferred is not None and preferred not in {url, str(document.source_url)}:
            continue
        if connector_name(document) in _FILING_FEEDS and filings.is_attachment(document.publisher, url):
            filings_by_url.setdefault(url, document)
        if len(filings_by_url) == filings.MAX_ATTACHMENTS:
            break
    excerpts = await asyncio.gather(*(
        filings.fetch_excerpt(document.publisher, url) for url, document in filings_by_url.items()
    ))
    retrieved = utcnow()
    pdf_documents = []
    for (url, document), excerpt in zip(filings_by_url.items(), excerpts, strict=True):
        if excerpt is None:
            continue
        page_label = f" (PDF p. {excerpt.page})"
        pdf_documents.append(_attest(
            f"{document.publisher.lower()}-pdf", source_url=f"{url}#page={excerpt.page}",
            retrieval_url=url, attachment_url=url, title=document.title[:500 - len(page_label)] + page_label, text=excerpt.text,
            published_at=document.published_at, retrieved_at=retrieved, publisher=document.publisher,
            kind="filing", symbols=document.symbols,
        ))
    return pdf_documents


async def fetch_matching_filing(documents: list[Document], asserted_url: str | None) -> list[Document]:
    """Follow a connector-discovered attachment only under the operator's policy."""
    if not asserted_url or os.environ.get("MARKINIT_FILING_PDFS") != "1":
        return []
    if os.environ.get("MARKINIT_PUBLIC_DEPLOYMENT") == "1" and os.environ.get("MARKINIT_PUBLIC_LICENSED_FEEDS") != "1":
        return []
    preferred = asserted_url.split("#", 1)[0]
    if any(str(doc.attachment_url) == preferred and doc.source_url and doc.source_url.fragment
           for doc in documents if connector_name(doc) in {"nse-pdf", "bse-pdf"}):
        return []
    return await _filing_pdfs(documents, preferred)


async def fetch_documents(company: Company) -> tuple[list[Document], list[str]]:
    """Read configured feeds and optionally enrich allowlisted exchange filings."""
    if os.environ.get("MARKINIT_EVIDENCE_MODE") == "off":
        return [], ["External disclosure ingestion is disabled by the operator."]
    async with _client() as client:
        public = os.environ.get("MARKINIT_PUBLIC_DEPLOYMENT") == "1"
        licensed = not public or os.environ.get("MARKINIT_PUBLIC_LICENSED_FEEDS") == "1"
        nse_allowed = licensed or os.environ.get("MARKINIT_PUBLIC_NSE_DISCLOSURES") == "1"
        feeds = [
            feed for feed in _FEEDS
            if licensed or feed.name == "rbi" or (nse_allowed and feed.publisher == "NSE")
        ]
        sources = [(feed.name, _rss(client, feed, company)) for feed in feeds]
        if os.getenv("MARKINIT_RBI_POLICY_RESOLUTIONS") == "1":
            sources.append(("rbi-policy", fetch_rbi_policy_decisions(client)))
        if nse_allowed and os.environ.get("MARKINIT_NSE_WEB_API") == "1":
            sources.append(("nse-company", _nse_company(client, company)))
        if licensed and company.bse_code:
            sources.append(("bse", _bse(client, company)))
        results = await asyncio.gather(*(fetch for _, fetch in sources), return_exceptions=True)
    documents: list[Document] = []
    warnings: list[str] = []
    for (name, _), result in zip(sources, results, strict=True):
        if isinstance(result, ConnectorUnavailable):
            warnings.append(f"{name}: {result}")
        elif isinstance(result, BaseException):
            raise result
        elif result:
            documents.extend(result)
        else:
            warnings.append(f"{name}: no recent matching items")
    if licensed and os.environ.get("MARKINIT_FILING_PDFS") == "1":
        excerpts = await _filing_pdfs(documents)
        documents.extend(excerpts)
        if not excerpts:
            warnings.append("exchange PDFs: no eligible attachment text was retrieved")
    return documents, warnings


def _market_bars(payload: bytes, provider_symbol: str, retrieved: datetime) -> list[Bar]:
    try:
        chart = json.loads(payload)["chart"]["result"][0]
        meta = chart["meta"]
        if meta["symbol"] != provider_symbol or meta["currency"] != "INR":
            raise ValueError("wrong instrument")
        if meta["exchangeTimezoneName"] != "Asia/Kolkata" or meta["dataGranularity"] != "1d":
            raise ValueError("wrong interval or exchange time zone")
        timestamps = chart["timestamp"]
        quotes = chart["indicators"]["quote"][0]
        closes = quotes["close"]
        if not isinstance(timestamps, list) or not isinstance(closes, list) or (
            len(timestamps) != len(closes) or len(timestamps) > 2_000
        ):
            raise ValueError("invalid price arrays")
        volumes = quotes.get("volume")
    except (KeyError, IndexError, TypeError, ValueError, RecursionError) as exc:
        raise ConnectorUnavailable("invalid Yahoo Finance daily price response") from exc

    now_ist = retrieved.astimezone(_IST)
    period = meta.get("currentTradingPeriod")
    regular = period.get("regular") if isinstance(period, dict) else None
    regular_end = regular.get("end") if isinstance(regular, dict) else None
    bars: dict[date, Bar] = {}
    for index, (timestamp, close) in enumerate(zip(timestamps, closes, strict=True)):
        if type(timestamp) is not int or type(close) not in (int, float):
            continue
        try:
            instant = datetime.fromtimestamp(timestamp, _IST)
            numeric_close = float(close)
        except (ValueError, OSError, OverflowError):
            continue
        session = instant.date()
        if not math.isfinite(numeric_close) or numeric_close <= 0 or instant > now_ist:
            continue
        if session == now_ist.date() and (
            type(regular_end) is not int
            or not timestamp < regular_end <= int(retrieved.timestamp())
            or now_ist.time() < time(15, 30)
        ):
            continue
        volume = volumes[index] if isinstance(volumes, list) and index < len(volumes) else None
        bar = Bar(
            date=session, close=numeric_close,
            volume=volume if type(volume) is int and volume >= 0 else None,
        )
        if session in bars and bars[session] != bar:
            raise ConnectorUnavailable("conflicting prices for the same Yahoo Finance session")
        bars[session] = bar
    return [bars[session] for session in sorted(bars)]


async def fetch_market(symbol: str) -> MarketSeries:
    """Fetch up to five years of daily NSE closes through the latest completed session."""
    symbol = symbol.strip().upper()
    if symbol != "^NSEI" and re.fullmatch(r"[A-Z0-9][A-Z0-9&-]{0,24}", symbol) is None:
        raise ConnectorUnavailable("invalid NSE symbol")
    provider_symbol = symbol if symbol == "^NSEI" else f"{symbol}.NS"
    async with _client() as client:
        source, payload = await _get(
            client, _MARKET + quote(provider_symbol, safe=""),
            params={"range": "5y", "interval": "1d", "includePrePost": "false"},
        )
    retrieved = utcnow()
    bars = _market_bars(payload, provider_symbol, retrieved)
    if not bars:
        raise ConnectorUnavailable("Yahoo Finance returned no completed daily bars")
    if retrieved.astimezone(_IST).date() - bars[-1].date > timedelta(days=10):
        raise ConnectorUnavailable("Yahoo Finance daily prices are stale")
    return MarketSeries(
        symbol=symbol, source_url=source, retrieved_at=retrieved, bars=bars, price_type="close",
    )


# Allowlisted newsroom metadata is secondary reporting, never an official filing.
TRUSTED_PUBLISHERS = {
    "economictimes.indiatimes.com": "The Economic Times",
    "m.economictimes.com": "The Economic Times",
    "www.livemint.com": "Mint",
    "livemint.com": "Mint",
    "www.business-standard.com": "Business Standard",
    "www.moneycontrol.com": "Moneycontrol",
    "moneycontrol.com": "Moneycontrol",
    "www.reuters.com": "Reuters",
    "www.thehindubusinessline.com": "The Hindu BusinessLine",
    "www.financialexpress.com": "Financial Express",
    "www.ndtvprofit.com": "NDTV Profit",
    "www.cnbctv18.com": "CNBC-TV18",
    "www.bloomberg.com": "Bloomberg",
}


def trusted_publisher(url: str | None) -> str | None:
    if not url:
        return None
    try:
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.username or parts.password or parts.port is not None:
            return None
        return TRUSTED_PUBLISHERS.get((parts.hostname or "").casefold())
    except ValueError:
        return None


class _ArticleMetadata(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.title_parts: list[str] = []
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        if tag == "meta":
            fields = dict(attrs)
            key = fields.get("property") or fields.get("name") or fields.get("itemprop")
            value = fields.get("content")
            if key and value and len(value) <= 2000:
                self.meta.setdefault(key.casefold(), value.strip())
        elif tag == "title":
            self.in_title = True

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False

    def handle_data(self, text):
        if self.in_title and sum(map(len, self.title_parts)) < 500:
            self.title_parts.append(text[:500])


def _article_fields(body: bytes) -> tuple[str, str, datetime | None]:
    parser = _ArticleMetadata()
    parser.feed(body[:_MAX_BYTES].decode("utf-8", errors="replace"))
    meta = parser.meta
    title = _plain(meta.get("og:title") or meta.get("twitter:title") or " ".join(parser.title_parts))
    description = _plain(meta.get("og:description") or meta.get("description") or "")
    for key in ("article:published_time", "datepublished", "publish-date"):
        if raw := meta.get(key):
            try:
                published = datetime.fromisoformat(raw.strip())
                if published.tzinfo is not None:
                    return title, description, published
            except ValueError:
                continue
    return title, description, None


def _headline_symbols(title: str) -> list[str]:
    from .universe import COMPANIES

    aliases = {"RELIANCE": ("Reliance Jio", "Reliance"), "BHARTIARTL": ("Airtel",)}
    return sorted(company.symbol for company in COMPANIES.values()
                  if any(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", title, re.IGNORECASE)
                         for name in (company.name, company.symbol, *aliases.get(company.symbol, ()))))


async def fetch_publisher_article(url: str | None, symbols: list[str] | None = None) -> list[Document]:
    publisher = trusted_publisher(url)
    if (publisher is None or os.environ.get("MARKINIT_EVIDENCE_MODE") == "off"
            or os.environ.get("MARKINIT_PUBLISHER_FETCH", "1") != "1"):
        return []
    link = _source_link(url, frozenset(TRUSTED_PUBLISHERS))
    if link is None:
        return []
    async with _client() as client:
        retrieval_url, body = await _get(client, link, headers={"Accept": "text/html"})
    if trusted_publisher(retrieval_url) != publisher:
        raise ConnectorUnavailable("publisher response left its allowlisted host")
    title, description, published = _article_fields(body)
    retrieved = utcnow()
    # Publication and issuer must originate in the page; never invent them from the submission.
    actual_symbols = _headline_symbols(title)
    if not title or len(title) > 500 or not published or published > retrieved:
        return []
    if not actual_symbols or (symbols and set(actual_symbols) != set(symbols)):
        return []
    text = title + ("\n" + description if description else "")
    return [_attest(
        "publisher", source_url=link, retrieval_url=retrieval_url, title=title[:160],
        text=text[:3900], published_at=published, retrieved_at=retrieved,
        publisher=publisher, kind="news", symbols=actual_symbols,
    )]
