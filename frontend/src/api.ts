import { useEffect, useState } from 'react'
import type { Company, RunEvent, RunSnapshot, ShockRequest } from './contracts'

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch('/api/' + path, {
    ...init,
    headers: { Accept: 'application/json', ...init?.headers },
  })
  if (response.ok) return response.json() as Promise<T>

  const body = await response.json().catch(() => null)
  const detail = body?.detail
  const messages = Array.isArray(detail)
    ? detail.map((item) => `${item.loc?.slice(1).join('.') || 'Request'}: ${item.msg}`).join(' · ')
    : typeof detail === 'string' ? detail : null
  if (response.status === 429) {
    const retryAfter = response.headers.get('Retry-After')
    const wait = retryAfter && /^\d{1,6}$/.test(retryAfter) ? Number(retryAfter) : null
    throw new Error([
      'Request limit reached.',
      messages,
      wait ? `Try again in ${wait} seconds or open a saved recording.` : 'Try again later or open a saved recording.',
    ].filter(Boolean).join(' '))
  }
  throw new Error(messages || `Request failed (HTTP ${response.status}).`)
}

function post<T>(path: string, data: object) {
  return api<T>(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  })
}

export function startResearch(symbol: string, refresh: boolean) {
  return post<{ run_id: string; replayed: boolean }>('research', { symbol, refresh })
}

export function startShock(baselineRunId: string, request: ShockRequest) {
  return post<{ run_id: string }>('shocks', { ...request, baseline_run_id: baselineRunId })
}

export function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : 'The request could not be completed.'
}

export function useCompanies() {
  const { data, error, reload } = useResource<Company[]>('companies')
  return { companies: data ?? [], loading: !data && !error, error, reload }
}

export function useResource<T>(path: string | null) {
  const [generation, setGeneration] = useState(0)
  const [state, setState] = useState<{ path: string; generation: number; data?: T; error?: string }>()
  useEffect(() => {
    if (!path) return
    const controller = new AbortController()
    api<T>(path, { signal: controller.signal })
      .then((data) => setState({ path, generation, data }))
      .catch((error: unknown) => {
        if (!controller.signal.aborted) setState({ path, generation, error: errorMessage(error) })
      })
    return () => controller.abort()
  }, [path, generation])
  const current = state?.path === path && state?.generation === generation ? state : undefined
  return { data: current?.data, error: current?.error, reload: () => setGeneration((value) => value + 1) }
}

export function mergeEvents(current: RunEvent[], incoming: RunEvent[]) {
  const key = (event: RunEvent) => event.seq > 0 ? String(event.seq) : JSON.stringify(event)
  const byKey = new Map(current.map((event) => [key(event), event]))
  incoming.forEach((event) => byKey.set(key(event), event))
  return [...byKey.values()].sort((left, right) => left.seq - right.seq)
}

function isTerminal<T>({ state, result, error }: RunSnapshot<T>) {
  return result !== null || error !== null || state === 'complete' || state === 'failed'
}

interface RunState<T> {
  id: string
  snapshot?: RunSnapshot<T>
  events: RunEvent[]
  connection: 'connecting' | 'live' | 'reconnecting' | 'closed'
  requestError?: string
}

export function useRun<T>(kind: 'research' | 'shocks', id: string | null) {
  const [state, setState] = useState<RunState<T>>()
  const [generation, setGeneration] = useState(0)

  useEffect(() => {
    if (!id) return
    const controller = new AbortController()
    const identifier = encodeURIComponent(id)
    const initial: RunState<T> = { id, events: [], connection: 'connecting' }
    let stream: EventSource | undefined
    let timer: ReturnType<typeof setTimeout> | undefined
    let pending = false
    let terminal = false
    let snapshotSucceeded = false
    let lastSeq = 0

    setState((previous) => previous?.id === id ? { ...previous, requestError: undefined, connection: 'connecting' } : initial)
    function update(transform: (current: RunState<T>) => RunState<T>) {
      if (!controller.signal.aborted) {
        setState((previous) => transform(previous?.id === id ? previous : initial))
      }
    }
    function stop() {
      terminal = true
      stream?.close()
      clearTimeout(timer)
      update((current) => ({ ...current, connection: 'closed' }))
    }
    function loadAudit() {
      void api<RunEvent[]>('audit/' + identifier + '?after=' + lastSeq, { signal: controller.signal })
        .then((events) => {
          lastSeq = Math.max(lastSeq, ...events.map((event) => event.seq))
          update((current) => ({ ...current, events: mergeEvents(current.events, events) }))
        })
        .catch(() => { /* The Audit view has its own retryable request. */ })
    }
    async function read() {
      if (pending || terminal || controller.signal.aborted) return
      pending = true
      clearTimeout(timer)
      try {
        const snapshot = await api<RunSnapshot<T>>(`${kind}/${identifier}`, { signal: controller.signal })
        snapshotSucceeded = true
        loadAudit()
        update((current) => ({ ...current, snapshot, requestError: undefined }))
        if (isTerminal(snapshot)) {
          stop()
          loadAudit()
        } else if (!stream) {
          connect()
        }
      } catch (error) {
        update((current) => ({ ...current, requestError: errorMessage(error) }))
        if (!snapshotSucceeded) stop()
      } finally {
        pending = false
        if (!terminal && !controller.signal.aborted) timer = setTimeout(read, 2500)
      }
    }
    function connect() {
      if (typeof EventSource === 'undefined') {
        update((current) => ({ ...current, connection: 'reconnecting' }))
        return
      }
      stream = new EventSource('/api/research/' + identifier + '/events')
      stream.onopen = () => update((current) => ({ ...current, connection: 'live' }))
      stream.onmessage = ({ data }) => {
        try {
          const event = JSON.parse(data) as RunEvent
          // The audit cursor follows contiguous pages. A recovered SSE event may arrive out of order.
          if (event.seq === lastSeq + 1) lastSeq = event.seq
          update((current) => ({ ...current, events: mergeEvents(current.events, [event]) }))
        } catch {
          // A malformed event cannot replace the persisted snapshot or audit.
        }
      }
      stream.onerror = () => {
        update((current) => ({ ...current, connection: 'reconnecting' }))
        void read()
      }
      stream.addEventListener('done', () => {
        stream?.close()
        void read()
      })
    }
    void read()

    return () => {
      controller.abort()
      stream?.close()
      clearTimeout(timer)
    }
  }, [kind, id, generation])

  const current = state?.id === id ? state : undefined
  const snapshot = current?.snapshot
  return {
    result: snapshot?.result ?? null,
    state: snapshot?.state,
    events: current?.events ?? [],
    connection: current?.connection ?? 'connecting',
    error: snapshot?.error ?? current?.requestError,
    pending: !!id && !(snapshot && isTerminal(snapshot)) && current?.connection !== 'closed',
    reload: () => setGeneration((value) => value + 1),
  }
}
