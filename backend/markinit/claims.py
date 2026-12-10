"""Closed, source-preserving semantic forms for financial evidence."""

import re
import unicodedata
from calendar import monthrange
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import lru_cache
from typing import Literal

from .universe import COMPANIES

Verdict = Literal["entailed", "contradicted", "insufficient"]


@dataclass(frozen=True)
class Claim:
    scope: tuple[str, ...]
    value: Decimal | bool
    quote: str
    start: int
    end: int


_ISSUER = r"(?P<subject>[a-z][\w& .’'-]{1,100}?)"
_METRIC = r"(?P<metric>revenue(?: from operations)?|turnover|sales|net profit(?: after tax)?|net income|profit after tax|pat|ebitda)"
_BASIS = r"(?P<basis>consolidated|standalone)"
_STATISTIC = rf"{_BASIS} {_METRIC}"
_DAY = r"(?:20\d\d-\d{2}-\d{2}|\d{1,2}(?:st|nd|rd|th)? [a-z]{3,9} 20\d\d|[a-z]{3,9} \d{1,2},? 20\d\d)"
_FISCAL = r"(?:fy[- ]?|fiscal year |financial year )\s*(?:20\d\d|\d\d)(?:[-–](?:20)?\d\d)?"
_PERIOD = (rf"(?P<period>q[1-4](?: of)? {_FISCAL}|(?:the )?(?:first|second|third|fourth) quarter of {_FISCAL}|"
           rf"{_FISCAL}|(?:the )?(?:(?:financial )?year|quarter|three months) end(?:ed|ing) {_DAY})")
_NUMBER = r"(?P<number>[+-]?(?:\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})*,\d{3}|\d+)(?:\.\d+)?)"
_SCALE = r"(?P<unit>crores?|lakhs?|millions?|billions?|thousands?)"
_INR = rf"(?P<amount>(?:(?:inr|rs\.?|₹)\s*)?{_NUMBER}(?:\s*{_SCALE})?(?:\s+(?:indian )?rupees)?)"
_METRICS = tuple(re.compile(pattern) for pattern in (
    rf"{_ISSUER}(?:['’]s)? (?:(?:reported|announced|posted) )?{_STATISTIC} (?:for|in) {_PERIOD} (?:was|stood at|of|at|came in at) {_INR}",
    rf"{_ISSUER} (?:reported|recorded|posted|announced|earned) {_STATISTIC} (?:of|at) {_INR} (?:for|in|during) {_PERIOD}",
    rf"{_ISSUER}(?:['’]s)? {_STATISTIC} (?:was|stood at|came in at) {_INR} (?:for|in|during) {_PERIOD}",
    rf"{_INR} in {_STATISTIC} (?:for|in) {_PERIOD} was (?:reported|recorded|posted) by {_ISSUER}",
    rf"{_INR} in {_BASIS} {_PERIOD} {_METRIC} was (?:reported|recorded|posted) by {_ISSUER}",
    rf"for {_PERIOD}, {_ISSUER} (?:reported|recorded|posted) {_STATISTIC} (?:of|at) {_INR}",
    rf"{_ISSUER} (?:reported|posted|recorded) {_METRIC} of {_INR} on a {_BASIS} basis (?:for|during) {_PERIOD}",
    rf"{_ISSUER} (?:reported|posted|recorded) {_INR} (?:in|of) {_STATISTIC} (?:for|during) {_PERIOD}",
    rf"for {_PERIOD}, {_ISSUER}(?:['’]s)? {_STATISTIC} (?:was|stood at|came in at) {_INR}",
    rf"{_ISSUER}(?:['’]s|:)? {_PERIOD} {_STATISTIC} (?:was|stood at|came in at|of|at) {_INR}",
    rf"{_ISSUER}(?:['’]s|:)? {_STATISTIC} (?:of|at) {_INR} (?:for|in|during) {_PERIOD}",
    rf"{_ISSUER} (?:reports|posts|records|announces) {_STATISTIC} (?:of|at) {_INR} (?:for|in|during) {_PERIOD}",
))
_MOVE = r"(?P<direction>rose|grew|increased|expanded|climbed|surged|jumped|up|declined|fell|decreased|dropped|slipped|down)"
_CHANGE = r"(?P<changeunit>%|per cent|percent|percentage points|basis points|bps)"
_BASELINE = r"(?P<comparison>year[- ]on[- ]year|quarter[- ]on[- ]quarter|yoy|qoq)"
_DIRECTIONS = tuple(re.compile(p) for p in (
    rf"{_ISSUER}(?:['’]s)? {_STATISTIC} {_MOVE} by {_NUMBER}\s*{_CHANGE} {_BASELINE} (?:in|for) {_PERIOD}",
    rf"{_ISSUER}(?:['’]s)? {_STATISTIC} (?:in|for) {_PERIOD} {_MOVE} by {_NUMBER}\s*{_CHANGE} {_BASELINE}",
    rf"{_ISSUER}(?:['’]s)? {_STATISTIC} {_MOVE} {_NUMBER}\s*{_CHANGE} {_BASELINE} (?:in|for) {_PERIOD}",
    rf"{_ISSUER}(?:['’]s|:)? {_STATISTIC} (?:was )?{_MOVE} (?:by )?{_NUMBER}\s*{_CHANGE} {_BASELINE} (?:in|for|during) {_PERIOD}",
    rf"{_ISSUER}(?:['’]s|:)? {_PERIOD} {_STATISTIC} (?:was )?{_MOVE} (?:by )?{_NUMBER}\s*{_CHANGE} {_BASELINE}",
    rf"for {_PERIOD}, {_ISSUER}(?:['’]s)? {_STATISTIC} (?:was )?{_MOVE} (?:by )?{_NUMBER}\s*{_CHANGE} {_BASELINE}",
    rf"{_ISSUER}(?:['’]s|:)? {_STATISTIC} (?:was )?{_MOVE} (?:by )?{_NUMBER}\s*{_CHANGE} (?:in|for|during) {_PERIOD},? {_BASELINE}",
))
_DISCLOSURE = re.compile(
    rf"{_ISSUER} (?:has )?(?:(?:informed|notified|advised) (?:the )?exchange (?:about|of|regarding|on)|"
    r"(?:filed|submitted) (?:an? )?exchange (?:notice|disclosure) (?:about|on|regarding|concerning)) "
    r"(?P<object>[^\r\n!?;]{3,300})", re.IGNORECASE,
)
_CONFIRMATION = re.compile(
    rf"{_ISSUER} (?P<verb>confirmed|denied) that (?P<object>[\w][\w .,&%'₹()/\-]{{2,300}})", re.IGNORECASE,
)
_BOARD = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    rf"{_ISSUER}(?:['’]s)? board(?: of directors)? (?:has )?(?P<action>approved|rejected|recommended) (?P<subject_matter>[^.!?;]{{3,240}})",
    rf"(?:the )?board(?: of directors)? of {_ISSUER} (?:has )?(?P<action>approved|rejected|recommended) (?P<subject_matter>[^.!?;]{{3,240}})",
))
_DIVIDEND = re.compile(
    rf"{_ISSUER}(?:['’]s (?:board(?: of directors)?))? (?:has )?(?P<action>recommended|declared) "
    rf"(?:a |an )?(?P<class>final|interim) dividend of {_INR} (?:per|for each) (?:equity )?share "
    rf"(?:for|in) {_PERIOD}(?:,? (?P<condition>subject to (?:the )?(?:approval of (?:the )?shareholders|"
    r"shareholder approval|approval at the annual general meeting)))?",
)
_EVENT = re.compile(
    rf"{_ISSUER} (?:has )?(?P<negation>did not )?"
    r"(?P<verb>approved|authorized|authorised|approve|authorize|authorise|rejected|reject|"
    r"signed|executed|sign|execute|opened|open|commissioned|commission|completed|complete|"
    r"acquired|acquire|launched|launch|appointed|appoint|declared|declare|suspended|suspend|"
    r"resumed|resume|terminated|terminate) (?P<object>[\w][\w .,&%'₹()/\-]{2,300})",
    re.IGNORECASE,
)
_POLICY = re.compile(
    rf"(?P<bank>rbi|(?:the )?reserve bank of india|(?:the )?rbi monetary policy committee) "
    r"(?P<action>kept|held|retained|maintained|left|raised|increased|cut|reduced|lowered) "
    r"(?:the )?(?P<rate>policy repo rate|repo rate|reverse repo rate|standing deposit facility rate|"
    rf"marginal standing facility rate|cash reserve ratio)(?: unchanged)? (?:at|to) {_NUMBER}\s*(?:%|percent|per cent)"
    rf"(?: on (?P<day>{_DAY}))?",
)
# Distinguish a change in the rate from its resulting absolute level.
_POLICY_DELTA = re.compile(
    rf"(?P<bank>rbi|(?:the )?reserve bank of india|(?:the )?rbi monetary policy committee) "
    r"(?P<action>raised|raises|increased|increases|hiked|hikes|cut|cuts|reduced|reduces|lowered|lowers) "
    r"(?:the )?(?P<rate>policy repo rate|repo rate|reverse repo rate|standing deposit facility rate|"
    rf"marginal standing facility rate|cash reserve ratio) by {_NUMBER}\s*"
    rf"(?P<unit>basis points?|bps|percentage points?)(?: on (?P<day>{_DAY}))?",
)
# Closed form used for the RBI's resolution sentence. Capture both the signed
# change and the new level. A valid citation may entail either projection.
_RBI_MOVE = (
    r"the (?:monetary policy committee \(mpc\)|mpc) (?:voted(?: unanimously)?|decided) to (?P<action>increase|raise|reduce|cut) the (?:policy )?repo rate"
    r"(?: under the liquidity adjustment facility \(laf\))? by (?P<delta>\d{1,3}(?:\.\d+)?) "
    r"(?:bps|basis points)(?: \(bps\))? to (?P<level>\d{1,2}(?:\.\d+)?)\s*(?:per cent|percent|%)"
    r"(?:,? with immediate effect)?"
)
_RBI_HOLD = re.compile(
    rf"the (?:monetary policy committee \(mpc\)|mpc) (?:decided|voted(?: unanimously)?) to keep the "
    rf"(?:policy repo rate|repo rate)(?: under the liquidity adjustment facility \(laf\))? unchanged at "
    rf"{_NUMBER}\s*(?:%|percent|per cent)",
)
# Bounded news headline grammar. Preserve both the signed change and new level.
_RBI_HEADLINE = re.compile(
    r"(?:the )?(?:rbi|reserve bank of india)(?:['’]s)?(?: (?:mpc|monetary policy committee))? "
    r"(?P<action>hikes|hiked|raises|raised|increases|increased|cuts|cut|reduces|reduced|lowers|lowered) "
    r"(?:the )?(?:key )?(?:policy )?(?:repo rate|repo|policy rate|benchmark (?:repo |lending )?rate|key rate|interest rates?) "
    r"(?:by )?(?P<delta>\d{1,3}(?:\.\d+)?)\s*(?P<unit>bps|basis points?|bp|percentage points?|pp)"
    r"(?:(?:,| and)? (?:to|takes it to|raises it to|cuts it to|lowers it to) "
    r"(?P<level>\d{1,2}(?:\.\d+)?)\s*(?:per cent|percent|%))?",
    re.IGNORECASE,
)
_ATTRIBUTION = re.compile(
    r"^\s*\((?:reuters|pti|ani|ians|bloomberg)\)\s*[-–—:]?\s*"
    r"|\s*(?:[-–—|:]\s*|\()(?:reuters|pti|ani|ians|bloomberg|the economic times|economic times|et markets|"
    r"livemint|mint|business standard|moneycontrol|cnbc-tv18|cnbc tv18|the hindu businessline|"
    r"hindu businessline|financial express|ndtv profit|the hindu|times of india)\)?\s*$",
    re.IGNORECASE,
)


def strip_attribution(value: str) -> str:
    previous = None
    while previous != value:
        previous, value = value, _ATTRIBUTION.sub("", value).strip()
    return value


RBI_DECISION_SENTENCE = re.compile(r"\b" + _RBI_MOVE + r"\.", re.IGNORECASE)
_DATES = re.compile(rf"\b{_DAY}\b", re.IGNORECASE)
_SPLIT = re.compile(r"(?<!\bRs\.)(?<!\bLtd\.)(?<=[.!?])\s+(?=[A-Za-z\d₹])|(?<=[;:])\s*\n|(?<=;)\s+",
                    re.IGNORECASE)
_NOTICE_PHRASES = frozenset({
    "financial results", "press release", "exchange filing", "for immediate release",
    "please take the above on record", "this is for your information and records",
})


def _notice_phrase(text: str) -> bool:
    return normalize_quote(text).removesuffix(":").casefold() in _NOTICE_PHRASES
_SCALE_VALUES = {None: 1, "lakh": 100_000, "crore": 10_000_000,
                 "thousand": 1_000, "million": 1_000_000, "billion": 1_000_000_000}
_MONTHS = {name: index for index, name in enumerate(
    ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"), 1
)}
_NOUNS = {"net income": "net profit", "net profit after tax": "net profit", "profit after tax": "net profit", "pat": "net profit"}
_VERBS = {
    written: canonical
    for canonical, forms in {
        "approve": ("approve", "approved", "authorized", "authorised", "authorize", "authorise"),
        "reject": ("reject", "rejected"),
        "sign": ("signed", "sign", "executed", "execute"),
        "open": ("opened", "open"),
        "commission": ("commissioned", "commission"),
        "complete": ("completed", "complete"),
        "acquire": ("acquired", "acquire"),
        "launch": ("launched", "launch"),
        "appoint": ("appointed", "appoint"),
        "declare": ("declared", "declare"),
        "suspend": ("suspended", "suspend"),
        "resume": ("resumed", "resume"),
        "terminate": ("terminated", "terminate"),
    }.items()
    for written in forms
}


def normalize_quote(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).split()).removesuffix(".")


def _issuer(value: str) -> str:
    plain = value.casefold().removesuffix("'s").removesuffix("’s")
    normalized = re.sub(r" (?:limited|ltd\.?)$", "", plain)
    aliases = {"reliance": "RELIANCE", "airtel": "BHARTIARTL", "bharti airtel": "BHARTIARTL"}
    company = COMPANIES.get(aliases.get(normalized, normalized.upper()))
    return company.name.casefold() if company else normalized


def _date(value: str) -> str | None:
    value = value.lower().replace(",", "")
    try:
        if "-" in value:
            return date.fromisoformat(value).isoformat()
        fields = value.split()
        if len(fields) != 3:
            return None
        if fields[0].isdigit() or fields[0][0].isdigit():
            number, month, year = fields
        else:
            month, number, year = fields
        day = int(re.sub(r"(?:st|nd|rd|th)$", "", number))
        month_id = next((i for name, i in _MONTHS.items() if name == month or name[:3] == month), None)
        return date(int(year), month_id, day).isoformat() if month_id else None
    except ValueError:
        return None


_MARCH_YEAR_END = frozenset({"tata consultancy services", "infosys", "reliance industries", "bharti airtel"})


def _period(value: str, issuer: str) -> str | None:
    value = value.removeprefix("the ")
    if fiscal := re.search(_FISCAL, value):
        year = re.search(r"\d.*", fiscal.group()).group()
        pieces = re.split("[-–]", year)
        first = int(pieces[0]) + (2000 if len(pieces[0]) == 2 else 0)
        if len(pieces) == 2:
            final = int(pieces[1]) + (2000 if len(pieces[1]) == 2 else 0)
            if final != first + 1:
                return None
        else:
            final = first
        value = value[:fiscal.start()] + f"fy{final}"
    value = value.replace(" of fy", " fy")
    for index, word in enumerate(("first", "second", "third", "fourth"), 1):
        value = value.replace(f"{word} quarter fy", f"q{index} fy")
    if match := _DATES.search(value):
        normalized = _date(match.group())
        if not normalized:
            return None
        ending = date.fromisoformat(normalized)
        period_type = "year" if "year" in value else "quarter"
        if issuer in _MARCH_YEAR_END and ending.day == monthrange(ending.year, ending.month)[1]:
            if period_type == "year" and ending.month == 3:
                return f"fy{ending.year}"
            if period_type == "quarter" and ending.month in {3, 6, 9, 12}:
                return f"q{(ending.month // 3 - 2) % 4 + 1} fy{ending.year + (ending.month != 3)}"
        return f"{period_type} ended {normalized}"
    return value


def _object(value: str) -> str:
    # Preserve case for measured objects. For example, mW and MW must differ.
    with_dates = _DATES.sub(lambda match: _date(match.group()) or match.group(), value)
    return with_dates if any(char.isdigit() for char in with_dates) else with_dates.casefold()


def _decimal(value: str) -> Decimal | None:
    number = value.replace(",", "")
    return Decimal(number) if len(number) <= 20 else None


def _rupees(fields: dict) -> Decimal | None:
    if not re.search(r"^(?:inr|rs\.?\s*\d|₹)|rupees$", fields["amount"]):
        return None
    amount, unit = _decimal(fields["number"]), fields["unit"]
    return amount * _SCALE_VALUES[unit.removesuffix("s") if unit else None] if amount is not None else None


def _parse_policy(text: str) -> tuple[tuple[str, ...], Decimal] | None:
    if unchanged := _RBI_HOLD.fullmatch(text):
        amount = _decimal(unchanged["number"])
        if amount is not None and amount >= 0:
            return (("policy-rate", "rbi", "repo rate", "retained", ""), amount)
    if movement := _POLICY_DELTA.fullmatch(text):
        p = movement.groupdict()
        amount = _decimal(p["number"])
        day = _date(p["day"]) if p["day"] else ""
        if amount is None or amount < 0 or day is None:
            return None
        if p["unit"].startswith("basis") or p["unit"] == "bps":
            amount /= 100
        if p["action"] in {"cut", "cuts", "reduced", "reduces", "lowered", "lowers"}:
            amount = -amount
        return (("policy-rate-change-pp", "rbi", p["rate"].removeprefix("policy "), day), amount)
    if policy := _POLICY.fullmatch(text):
        p = policy.groupdict()
        amount, day = _decimal(p["number"]), _date(p["day"]) if p["day"] else ""
        if amount is None or amount < 0 or day is None:
            return None
        verb = p["action"]
        action = "retained" if verb in {"kept", "held", "retained", "maintained", "left"} else (
            "raised" if verb in {"raised", "increased"} else "cut"
        )
        return (("policy-rate", "rbi", p["rate"].removeprefix("policy "), action, day), amount)
    return None


def _parse(text: str) -> tuple[tuple[str, ...], Decimal | bool] | None:
    lower = text.casefold()
    for pattern in _METRICS:
        if metric := pattern.fullmatch(lower):
            p = metric.groupdict()
            if not re.search(r"^(?:inr|rs\.?\s*\d|₹)|\brupees$", p["amount"]):
                return None
            issuer = _issuer(p["subject"])
            amount, period = _decimal(p["number"]), _period(p["period"], issuer)
            if amount is None or period is None:
                return None
            return (("level", _issuer(p["subject"]), p["basis"], _NOUNS.get(p["metric"], p["metric"]), period),
                    amount * _SCALE_VALUES[p["unit"].removesuffix("s") if p["unit"] else None])
    for pattern in _DIRECTIONS:
        if change := pattern.fullmatch(lower):
            p = change.groupdict()
            issuer = _issuer(p["subject"])
            amount, period = _decimal(p["number"]), _period(p["period"], issuer)
            if amount is None or amount < 0 or period is None:
                return None
            unit = p["changeunit"]
            if unit in {"basis points", "bps"}:
                amount, unit = amount / 100, "percentage points"
            if unit != "percentage points":
                unit = "percent"
            comparison = p["comparison"]
            comparison = "yoy" if comparison.startswith("year") or comparison == "yoy" else "qoq"
            if p["direction"] in {"declined", "fell", "decreased", "dropped", "slipped", "down"}:
                amount = -amount
            return (("change", issuer, p["basis"], _NOUNS.get(p["metric"], p["metric"]), period,
                     comparison, unit), amount)
    if policy := _parse_policy(lower):
        return policy
    if dividend := _DIVIDEND.fullmatch(lower):
        p = dividend.groupdict()
        issuer = _issuer(p["subject"])
        amount, period = _rupees(p), _period(p["period"], issuer)
        if amount is None or amount <= 0 or period is None or p["unit"]:
            return None
        condition = p["condition"] or ""
        if condition and "annual general meeting" not in condition:
            condition = "subject to shareholder approval"
        return (("dividend-inr-per-share", issuer, p["action"], p["class"], period, condition), amount)
    for pattern in _BOARD:
        if board := pattern.fullmatch(text):
            action = board["action"].lower()
            scope = "board-recommendation" if action == "recommended" else "board-approval"
            return ((scope, _issuer(board["subject"]), _object(board["subject_matter"])), action != "rejected")
    if found := _DISCLOSURE.fullmatch(text):
        raw = found["object"].strip()
        if (raw[0], raw[-1]) in {("'", "'"), ('"', '"'), ("‘", "’"), ("“", "”")}:
            raw = raw[1:-1].strip()
        if not raw:
            return None
        obj = _object(raw)
        if obj in {"action(s) taken or orders passed", "actions taken or orders passed", "actions or orders"}:
            obj = "actions taken or orders passed"
        return (("disclosed-to-exchange", _issuer(found["subject"]), obj), True)
    if found := _CONFIRMATION.fullmatch(text):
        return (("confirmed", _issuer(found["subject"]), _object(found["object"])), found["verb"].casefold() == "confirmed")
    if found := _EVENT.fullmatch(text):
        verb = found["verb"].casefold()
        if verb in {"execute", "executed"} and not re.search(
            r"\b(?:agreement|contract|memorandum)\b", found["object"], re.IGNORECASE
        ):
            return None
        # A conditional event must retain its conditions verbatim in the object.
        return ((_VERBS[verb], _issuer(found["subject"]), _object(found["object"])),
                found["negation"] is None)
    return None


@lru_cache(maxsize=512)
def extract_claims(value: str, *, notice: bool = False) -> tuple[Claim, ...]:
    """Parse a passage only if every clause is covered by a closed form.

    Keep exact character spans. An unknown adjacent sentence can carry a
    qualification, so partial parsing stays outside the corroboration path.
    """
    boundaries = {(match.start(), match.end()) for match in _SPLIT.finditer(value)}
    if notice:
        # A line may introduce a known notice heading. Unknown lines, even
        # after a valid claim, can change its meaning and force abstention.
        for match in re.finditer(r"\r?\n+", value):
            before = value[:match.start()].rsplit("\n", 1)[-1]
            after = value[match.end():].split("\n", 1)[0]
            if (_notice_phrase(before) or _notice_phrase(after)
                    or (_parse(normalize_quote(before)) is not None and _parse(normalize_quote(after)) is not None)):
                boundaries.add((match.start(), match.end()))
    start = 0
    claims = []
    for end, following in [*sorted(boundaries), (len(value), len(value))]:
        if end < start:
            start = max(start, following)
            continue
        quote = value[start:end].strip().removesuffix(";")
        offset = value.find(quote, start, end)
        start = following
        normalized = normalize_quote(quote)
        if notice and (not normalized or _notice_phrase(normalized)):
            continue
        if headline := _RBI_HEADLINE.fullmatch(strip_attribution(normalized)):
            rising = headline["action"].casefold().startswith(("hike", "raise", "increase"))
            delta = Decimal(headline["delta"])
            if headline["unit"].casefold().startswith("b"):
                delta /= 100
            if not 0 < delta <= 10:
                return ()
            claims.append(Claim(("policy-rate-change-pp", "rbi", "repo rate", ""), delta if rising else -delta,
                                quote, offset, offset + len(quote)))
            if headline["level"]:
                claims.append(Claim(("policy-rate", "rbi", "repo rate", "raised" if rising else "cut", ""),
                                    Decimal(headline["level"]), quote, offset, offset + len(quote)))
            continue
        if decision := re.fullmatch(_RBI_MOVE, normalized, re.IGNORECASE):
            rising = decision["action"].casefold() in {"increase", "raise"}
            move = Decimal(decision["delta"]) / (100 if rising else -100)
            claims.extend((
                Claim(("policy-rate-change-pp", "rbi", "repo rate", ""), move, quote, offset, offset + len(quote)),
                Claim(("policy-rate", "rbi", "repo rate", "raised" if rising else "cut", ""),
                      Decimal(decision["level"]), quote, offset, offset + len(quote)),
            ))
            continue
        parsed = _parse(normalized) if quote else None
        if parsed is None:
            return ()
        scope, observation = parsed
        claims.append(Claim(scope, observation, quote, offset, offset + len(quote)))
    return tuple(claims)


def compare_claims(source: tuple[Claim, ...], candidate: tuple[Claim, ...]) -> Verdict:
    if not (source and candidate):
        return "insufficient"
    source_values = {}
    for item in source:
        source_values.setdefault(item.scope, set()).add(item.value)
    offered = [source_values.get(item.scope, set()) for item in candidate]
    if any(values and values != {item.value} for item, values in zip(candidate, offered, strict=True)):
        return "contradicted"
    if all(offered):
        return "entailed"
    return "insufficient"


def citation_entailment(passage: str, statement: str) -> Verdict:
    source, candidate = normalize_quote(passage), normalize_quote(statement)
    if source and source == candidate:
        return "entailed"
    return compare_claims(extract_claims(passage, notice=True), extract_claims(statement))
