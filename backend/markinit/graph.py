"""Directed lineage from retrieved documents to derived decisions."""

import hashlib

from .contracts import (
    Debate,
    Evidence,
    EvidenceGraph,
    Forecast,
    GraphEdge,
    GraphNode,
    MarketSeries,
    Portfolio,
)


def market_node_id(series: MarketSeries) -> str:
    digest = hashlib.sha256(series.model_dump_json().encode()).hexdigest()
    return f"market:{digest}"


def research_graph(
    run_id: str,
    evidence: list[Evidence],
    debate: Debate,
    forecasts: dict[str, Forecast],
    markets: dict[str, MarketSeries],
    portfolio: Portfolio,
    focus: str,
    *,
    link_allocation: bool = True,
) -> EvidenceGraph:
    nodes: dict[str, GraphNode] = {}
    edges: dict[tuple[str, str, str], GraphEdge] = {}

    def node(node_id, kind, label):
        nodes.setdefault(node_id, GraphNode(id=node_id, kind=kind, label=label))

    def edge(source, target, relation):
        if source in nodes and target in nodes and source != target:
            edges[(source, target, relation)] = GraphEdge(
                source=source, target=target, relation=relation
            )

    for item in evidence:
        node(item.document_id, "document", item.title)
        node(item.id, "evidence", item.passage[:160])
        edge(item.document_id, item.id, "contains")
    for item in evidence:
        for evidence_id in item.corroborates:
            edge(evidence_id, item.id, "corroborates")
        for evidence_id in item.contradicts:
            edge(evidence_id, item.id, "contradicts")
    for symbol, series in markets.items():
        node(market_node_id(series), "document", f"{symbol} • {series.source_url}")
    for symbol, forecast in forecasts.items():
        node(forecast.id, "forecast", f"{symbol} • {forecast.horizon_sessions} sessions")
        for ticker in {symbol, forecast.benchmark}:
            if ticker in markets:
                edge(market_node_id(markets[ticker]), forecast.id, "market input")
    thesis_id = f"thesis:{run_id}"
    node(thesis_id, "thesis", debate.thesis.summary[:160])
    for argument in debate.arguments:
        node(argument.id, "argument", f"{argument.role} • round {argument.round}")
    indexed = {item.id: item for item in evidence}
    for argument in debate.arguments:
        for claim in argument.claims:
            if claim.evidence_id in indexed:
                node(claim.id, "claim", claim.statement[:160])
                edge(claim.evidence_id, claim.id, "entails")
                edge(claim.id, argument.id, "supports")
        for evidence_id in argument.evidence_ids:
            if evidence_id in indexed:
                edge(evidence_id, argument.id, "quoted by")
        for target in argument.challenges:
            edge(target, argument.id, "challenged by")
        if argument.revises:
            edge(argument.revises, argument.id, "revised by")
        if argument.id in debate.thesis.argument_ids:
            edge(argument.id, thesis_id, "weighed by")
    for evidence_id in debate.thesis.evidence_ids:
        edge(evidence_id, thesis_id, "cited by")
    if focus in forecasts:
        edge(forecasts[focus].id, thesis_id, "statistical context")
    node(portfolio.id, "portfolio", "Paper portfolio allocation")
    if link_allocation:
        for forecast in forecasts.values():
            edge(forecast.id, portfolio.id, "allocation input")
    return EvidenceGraph(nodes=list(nodes.values()), edges=list(edges.values()))


def invalidate_graph(graph: EvidenceGraph, evidence_ids: set[str]) -> EvidenceGraph:
    downstream = {node.id for node in graph.nodes if node.id in evidence_ids}
    dependents: dict[str, list[str]] = {}
    for edge in graph.edges:
        if edge.relation != "contradicts":
            dependents.setdefault(edge.source, []).append(edge.target)
    stack = list(downstream)
    while stack:
        for node_id in dependents.get(stack.pop(), []):
            if node_id not in downstream:
                downstream.add(node_id)
                stack.append(node_id)
    return graph.model_copy(update={"nodes": [
        node.model_copy(update={"state": "invalidated"}) if node.id in downstream else node
        for node in graph.nodes
    ]})


def include_baseline(current: EvidenceGraph, baseline: EvidenceGraph, original_portfolio_id: str,
                     new_portfolio_id: str) -> EvidenceGraph:
    """Retain the baseline market and portfolio calculation inputs in a comparison."""
    original_nodes = [node for node in baseline.nodes
                      if node.kind == "forecast" or node.id.startswith("market:")
                      or node.id == original_portfolio_id]
    input_ids = {node.id for node in original_nodes}
    nodes = {node.id: node for node in [*original_nodes, *current.nodes]}
    edges = {
        (edge.source, edge.target, edge.relation): edge for edge in (
            *current.edges,
            *(edge for edge in baseline.edges if edge.source in input_ids and edge.target in input_ids),
        )
    }
    if original_portfolio_id in nodes and new_portfolio_id != original_portfolio_id:
        edge = GraphEdge(source=original_portfolio_id, target=new_portfolio_id, relation="scenario baseline")
        edges[(edge.source, edge.target, edge.relation)] = edge
    return EvidenceGraph(nodes=list(nodes.values()), edges=list(edges.values()))
