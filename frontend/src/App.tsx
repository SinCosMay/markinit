import {
  Activity, ArrowRight, ArrowUpRight, AudioLines, BriefcaseBusiness, ChartNoAxesCombined,
  ChevronRight, Fingerprint, FlaskConical, Gauge, History, LoaderCircle, Menu, PanelLeftClose,
  PanelLeftOpen, Radar, Settings2, ShieldCheck, X,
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
import SettingsView from './SettingsView'
import ShockView from './ShockView'
import { Badge, Empty, InferenceBadge, Loading, Metric, Notice, Panel, RefList, date, percent, timestamp } from './ui'

const pages = {
  research: { nav: 'Research desk', title: 'Company research', description: 'Market data, evidence, and investment thesis in one workspace.', icon: ChartNoAxesCombined },
  forecasts: { nav: 'Forecasts', title: 'Forecasts & calibration', description: 'Inspect benchmark-relative probabilities and their validation.', icon: Gauge },
  debate: { nav: 'Agent debate', title: 'Agent debate', description: 'Follow each argument from first claim to final thesis.', icon: AudioLines },
  evidence: { nav: 'Evidence register', title: 'Evidence register', description: 'Inspect quoted passages, verification decisions, and withheld claims.', icon: Fingerprint },
  portfolio: { nav: 'Paper portfolio', title: 'Paper portfolio', description: 'Review allocations, concentration limits, and modeled stress outcomes.', icon: BriefcaseBusiness },
  shocks: { nav: 'Market shocks', title: 'Market shock lab', description: 'Evaluate a submitted event or test a hypothetical price move against a baseline.', icon: FlaskConical },
  audit: { nav: 'Audit & lineage', title: 'Audit & lineage', description: 'Trace how the desk reached a result and which sources it used.', icon: Activity },
  settings: { nav: 'Provider settings', title: 'Provider settings', description: 'Manage model connections and choose which models the research desk uses.', icon: Settings2 },
}
type Page = keyof typeof pages
type Scope = 'research' | 'shock'
type LocationState = {
  page: Page
  run: string | null
  shock: string | null
  symbol: string | null
  citation: string | null
  scope: Scope
  chatgpt: 'connected' | 'failed' | null
}

function readLocation(): LocationState {
  const url = new URL(window.location.href)
  const hash = url.hash.slice(1)
  const settings = url.searchParams.get('settings') === '1'
  const outcome = settings ? url.searchParams.get('chatgpt') : null
  return {
    page: settings ? 'settings' : Object.hasOwn(pages, hash) ? hash as Page : 'research',
    run: url.searchParams.get('run'),
    shock: url.searchParams.get('shock'),
    symbol: url.searchParams.get('symbol'),
    citation: url.searchParams.get('citation'),
    scope: url.searchParams.get('scope') === 'shock' ? 'shock' : 'research',
    chatgpt: outcome === 'connected' || outcome === 'failed' ? outcome : null,
  }
}

function makeUrl(patch: Partial<Omit<LocationState, 'chatgpt'>>) {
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

function SidebarContent({ current, service, select, companies, symbol, browse, recent, run, openRun, control }: {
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
}) {
  const groups: { name: string; items: Page[] }[] = [
    { name: 'Research', items: ['research', 'forecasts', 'debate', 'evidence'] },
    { name: 'Risk & oversight', items: ['portfolio', 'shocks', 'audit'] },
    { name: 'Workspace', items: ['settings'] },
  ]
  return <>
    <div className="sidebar-head">
      <a className="brand" aria-label="Markinit research desk" href={makeUrl({ page: 'research', citation: null }).href}
        onClick={(event) => followLink(event, () => select('research'))}>
        <span className="brand-icon"><ChartNoAxesCombined size={20} strokeWidth={2} aria-hidden="true" /></span>
        <span className="sidebar-copy">Markinit</span>
      </a>
      {control}
    </div>
    {!!companies.length && <label className="sidebar-company sidebar-copy">
      <span className="sidebar-label">Company recordings</span>
      <select aria-label="Browse company recordings" value={symbol} onChange={(event) => browse(event.target.value)}>
        <option value="" disabled>Choose a company</option>
        {companies.map((company) => <option key={company.symbol} value={company.symbol}>{company.symbol} · {company.name}</option>)}
      </select>
    </label>}
    <nav aria-label="Workspace">
      {groups.map(({ name, items }) => <div className="nav-group" key={name}>
        <p className="sidebar-label sidebar-copy">{name}</p>
        {items.map((page) => {
          const { icon: Icon, nav } = pages[page]
          return <a key={page} aria-label={nav} title={nav} href={makeUrl({ page, citation: null }).href} className="nav-link"
            aria-current={page === current ? 'page' : undefined} onClick={(event) => followLink(event, () => select(page))}>
            <Icon size={18} strokeWidth={1.8} aria-hidden="true" /><span className="sidebar-copy">{nav}</span>
          </a>
        })}
      </div>)}
    </nav>
    {!!recent.length && <nav className="sidebar-history sidebar-copy" aria-label="Recent research">
      <p className="sidebar-label">Recent research</p>
      {recent.map((entry) => <a key={entry.id} className="history-link" aria-current={run === entry.id ? 'true' : undefined}
        href={makeUrl({ page: 'research', run: entry.id, symbol: entry.symbol, shock: null, citation: null, scope: 'research' }).href}
        onClick={(event) => followLink(event, () => openRun(entry))}>
        <History size={15} aria-hidden="true" /><span>{entry.symbol}<small>{entry.id.slice(0, 8)}</small></span>
      </a>)}
    </nav>}
    <div className="sidebar-status" title={'Research service: ' + service}>
      <span className="service-state"><i data-status={service} /><span className="sidebar-copy">Service {service.toLowerCase()}</span></span>
    </div>
  </>
}

function Overview({ company, research, pending, events, connection, go, openEvidence }: {
  company: Company | undefined
  research: CompanyResearch | null
  pending: boolean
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

  return (
    <div className="stack overview">
      <section className="company-banner" aria-labelledby="company-heading">
        <div className="banner-content">
          <div className="banner-tagline"><span>{company?.symbol || 'Indian equities'}</span>{company && <span>{company.sector}</span>}</div>
          <h2 id="company-heading">{company?.name || 'Company research'}</h2>
          <p className="forecast-summary">{forecast && forecast.probability !== null
            ? `The estimated chance of beating ${benchmark} over the next ${forecast.horizon_sessions} trading sessions is ${percent(forecast.probability)}.`
            : pending ? 'The desk is gathering the data needed for a forecast.' : 'A probability estimate will appear when a completed run has sufficient market history.'}</p>
          <div className="banner-actions">
            <button className="button secondary" type="button" onClick={() => go('debate')}><AudioLines size={16} aria-hidden="true" /> Read debate</button>
            <button className="button secondary" type="button" onClick={() => go('shocks')}><FlaskConical size={16} aria-hidden="true" /> Test a shock</button>
          </div>
        </div>
        {research && <div className="banner-status">
          {thesis && <InferenceBadge mode={thesis.mode} />}
          {forecast?.as_of && <p>Forecast as of <time dateTime={forecast.as_of}>{date(forecast.as_of)}</time></p>}
          <p>Educational paper research</p>
        </div>}
      </section>
      <div className="overview-metrics">
        <button className="metric-link" type="button" onClick={() => go('forecasts')}>
          <span className="metric-icon"><Gauge size={18} aria-hidden="true" /></span>
          <Metric label="Outperformance probability" value={forecast ? percent(forecast.probability) : '—'} detail={forecast ? `${forecast.horizon_sessions} sessions vs ${benchmark}` : 'Waiting for a forecast'} />
          <ArrowUpRight size={16} aria-hidden="true" />
        </button>
        <button className="metric-link" type="button" onClick={() => go('evidence')}>
          <span className="metric-icon"><ShieldCheck size={18} aria-hidden="true" /></span>
          <Metric label="Verified passages" value={verified ?? '—'} detail={research ? `${held} withheld · ${research.evidence.length} total` : 'Waiting for verification'} />
          <ArrowUpRight size={16} aria-hidden="true" />
        </button>
        <button className="metric-link" type="button" onClick={() => go('portfolio')}>
          <span className="metric-icon"><BriefcaseBusiness size={18} aria-hidden="true" /></span>
          <Metric label="Paper portfolio cash" value={research ? percent(research.portfolio.cash_weight) : '—'} detail={research ? `${research.portfolio.positions.length} modeled holdings` : 'Waiting for allocation'} />
          <ArrowUpRight size={16} aria-hidden="true" />
        </button>
      </div>
      <div className="overview-grid">
        <MarketChart market={research?.market ?? null} pending={pending} symbol={company?.symbol} />
        <ActivityPanel events={events} pending={pending} connection={connection} open={() => go('audit')} />
      </div>
      <Panel title="Research thesis" detail="Synthesis from the agent debate" action={thesis && <InferenceBadge mode={thesis.mode} />}>
        {thesis ? <>
          <p className="thesis-body">{thesis.summary}</p>
          <div className="ref-block"><h3>Supporting evidence</h3><RefList ids={thesis.evidence_ids} open={openEvidence} /></div>
          <button className="text-button panel-link" type="button" onClick={() => go('debate')}>Read the debate and explanation <ArrowRight size={15} aria-hidden="true" /></button>
        </> : <Empty icon={AudioLines} title={pending ? 'Thesis in progress' : 'No completed thesis'} detail="The desk records a thesis when the agents finish deliberating." />}
      </Panel>
      {research && research.warnings.length > 0 && <Panel title="Data and connector warnings"><ul className="content-list">
        {research.warnings.map((warning, index) => <li key={index}>{warning}</li>)}
      </ul></Panel>}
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
  const main = useRef<HTMLElement>(null)
  const universe = useCompanies()
  const health = useResource<{ status: string }>('health')
  const recorded = useResource<{ run_id: string; symbol: string; executed_at: string; models: string[] } | null>(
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
    if (location.page === 'settings' && new URLSearchParams(window.location.search).get('settings') === '1') {
      window.history.replaceState(window.history.state, '', makeUrl({ page: 'settings' }))
    }
  }, [location])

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
  const displayEvents = displayRun === shock.result ? shock.events : research.events
  const recordedAt = displayRun && ('provenance' in displayRun ? displayRun.provenance?.created_at : displayEvents[0]?.at)
  const recordedReplay = !!replayRun && !startedRuns.has(replayRun)
  const service = health.data?.status === 'ok' ? 'Online' : health.error || health.data ? 'Unavailable' : 'Checking'
  const sidebar = {
    current: page, service, companies: universe.companies, recent, run: location.run,
    symbol: company?.symbol ?? selected,
    select: (target: Page) => go(target),
    browse: (symbol: string) => {
      setChoice('')
      navigate({ page: 'research', symbol, run: null, shock: null, citation: null, scope: 'research' })
    },
    openRun: (entry: RecentRun) => {
      setChoice('')
      navigate({ page: 'research', symbol: entry.symbol, run: entry.id, shock: null, citation: null, scope: 'research' })
    },
  }
  const view = {
    research: <Overview company={company} research={research.result} pending={research.pending} events={research.events} connection={research.connection} go={(target) => go(target)} openEvidence={openEvidence} />,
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
    settings: <SettingsView chatgpt={location.chatgpt} metrics={research.result?.debate.metrics} runId={research.result?.run_id} />,
  }[page]

  return (
    <div className="app" data-sidebar={collapsed ? 'collapsed' : 'expanded'}>
      <a className="skip-link" href="#main-content" onClick={(event) => {
        event.preventDefault()
        document.getElementById('main-content')?.focus()
      }}>Skip to content</a>
      <aside className="sidebar desktop-sidebar" aria-label="Research navigation">
        <SidebarContent {...sidebar} control={<button className="icon-button sidebar-toggle" type="button"
          aria-expanded={!collapsed} aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'} onClick={() => setCollapsed(!collapsed)}>
          {collapsed ? <PanelLeftOpen size={18} aria-hidden="true" /> : <PanelLeftClose size={18} aria-hidden="true" />}
        </button>} />
      </aside>
      <dialog ref={drawer} className="mobile-drawer" id="mobile-navigation" aria-label="Research navigation"
        onClick={(event) => { if (event.target === event.currentTarget) drawer.current?.close() }}>
        <div className="sidebar drawer-body">
          <SidebarContent {...sidebar} control={<button className="icon-button" autoFocus type="button"
            aria-label="Close navigation" onClick={() => drawer.current?.close()}><X size={20} aria-hidden="true" /></button>} />
        </div>
      </dialog>
      <div className="workspace">
        <header className="topbar">
          <div className="topbar-main">
            <button className="icon-button menu-button" type="button" aria-haspopup="dialog"
              aria-controls="mobile-navigation" aria-label="Open navigation" onClick={() => drawer.current?.showModal()}>
              <Menu size={21} aria-hidden="true" />
            </button>
            <div className="breadcrumb"><span>Workspace</span><ChevronRight size={14} aria-hidden="true" /><strong>{pages[page].nav}</strong></div>
          </div>
          {page !== 'settings' && recordedReplay
            ? <Badge value="replay" label={recordedMode === 'mixed'
              ? 'Recorded replay · mixed inference' : 'Recorded replay'} />
            : <span className="paper-label"><span /><span>Paper research</span></span>}
        </header>
        <main ref={main} id="main-content" className="main" tabIndex={-1}>
          <div className="page-head">
            <div><h1>{pages[page].title}</h1><p>{pages[page].description}</p></div>
            {page !== 'settings' && <div className="research-controls" data-expanded={showResearchControls}>
              <button type="button" className="button secondary research-toggle" aria-expanded={showResearchControls}
                aria-controls="research-form" onClick={() => setShowResearchControls(!showResearchControls)}>
                <Radar size={16} aria-hidden="true" /> Research options
              </button>
              <form className="research-form" id="research-form" onSubmit={runResearch}>
                <label className="company-select"><span className="sr-only">Company to research</span>
                  <select value={selected} disabled={!universe.companies.length || sending} onChange={(event) => setChoice(event.target.value)}>
                    {!universe.companies.length && <option value="">{universe.loading ? 'Loading companies…' : 'No companies'}</option>}
                    {universe.companies.map((item) => <option key={item.symbol} value={item.symbol}>{item.symbol} · {item.name}</option>)}
                  </select>
                </label>
                <button className="button primary" type="submit" disabled={!selected || sending || postingShock || research.pending}>
                  {sending || research.pending ? <LoaderCircle size={17} className="spin" aria-hidden="true" /> : <Radar size={17} aria-hidden="true" />}
                  {sending || research.pending ? 'Research running' : 'Run research'}
                </button>
                <label className="checkbox-label refresh"><input type="checkbox" checked={refresh} onChange={(event) => setRefresh(event.target.checked)} /> Refresh source data</label>
              </form>
            </div>}
          </div>
          {page !== 'settings' && <>
            {recordedReplay && recordedAt && <p className="recorded-meta muted">
              Recorded {timestamp(recordedAt)}
              {Array.from(new Set(displayEvents.flatMap(event => event.inference?.source === 'live' && event.inference.model
                ? [event.inference.model] : []))).map(model => <span key={model}> · {model}</span>)}
            </p>}
            {page === 'research' && !location.run && !sending && recorded.data === undefined && !recorded.error && <Loading text="Looking for a recorded analysis" />}
            {recorded.error && <Notice text={recorded.error} retry={recorded.reload} />}
            {page === 'research' && !location.run && recorded.data === null && <p className="recorded-meta muted">No completed recording is available for this company. Run research to start an analysis.</p>}
            {sending && <p className="muted" role="status">Research is in progress. Open the audit trail when the run finishes.</p>}
            {universe.error && <Notice text={'Company list: ' + universe.error} retry={universe.reload} />}
            {submitError && <Notice text={submitError} />}
            {errorRun.error && <Notice text={errorRun.error} retry={errorRun.state === 'failed' ? undefined : errorRun.reload} />}
            {pagePending && <Loading text={page === 'shocks' || scopedShock ? 'Shock evaluation in progress' : 'Research run in progress'} />}
          </>}
          {view}
        </main>
      </div>
    </div>
  )
}
