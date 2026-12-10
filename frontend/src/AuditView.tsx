import { Activity, Network, Search } from 'lucide-react'
import { useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { mergeEvents, useResource } from './api'
import type { EvidenceGraph, GraphNode, MarketSeries, RunEvent, RunRevision } from './contracts'
import { EventList } from './DebateView'
import MarketChart from './MarketChart'
import { Badge, DataTable, Empty, Loading, Notice, Panel } from './ui'

function GraphView({ graph, runId, openEvidence }: {
  graph: EvidenceGraph
  runId: string
  openEvidence: (id: string) => void
}) {
  const [query, setQuery] = useState('')
  const [invalidated, setInvalidated] = useState(false)
  const [marketId, setMarketId] = useState<string | null>(null)
  const market = useResource<MarketSeries>(marketId ? `graph/${encodeURIComponent(runId)}/market/${encodeURIComponent(marketId)}` : null)
  const needle = query.trim().toLowerCase()
  const byId = new Map(graph.nodes.map((node) => [node.id, node]))
  const nodes = graph.nodes.filter((node) =>
    (!invalidated || node.state === 'invalidated') &&
    [node.id, node.kind, node.label].some((value) => value.toLowerCase().includes(needle)))
  const ids = new Set(nodes.map((node) => node.id))
  const edges = graph.edges.filter((edge) => ids.has(edge.source) || ids.has(edge.target))
  function nodeId(id: string) {
    if (byId.get(id)?.kind === 'evidence') {
      return <button className="ref" type="button" onClick={() => openEvidence(id)}>{id}</button>
    }
    if (id.startsWith('market:')) {
      return <div className="graph-endpoint"><code>{id}</code><button className="text-button" type="button" aria-pressed={marketId === id} onClick={() => setMarketId((previous) => previous === id ? null : id)}>Inspect market input</button></div>
    }
    return <code>{id}</code>
  }
  function endpoint(id: string) {
    const node = byId.get(id)
    return <div className="graph-endpoint"><strong>{node?.label || 'Unknown node'}</strong>{nodeId(id)}</div>
  }
  function nodeRow(node: GraphNode) {
    return <tr key={node.id}><th scope="row">{node.label}</th><td>{node.kind}</td><td><Badge value={node.state} /></td><td>{nodeId(node.id)}</td></tr>
  }

  return (
    <>
      <div className="filter-bar">
        <label className="search-field"><Search size={16} aria-hidden="true" /><input aria-label="Search graph nodes" placeholder="Search nodes" value={query} onChange={(event) => setQuery(event.target.value)} /></label>
        <label className="checkbox-label"><input type="checkbox" checked={invalidated} onChange={(event) => setInvalidated(event.target.checked)} /> Invalidated only</label>
      </div>
      <p className="muted graph-count">{nodes.length} of {graph.nodes.length} nodes · {edges.length} of {graph.edges.length} relationships</p>
      {nodes.length ? <DataTable label="Lineage nodes" headers={['Node', 'Kind', 'State', 'ID']}>{nodes.map(nodeRow)}</DataTable> :
        <Empty icon={Network} title="No matching provenance nodes" />}
      {marketId && <div className="ref-block">
        <p className="record-id">Market input <code>{marketId}</code></p>
        {market.error ? <Notice text={market.error} retry={market.reload} /> : market.data ?
          <MarketChart key={marketId} market={market.data} pending={false} /> : <Loading text="Loading exact market input" />}
      </div>}
      {edges.length > 0 && <details className="expandable" open>
        <summary>Directed relationships</summary>
        <DataTable label="Directed provenance relationships" headers={['Source', 'Relationship', 'Target']}>
          {edges.map((edge, index) => <tr key={index}><td>{endpoint(edge.source)}</td><td>{edge.relation}</td><td>{endpoint(edge.target)}</td></tr>)}
        </DataTable>
      </details>}
    </>
  )
}

export default function AuditView({ runId, events, pending, scopeControl, warnings, openEvidence, openRevision }: {
  runId: string | null
  events: RunEvent[]
  pending: boolean
  scopeControl?: ReactNode
  warnings?: string[]
  openEvidence: (id: string) => void
  openRevision: (id: string, symbol: string) => void
}) {
  const identifier = runId ? encodeURIComponent(runId) : null
  const audit = useResource<RunEvent[]>(identifier ? 'audit/' + identifier : null)
  const graph = useResource<EvidenceGraph>(identifier && !pending ? 'graph/' + identifier : null)
  const revisions = useResource<RunRevision[]>(identifier && !pending ? 'revisions/' + identifier : null)
  const [stage, setStage] = useState('all')
  const ordered = useMemo(() => mergeEvents(audit.data ?? [], events).reverse(), [audit.data, events])
  const stages = [...new Set(ordered.map((event) => event.stage))]
  const validStage = stages.includes(stage) ? stage : 'all'
  const visible = validStage === 'all' ? ordered : ordered.filter((event) => event.stage === validStage)

  return <div className="stack">
    <Panel title="Event log" detail={runId ? 'Research and verification milestones.' : 'Inspect a research or shock run.'} action={scopeControl}>
      {runId && <div className="record-id">Run <code>{runId}</code></div>}
      {audit.error && <Notice text={audit.error} retry={audit.reload} />}
      {ordered.length > 0 ? <>
        <EventList events={ordered} compact />
        <details className="expandable" key={runId}>
          <summary>Technical event details</summary>
          <label className="inline-select audit-filter"><span>Stage</span><select value={validStage} onChange={(event) => setStage(event.target.value)}>
            <option value="all">All stages</option>
            {stages.map((item) => <option key={item}>{item}</option>)}
          </select></label>
          <EventList events={visible} />
          {!!warnings?.length && <div className="ref-block">
            <h3>Data and connector warnings</h3>
            <ul className="content-list">
              {warnings.map((warning, index) => <li key={index}>{warning}</li>)}
            </ul>
          </div>}
        </details>
      </> : identifier && !audit.error && !audit.data ? <Loading text="Loading run events" /> :
        <Empty icon={Activity} title={runId ? 'No events available' : 'No run selected'} />}
    </Panel>
    <Panel title="Provenance graph" detail="Trace directed dependencies and invalidated results for this run.">
      {graph.error && <Notice text={graph.error} retry={graph.reload} />}
      {graph.data && runId ? <GraphView key={runId} runId={runId} graph={graph.data} openEvidence={openEvidence} /> :
        identifier && !pending && !graph.error ? <Loading text="Loading provenance graph" /> :
          <Empty icon={Network} title={pending ? 'Provenance graph pending' : 'No provenance graph available'} />}
    </Panel>
    {(revisions.data?.length ?? 0) > 0 && <Panel title="Linked research revisions" detail="Recomputed runs linked to changes in source evidence.">
      <DataTable label="Linked research revisions" headers={['Company', 'State', 'Original run', 'Trigger', 'Revised run']}>
        {revisions.data?.map((item) => <tr key={item.original_id + item.revision_id}>
          <th scope="row">{item.symbol}</th><td><Badge value={item.state} /></td>
          <td><code>{item.original_id}</code></td><td><code>{item.trigger_id}</code></td>
          <td><button type="button" className="ref" onClick={() => openRevision(item.revision_id, item.symbol)}>{item.revision_id}</button></td>
        </tr>)}
      </DataTable>
    </Panel>}
  </div>
}
