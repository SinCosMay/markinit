"""Rejudge a complete compact analyst panel using its stored audit."""

from dataclasses import replace
from hashlib import sha256
from json import dumps

from pydantic import Field

from .compact_debate import (
    _PROMPT,
    _ROLES,
    _STANCES,
    CompactChallenge,
    CompactJudgment,
    CompactOpening,
    Stance,
    _compact_output_cap,
    _CompactPanel,
    _validate_reply,
    fact_registry,
)
from .contracts import CompanyResearch, Debate, Evidence, RunEvent
from .debate import _Reply, _stance
from .inference_budget import InferenceBudget
from .provider import (
    MODEL_RESPONSE_INCOMPLETE,
    MODEL_RESPONSE_TRUNCATED,
    ProviderConfig,
    StructuredProvider,
)


class RecoveryJudgment(_Reply):
    view: Stance
    english: str = Field(min_length=1, max_length=120)
    facts: list[str] = Field(max_length=3)


_RECOVERY_HINDI = {
    "up": "निर्णायक का आकलन संभावित सकारात्मक प्रभाव की ओर झुकता है।",
    "neutral": "निर्णायक ने प्रभाव को अनिश्चित माना।",
    "down": "निर्णायक का आकलन संभावित नकारात्मक प्रभाव की ओर झुकता है।",
}


class RecoveryRejected(ValueError):
    """The original run or the current inputs do not support judge-only recovery."""


def _matches_input(panel, event, ids, data):
    return event.inference.input_sha256 == sha256(
        dumps(panel.inputs(data, ids), ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def restore_panel(panel: _CompactPanel, archive: CompanyResearch, events: list[RunEvent]):
    arguments = [event for event in events if event.argument]
    if (
        archive.debate.thesis.mode != "mixed"
        or [event.argument for event in arguments] != archive.debate.arguments
        or not arguments
        or any(event.archived_from or (event.inference and not event.argument) for event in events)
    ):
        raise RecoveryRejected("The original panel and its audit do not match.")

    def next_stage(stage, role):
        event = next(stages, None)
        if event is None or (event.stage, event.actor, event.argument.role) != (stage, role, role):
            raise RecoveryRejected("The original panel stages are missing or out of order.")
        return event

    def require_live(event, ids, data):
        trace = event.inference
        if not (event.state == "complete" and trace and trace.source == "live" and trace.attempted
                and not trace.failure and trace.provider and trace.model and (trace.request_id or trace.response_id)
                and _matches_input(panel, event, ids, data)):
            raise RecoveryRejected("An original analyst request does not match the verified inputs.")

    def read(argument, prefix, round_number, ids, **links):
        text = argument.analysis.removeprefix(prefix)
        if text == argument.analysis:
            raise RecoveryRejected("An archived analyst argument has no validated model text.")
        reply = CompactOpening(
            text=text, view=views[argument.stance],
            facts=[fact_keys.get((claim.evidence_id, claim.quote), "") for claim in argument.claims],
        )
        _validate_reply(reply, ids)
        if argument != panel.create(argument.role, round_number, argument.stance, argument.analysis, reply.facts, **links):
            raise RecoveryRejected("An archived analyst argument does not match its fact references.")
        return reply

    stages = iter(arguments)
    revisions = {event.seq for event in arguments if event.stage == "revision"}
    views = {stance: view for view, stance in _STANCES.items()}
    fact_keys = {(card.evidence.id, card.text): key for key, card in panel.registry.items()}
    quant_event = next_stage("forecast", "quant")
    quant = quant_event.argument
    if quant_event.inference or quant != panel.create(
        "quant", 1, _stance(panel.forecast.probability), panel.statistic_en, (),
    ):
        raise RecoveryRejected("The archived statistical context does not match.")
    openings = {}
    for role in _ROLES:
        event = next_stage("analysis", role)
        ids = panel.opening_ids(role)
        require_live(event, ids, {})
        openings[role] = (read(event.argument, "Unverified model interpretation: ", 1, ids), event.argument)

    finalists = []
    for role, peer in zip(_ROLES, (*_ROLES[1:], _ROLES[0]), strict=True):
        event = next_stage("challenge", role)
        own, original = openings[role]
        opposite, target = openings[peer]
        ids, context = panel.rebuttal_context(own, opposite)
        require_live(event, ids, context)
        if event.argument.stance != original.stance:
            raise RecoveryRejected("An archived challenge does not match its opening.")
        objection = read(event.argument, "Unverified model objection: ", 2, ids, challenges=[target.id])
        frame, finalist = own, original
        # A revision without inference belongs to its preceding challenge response.
        if event.seq + 1 in revisions:
            revision = next_stage("revision", role)
            if revision.state != "complete" or revision.inference:
                raise RecoveryRejected("An archived revision does not belong to its challenge.")
            frame = read(revision.argument, "Unverified model revision: ", 3, ids, revises=original.id)
            finalist = revision.argument
        finalists.append((frame, finalist, CompactChallenge(text=objection.text, facts=objection.facts, change=None)))

    judge = next_stage("judge", "judge")
    trace = judge.inference
    ids, data = panel.judgment_context(finalists)
    if trace and not _matches_input(panel, judge, ids, data):
        ids, data = panel.judgment_context(finalists, compact=True)
    if trace and not _matches_input(panel, judge, ids, data):
        ids, data = panel.judgment_context(finalists, include_forecast=True)
    if (
        next(stages, None) is not None or judge.state != "degraded" or not trace
        or trace.source != "fallback" or not trace.attempted
        or trace.failure not in {MODEL_RESPONSE_INCOMPLETE, MODEL_RESPONSE_TRUNCATED}
        or not _matches_input(panel, judge, ids, data)
    ):
        raise RecoveryRejected("The original judge did not fail on these exact inputs.")
    return arguments[:-1], quant, finalists, ids, data


async def recover_judgment(
    archive: CompanyResearch, events: list[RunEvent], evidence: list[Evidence],
    config: ProviderConfig, budget: InferenceBudget, emit, *, provider_factory=StructuredProvider,
) -> Debate:
    registry = fact_registry(archive.company, evidence, structured_only=True)
    if not registry:
        raise RecoveryRejected("No verified compact evidence cards are available.")
    panel = _CompactPanel(archive.company, archive.forecast, emit, registry, {}, frozenset())
    archived, quant, finalists, ids, context = restore_panel(panel, archive, events)
    for event in archived:
        panel.messages.append(event.argument)
        await emit(event.model_copy(update={
            "archived_from": archive.run_id, "archive_seq": event.seq,
            "message": "Archived " + ("statistical argument" if event.actor == "quant" else "analyst argument"),
        }))

    # One provider call uses the regular atomic daily ledger admission. Cache
    # and fallback are disabled so this invocation cannot replay or retry it.
    config = replace(config, max_output_tokens=_compact_output_cap(config, judge=True), cache_size=0, fallback=None)
    traces = []
    async with provider_factory(config, budget=budget) as client:
        decision = await client.resolve(
            f"{_PROMPT} Weigh the evidence quality and unresolved objections in one short English sentence. "
            "Cite at most three supplied fact IDs. Do not add numbers, facts or a probability.",
            panel.inputs(context, ids), RecoveryJudgment, lambda reply: _validate_reply(reply, ids),
            record=traces.append,
        )
        metrics = client.snapshot()
    trace, = traces
    if decision is None or trace.source != "live" or not trace.attempted:
        await emit(RunEvent(actor="judge", stage="judge", state="failed", message="Fresh judge response failed validation.",
                            inference=trace))
        raise RecoveryRejected("A fresh validated judge response was unavailable.")
    judgment = CompactJudgment(**decision.model_dump(), hindi=_RECOVERY_HINDI[decision.view])
    thesis = await panel.record_judgment(judgment, trace, finalists, quant, recovered=True)
    return Debate(arguments=panel.messages, metrics=metrics, thesis=thesis)
