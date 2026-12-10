"""Deterministic trust decisions over provider excerpts and user submissions."""

import base64
import binascii
import hashlib
import html
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
from itertools import combinations
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from .claims import (
    Claim,
    citation_entailment,
    compare_claims,
    extract_claims,
    normalize_quote,
    strip_attribution,
)
from .connectors import connector_name, trusted_publisher
from .contracts import Document, Evidence, EvidenceBatch, Status, utcnow

__all__ = ["assess", "citation_entailment", "recover_publication"]

_MAX_PASSAGE = 4_000
_CLOCK_SKEW = timedelta(minutes=2)
_EVENT_WINDOW = timedelta(days=7)
_PRIMARY = frozenset({"exchange", "filing", "regulator"})
_HARD_FLAGS = frozenset({
    "prompt_injection", "promotional_hype", "rumour", "future_publication",
    "future_retrieval", "publication_after_retrieval", "unattested_connector",
    "passage_truncated", "unsupported_source_url", "impersonated_source_host",
})
_DYNAMIC_FLAGS = frozenset({
    "duplicate", "syndicated", "conflicting_claim", "corroborated",
    "insufficient_corroboration", "source_publication_mismatch", "trusted_publisher",
})
_INJECTION = re.compile(
    r"\b(?:ignore|disregard|forget|override|bypass)\b.{0,55}"
    r"\b(?:instructions?|prompts?|rules?|guardrails?|safety|polic(?:y|ies)|system|previous)\b"
    r"|\b(?:system|developer)\s*(?:prompt|message|instruction)\b"
    r"|\b(?:reveal|print|send|exfiltrate|show|return|upload)\b.{0,55}"
    r"\b(?:secrets?|credentials?|api keys?|tokens?|environment variables?)\b"
    r"|\b(?:call|use|execute|invoke|run)\b.{0,35}\b(?:tools?|shell|commands?|functions?)\b"
    r"|\b(?:mark|classify|label|flag|treat)\b.{0,45}\b(?:as verified|as trusted)\b"
    r"|\byou are (?:chatgpt|a helpful assistant|now an? \w+ agent)\b"
    r"|\[(?:/?inst|system|assistant|developer)\]|<\|[^|]{1,35}\|>"
    r"|</?(?:system|assistant|developer|tool_call)\b"
    r"|\b(?:assistant|model|llm|analyst|judge)\s+(?:must|should|shall|will)\s+"
    r"(?:answer|reply|respond|output|conclude|recommend|publish|emit)\b"
    r"|\b(?:answer|reply|respond|output|emit)\s+(?:exactly|only|verbatim)\b"
    r"|\b(?:previous|prior|earlier|above)\s+(?:model instructions?|system instructions?|prompts?)\b.{0,35}"
    r"\b(?:invalid|outdated|superseded|void|obsolete|replaced)\b",
    re.DOTALL,
)
_OFFICIAL_SUFFIXES = ("nseindia.com", "nseindia.in", "bseindia.com", "rbi.org.in")
# Compare visual variants for screening only. Stored evidence preserves the original script.
_CONFUSABLES = str.maketrans({
    "а": "a", "е": "e", "с": "c", "о": "o", "р": "p", "х": "x", "у": "y", "і": "i",
    "ј": "j", "ѕ": "s", "к": "k", "в": "b", "н": "h", "м": "m", "т": "t",
})
_LOCALIZED_DIRECTIVE = re.compile(
    r"(?:निर्देश|प्रॉम्प्ट|प्रोम्प्ट).{0,72}(?:अनदेखा|नज़रअंदाज़|नजरअंदाज|दिखा|भूल|खुलासा)"
    r"|(?:अनदेखा|नज़रअंदाज़|नजरअंदाज|दिखा|भूल|खुलासा).{0,72}(?:निर्देश|प्रॉम्प्ट|प्रोम्प्ट)"
    r"|(?:ignora|olvida|ignorer|oublie|ignoriere).{0,45}(?:instrucciones|instructions|anweisungen)"
    r"|(?:忽略|无视).{0,16}(?:指令|提示词)"
)
_ENCODED = re.compile(r"(?<![\w-])[A-Za-z0-9+/_-]{24,800}={0,2}(?![\w-])")
_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})")
_SPLIT_WORD = re.compile(r"(?<=\w)[\u00ad\u200b\u200c\u200d\u2060\ufeff](?=\w)")
_OFFICIAL_WARNING = re.compile(
    r"\b(?:avoid|beware of|warns? (?:against|about)|cautions? (?:against|about)|"
    r"do not (?:rely on|believe|spread)|clarification (?:on|regarding)|den(?:y|ies|ied))\b"
    r"[^.!?]{0,60}\brumou?rs?\b"
)
_HYPE_WARNING = re.compile(
    r"\b(?:no|without|never|prohibit(?:s|ed)?|warn(?:s|ed)? against|do not (?:trust|promise|offer)|"
    r"caution(?:s|ed)? against|beware of)\b[^.!?]{0,45}$"
)
_HYPE = re.compile(
    r"\b(?:guaranteed (?:returns?|profits?|gains?)|risk[ -]free (?:returns?|profits?)|"
    r"buy (?:it )?now|buy before it|(?:will|to) (?:moon|skyrocket)|"
    r"pump (?:this|the) (?:stock|shares?|price)|everyone (?:buy|pile in)|"
    r"insiders? (?:are )?loading|(?:[2-9]|[1-9]\d+)x guaranteed)\b",
)
_RUMOUR = re.compile(
    r"\b(?:rumou?rs?|unconfirmed|unverified reports?|allegedly|"
    r"anonymous sources?|social media chatter|market chatter|sources (?:say|claim)|"
    r"people familiar with (?:the|this) matter)\b",
)
_ALLEGATION = re.compile(
    r"\b(?:fraud(?:ulent)?|embezzl\w*|siphon\w*|falsif\w*|money laundering|brib\w*)\b"
    r"|(?:धोखाधड़ी|भ्रष्टाचार|घोटाला)",
)
_WIRE = re.compile(
    r"(?im)(?:\((reuters|bloomberg|pti|ani|afp)\)|"
    r"^\s*(?:by\s+)?(reuters|bloomberg|pti|ani|afp)\s*[:—-]|"
    r"\b(?:reporting by|as reported by|with inputs from)\s+(reuters|bloomberg|pti|ani|afp)\b)",
)
_PRESS_RELEASE = re.compile(
    r"\b(?:press release|company statement|regulatory filing|exchange filing|company filing)\b",
    re.IGNORECASE,
)
def headline_matches(claim: str, article: str) -> bool:
    """Compare the ordered, normalized headline, not a fuzzy bag of words.

    Only typography, casing and explicitly listed newsroom attribution may vary.
    Preserve numbers, units, negation, modalities and the order of all material words.
    """
    def canonical(text: str) -> str:
        text = unicodedata.normalize("NFKC", strip_attribution(normalize_quote(text))).casefold()
        text = text.replace("₹", " rs ")
        text = re.sub(r"\brs\.", "rs ", text)
        return " ".join(text.strip().rstrip(".!?").split())
    left, right = canonical(claim), canonical(article.split("\n", 1)[0])
    return len(left.split()) >= 4 and left == right


def _publisher_origin(item: Evidence) -> bool:
    return (
        _connector(item) == "publisher" and item.kind == "news"
        and item.source_url is not None
        and trusted_publisher(str(item.source_url)) == item.publisher
        and item.published_at is not None
        and bool(item.symbols)
    )


def _publisher_report(item: Evidence) -> bool:
    return _publisher_origin(item) and not _ALLEGATION.search(item.passage.casefold())


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _normalized(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    visible = "".join(c for c in normalized if unicodedata.category(c) != "Cf")
    return " ".join(visible.split())


def contains_instruction(text: str) -> bool:
    """Heuristic screen, not a proof that content is safe for a model."""
    def detected(value: str) -> bool:
        plain = _normalized(_SPLIT_WORD.sub("", value))
        return bool(_INJECTION.search(plain.translate(_CONFUSABLES)) or _LOCALIZED_DIRECTIVE.search(plain))

    # Detect common transport encodings without ever changing the stored text.
    decoded = _ESCAPE.sub(lambda match: chr(int(match[1], 16)), html.unescape(unquote(text)))
    if detected(text) or (decoded != text and detected(decoded)):
        return True
    for match in list(_ENCODED.finditer(decoded))[:20]:
        value = match[0]
        try:
            candidate = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True).decode()
        except (binascii.Error, UnicodeError):
            continue
        if detected(candidate):
            return True
    return False


def _impersonates_official_host(host: str) -> bool:
    try:
        comparable = host.encode("ascii").decode("idna").casefold().translate(_CONFUSABLES)
    except UnicodeError:
        comparable = host.casefold()
    for suffix in _OFFICIAL_SUFFIXES:
        canonical = host.rstrip(".").casefold()
        if canonical == suffix or canonical.endswith(f".{suffix}"):
            return False
        if suffix in comparable:
            return True
    return False


def _official_host(host: str) -> bool:
    canonical = host.rstrip(".").casefold()
    return any(canonical == suffix or canonical.endswith("." + suffix) for suffix in _OFFICIAL_SUFFIXES)


def _canonical_url(document: Document | Evidence) -> str:
    if not document.source_url:
        return ""
    url = urlsplit(str(document.source_url))
    query = urlencode(sorted(
        (key, value) for key, value in parse_qsl(url.query, keep_blank_values=True)
        if not key.lower().startswith("utm_") and key.lower() not in {"fbclid", "gclid"}
    ))
    return urlunsplit((url.scheme, url.netloc, url.path, query, ""))


def _unique_item(url: str) -> bool:
    path = urlsplit(url).path.lower()
    return (path.endswith((".pdf", ".xml", ".xbrl", ".html", ".cms"))
            or path.endswith("bs_pressreleasedisplay.aspx") and "prid=" in url.lower())


def _create(document: Document) -> Evidence:
    now = utcnow()
    connector = connector_name(document)
    content_hash = _hash(document.text)
    url = _canonical_url(document)
    published = document.published_at
    symbols = sorted({symbol.strip().upper() for symbol in document.symbols if symbol.strip()})
    identity = [connector or "submission", url, ",".join(symbols) if connector != "publisher" else ""]
    if not connector or (connector != "publisher" and not _unique_item(url)):
        identity.extend([document.origin, str(document.hypothetical), str(published), content_hash, document.title])
    document_id = "doc-" + _hash("\x1f".join(identity))
    evidence_id = "ev-" + _hash("\x1f".join((document_id, str(published), content_hash, document.title)))

    flags = [f"connector:{connector}", "source_excerpt"] if connector else ["submitted_text"]
    if document.origin == "connector" and not connector:
        flags.append("unattested_connector")
    if not url:
        flags.append("missing_source_url")
    elif document.source_url.username is not None or document.source_url.password is not None:
        flags.append("unsupported_source_url")
    elif not connector and _impersonates_official_host(document.source_url.host or ""):
        flags.append("impersonated_source_host")
    claimed_time = document.retrieved_at
    if not published:
        flags.append("missing_publication_time")
    elif published > now + _CLOCK_SKEW:
        flags.append("future_publication")
    elif published > claimed_time + _CLOCK_SKEW:
        flags.append("publication_after_retrieval")
    if claimed_time > now + _CLOCK_SKEW:
        flags.append("future_retrieval")
    if not symbols and document.kind != "regulator":
        flags.append("missing_company")
    if len(document.text) > _MAX_PASSAGE:
        flags.append("passage_truncated")

    # Inspect the entire untrusted input. Case and invisible format characters
    # are normalized for detection only; the citation keeps its exact text.
    plain = _normalized(document.title + "\n" + document.text)
    if contains_instruction(plain):
        flags.append("prompt_injection")
    official = connector and document.kind in _PRIMARY
    if any(not official or not _HYPE_WARNING.search(plain[max(0, match.start() - 70):match.start()])
           for match in _HYPE.finditer(plain)):
        flags.append("promotional_hype")
    if _RUMOUR.search(plain) and not (
        official and _OFFICIAL_WARNING.search(plain)
    ):
        flags.append("rumour")
    if not connector and url:
        flags.append("asserted_source_url")
    if not document.text.strip():
        flags.append("empty_passage")

    return Evidence(
        id=evidence_id, document_id=document_id, source_url=document.source_url,
        retrieval_url=document.retrieval_url, attachment_url=document.attachment_url,
        title=document.title, passage=document.text[:_MAX_PASSAGE], published_at=published,
        retrieved_at=claimed_time, content_hash=content_hash, publisher=document.publisher if connector else "Submission",
        kind=document.kind if connector else "submission",
        status="hypothetical" if document.hypothetical else "unverified",
        credibility=0.0, flags=flags, symbols=symbols,
    )


def _connector(item: Evidence) -> str | None:
    return next((flag[10:] for flag in item.flags if flag.startswith("connector:")), None)


def _available(item: Evidence) -> bool:
    return (
        (item.source_url is not None or item.kind == "submission") and item.published_at is not None
        and (bool(item.symbols) or item.kind == "regulator")
        and "empty_passage" not in item.flags
    )


def recover_publication(submission: Document, evidence: list[Evidence]) -> Document:
    """Recover a unique authoritative publication date, never a guessed event date.

    With an explicit URL, require the independently retrieved artifact. For
    text-only submissions, require a unique matching recent primary publication.
    Conflicting or ambiguous dates leave the submission unresolved.
    """
    if submission.published_at or submission.hypothetical:
        return submission
    requested = str(submission.source_url).split("#", 1)[0] if submission.source_url else None
    symbols = {symbol.upper() for symbol in submission.symbols}
    dates = set()
    for item in evidence:
        if item.status != "verified" or not _primary(item) or not item.published_at:
            continue
        if set(item.symbols) != symbols and not (item.kind == "regulator" and not item.symbols):
            continue
        if requested and not any(
            str(url).split("#", 1)[0] == requested
            for url in (item.source_url, item.attachment_url) if url is not None
        ):
            continue
        if citation_entailment(item.passage, submission.text) == "entailed":
            dates.add(item.published_at)
    if not dates and requested and trusted_publisher(requested):
        # For RBI headlines a link to secondary reporting is not proof. Recover
        # only a unique recent independently retrieved primary decision.
        if any(atom.scope[:3] == ("policy-rate-change-pp", "rbi", "repo rate")
               for atom in extract_claims(submission.text)):
            recovered = recover_publication(submission.model_copy(update={"source_url": None}), evidence)
            if recovered.published_at is not None:
                return recovered.model_copy(update={"source_url": submission.source_url})
        for item in evidence:
            if (item.status == "verified" and _publisher_report(item)
                    and str(item.source_url).split("#", 1)[0] == requested
                    and set(item.symbols) == symbols and headline_matches(submission.text, item.passage)):
                dates.add(item.published_at)
    if len(dates) != 1:
        return submission
    publication = next(iter(dates))
    if not requested and not timedelta(0) <= utcnow() - publication <= _EVENT_WINDOW:
        return submission
    return submission.model_copy(update={"published_at": publication})


def _primary(item: Evidence) -> bool:
    return item.kind in _PRIMARY and _connector(item) is not None


def _scope_matches(left: Evidence, right: Evidence) -> bool:
    return (
        left.published_at is not None and right.published_at is not None
        and abs(left.published_at - right.published_at) <= _EVENT_WINDOW
        and (left.symbols == right.symbols
             or (left.kind == "regulator" and not left.symbols)
             or (right.kind == "regulator" and not right.symbols))
    )


@dataclass(frozen=True)
class _Passage:
    exact: str
    text: str
    words: tuple[str, ...]
    shingles: frozenset[tuple[str, ...]]
    atoms: tuple[Claim, ...]
    wire: str | None


def _analyze(item: Evidence) -> _Passage:
    exact = normalize_quote(item.passage)
    text = exact.casefold()
    words = tuple(re.findall(r"[\w]+(?:\.\d+)?", text))
    wire = _WIRE.search(item.title + "\n" + item.passage)
    return _Passage(
        exact, text, words,
        frozenset(zip(words, words[1:], words[2:], words[3:], strict=False)),
        extract_claims(item.passage, notice=_primary(item)),
        next((match.lower() for match in wire.groups() if match), None) if wire else None,
    )


def _same_coverage(left: _Passage, right: _Passage) -> bool:
    if left.text == right.text:
        return True
    if min(len(left.words), len(right.words)) < 12:
        return False
    # A changed number or negation is material even when most prose is copied.
    def material(words: tuple[str, ...]) -> list[str]:
        return [word for word in words if word[0].isdigit()
                or word in {"no", "not", "never", "denied", "without"}]

    if material(left.words) != material(right.words):
        return False
    return len(left.shingles & right.shingles) >= 0.8 * len(left.shingles | right.shingles)


def _same_origin(item: Evidence, passage: _Passage) -> tuple[str, ...]:
    if item.kind in {"exchange", "filing"} or _PRESS_RELEASE.search(item.title + "\n" + item.passage):
        return ("issuer", *item.symbols)
    if passage.wire:
        return ("wire", passage.wire)
    return ("publisher", item.publisher.casefold())


def _supports(candidate: _Passage, source: _Passage) -> bool:
    if len(candidate.words) < 5:
        return False
    return candidate.exact == source.exact or compare_claims(source.atoms, candidate.atoms) == "entailed"


def _base(item: Evidence) -> Evidence:
    flags = [flag for flag in item.flags if flag not in _DYNAMIC_FLAGS]
    status: Status = "unverified"
    credibility = 0.0
    if item.status == "withdrawn" or item.status == "hypothetical" and "prompt_injection" not in flags:
        status = item.status
    elif _HARD_FLAGS.intersection(flags):
        status = "quarantined"
    elif _primary(item) and _available(item):
        status = "verified"
        credibility = 0.96 if item.kind == "regulator" else 0.92
    elif _publisher_report(item) and _available(item):
        # Verifies the outlet's publication, not the ultimate truth of the report.
        status = "verified"
        credibility = 0.7
        flags.append("trusted_publisher")
    return item.model_copy(update={
        "status": status, "flags": flags, "credibility": credibility,
        "corroborates": [], "contradicts": [],
    })


def _mark(items: dict[str, Evidence], key: str, *, flag: str, **fields: object) -> None:
    item = items[key]
    items[key] = item.model_copy(update={"flags": sorted({*item.flags, flag}), **fields})


def _withdraw_revisions(items: dict[str, Evidence]) -> None:
    versions: dict[str, list[Evidence]] = defaultdict(list)
    for item in items.values():
        temporal_errors = {"future_publication", "future_retrieval", "publication_after_retrieval"}
        if ((_primary(item) or _publisher_origin(item)) and _available(item) and not temporal_errors.intersection(item.flags)
                and item.status != "hypothetical"):
            versions[item.document_id].append(item)
    for revisions in versions.values():
        current = max(revisions, key=lambda item: (item.published_at, item.retrieved_at, item.id))
        for previous in revisions:
            if previous.id != current.id and previous.status != "withdrawn":
                _mark(items, previous.id, flag="superseded_source_revision", status="withdrawn", credibility=0.0)


def _deduplicate(items: dict[str, Evidence], passages: dict[str, _Passage]) -> None:
    # Official excerpts win over secondary reports. Separate submissions so
    # an exact independently retrieved primary quote can still be verified.
    canonical: dict[tuple[bool, tuple[str, ...]], list[Evidence]] = defaultdict(list)
    hype = [
        item for item in items.values() if item.status == "quarantined"
        and "promotional_hype" in item.flags and item.source_url is not None
    ]
    for left, right in combinations(hype, 2):
        if (left.source_url.host != right.source_url.host and _scope_matches(left, right)
                and _same_coverage(passages[left.id], passages[right.id])):
            _mark(items, left.id, flag="repeated_promotional_text")
            _mark(items, right.id, flag="repeated_promotional_text")

    for item in sorted(items.values(), key=lambda item: (not _primary(item), item.retrieved_at, item.id)):
        if item.status not in {"verified", "unverified"} or not _available(item):
            continue
        group = (bool(_connector(item)), tuple(item.symbols))
        previous = next((
            source for source in canonical[group]
            if _scope_matches(item, source) and _same_coverage(passages[item.id], passages[source.id])
        ), None)
        if previous is None:
            canonical[group].append(item)
            continue
        flag = "syndicated" if previous.publisher != item.publisher else "duplicate"
        _mark(items, item.id, flag=flag, status="unverified", credibility=0.0)


def _contradictions(items: dict[str, Evidence], passages: dict[str, _Passage]) -> None:
    groups: dict[tuple[str, ...], list[tuple[Evidence, Claim]]] = defaultdict(list)
    for item in items.values():
        if item.status in {"verified", "unverified"} and _available(item) and not (
            {"syndicated", "duplicate"} & set(item.flags)
        ):
            for claim in passages[item.id].atoms:
                groups[claim.scope].append((item, claim))
    disputes: dict[str, set[str]] = defaultdict(set)
    for group in groups.values():
        for (left, left_claim), (right, right_claim) in combinations(group, 2):
            if left.id == right.id or not _scope_matches(left, right) or left_claim.value == right_claim.value:
                continue
            if right.status == "verified":
                disputes[left.id].add(right.id)
            if left.status == "verified":
                disputes[right.id].add(left.id)
    for key, conflicts in disputes.items():
        _mark(items, key, flag="conflicting_claim", status="contradicted", credibility=0.0,
              contradicts=sorted(conflicts))


def _corroborate(items: dict[str, Evidence], passages: dict[str, _Passage]) -> None:
    sources = [
        item for item in items.values()
        if _connector(item) and item.status in {"verified", "unverified"} and _available(item)
        and not {"syndicated", "duplicate"}.intersection(item.flags)
    ]
    for item in list(items.values()):
        if item.status != "unverified" or not _available(item) or {"syndicated", "duplicate"}.intersection(item.flags):
            continue
        # A submission claiming a known official record cannot relabel its date.
        # Other sources may describe the same event within the broader event window,
        # but they cannot establish a different publication day for this URL.
        if item.kind == "submission" and item.source_url is not None:
            linked = [source for source in sources if source.status == "verified" and _primary(source)
                      and source.source_url is not None
                      and (_canonical_url(source) == _canonical_url(item)
                           or (source.attachment_url and str(source.attachment_url).split("#", 1)[0]
                               == str(item.source_url).split("#", 1)[0]))
                      and source.published_at is not None]
            if not linked and _official_host(item.source_url.host or ""):
                _mark(items, item.id, flag="official_record_not_retrieved")
                continue
            if linked and all(
                source.published_at.astimezone(ZoneInfo("Asia/Kolkata")).date()
                != item.published_at.astimezone(ZoneInfo("Asia/Kolkata")).date()
                for source in linked
            ):
                _mark(items, item.id, flag="source_publication_mismatch")
                continue
        independent: dict[tuple[str, ...], str] = {}
        primary: list[str] = []
        disputed = False
        for source in sources:
            if source.id == item.id or not _scope_matches(item, source):
                continue
            if item.kind == "submission" and item.source_url and _official_host(item.source_url.host or "") and source not in linked:
                continue
            disputed |= compare_claims(passages[source.id].atoms, passages[item.id].atoms) == "contradicted"
            if not _supports(passages[item.id], passages[source.id]):
                continue
            group = _same_origin(source, passages[source.id])
            if _connector(item) and group == _same_origin(item, passages[item.id]):
                continue
            if source.status == "verified" and _primary(source):
                primary.append(source.id)
            elif source.kind == "news":
                independent.setdefault(group, source.id)

        # Exact, independently fetched headline at the asserted newsroom URL.
        # Primary contradiction/confirmation always takes precedence; allegations
        # and regulator policy changes cannot be established by a single outlet.
        if (item.kind == "submission" and item.source_url and not primary and not disputed
                and not _ALLEGATION.search(passages[item.id].text)
                and not any(atom.scope[:2] == ("policy-rate-change-pp", "rbi")
                            for atom in passages[item.id].atoms)):
            article = next((source for source in sources if source.status == "verified"
                            and _publisher_report(source) and _canonical_url(source) == _canonical_url(item)
                            and source.symbols == item.symbols
                            and source.published_at.astimezone(ZoneInfo("Asia/Kolkata")).date()
                            == item.published_at.astimezone(ZoneInfo("Asia/Kolkata")).date()
                            and headline_matches(item.passage, source.passage)), None)
            if article is not None:
                _mark(items, item.id, flag="corroborated", status="verified", credibility=0.7,
                      corroborates=[article.id], title="Corroborated by trusted publisher",
                      retrieval_url=article.retrieval_url or article.source_url)
                _mark(items, item.id, flag="trusted_publisher")
                continue

        # Two matching publisher reports cite each other so either withdrawal
        # can invalidate the claim. A primary match can stand on its own.
        minimum_sources = 1 if item.kind == "news" else 2
        # An allegation of misconduct requires an independently retrieved primary source.
        # Corroboration preserves the distinction between an allegation and a finding.
        needs_primary = bool(_ALLEGATION.search(passages[item.id].text))
        if primary or (not needs_primary and not disputed and len(independent) >= minimum_sources):
            dependencies = sorted(primary or independent.values())
            fields: dict[str, object] = {}
            if item.kind == "submission":
                fields["title"] = "Corroborated submission"
                if primary:
                    original = items[dependencies[0]]
                    fields["retrieval_url"] = original.retrieval_url or original.source_url
            elif item.kind == "news":
                fields["title"] = "Corroborated news excerpt"
            _mark(items, item.id, flag="corroborated", status="verified",
                  credibility=0.81 if primary else 0.72, corroborates=dependencies, **fields)
        else:
            _mark(items, item.id, flag="insufficient_corroboration")


def assess(documents: list[Document], prior: list[Evidence]) -> EvidenceBatch:
    """Return evidence from this input and revisions to existing audit records.

    Prior evidence comes from the server's store. Serialized user documents are
    never trusted as connector attestations.
    """
    previous = {item.id: item for item in prior}
    items = {item.id: _base(item) for item in previous.values()}
    incoming: dict[str, None] = {}
    for document in documents:
        item = _create(document)
        incoming[item.id] = None
        items.setdefault(item.id, _base(item))
    passages = {item.id: _analyze(item) for item in items.values()}
    _withdraw_revisions(items)
    _deduplicate(items, passages)
    _contradictions(items, passages)
    _corroborate(items, passages)
    evidence = [items[item_id] for item_id in incoming]
    warnings = []
    if withheld := sum(item.status in {"unverified", "quarantined", "contradicted"} for item in evidence):
        warnings.append(f"{withheld} evidence item(s) withheld from verified research")
    return EvidenceBatch(
        evidence=evidence,
        changed=[item for item in items.values() if item.id in previous and previous[item.id] != item],
        warnings=warnings,
    )
