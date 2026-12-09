from datetime import date

from markinit.contracts import (
    Argument,
    Debate,
    Evidence,
    Forecast,
    GroundedClaim,
    Portfolio,
    RunEvent,
    Thesis,
    utcnow,
)
from markinit.graph import invalidate_graph, research_graph
from markinit.store import Store


def test_invalidation_traverses_grounded_claims_and_keeps_statistical_baseline(tmp_path):
    passage = Evidence(
        id="e1", document_id="d1", source_url="https://example.org/fixture",
        title="Synthetic fixture", passage="Fixture revenue statement.", published_at=utcnow(),
        retrieved_at=utcnow(), content_hash="fixture", publisher="Fixture", kind="filing",
        status="verified", credibility=0.9, symbols=["TCS"],
    )
    debate = Debate(arguments=[
        Argument(id="a1", role="bull", round=1, stance="bullish", analysis="Fixture analysis", evidence_ids=["e1"],
                 claims=[GroundedClaim(id="claim:e1", evidence_id="e1",
                                       statement=passage.passage, quote=passage.passage)]),
        Argument(id="a2", role="skeptic", round=2, stance="neutral", analysis="Fixture rebuttal", challenges=["a1"]),
    ], thesis=Thesis(
        summary="Fixture thesis", evidence_ids=["e1"], argument_ids=["a1", "a2"],
        explanation_en="Fixture", explanation_hi="Fixture", mode="deterministic",
    ))
    statistical = Forecast(id="f1", symbol="TCS", benchmark="^NSEI", as_of=date(2026, 1, 1),
                           horizon_sessions=20, method="Fixture", probability=0.6)
    paper = Portfolio(id="p1", max_position=0.15, max_sector=0.3, drawdown=0,
                      drawdown_limit=0.1, drawdown_triggered=False)
    store = Store(str(tmp_path / "desk.sqlite"))
    run_id = store.create("research", "TCS")
    graph = research_graph(run_id, [passage], debate, {"TCS": statistical}, {}, paper, "TCS")
    store.record_evidence(run_id, [passage])
    store.event(run_id, RunEvent(stage="debate", actor="bull", state="complete", message="Fixture"))
    store.complete(run_id, debate, graph, statistical, {"e1"})

    invalidated = invalidate_graph(store.graph(run_id), {"e1"})
    states = {node.id: node.state for node in invalidated.nodes}
    assert {node for node, status in states.items() if status == "invalidated"} == {
        "e1", "claim:e1", "a1", "a2", f"thesis:{run_id}",
    }
    assert store.events(run_id)[0].seq == 1
    assert store.latest("TCS")["id"] == run_id
    withdrawn = passage.model_copy(update={"status": "withdrawn"})
    store.record_evidence(run_id, [withdrawn, passage])
    assert store.canonical("TCS")[0].status == "withdrawn"
    assert store.latest("TCS") is None
    assert store.affected("e1") == [run_id]
    assert store.forecast_history("TCS") == [statistical]
