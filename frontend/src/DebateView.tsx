import { Activity, Bot, Gavel, TrendingDown, TrendingUp, Calculator, SearchCheck, Volume2, Square } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useResource } from './api'
import type { Argument, Debate, InferenceTrace, ModelMetrics, Role, RunEvent, Thesis } from './contracts'
import { Badge, Empty, InferenceBadge, Metric, Panel, RefList, number, timestamp } from './ui'

const roles: Record<Role, { label: string; icon: typeof Bot }> = {
  bull: { label: 'Bull', icon: TrendingUp },
  bear: { label: 'Bear', icon: TrendingDown },
  quant: { label: 'Quant', icon: Calculator },
  skeptic: { label: 'Skeptic', icon: SearchCheck },
  judge: { label: 'Judge', icon: Gavel },
}

export type VoiceRun = { kind: 'research' | 'shock'; id: string }

export function Explanation({ thesis, voiceRun }: { thesis: Thesis; voiceRun?: VoiceRun }) {
  const [language, setLanguage] = useState<'en' | 'hi'>('en')
  const [speechStatus, setSpeechStatus] = useState('')
  const [speaking, setSpeaking] = useState(false)
  const activeSpeech = useRef<SpeechSynthesisUtterance | null>(null)
  const playback = useRef<HTMLAudioElement | null>(null)
  const request = useRef<AbortController | null>(null)
  const audioUrl = useRef('')
  const [recording, setRecording] = useState('')
  const [preparing, setPreparing] = useState(false)
  const [preferBrowser, setPreferBrowser] = useState(false)
  const speech = useResource<string[]>(voiceRun ? 'voice/languages' : null)
  const text = language === 'en' ? thesis.explanation_en : thesis.explanation_hi
  const lang = language === 'en' ? 'en-IN' : 'hi-IN'
  const supported = typeof window !== 'undefined'
    && 'speechSynthesis' in window && 'SpeechSynthesisUtterance' in window
  const serverVoice = !!voiceRun && speech.data?.includes(language) && !preferBrowser

  useEffect(() => () => {
    request.current?.abort()
    if (audioUrl.current) URL.revokeObjectURL(audioUrl.current)
    if (activeSpeech.current) {
      activeSpeech.current = null
      window.speechSynthesis.cancel()
    }
  }, [])

  function stop() {
    request.current?.abort()
    playback.current?.pause()
    if (audioUrl.current) URL.revokeObjectURL(audioUrl.current)
    audioUrl.current = ''
    setRecording('')
    setPreparing(false)
    if (activeSpeech.current) {
      activeSpeech.current = null
      window.speechSynthesis.cancel()
    }
    setSpeaking(false)
    setSpeechStatus('')
  }

  async function readAloud() {
    if (!text) return
    if (serverVoice && voiceRun) {
      const controller = new AbortController()
      request.current = controller
      setSpeechStatus('')
      setPreparing(true)
      try {
        const response = await fetch(`/api/voice/${voiceRun.kind}/${voiceRun.id}/${language}`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}', signal: controller.signal,
        })
        if (!response.ok) {
          const body = await response.json().catch(() => null)
          throw new Error(typeof body?.detail === 'string' ? body.detail : 'Narration is unavailable.')
        }
        const blob = await response.blob()
        if (!controller.signal.aborted) {
          audioUrl.current = URL.createObjectURL(blob)
          setRecording(audioUrl.current)
        }
      } catch (error) {
        if (!controller.signal.aborted) setSpeechStatus(error instanceof Error ? error.message : 'Narration is unavailable.')
      } finally {
        if (request.current === controller) {
          request.current = null
          setPreparing(false)
        }
      }
      return
    }
    if (!supported) return
    if (speaking) {
      stop()
      return
    }
    const player = window.speechSynthesis
    const voices = player.getVoices()
    const voice = voices.find(item => item.lang.toLowerCase() === lang.toLowerCase())
      ?? voices.find(item => item.lang.toLowerCase().startsWith(language))
    if (language === 'hi' && voices.length && !voice) {
      setSpeechStatus('This device has no Hindi speech voice.')
      return
    }
    const speech = new SpeechSynthesisUtterance(text)
    speech.lang = lang
    if (voice) speech.voice = voice
    const finished = () => {
      if (activeSpeech.current !== speech) return
      activeSpeech.current = null
      setSpeaking(false)
    }
    speech.onend = finished
    speech.onerror = () => {
      if (activeSpeech.current !== speech) return
      finished()
      setSpeechStatus('This browser could not read the explanation aloud.')
    }
    activeSpeech.current = speech
    setSpeechStatus('')
    setSpeaking(true)
    player.speak(speech)
  }

  function changeLanguage(next: 'en' | 'hi') {
    if (next !== language) stop()
    setSpeechStatus('')
    setLanguage(next)
  }

  return (
    <div className="explanation">
      <div className="explanation-head">
        <h3>Explanation</h3>
        <div className="segments" aria-label="Explanation language">
          <button type="button" aria-pressed={language === 'en'} onClick={() => changeLanguage('en')}>English</button>
          <button type="button" lang="hi" aria-pressed={language === 'hi'} onClick={() => changeLanguage('hi')}>हिन्दी</button>
        </div>
      </div>
      <p lang={language}>{text || (language === 'hi' ? 'व्याख्या उपलब्ध नहीं है।' : 'Explanation unavailable.')}</p>
      {(supported || serverVoice) && text && !recording && <button className="text-button read-aloud" type="button" disabled={preparing} onClick={() => void readAloud()}>
        {speaking ? <Square size={15} aria-hidden="true" /> : <Volume2 size={15} aria-hidden="true" />}
        {preparing ? 'Preparing audio' : speaking ? 'Stop reading' : 'Read aloud'}
      </button>}
      {recording && <div>
        <audio ref={playback} src={recording} controls aria-label="Explanation narration"
          onError={() => setSpeechStatus('This device could not play the recorded audio.')} />
        <button type="button" className="text-button read-aloud" onClick={stop}>Stop audio</button>
      </div>}
      {serverVoice && supported && !recording && !preparing && <button type="button" className="text-button read-aloud"
        onClick={() => { setPreferBrowser(true); setSpeechStatus('') }}>Use device voice</button>}
      {speechStatus && <p className="muted" role="status">{speechStatus}</p>}
    </div>
  )
}

function InferenceDetail({ trace, compact = false, archived = false }: {
  trace: InferenceTrace
  compact?: boolean
  archived?: boolean
}) {
  const labels = { live: archived ? 'Archived provider response' : 'Provider response', cache: 'Cached model response', fallback: 'Deterministic fallback' }
  const identity = [trace.provider, trace.model].filter(Boolean).join(' · ')
  const usage = !compact && trace.latency_ms !== null
    ? `${number(trace.latency_ms)} ms${trace.input_tokens !== null && trace.output_tokens !== null
      ? ` · ${number(trace.input_tokens)} in · ${number(trace.output_tokens)} out` : ''}`
    : null
  return <p className="muted">{[labels[trace.source], identity, usage, trace.failure].filter(Boolean).join(' · ')}</p>
}

export function EventList({ events, compact = false }: { events: RunEvent[]; compact?: boolean }) {
  if (!events.length) return null
  return (
    <ol className={compact ? 'timeline compact' : 'timeline'}>
      {events.map((event, index) => (
        <li key={event.seq > 0 ? 'seq-' + event.seq : 'event-' + index}>
          <span className="timeline-dot" data-value={event.state} />
          <div>
            <div className="event-head"><strong>{event.actor}</strong><span>{event.stage}</span><Badge value={event.state} /></div>
            <p>{event.message}</p>
            {event.inference && <InferenceDetail trace={event.inference} compact={compact} archived={Boolean(event.archived_from)} />}
            {!compact && event.argument && <code>Argument {event.argument.id}</code>}
          </div>
          <time dateTime={event.at}>{compact ? new Intl.DateTimeFormat('en-IN', {
            hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false, timeZone: 'Asia/Kolkata',
          }).format(new Date(event.at)) : timestamp(event.at)}</time>
        </li>
      ))}
    </ol>
  )
}

export function argumentAnchor(id: string) {
  return 'argument-' + encodeURIComponent(id)
}

function openArgument(id: string) {
  const entry = document.getElementById(argumentAnchor(id))
  entry?.focus()
}

export function ModelUsage({ metrics, detail }: { metrics?: ModelMetrics; detail?: string }) {
  return <Panel title="Model usage" detail={detail}>
    {metrics ? <div className="metric-grid four">
      <Metric label="Requests" value={number(metrics.requests)} detail={`${number(metrics.failures)} failures`} />
      <Metric label="Cache hits" value={number(metrics.cache_hits)} />
      <Metric label="Tokens" value={number(metrics.input_tokens + metrics.output_tokens)} detail={`${number(metrics.input_tokens)} in · ${number(metrics.output_tokens)} out`} />
      <Metric label="Cumulative call latency" value={`${number(metrics.latency_ms)} ms`} detail={metrics.estimated_cost_usd === null ? 'Cost unavailable' : `Estimated cost $${metrics.estimated_cost_usd.toPrecision(3)} USD`} />
    </div> : <Empty icon={Bot} title="No model usage recorded" detail="Open a completed research run to see its debate metrics." />}
  </Panel>
}

export function DebateView({ debate, events, pending, openEvidence, voiceRun }: {
  debate?: Debate
  events: RunEvent[]
  pending: boolean
  openEvidence: (id: string) => void
  voiceRun?: VoiceRun
}) {
  const liveArguments = new Map<string, Argument>()
  const execution = new Map<string, RunEvent>()
  events.forEach(event => {
    const { argument, inference } = event
    if (!argument) return
    liveArguments.set(argument.id, argument)
    if (inference) execution.set(argument.id, event)
  })
  const argumentsShown = debate?.arguments ?? [...liveArguments.values()]
  const [role, setRole] = useState<Role | 'all'>('all')
  const visible = role === 'all' ? argumentsShown : argumentsShown.filter((argument) => argument.role === role)
  const thesis = debate?.thesis

  function showArgument(id: string) {
    setRole('all')
    requestAnimationFrame(() => openArgument(id))
  }

  return (
    <div className="stack">
      {thesis && (
        <Panel title="Final thesis" action={<InferenceBadge mode={thesis.mode} />}>
          <p className="muted">{{
            frontier: 'Model responses supplied all openings, challenges, revisions, and the judgment.',
            mixed: events.some(event => event.archived_from)
              ? 'The six analyst responses come from the original run. A fresh model judged the same inputs.'
              : 'This debate combined model responses with cached stages or deterministic logic. The activity log shows each stage.',
            deterministic: 'The debate used source screening and quantitative rules.',
            replayed: 'This debate reused validated responses from a prior run.',
          }[thesis.mode]}</p>
          <p className="thesis-body">{thesis.summary}</p>
          <div className="thesis-meta">
            <div><h3>Supporting evidence</h3><RefList ids={thesis.evidence_ids} open={openEvidence} /></div>
          </div>
          {thesis.argument_ids.length > 0 && <div className="ref-block"><h3>Contributing arguments</h3><RefList ids={thesis.argument_ids} open={showArgument} /></div>}
          {thesis.disagreements.length > 0 && <details className="expandable" open>
            <summary>Open disagreements</summary><ul className="content-list">{thesis.disagreements.map((item, index) => <li key={index}>{item}</li>)}</ul>
          </details>}
          <Explanation key={voiceRun?.id} thesis={thesis} voiceRun={voiceRun} />
        </Panel>
      )}
      <Panel title={pending ? 'Live agent debate' : 'Debate record'} detail="Arguments, challenges, and evidence references." action={
        argumentsShown.length > 0 && <label className="inline-select"><span>Role</span><select value={role} onChange={(event) => setRole(event.target.value as Role | 'all')}>
          <option value="all">All roles</option>
          {Object.entries(roles).map(([key, item]) => <option key={key} value={key}>{item.label}</option>)}
        </select></label>
      }>
        {!visible.length ? (
          <Empty icon={Bot} title={pending ? 'Waiting for the first argument' : 'No arguments to display'} detail={pending ? 'Incoming arguments appear as the run streams events.' : undefined} />
        ) : <ol className="argument-list">
          {visible.map((item) => {
            const { label, icon: Icon } = roles[item.role]
            const event = execution.get(item.id)
            return (
              <li key={item.id} id={argumentAnchor(item.id)} tabIndex={-1}>
                <span className="role-icon" data-role={item.role}><Icon size={19} aria-hidden="true" /></span>
                <div className="argument-body">
                  <div className="argument-title"><h3>{label}</h3><span>Round {item.round}</span><Badge value={item.stance} /></div>
                  <code>{item.id}</code>
                  {event?.inference && <InferenceDetail trace={event.inference} archived={Boolean(event.archived_from)} />}
                  <p>{item.analysis}</p>
                  {!!item.claims?.length && <div className="ref-block"><h4>Evidence-backed statements</h4>
                    {item.claims.map((claim) => <details className="claim-detail" key={claim.id}>
                      <summary>{claim.statement}</summary>
                      {claim.quote !== claim.statement && <blockquote>{claim.quote}</blockquote>}
                      <button type="button" className="text-button" onClick={() => openEvidence(claim.evidence_id)}>Inspect source and verification</button>
                    </details>)}
                  </div>}
                  <RefList ids={item.evidence_ids} open={openEvidence} />
                  {item.challenges.length > 0 && <div className="ref-block"><h4>Challenges</h4><RefList ids={item.challenges} open={showArgument} /></div>}
                  {item.revises && <div className="ref-block"><h4>Revises</h4><RefList ids={[item.revises]} open={showArgument} /></div>}
                </div>
              </li>
            )
          })}
        </ol>}
      </Panel>
      {debate && <ModelUsage metrics={debate.metrics} />}
    </div>
  )
}

export function ActivityPanel({ events, pending, connection, open }: {
  events: RunEvent[]
  pending: boolean
  connection: string
  open: () => void
}) {
  return (
    <Panel title="Run activity" detail={pending && connection === 'reconnecting' ? 'Reconnecting to run events' : 'Research and verification events'}
      action={pending && <Badge value={connection === 'live' ? 'live' : 'running'} />}>
      {events.length ? <EventList events={events.slice(-5).reverse()} compact /> : (
        <Empty icon={Activity} title={pending ? 'Waiting for events' : 'No research activity'} detail="Research activity appears when events are available." />
      )}
      {events.length > 0 && <button className="text-button panel-link" type="button" onClick={open}>View audit trail <span aria-hidden="true">↗</span></button>}
    </Panel>
  )
}
