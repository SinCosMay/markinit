from datetime import timedelta

import pytest
from markinit.claims import citation_entailment, extract_claims
from markinit.compact_debate import fact_registry
from markinit.connectors import _attest
from markinit.contracts import Document, utcnow
from markinit.evidence import assess
from markinit.universe import COMPANIES

MONEY = "Tata Consultancy Services Limited reported consolidated net profit of Rs. 12.50 crore for Q2 FY2026–27."
STATEMENT = "TCS consolidated net profit for Q2 of FY2027 was INR 125000000."
BOARD = "The Board of Directors of Tata Consultancy Services Limited approved construction of a testing centre."
BOARD_STATEMENT = "TCS's board approved construction of a testing centre."


@pytest.mark.parametrize(("source", "claim", "expected"), [
    (MONEY, STATEMENT, "entailed"),
    ("Financial results:\n" + MONEY + "\nPlease take the above on record.", STATEMENT, "entailed"),
    ("Press release\n" + MONEY + "\nThis is for your information and records.", STATEMENT, "entailed"),
    (BOARD, BOARD_STATEMENT, "entailed"),
    (BOARD.replace("approved", "rejected"), BOARD_STATEMENT, "contradicted"),
    (BOARD.replace("approved", "recommended"), BOARD_STATEMENT, "insufficient"),
    (BOARD + " Work is conditional on court approval.", BOARD_STATEMENT, "insufficient"),
    (BOARD, "TCS completed construction of a testing centre.", "insufficient"),
    ("TCS denied that the subsidiary concealed losses.", "Tata Consultancy Services confirmed that the subsidiary concealed losses.",
     "contradicted"),
    ("TCS confirmed that the subsidiary disclosed losses.", "TCS disclosed losses.", "insufficient"),
    (MONEY, STATEMENT.replace("consolidated", "standalone"), "insufficient"),
    (MONEY, STATEMENT.replace("FY2027", "FY2028"), "insufficient"),
    (MONEY, STATEMENT.replace("TCS", "Infosys"), "insufficient"),
    (MONEY, STATEMENT.replace("125000000", "125000001"), "contradicted"),
    (MONEY.replace("FY2026–27", "FY2026–28"), STATEMENT, "insufficient"),
    (MONEY + " The first figure above is provisional.", STATEMENT, "insufficient"),
    (MONEY + " The next sentence supersedes these numbers.", STATEMENT, "insufficient"),
    (MONEY, STATEMENT + " The issuer concealed fraud.", "insufficient"),
    (MONEY.replace("Rs. 12.50", "USD 12.50"), STATEMENT, "insufficient"),
])
def test_scope_preserving_entailment(source, claim, expected):
    assert citation_entailment(source, claim) == expected


def test_notice_recovers_complete_atomic_claim_with_unchanged_connector_boundary():
    published = utcnow() - timedelta(hours=2)
    url = "https://www.nseindia.com/test/filing.pdf"
    text = "Financial results:\n" + MONEY + "\nPlease take the above on record."
    fields = {
        "source_url": url, "title": "Financial disclosure", "text": text,
        "kind": "filing", "published_at": published, "symbols": ["TCS"],
    }
    submitted = Document(title="Submitted claim", text=STATEMENT, published_at=published, source_url=url, symbols=["TCS"])
    official = _attest("nse", publisher="NSE", **fields)
    genuine, accepted = assess([official, submitted], []).evidence
    assert accepted.status == "verified" and accepted.corroborates == [genuine.id]
    atom, = extract_claims(genuine.passage, notice=True)
    assert genuine.passage[atom.start:atom.end] == atom.quote == MONEY
    cards = fact_registry(COMPANIES["TCS"], [genuine, accepted], structured_only=True)
    assert [card.text for card in cards.values()] == [MONEY]
    assert all(card.evidence.id == genuine.id for card in cards.values())
    _, fake = assess([Document(**fields, origin="connector"), submitted], []).evidence
    assert fake.status == "unverified"
    malformed = _attest("nse", publisher="NSE", **(fields | {"text": text + "\nUnparsed directions may be present."}))
    bad, held = assess([malformed, submitted], []).evidence
    assert held.status == "unverified"
    assert not fact_registry(COMPANIES["TCS"], [bad], structured_only=True)
