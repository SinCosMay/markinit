import {
  Activity, ArrowRight, ArrowUpRight, AudioLines, BriefcaseBusiness, Building2,
  ChartNoAxesCombined, FlaskConical, Gauge, History, LoaderCircle, Menu,
  PanelLeftClose, PanelLeftOpen, Play, RotateCw, ShieldCheck, X,
} from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { FormEvent, MouseEvent, ReactNode } from 'react'
import { errorMessage, startResearch, startShock, useCompanies, useResource, useRun } from './api'
import type { Company, CompanyResearch, ShockRequest, ShockResult } from './contracts'
import AuditView from './AuditView'
import { ActivityPanel, DebateView } from './DebateView'
import EvidenceView, { withheld } from './EvidenceView'
import ForecastView from './ForecastView'
import MarketChart from './MarketChart'
import PortfolioView from './PortfolioView'
import ShockView from './ShockView'
import { Badge, Empty, InferenceBadge, Loading, Metric, Notice, Panel, RefList, date, percent, timestamp } from './ui'

const pages = {
  research: { nav: 'Overview', title: 'Overview', description: 'Forecast summary, price history, and thesis synthesis for this session.', icon: ChartNoAxesCombined },
  forecasts: { nav: 'Forecasts', title: 'Forecasts & calibration', description: 'Benchmark-relative probabilities, intervals, and out-of-sample calibration.', icon: Gauge },
  debate: { nav: 'Debate', title: 'Agent debate', description: 'Multi-role deliberation from initial claims to final thesis and explanation.', icon: AudioLines },
  evidence: { nav: 'Evidence', title: 'Evidence register', description: 'Quoted source passages, verification verdicts, and withheld claims.', icon: ShieldCheck },
  portfolio: { nav: 'Portfolio', title: 'Paper portfolio', description: 'Modeled allocations, concentration limits, and scenario stress tests.', icon: BriefcaseBusiness },
  shocks: { nav: 'Shock lab', title: 'Market shock lab', description: 'Test a disclosure or hypothetical price move against the recorded baseline.', icon: FlaskConical },
  audit: { nav: 'Audit', title: 'Audit & lineage', description: 'Chronological event trace, dependency graph, and linked revisions.', icon: Activity },
}
type Page = keyof typeof pages
const pageOrder: Page[] = ['research', 'forecasts', 'debate', 'evidence', 'portfolio', 'shocks', 'audit']
type Scope = 'research' | 'shock'
type LocationState = {
  page: Page
  run: string | null
  shock: string | null
  symbol: string | null
  citation: string | null
  scope: Scope
}

function readLocation(): LocationState {
  const url = new URL(window.location.href)
  const hash = url.hash.slice(1)
  return {
    page: Object.hasOwn(pages, hash) ? hash as Page : 'research',
    run: url.searchParams.get('run'),
    shock: url.searchParams.get('shock'),
    symbol: url.searchParams.get('symbol'),
    citation: url.searchParams.get('citation'),
    scope: url.searchParams.get('scope') === 'shock' ? 'shock' : 'research',
  }
}

function makeUrl(patch: Partial<LocationState>) {
  const url = new URL(window.location.href)
  const { page, ...values } = patch
  if (page) {
    url.hash = page
    url.searchParams.delete('settings')
    url.searchParams.delete('chatgpt')
  }
  for (const [key, value] of Object.entries(values)) {
    if (!value || (key === 'scope' && value === 'research')) url.searchParams.delete(key)
    else url.searchParams.set(key, value)
  }
  return url
}

type RecentRun = { id: string; symbol: string }
const historyKey = 'markinit.recent-runs'

function readRecent(): RecentRun[] {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(historyKey) ?? '[]')
    return Array.isArray(saved) ? saved.filter((item): item is RecentRun =>
      !!item && typeof item.id === 'string' && typeof item.symbol === 'string').slice(0, 6) : []
  } catch {
    return []
  }
}

function followLink(event: MouseEvent<HTMLAnchorElement>, action: () => void) {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
  event.preventDefault()
  action()
}

function deriveStatus({
  hasError, pending, connection, displayRun, recordedReplay, mode,
}: {
  hasError: boolean
  pending: boolean
  connection: string
  displayRun: CompanyResearch | ShockResult | null
  recordedReplay: boolean
  mode?: 'frontier' | 'mixed' | 'deterministic' | 'replayed'
}): { value: string; label: string } {
  if (hasError) return { value: 'failed', label: 'Error' }
  if (pending) {
    if (connection === 'live') return { value: 'live', label: 'Running · Streaming' }
    if (connection === 'reconnecting') return { value: 'degraded', label: 'Reconnecting' }
    return { value: 'running', label: 'Running' }
  }
  if (displayRun && recordedReplay) {
    if (mode === 'mixed') return { value: 'mixed', label: 'Recorded · Mixed' }
    if (mode === 'deterministic') return { value: 'deterministic', label: 'Recorded · Deterministic' }
    return { value: 'replay', label: 'Recorded' }
  }
  if (displayRun && !recordedReplay) {
    if (mode === 'frontier') return { value: 'live', label: 'Live' }
    if (mode === 'mixed') return { value: 'mixed', label: 'Mixed' }
    if (mode === 'deterministic') return { value: 'deterministic', label: 'Deterministic' }
    return { value: 'replay', label: 'Recorded' }
  }
  return { value: 'paper', label: 'Paper research' }
}

function SidebarContent({
  current, service, select, companies, symbol, browse, recent, run, openRun, control, includeViews = false,
}: {
  current: Page
  service: string
  select: (page: Page) => void
  companies: Company[]
  symbol: string
  browse: (symbol: string) => void
  recent: RecentRun[]
  run: string | null
  openRun: (entry: RecentRun) => void
  control: ReactNode
  includeViews?: boolean
}) {
  return <>
    <div className="sidebar-head">
      <a className="brand" aria-label="Markinit research workspace" href={makeUrl({ page: 'research', citation: null }).href}
        onClick={(event) => followLink(event, () => select('research'))}>
        <span className="brand-icon"><ChartNoAxesCombined size={17} strokeWidth={2.1} aria-hidden="true" /></span>
        <span className="sidebar-copy">Markinit</span>
      </a>
      {control}
    </div>

    <div className="sidebar-scroll">
      {!!companies.length && (
        <nav className="rail-section" aria-label="Company sessions">
          <p className="sidebar-label sidebar-copy">Company sessions</p>
          <ul className="session-list">
            {companies.map((item) => {
              const active = item.symbol === symbol
              return (
                <li key={item.symbol}>
                  <button
                    type="button"
                    className="session-item"
                    aria-current={active ? 'true' : undefined}
                    title={`${item.symbol} · ${item.name}`}
                    onClick={() => browse(item.symbol)}
                  >
                    <span className="session-glyph" aria-hidden="true">{item.symbol.slice(0, 3)}</span>
                    <span className="session-text sidebar-copy">
                      <strong>{item.symbol}</strong>
                      <small>{item.name}</small>
                    </span>
                  </button>
                </li>
              )
            })}
          </ul>
        </nav>
      )}

      {includeViews && (
        <nav className="rail-section" aria-label="Workspace views">
          <p className="sidebar-label sidebar-copy">Views</p>
          <div className="drawer-views">
            {pageOrder.map((page) => {
              const { icon: Icon, nav } = pages[page]
              return (
                <a key={page} aria-label={nav} href={makeUrl({ page, citation: null }).href} className="nav-link"
                  aria-current={page === current ? 'page' : undefined} onClick={(event) => followLink(event, () => select(page))}>
                  <Icon size={16} strokeWidth={1.85} aria-hidden="true" />
                  <span className="sidebar-copy">{nav}</span>
                </a>
              )
            })}
          </div>
        </nav>
      )}

      {!!recent.length && (
        <nav className="rail-section sidebar-copy" aria-label="Recent research">
          <p className="sidebar-label">Recent runs</p>
          <div className="history-list">
            {recent.map((entry) => (
              <a key={entry.id} className="history-link" aria-current={run === entry.id ? 'true' : undefined}
                href={makeUrl({ page: 'research', run: entry.id, symbol: entry.symbol, shock: null, citation: null, scope: 'research' }).href}
                onClick={(event) => followLink(event, () => openRun(entry))}>
                <History size={14} aria-hidden="true" />
                <span>{entry.symbol}<small>{entry.id.slice(0, 8)}</small></span>
              </a>
            ))}
          </div>
        </nav>
      )}
    </div>

    <div className="sidebar-status" title={'Research service: ' + service}>
      <span className="service-state"><i data-status={service} /><span className="sidebar-copy">Service {service.toLowerCase()}</span></span>
    </div>
  </>
}

function Overview({ company, research, pending, failed, events, connection, go, openEvidence }: {
  company: Company | undefined
  research: CompanyResearch | null
  pending: boolean
  failed: boolean
  events: ReturnType<typeof useRun<CompanyResearch>>['events']
  connection: string
  go: (page: Page) => void
  openEvidence: (id: string) => void
}) {
  const forecast = research?.forecast
  const benchmark = forecast?.benchmark === '^NSEI' ? 'the Nifty 50' : forecast?.benchmark
  const verified = research?.evidence.filter((item) => item.status === 'verified').length
  const held = research?.evidence.filter(withheld).length
  const thesis = research?.debate.thesis
  const [summary, ...sourcePassages] = thesis?.summary.split(
    /\n(?=Verified (?:source|passage) |Attributed source excerpt )/,
  ) ?? []

  return (
    <div className="stack overview">
      <section className="lead-section" aria-labelledby="forecast-lead-heading">
        <div className="lead-top">
          <div className="lead-copy">
            <div className="lead-eyebrow">
              <span>Forecast summary</span>
              {forecast?.as_of && <span>As of <time dateTime={forecast.as_of}>{date(forecast.as_of)}</time></span>}
              {thesis && <InferenceBadge mode={thesis.mode} />}
            </div>
            <h2 id="forecast-lead-heading" className="lead-headline">
              {forecast && forecast.probability !== null ? (
                <>
                  <span className="lead-prob">{percent(forecast.probability)}</span>
                  <span className="lead-verb">chance {company?.symbol || forecast.symbol} beats {benchmark} over {forecast.horizon_sessions} sessions</span>
                </>
              ) : failed ? (
                <span className="lead-verb">Research run could not produce a forecast</span>
              ) : pending ? (
                <span className="lead-verb">Gathering market data and evidence for forecast…</span>
              ) : (
                <span className="lead-verb">Awaiting a completed run with sufficient market history</span>
              )}
            </h2>
            {forecast?.interval && (
              <p className="lead-interval muted">
                Estimated interval {forecast.interval.map(percent).join(' – ')} · {forecast.samples} historical samples · Educational paper research
              </p>
            )}
          </div>
          <div className="lead-actions">
            <button className="button secondary" type="button" onClick={() => go('debate')}>
              <AudioLines size={15} aria-hidden="true" /> Read debate
            </button>
            <button className="button secondary" type="button" onClick={() => go('shocks')}>
              <FlaskConical size={15} aria-hidden="true" /> Test shock
            </button>
          </div>
        </div>

        <div className="thesis-lead">
          {thesis ? (
            <>
              <p className="thesis-body">{summary}</p>
              {sourcePassages.length > 0 && <details className="expandable">
                <summary>Quoted passages in the judgment</summary>
                <p className="thesis-body">{sourcePassages.join('\n')}</p>
              </details>}
              {thesis.evidence_ids.length > 0 && (
                <div className="thesis-citations">
                  <span className="citation-label">Sources</span>
                  <RefList ids={thesis.evidence_ids} open={openEvidence} />
                </div>
              )}
            </>
          ) : (
            <Empty icon={AudioLines} title={pending ? 'Synthesis in progress' : failed ? 'Synthesis unavailable' : 'No completed thesis'}
              detail={failed ? 'Inspect the audit log for stage errors.' : 'The desk records a thesis when deliberation finishes.'} />
          )}
        </div>

        <div className="signal-strip">
          <button className="signal-link" type="button" onClick={() => go('forecasts')}>
            <Gauge size={16} aria-hidden="true" />
            <Metric label="Forecast & calibration" value={forecast ? percent(forecast.probability) : '—'}
              detail={forecast ? `${forecast.horizon_sessions} sessions vs ${benchmark}` : 'Waiting for forecast'} />
            <ArrowUpRight size={15} aria-hidden="true" />
          </button>
          <button className="signal-link" type="button" onClick={() => go('evidence')}>
            <ShieldCheck size={16} aria-hidden="true" />
            <Metric label="Verified evidence" value={verified ?? '—'}
              detail={research ? `${held} withheld · ${research.evidence.length} total` : 'Waiting for verification'} />
            <ArrowUpRight size={15} aria-hidden="true" />
          </button>
          <button className="signal-link" type="button" onClick={() => go('portfolio')}>
            <BriefcaseBusiness size={16} aria-hidden="true" />
            <Metric label="Paper cash" value={research ? percent(research.portfolio.cash_weight) : '—'}
              detail={research ? `${research.portfolio.positions.length} modeled holdings` : 'Waiting for allocation'} />
            <ArrowUpRight size={15} aria-hidden="true" />
          </button>
        </div>
      </section>

      <div className="overview-grid">
        <MarketChart market={research?.market ?? null} pending={pending} symbol={company?.symbol} />
        <ActivityPanel events={events} pending={pending} connection={connection} open={() => go('audit')} />
      </div>

      {research && research.warnings.length > 0 && (
        <Panel title="Data and connector warnings">
          <ul className="content-list">
            {research.warnings.map((warning, index) => <li key={index}>{warning}</li>)}
          </ul>
        </Panel>
      )}
    </div>
  )
}

export default function App() {
  const [location, setLocation] = useState(readLocation)
  const [startedRuns, setStartedRuns] = useState<ReadonlySet<string>>(() => new Set())
  const [choice, setChoice] = useState('')
  const [refresh, setRefresh] = useState(false)
  const [sending, setSending] = useState(false)
  const [postingShock, setPostingShock] = useState(false)
  const [submitError, setSubmitError] = useState('')
  const [collapsed, setCollapsed] = useState(false)
  const [showResearchControls, setShowResearchControls] = useState(false)
  const [recent, setRecent] = useState(readRecent)
  const drawer = useRef<HTMLDialogElement>(null)
  const drawerClose = useRef<HTMLButtonElement>(null)
  const main = useRef<HTMLElement>(null)
  const universe = useCompanies()
  const health = useResource<{ status: string }>('health')
  const recorded = useResource<{ run_id: string; symbol: string; executed_at: string } | null>(
    !location.run && !location.shock && location.page === 'research'
      ? 'recorded' + (location.symbol ? '?symbol=' + encodeURIComponent(location.symbol) : '') : null,
  )
  const research = useRun<CompanyResearch>('research', location.run)
  const shock = useRun<ShockResult>('shocks', location.shock)

  useEffect(() => {
    if (!research.result || recent[0]?.id === research.result.run_id) return
    const entry = { id: research.result.run_id, symbol: research.result.company.symbol }
    const next = [entry, ...recent.filter((value) => value.id !== entry.id)].slice(0, 6)
    setRecent(next)
    try {
      localStorage.setItem(historyKey, JSON.stringify(next))
    } catch {
      // Research remains available when browser storage is disabled.
    }
  }, [research.result, recent])

  useEffect(() => {
    const desktop = window.matchMedia('(min-width: 801px)')
    const closeDrawer = () => {
      if (desktop.matches) drawer.current?.close()
    }
    desktop.addEventListener('change', closeDrawer)
    return () => desktop.removeEventListener('change', closeDrawer)
  }, [])

  useEffect(() => {
    const entry = recorded.data
    if (!entry || sending || readLocation().run || readLocation().page !== 'research') return
    window.history.replaceState(null, '', makeUrl({ run: entry.run_id, symbol: entry.symbol }))
    setLocation(readLocation())
  }, [recorded.data, sending])

  useEffect(() => {
    const restore = () => {
      setChoice('')
      setLocation(readLocation())
    }
    window.addEventListener('popstate', restore)
    window.addEventListener('hashchange', restore)
    return () => {
      window.removeEventListener('popstate', restore)
      window.removeEventListener('hashchange', restore)
    }
  }, [])

  useEffect(() => {
    if (shock.result && shock.result.baseline_run_id !== location.run) {
      const url = makeUrl({ run: shock.result.baseline_run_id, symbol: shock.result.previous_forecast.symbol })
      window.history.replaceState(null, '', url)
      setLocation(readLocation())
    }
  }, [shock.result, location.run])

  function navigate(patch: Partial<LocationState>, resetScroll = true) {
    const url = makeUrl(patch)
    if (url.href !== window.location.href) {
      window.history.pushState(null, '', url)
      setLocation(readLocation())
    }
    if (resetScroll) {
      drawer.current?.close()
      window.scrollTo({ top: 0 })
      main.current?.focus({ preventScroll: true })
    }
  }

  function go(page: Page, scope: Scope = 'research') {
    navigate({ page, scope, citation: null })
  }

  function openEvidence(id: string, scope: Scope = 'research') {
    navigate({ page: 'evidence', scope, citation: id })
  }

  const selected = [choice, location.symbol, research.result?.company.symbol, universe.companies[0]?.symbol]
    .find((symbol) => universe.companies.some((company) => company.symbol === symbol)) ?? ''
  const company = research.result?.company ?? universe.companies.find((item) => item.symbol === (location.symbol || selected))
  const scopedShock = location.scope === 'shock' && !!location.shock
  const scopedRun = scopedShock ? shock : research
  const scopeControl = location.shock ? (
    <div className="segments" aria-label="Run scope">
      <button type="button" aria-pressed={!scopedShock} onClick={() => navigate({ scope: 'research', citation: null }, false)}>Research</button>
      <button type="button" aria-pressed={scopedShock} onClick={() => navigate({ scope: 'shock', citation: null }, false)}>Shock</button>
    </div>
  ) : undefined
  const evidence = research.result?.evidence ?? []
  const shockEvidence = new Map(evidence.map((item) => [item.id, item]))
  shock.result?.source_evidence?.forEach((item) => shockEvidence.set(item.id, item))
  shock.result?.evidence.forEach((item) => shockEvidence.set(item.id, item))

  async function runResearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!selected || sending || postingShock || research.pending) return
    setSending(true)
    setSubmitError('')
    try {
      const { run_id, replayed } = await startResearch(selected, refresh)
      if (!replayed) setStartedRuns((runs) => new Set(runs).add(run_id))
      const resetShock = run_id !== location.run ? { shock: null } : {}
      navigate({ run: run_id, ...resetShock, symbol: selected, page: 'research', scope: 'research', citation: null })
      setChoice('')
      setShowResearchControls(false)
    } catch (error) {
      setSubmitError(errorMessage(error))
    } finally {
      setSending(false)
    }
  }

  async function runShock(request: ShockRequest) {
    if (!research.result || sending) throw new Error('Wait for the research snapshot before evaluating a shock.')
    const baseline = research.result
    setPostingShock(true)
    try {
      const { run_id } = await startShock(baseline.run_id, request)
      setStartedRuns((runs) => new Set(runs).add(run_id))
      navigate({ page: 'shocks', run: baseline.run_id, shock: run_id, symbol: baseline.company.symbol, scope: 'shock', citation: null }, false)
    } finally {
      setPostingShock(false)
    }
  }

  const { page } = location
  const errorRun = page === 'shocks' || (['evidence', 'audit'].includes(page) && scopedShock) ? shock : research
  const pagePending = page === 'shocks' ? shock.pending : page === 'evidence' || page === 'audit' ? scopedRun.pending : research.pending
  const displayRun = page === 'shocks' ? shock.result ?? research.result : errorRun.result
  const replayRun = displayRun && ('run_id' in displayRun ? displayRun.run_id : displayRun.id)
  const recordedMode = displayRun && ('debate' in displayRun ? displayRun.debate.thesis.mode : displayRun.revised_thesis.mode)
  const recordedAt = displayRun && ('provenance' in displayRun ? displayRun.provenance?.created_at : (displayRun === shock.result ? shock.events : research.events)[0]?.at)
  const recordedReplay = !!replayRun && !startedRuns.has(replayRun)
  const service = health.data?.status === 'ok' ? 'Online' : health.error || health.data ? 'Unavailable' : 'Checking'
  const hasRunError = !!(errorRun.error || errorRun.state === 'failed' || submitError || recorded.error || universe.error)
  const statusPill = deriveStatus({
    hasError: hasRunError,
    pending: pagePending || sending || postingShock,
    connection: errorRun.connection,
    displayRun,
    recordedReplay,
    mode: recordedMode ?? undefined,
  })

  function browseCompany(targetSymbol: string) {
    setChoice('')
    navigate({ page: 'research', symbol: targetSymbol, run: null, shock: null, citation: null, scope: 'research' })
  }

  const sidebar = {
    current: page, service, companies: universe.companies, recent, run: location.run,
    symbol: company?.symbol ?? selected,
    select: (target: Page) => go(target),
    browse: browseCompany,
    openRun: (entry: RecentRun) => {
      setChoice('')
      navigate({ page: 'research', symbol: entry.symbol, run: entry.id, shock: null, citation: null, scope: 'research' })
    },
  }
  const view = {
    research: <Overview company={company} research={research.result} pending={research.pending}
      failed={research.state === 'failed' || !!research.error}
      events={research.events} connection={research.connection} go={(target) => go(target)} openEvidence={openEvidence} />,
    forecasts: <ForecastView forecast={research.result?.forecast} history={research.result?.forecast_history ?? []} pending={research.pending} />,
    debate: <DebateView debate={research.result?.debate} events={research.events} pending={research.pending} openEvidence={openEvidence}
      voiceRun={research.result ? { kind: 'research', id: research.result.run_id } : undefined} />,
    evidence: <EvidenceView key={location.scope} items={scopedShock ? [...shockEvidence.values()] : evidence} selected={location.citation} pending={scopedRun.pending}
      open={(id) => openEvidence(id, location.scope)} scopeControl={scopeControl}
      auditLink={<button type="button" className="button secondary" onClick={() => go('audit', location.scope)}>View run lineage <ArrowRight size={15} aria-hidden="true" /></button>} />,
    portfolio: <PortfolioView portfolio={research.result?.portfolio} pending={research.pending} />,
    shocks: <ShockView baseline={research.result} result={shock.result} events={shock.events} pending={shock.pending} submit={runShock}
      goResearch={() => go('research')} goAudit={() => go('audit', 'shock')} openEvidence={(id) => openEvidence(id, 'shock')} openBaselineEvidence={openEvidence} />,
    audit: <AuditView runId={scopedShock ? location.shock : location.run} pending={scopedRun.pending} events={scopedRun.events} scopeControl={scopeControl}
      openEvidence={(id) => openEvidence(id, location.scope)}
      openRevision={(run, symbol) => {
        setChoice('')
        navigate({ page: 'research', run, symbol, scope: 'research', shock: null, citation: null })
      }} />,
  }[page]

  return (
    <div className="app" data-sidebar={collapsed ? 'collapsed' : 'expanded'}>
      <a className="skip-link" href="#main-content" onClick={(event) => {
        event.preventDefault()
        document.getElementById('main-content')?.focus()
      }}>Skip to content</a>

      <aside className="sidebar desktop-sidebar" aria-label="Session navigation">
        <SidebarContent {...sidebar} control={<button className="icon-button sidebar-toggle" type="button"
          aria-expanded={!collapsed} aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'} onClick={() => setCollapsed(!collapsed)}>
          {collapsed ? <PanelLeftOpen size={17} aria-hidden="true" /> : <PanelLeftClose size={17} aria-hidden="true" />}
        </button>} />
      </aside>

      <dialog ref={drawer} className="mobile-drawer" id="mobile-navigation" aria-label="Workspace navigation"
        onClick={(event) => { if (event.target === event.currentTarget) drawer.current?.close() }}>
        <div className="sidebar drawer-body">
          <SidebarContent {...sidebar} includeViews control={<button ref={drawerClose} className="icon-button" autoFocus type="button"
            aria-label="Close navigation" onClick={() => drawer.current?.close()}><X size={19} aria-hidden="true" /></button>} />
        </div>
      </dialog>

      <div className="workspace">
        <header className="topbar">
          <div className="topbar-main">
            <button className="icon-button menu-button" type="button" aria-haspopup="dialog"
              aria-controls="mobile-navigation" aria-label="Open navigation" onClick={() => {
                drawer.current?.showModal()
                drawerClose.current?.focus()
              }}>
              <Menu size={20} aria-hidden="true" />
            </button>
            <div className="session-pill">
              <Building2 size={14} aria-hidden="true" />
              <label className="quick-switcher">
                <span className="sr-only">Switch company session</span>
                <select value={selected} disabled={!universe.companies.length} onChange={(event) => browseCompany(event.target.value)}>
                  {!universe.companies.length && <option value="">{universe.loading ? 'Loading…' : 'No companies'}</option>}
                  {universe.companies.map((item) => <option key={item.symbol} value={item.symbol}>{item.symbol} · {item.name}</option>)}
                </select>
              </label>
            </div>
            {recordedReplay && recordedAt && (
              <span className="topbar-meta muted">Recorded {timestamp(recordedAt)}</span>
            )}
          </div>
          <Badge value={statusPill.value} label={statusPill.label} />
        </header>

        <main ref={main} id="main-content" className="main" tabIndex={-1}>
          <header className="session-header">
            <div className="session-title-row">
              <div className="session-identity">
                <div className="session-eyebrow">
                  <span>{company?.symbol || 'Indian equities'}</span>
                  {company?.sector && <span>{company.sector}</span>}
                  {location.run && <code>{location.run.slice(0, 8)}</code>}
                </div>
                <h1>{page === 'research' ? (company?.name || 'Equity research') : pages[page].title}</h1>
                {page !== 'research' && <p className="session-subtitle">{pages[page].description}</p>}
              </div>

              <div className="research-controls" data-expanded={showResearchControls}>
                <button type="button" className="button secondary research-toggle" aria-expanded={showResearchControls}
                  aria-controls="research-form" onClick={() => setShowResearchControls(!showResearchControls)}>
                  <Play size={14} aria-hidden="true" /> Research options
                </button>
                <form className="research-form" id="research-form" onSubmit={runResearch}>
                  <label className="checkbox-label refresh-toggle">
                    <input type="checkbox" checked={refresh} onChange={(event) => setRefresh(event.target.checked)} />
                    <RotateCw size={13} aria-hidden="true" />
                    <span>Refresh data</span>
                  </label>
                  <button className="button primary" type="submit" disabled={!selected || sending || postingShock || research.pending}>
                    {sending || research.pending ? <LoaderCircle size={15} className="spin" aria-hidden="true" /> : <Play size={14} aria-hidden="true" />}
                    {sending || research.pending ? 'Running…' : 'Run research'}
                  </button>
                </form>
              </div>
            </div>

            <nav className="view-tabs" aria-label="Workspace views">
              {pageOrder.map((item) => {
                const { icon: Icon, nav } = pages[item]
                return (
                  <a key={item} className="view-tab" href={makeUrl({ page: item, citation: null }).href}
                    aria-current={item === page ? 'page' : undefined}
                    onClick={(event) => followLink(event, () => go(item))}>
                    <Icon size={15} strokeWidth={1.85} aria-hidden="true" />
                    <span>{nav}</span>
                  </a>
                )
              })}
            </nav>
          </header>

          {page === 'research' && !location.run && !sending && recorded.data === undefined && !recorded.error && <Loading text="Looking for a recorded analysis" />}
          {recorded.error && <Notice text={recorded.error} retry={recorded.reload} />}
          {page === 'research' && !location.run && recorded.data === null && <p className="recorded-meta muted">No completed recording is available for this company. Run research to start an analysis.</p>}
          {sending && <p className="muted status-line" role="status">Research is in progress. Open Audit to follow live stages.</p>}
          {universe.error && <Notice text={'Company list: ' + universe.error} retry={universe.reload} />}
          {submitError && <Notice text={submitError} />}
          {errorRun.error && <Notice text={errorRun.error} retry={errorRun.state === 'failed' ? undefined : errorRun.reload} />}
          {pagePending && <Loading text={page === 'shocks' || scopedShock ? 'Shock evaluation in progress' : 'Research run in progress'} />}
          {view}
        </main>
      </div>
    </div>
  )
}
