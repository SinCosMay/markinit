import {
  Activity, ArrowRight, ArrowUpRight, AudioLines, BriefcaseBusiness, ChartNoAxesCombined,
  ChevronRight, Fingerprint, FlaskConical, Gauge, LoaderCircle, Radar, Settings2, ShieldCheck,
} from 'lucide-react'
import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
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
import { Badge, Empty, InferenceBadge, Loading, Metric, Notice, Panel, RefList, percent, timestamp } from './ui'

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

function SideNav({ current, service, select }: { current: Page; service: string; select: (page: Page) => void }) {
  const groups: { name: string; items: Page[] }[] = [
    { name: 'Research', items: ['research', 'forecasts', 'debate', 'evidence'] },
    { name: 'Risk & oversight', items: ['portfolio', 'shocks', 'audit'] },
    { name: 'Workspace', items: ['settings'] },
  ]
  return <aside className="sidebar">
    <a className="brand" href={makeUrl({ page: 'research', citation: null }).href} onClick={(event) => {
      if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
      event.preventDefault()
      select('research')
    }}>
      <span className="brand-icon"><ChartNoAxesCombined size={22} strokeWidth={2.2} aria-hidden="true" /></span>
      <span>Markinit<small>Equity intelligence</small></span>
    </a>
    <nav aria-label="Workspace">
      {groups.map(({ name, items }) => <div className="nav-group" key={name}>
        <p>{name}</p>
        {items.map((page) => {
          const { icon: Icon, nav } = pages[page]
          return <a key={page} href={makeUrl({ page, citation: null }).href} className="nav-link" aria-current={page === current ? 'page' : undefined} onClick={(event) => {
            if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
            event.preventDefault()
            select(page)
          }}>
            <Icon size={18} strokeWidth={1.8} aria-hidden="true" /><span>{nav}</span>
            {page === current && <ChevronRight className="nav-arrow" size={15} aria-hidden="true" />}
          </a>
        })}
      </div>)}
    </nav>
    <div className="sidebar-status">
      <span className="sidebar-status-icon"><Radar size={18} aria-hidden="true" /></span>
      <div><strong>Research service</strong><span className="service-state"><i data-status={service} />{service}</span></div>
    </div>
  </aside>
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
  const verified = research?.evidence.filter((item) => item.status === 'verified').length
  const held = research?.evidence.filter(withheld).length
  const thesis = research?.debate.thesis

  return (
    <div className="stack overview">
      <section className="company-banner" aria-label="Company snapshot">
        <div className="banner-content">
          <div className="banner-tagline"><span>{company?.symbol || 'INDIAN EQUITIES'}</span>{company && <span>{company.sector}</span>}</div>
          <h2>{company?.name || 'Equity research workspace'}</h2>
          <p>{company?.bse_code ? `BSE ${company.bse_code}` : 'Indian equity universe'}</p>
        </div>
        <div className="banner-status">
          <Badge value={research ? 'snapshot ready' : pending ? 'running' : 'awaiting run'} />
          {research && <code title={research.run_id}>{research.run_id}</code>}
        </div>
      </section>
      <div className="overview-metrics">
        <button className="metric-link" type="button" onClick={() => go('forecasts')}>
          <span className="metric-icon"><Gauge size={18} aria-hidden="true" /></span>
          <Metric label="Outperformance probability" value={forecast ? percent(forecast.probability) : '—'} detail={forecast ? `${forecast.horizon_sessions} sessions vs ${forecast.benchmark}` : 'Waiting for a forecast'} />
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
  const universe = useCompanies()
  const health = useResource<{ status: string }>('health')
  const recorded = useResource<{ run_id: string; symbol: string; executed_at: string; models: string[] } | null>(
    !location.run && !location.shock && location.page === 'research'
      ? 'recorded' + (location.symbol ? '?symbol=' + encodeURIComponent(location.symbol) : '') : null,
  )
  const research = useRun<CompanyResearch>('research', location.run)
  const shock = useRun<ShockResult>('shocks', location.shock)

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
    if (resetScroll) window.scrollTo({ top: 0 })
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
  const replayRun = errorRun.result && ('run_id' in errorRun.result ? errorRun.result.run_id : errorRun.result.id)
  const recordedReplay = !!replayRun && !startedRuns.has(replayRun)
  const service = health.data?.status === 'ok' ? 'Online' : health.error || health.data ? 'Unavailable' : 'Checking'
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
    <div className="app">
      <a className="skip-link" href="#main-content" onClick={(event) => {
        event.preventDefault()
        document.getElementById('main-content')?.focus()
      }}>Skip to content</a>
      <SideNav current={page} service={service} select={(target) => go(target)} />
      <div className="workspace">
        <header className="topbar">
          <div className="breadcrumb"><span>Workspace</span><ChevronRight size={14} aria-hidden="true" /><strong>{pages[page].nav}</strong></div>
          {page !== 'settings' && recordedReplay
            ? <Badge value="replay" label={research.result?.debate.thesis.mode === 'mixed'
              ? 'Recorded replay · mixed inference' : 'Recorded replay'} />
            : <span className="paper-label"><span /><span>Paper research</span></span>}
        </header>
        <main id="main-content" className="main" tabIndex={-1}>
          <div className="page-head">
            <div><h1>{pages[page].title}</h1><p>{pages[page].description}</p></div>
            {page !== 'settings' && <form className="research-form" onSubmit={runResearch}>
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
            </form>}
          </div>
          {page !== 'settings' && <>
            {recordedReplay && research.result?.provenance && <p className="muted">
              Recorded {timestamp(research.result.provenance.created_at)}
              {Array.from(new Set(research.events.flatMap(event => event.inference?.source === 'live' && event.inference.model
                ? [event.inference.model] : []))).map(model => <span key={model}> · {model}</span>)}
            </p>}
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
