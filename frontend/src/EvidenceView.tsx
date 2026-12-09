import { Fingerprint, Search, ShieldCheck } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import type { Evidence } from './contracts'
import { Badge, Empty, Panel, RefList, SourceLink, timestamp } from './ui'

export const withheld = (item: Evidence) => ['unverified', 'quarantined', 'contradicted', 'withdrawn'].includes(item.status)

function evidenceAnchor(id: string) {
  return 'evidence-' + encodeURIComponent(id)
}

export function EvidenceCard({ item, open, selected = false }: {
  item: Evidence
  open: (id: string) => void
  selected?: boolean
}) {
  return (
    <article className={'evidence-card' + (selected ? ' selected-evidence' : '')} id={evidenceAnchor(item.id)} tabIndex={-1}>
      <div className="evidence-head">
        <span className="role-icon"><Fingerprint size={18} aria-hidden="true" /></span>
        <div><p className="evidence-origin">{item.publisher} · {item.kind}</p><h3>{item.title}</h3></div>
        <Badge value={item.status} />
      </div>
      <blockquote>{item.passage}</blockquote>
      <div className="evidence-foot">
        <code>{item.id}</code>
        <SourceLink url={item.attachment_url && item.retrieval_url ? item.retrieval_url : item.source_url} label={item.kind === 'submission' ? 'Submitted URL' : 'Open source'} />
      </div>
      <details className="expandable" open={selected || undefined}>
        <summary>Provenance and trust checks</summary>
        <dl className="source-details">
          <div className="source-url"><dt>Source URL</dt><dd><code>{item.source_url || 'Unavailable'}</code></dd></div>
          {item.retrieval_url && <div className="source-url"><dt>Retrieved from</dt><dd><SourceLink url={item.retrieval_url} label="Open source record" /></dd></div>}
          {item.attachment_url && <div className="source-url"><dt>Attachment</dt><dd><SourceLink url={item.attachment_url} label="Open exchange attachment" /></dd></div>}
          <div><dt>Published</dt><dd>{item.published_at ? timestamp(item.published_at) : 'Unavailable'}</dd></div>
          <div><dt>Retrieved</dt><dd>{timestamp(item.retrieved_at)}</dd></div>
          <div><dt>Credibility score</dt><dd>{item.credibility.toFixed(2)} / 1</dd></div>
          <div><dt>Document ID</dt><dd><code>{item.document_id}</code></dd></div>
          <div><dt>Content hash</dt><dd><code>{item.content_hash}</code></dd></div>
          <div><dt>Symbols</dt><dd>{item.symbols.join(', ') || 'Unavailable'}</dd></div>
        </dl>
        {item.flags.length > 0 && <ul className="content-list">{item.flags.map((flag, index) => <li key={index}>{flag}</li>)}</ul>}
        {item.corroborates.length > 0 && <div className="ref-block"><h4>Corroborates</h4><RefList ids={item.corroborates} open={open} /></div>}
        {item.contradicts.length > 0 && <div className="ref-block"><h4>Contradicts</h4><RefList ids={item.contradicts} open={open} /></div>}
      </details>
    </article>
  )
}

export default function EvidenceView({ items, selected, pending, open, scopeControl, auditLink }: {
  items: Evidence[]
  selected: string | null
  pending: boolean
  open: (id: string) => void
  scopeControl?: ReactNode
  auditLink?: ReactNode
}) {
  const [filter, setFilter] = useState('all')
  const [query, setQuery] = useState('')
  const groups = [
    { key: 'all', label: 'All' },
    { key: 'verified', label: 'Verified' },
    { key: 'withheld', label: 'Withheld' },
    { key: 'hypothetical', label: 'Hypothetical' },
  ]
  const matchGroup = (item: Evidence, key: string) => key === 'all' || (key === 'withheld' ? withheld(item) : item.status === key)
  const chosen = items.find((item) => item.id === selected)
  const needle = query.trim().toLowerCase()
  const visible = items.filter((item) => item.id !== selected && matchGroup(item, filter) &&
    [item.id, item.title, item.publisher, item.passage, item.status].some((value) => value.toLowerCase().includes(needle)))

  useEffect(() => {
    if (chosen) document.getElementById(evidenceAnchor(chosen.id))?.focus()
  }, [chosen])

  return (
    <Panel title="Evidence register" detail="Exact passages, source provenance, and verification results." action={scopeControl}>
      <div className="filter-bar">
        <div className="segments" aria-label="Filter evidence">
          {groups.map((group) => <button type="button" key={group.key} aria-pressed={filter === group.key} onClick={() => setFilter(group.key)}>
            {group.label} <span className="segment-count">{items.filter((item) => matchGroup(item, group.key)).length}</span>
          </button>)}
        </div>
        <label className="search-field"><Search size={16} aria-hidden="true" /><input aria-label="Search evidence" placeholder="Search evidence" value={query} onChange={(event) => setQuery(event.target.value)} /></label>
      </div>
      {selected && !chosen && <Empty icon={Fingerprint} title={pending ? 'Citation pending' : 'Exact passage unavailable in this snapshot'}
        detail={pending ? 'Evidence will be available when the run returns its snapshot.' : `The API snapshot did not include the exact passage for ${selected}.`}
        action={auditLink} />}
      {chosen && <div className="selected-wrap"><EvidenceCard item={chosen} open={open} selected /></div>}
      <div className="evidence-list">
        {visible.map((item) => <EvidenceCard key={item.id} item={item} open={open} />)}
      </div>
      {!chosen && !selected && !visible.length && <Empty icon={ShieldCheck}
        title={pending ? 'Evidence verification pending' : items.length ? 'No matching evidence' : 'No evidence in this snapshot'}
        detail={items.length ? 'Try a different status or search term.' : 'Source passages appear here when returned by a run.'} />}
    </Panel>
  )
}
