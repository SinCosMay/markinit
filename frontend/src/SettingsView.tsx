import { useId, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { api, errorMessage, useResource } from './api'
import type {
  ConnectionTest, ModelChoice, ModelMetrics, ModelRole, ModelSelection, ProviderConnection,
  ProviderId, ProviderModel, ProviderSettings, ReasoningEffort,
} from './contracts'
import { ModelUsage } from './DebateView'
import { Badge, DataTable, Loading, Notice, Panel, SourceLink } from './ui'

const roles: [ModelRole, string][] = [
  ['bull', 'Bull'], ['bear', 'Bear'], ['quant', 'Quant'], ['skeptic', 'Skeptic'],
  ['judge', 'Judge'], ['extraction', 'Extraction'], ['verification', 'Verification'], ['explanation', 'Explanation'],
]
const modelIdPattern = String.raw`[A-Za-z0-9][A-Za-z0-9._:\/\-]{0,159}`
const effortLabel: Record<ReasoningEffort, string> = {
  minimal: 'Minimal', low: 'Low', medium: 'Medium', high: 'High', xhigh: 'Extra high',
}

type ChatGPTOutcome = 'connected' | 'failed' | null
type Area = 'connections' | 'routing'
type Feedback = { text: string; error?: boolean }
type SettingsAction = (task: () => Promise<Feedback>, fallbackError?: string) => void

function sendSettings<T>(path: string, method: 'PUT' | 'POST', data: object) {
  return api<T>(path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  })
}

function providerStatus(provider: ProviderConnection) {
  if (!provider.available) return 'Endpoint unavailable'
  if (!provider.connected && provider.status === 'disconnected') {
    return provider.id === 'gemini-adc' && provider.auth_methods.includes('application_default')
      ? 'Not verified' : 'Disconnected'
  }
  return provider.status
}

function ProviderStatus({ provider }: { provider: ProviderConnection }) {
  return <span className="settings-badges">
    <Badge value={providerStatus(provider)} />
    {provider.managed && <Badge value="server managed" />}
  </span>
}

function ResultNotice({ feedback }: { feedback?: Feedback }) {
  if (!feedback) return null
  return feedback.error ? <Notice text={feedback.text} /> : <p className="settings-result" role="status">{feedback.text}</p>
}

function modelChoice(provider: ProviderConnection, choice: ModelChoice) {
  const model = provider.models.find((entry) => entry.id === choice.model)
  return model && choice.effort && !model.reasoning_efforts.includes(choice.effort)
    ? { ...choice, effort: null } : choice
}

function ModelFields({ provider, choice, onChange }: {
  provider: ProviderConnection
  choice: ModelChoice
  onChange: (value: ModelChoice) => void
}) {
  const listId = useId()
  const model = provider.models.find((entry) => entry.id === choice.model)
  const effort = modelChoice(provider, choice).effort
  const options = model?.reasoning_efforts ?? (effort ? [effort] : [])

  return <>
    <label className="settings-field">
      <span>Model ID</span>
      <input value={choice.model} onChange={(event) => onChange({ ...choice, model: event.target.value, effort: null })}
        list={provider.models.length ? listId : undefined} pattern={modelIdPattern} maxLength={160}
        autoComplete="off" spellCheck={false} required />
      {provider.models.length > 0 && <datalist id={listId}>
        {provider.models.map((entry) => <option key={entry.id} value={entry.id} label={entry.label} />)}
      </datalist>}
    </label>
    <label className="settings-field">
      <span>Reasoning effort</span>
      <select value={effort ?? ''} disabled={!options.length}
        onChange={(event) => onChange({ ...choice, effort: event.target.value as ReasoningEffort || null })}>
        <option value="">Model default</option>
        {options.map((value) => <option key={value} value={value}>
          {effortLabel[value]}{!model && ' (saved)'}
        </option>)}
      </select>
    </label>
  </>
}

function ProfileFields({ label, providers, choice, onChange, inherited }: {
  label: string
  providers: ProviderConnection[]
  choice: ModelChoice | null
  onChange: (value: ModelChoice | null) => void
  inherited?: boolean
}) {
  const provider = providers.find(({ id }) => id === choice?.provider)
  return <fieldset className="settings-profile">
    <legend>{label}</legend>
    <div className="settings-fields">
      <label className="settings-field">
        <span>Provider</span>
        <select value={choice?.provider ?? ''} onChange={(event) => {
          const next = providers.find(({ id }) => id === event.target.value)
          onChange(next ? { provider: next.id, model: '', effort: null } : null)
        }}>
          <option value="">{inherited ? 'Use default' : 'No default'}</option>
          {providers.filter((item) => item.available || item.id === choice?.provider).map((item) => (
            <option key={item.id} value={item.id}>{item.label}</option>
          ))}
        </select>
      </label>
      {choice && provider && <ModelFields provider={provider} choice={choice} onChange={onChange} />}
    </div>
  </fieldset>
}

function ProviderControls({ provider, initialModel, busy, run, replace, update }: {
  provider: ProviderConnection
  initialModel: ModelChoice | undefined
  busy: boolean
  run: SettingsAction
  replace: (data: ProviderSettings) => void
  update: (id: ProviderId, patch: Partial<ProviderConnection>) => void
}) {
  const keyInput = useRef<HTMLInputElement>(null)
  const [trial, setTrial] = useState(initialModel)
  const choice = trial ?? { provider: provider.id, model: provider.models[0]?.id ?? '', effort: null }
  const { id, auth_methods: methods } = provider
  const adc = methods.includes('application_default')
  const canProbe = provider.available && (provider.connected || adc)
  const loopback = window.location.protocol === 'http:' && window.location.hostname === '127.0.0.1'

  function saveKey(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const input = keyInput.current
    if (!input || busy) return
    run(async () => {
      const request = sendSettings<ProviderSettings>('settings/credentials/' + id, 'PUT', { api_key: input.value })
      input.value = ''
      replace(await request)
      return { text: 'API key saved. Discover models or test the connection.' }
    }, 'The API key could not be saved. Check the key format and try again.')
  }

  return <div className="settings-connection">
    <div className="settings-connection-head">
      <h3>{provider.label}</h3><ProviderStatus provider={provider} />
    </div>
    {provider.managed && <p className="muted">The server supplies credentials for this provider. You can use a local API key as an override.</p>}
    {!provider.available && <p className="muted">Set the provider endpoint in the server configuration to connect.</p>}
    {provider.available && methods.includes('api_key') && <form onSubmit={saveKey} className="settings-key-form" autoComplete="off">
      <label className="settings-field">
        <span>{provider.managed ? 'Local API key override' : 'API key'}</span>
        <input ref={keyInput} type="password" autoComplete="off" spellCheck={false} required
          minLength={8} maxLength={2048} disabled={busy} />
      </label>
      <button type="submit" className="button secondary" disabled={busy}>Save API key</button>
    </form>}
    {provider.available && methods.includes('oauth') && (loopback ? <>
      {busy ? <button className="button secondary" type="button" disabled>Continue with ChatGPT</button> :
        <a className="button secondary" href="/api/settings/oauth/chatgpt/start">Continue with ChatGPT</a>}
    </> : <p className="muted">Open the desk at its configured 127.0.0.1 address over HTTP to connect ChatGPT.</p>)}
    {provider.available && adc && <div className="settings-adc">
      <p>Enable <code>MARKINIT_GOOGLE_ADC=1</code> on the local server. Run <code>gcloud auth application-default login</code> as the user running the server, then connect and discover models.</p>
      <SourceLink url="https://docs.cloud.google.com/docs/authentication/set-up-adc-local-dev-environment" label="Google sign-in instructions" />
      <button type="button" className="button secondary" disabled={busy} onClick={() => run(async () => {
        replace(await sendSettings<ProviderSettings>('settings/google/connect', 'POST', {}))
        return { text: 'Google credentials enabled. Discover models or test the connection to verify access.' }
      })}>Connect Google credentials</button>
    </div>}
    <div className="settings-actions">
      {canProbe && <button type="button" className="button secondary" disabled={busy} onClick={() => run(async () => {
        const { models } = await api<{ models: ProviderModel[] }>('settings/models/' + id)
        update(id, { models, connected: true, status: 'catalog available' })
        return { text: models.length ? `${models.length} models available.` : 'The provider returned no models.' }
      })}>{provider.models.length ? 'Refresh models' : 'Discover models'}</button>}
      {(provider.connected || (provider.available && adc)) && <button type="button" className="button secondary" disabled={busy} onClick={() => run(async () => {
        replace(await api<ProviderSettings>('settings/credentials/' + id, { method: 'DELETE' }))
        setTrial(undefined)
        return { text: provider.managed ? 'Local key removed. The server-managed connection is active.' : 'Provider disconnected.' }
      })}>{provider.managed ? 'Remove local key' : 'Disconnect'}</button>}
    </div>
    {canProbe && <form className="settings-test" onSubmit={(event) => {
      event.preventDefault()
      if (busy) return
      run(async () => {
        const { model, effort } = modelChoice(provider, choice)
        const result = await sendSettings<ConnectionTest>('settings/test/' + id, 'POST', { model, effort })
        update(id, { connected: true, status: result.status })
        return result.ok
          ? { text: `Connection verified for ${model}.` }
          : { text: `The connection test failed for ${model}.`, error: true }
      })
    }}>
      <fieldset disabled={busy}>
        <legend>Test a model</legend>
        <div className="settings-fields">
          <ModelFields provider={provider} choice={choice} onChange={setTrial} />
          <button type="submit" className="button secondary" disabled={!choice.model}>Test connection</button>
        </div>
      </fieldset>
    </form>}
  </div>
}

function EditableSettings({ initial, chatgpt }: { initial: ProviderSettings; chatgpt: ChatGPTOutcome }) {
  const [settings, setSettings] = useState(initial)
  const [selection, setSelection] = useState<ModelSelection>({ default: initial.default, roles: initial.roles })
  const [active, setActive] = useState<ProviderId | undefined>(chatgpt ? 'chatgpt' : initial.providers[0]?.id)
  const [pending, setPending] = useState<Area>()
  const [feedback, setFeedback] = useState<Partial<Record<Area, Feedback>>>({})
  const { providers } = settings
  const provider = providers.find(({ id }) => id === active)

  async function perform(area: Area, task: () => Promise<Feedback>, fallbackError?: string) {
    if (pending) return
    setPending(area)
    setFeedback((previous) => ({ ...previous, [area]: undefined }))
    try {
      const result = await task()
      setFeedback((previous) => ({ ...previous, [area]: result }))
    } catch (error) {
      setFeedback((previous) => ({ ...previous, [area]: { text: fallbackError ?? errorMessage(error), error: true } }))
    } finally {
      setPending(undefined)
    }
  }

  function saveProfiles(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    function normalize(choice: ModelChoice) {
      const current = providers.find(({ id }) => id === choice.provider)
      return current ? modelChoice(current, choice) : choice
    }
    void perform('routing', async () => {
      const next: ModelSelection = { default: selection.default && normalize(selection.default), roles: {} }
      for (const [role] of roles) {
        const choice = selection.roles[role]
        if (choice) next.roles[role] = normalize(choice)
      }
      const data = await sendSettings<ProviderSettings>('settings', 'PUT', next)
      setSettings(data)
      setSelection({ default: data.default, roles: data.roles })
      return { text: 'Model assignments saved.' }
    })
  }

  const storage = {
    encrypted: 'Local API keys are stored in an encrypted file.',
    session: 'Local API keys stay in memory until the server restarts.',
    unavailable: 'The local API key vault is unavailable. Check the server configuration.',
    server: 'Provider connections are managed by the server.',
  }[settings.storage]

  return <>
    <Panel title="Provider connections" detail={storage}>
      <div className="settings-provider-grid">
        <div className="settings-provider-list" role="group" aria-label="Choose a provider">
          {providers.map((item) => <button type="button" key={item.id} aria-pressed={item.id === active}
            disabled={!!pending} onClick={() => {
              setActive(item.id)
              setFeedback((previous) => ({ ...previous, connections: undefined }))
            }}>
            <span>{item.label}</span><ProviderStatus provider={item} />
          </button>)}
        </div>
        {provider && <ProviderControls key={provider.id} provider={provider} busy={!!pending}
          initialModel={[selection.default, ...Object.values(selection.roles)].find((item) => item?.provider === provider.id) ?? undefined}
          run={(task, fallbackError) => void perform('connections', task, fallbackError)} replace={setSettings}
          update={(id, patch) => setSettings((current) => ({
            ...current, providers: current.providers.map((item) => item.id === id ? { ...item, ...patch } : item),
          }))} />}
      </div>
      {pending === 'connections' && <Loading text="Updating provider connection" />}
      <ResultNotice feedback={feedback.connections} />
    </Panel>
    <Panel title="Model assignments" detail="Assignments survive server restarts. Roles inherit the default model unless you assign their own.">
      <form className="settings-model-form" onSubmit={saveProfiles}>
        <fieldset className="settings-model-grid" disabled={!!pending} aria-label="Model assignments">
          <ProfileFields label="Default" providers={providers} choice={selection.default}
            onChange={(choice) => setSelection((current) => ({ ...current, default: choice }))} />
          {roles.map(([role, label]) => <ProfileFields key={role} label={label} providers={providers}
            choice={selection.roles[role] ?? null} inherited onChange={(choice) => setSelection((current) => {
              const next = { ...current.roles }
              if (choice) next[role] = choice
              else delete next[role]
              return { ...current, roles: next }
            })} />)}
        </fieldset>
        <button type="submit" className="button primary" disabled={!!pending}>Save model assignments</button>
      </form>
      {pending === 'routing' && <Loading text="Saving model assignments" />}
      <ResultNotice feedback={feedback.routing} />
    </Panel>
  </>
}

function ReadOnlySettings({ settings }: { settings: ProviderSettings }) {
  const labels = new Map(settings.providers.map(({ id, label }) => [id, label]))
  const rows: [string, ModelChoice | undefined | null][] = [
    ['Default', settings.default], ...roles.map(([role, label]): [string, ModelChoice | undefined] => [label, settings.roles[role]]),
  ]
  return <>
    <Panel title="Provider connections" detail="The deployment operator manages connections and model assignments on the server.">
      <DataTable label="Provider connections" headers={['Provider', 'Status']}>
        {settings.providers.map((provider) => <tr key={provider.id}>
          <th scope="row">{provider.label}</th><td><ProviderStatus provider={provider} /></td>
        </tr>)}
      </DataTable>
    </Panel>
    <Panel title="Model assignments">
      <DataTable label="Model assignments" headers={['Role', 'Provider', 'Model', 'Reasoning effort']}>
        {rows.map(([label, choice]) => <tr key={label}>
          <th scope="row">{label}</th>
          {choice ? <>
            <td>{labels.get(choice.provider) ?? choice.provider}</td>
            <td><code>{choice.model}</code></td>
            <td>{choice.effort ? effortLabel[choice.effort] : 'Model default'}</td>
          </> : <td colSpan={3}>{label === 'Default' ? 'No default configured' : 'Uses default'}</td>}
        </tr>)}
      </DataTable>
    </Panel>
  </>
}

export default function SettingsView({ chatgpt, metrics, runId }: {
  chatgpt: ChatGPTOutcome
  metrics?: ModelMetrics
  runId?: string
}) {
  const { data, error, reload } = useResource<ProviderSettings>('settings')
  return <div className="stack">
    {chatgpt === 'connected' && <ResultNotice feedback={{ text: 'ChatGPT connected. Discover models or test the connection.' }} />}
    {chatgpt === 'failed' && <Notice text="ChatGPT sign-in could not be completed. Start sign-in again from the ChatGPT provider." />}
    {error ? <Notice text={error} retry={reload} /> : data
      ? data.editable ? <EditableSettings initial={data} chatgpt={chatgpt} /> : <ReadOnlySettings settings={data} />
      : <Loading text="Loading provider settings" />}
    <ModelUsage metrics={metrics} detail={runId ? 'Research run ' + runId : undefined} />
  </div>
}
