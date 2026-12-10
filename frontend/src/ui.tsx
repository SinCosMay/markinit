import { AlertCircle, ArrowUpRight, CircleDashed, LoaderCircle } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'

const numberFormat = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 })
const dateFormat = new Intl.DateTimeFormat('en-IN', {
  day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC',
})
const timeFormat = new Intl.DateTimeFormat('en-IN', {
  day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit',
  hour12: false, timeZone: 'Asia/Kolkata',
})
const priceFormat = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' })

export const number = (value: number) => numberFormat.format(value)
export const percent = (value: number | null) => value === null ? 'Unavailable' : `${number(value * 100)}%`
export const points = (value: number, unit = '%') => `${value > 0 ? '+' : ''}${number(value)}${unit}`
export const date = (value: string) => dateFormat.format(new Date(value))
export const timestamp = (value: string) => timeFormat.format(new Date(value)) + ' IST'
export const price = (value: number) => priceFormat.format(value)
export const human = (value: string) => value.replaceAll('_', ' ').replaceAll('-', ' ')
export const score = (value: number | null) => value === null ? 'Unavailable' : value.toFixed(3)

export function Badge({ value, label }: { value: string; label?: string }) {
  return <span className="badge" data-value={value}><span />{label ?? human(value)}</span>
}

export const inferenceMode = {
  frontier: 'Frontier inference',
  mixed: 'Mixed inference',
  deterministic: 'Deterministic fallback',
  replayed: 'Recorded replay',
} as const

export function InferenceBadge({ mode }: { mode: keyof typeof inferenceMode }) {
  return <Badge value={mode} label={inferenceMode[mode]} />
}

export function Panel({ title, detail, action, children, className = '', id }: {
  title: string
  detail?: string
  action?: ReactNode
  children: ReactNode
  className?: string
  id?: string
}) {
  return (
    <section className={'panel ' + className} id={id}>
      <div className="panel-head">
        <div>
          <h2>{title}</h2>
          {detail && <p>{detail}</p>}
        </div>
        {action}
      </div>
      {children}
    </section>
  )
}

export function Empty({ icon: Icon = CircleDashed, title, detail, action }: {
  icon?: LucideIcon
  title: string
  detail?: string
  action?: ReactNode
}) {
  return (
    <div className="empty">
      <span className="empty-icon"><Icon size={23} strokeWidth={1.65} aria-hidden="true" /></span>
      <strong>{title}</strong>
      {detail && <p>{detail}</p>}
      {action}
    </div>
  )
}

export function Notice({ text, retry }: { text: string; retry?: () => void }) {
  return (
    <div className="notice" role="alert">
      <AlertCircle size={17} aria-hidden="true" />
      <span>{text}</span>
      {retry && <button type="button" className="text-button" onClick={retry}>Retry</button>}
    </div>
  )
}

export function Loading({ text }: { text: string }) {
  return <div className="loading" role="status"><LoaderCircle size={17} className="spin" aria-hidden="true" />{text}</div>
}

export function SourceLink({ url, label = 'Open source' }: { url: string | null; label?: string }) {
  if (!url || !/^https?:\/\//i.test(url)) return null
  return <a className="source-link" href={url} target="_blank" rel="noreferrer">{label}<ArrowUpRight size={15} aria-hidden="true" /></a>
}

export function Metric({ label, value, detail, className = '' }: {
  label: string
  value: ReactNode
  detail?: ReactNode
  className?: string
}) {
  return <div className={'metric ' + className}><span>{label}</span><strong>{value}</strong>{detail && <small>{detail}</small>}</div>
}

export function RefList({ ids, open, empty = 'No evidence citations' }: {
  ids: string[]
  open: (id: string) => void
  empty?: string
}) {
  if (!ids.length) return <span className="muted">{empty}</span>
  return (
    <div className="ref-list">
      {ids.map((id) => <button className="ref" key={id} type="button" onClick={() => open(id)} title={id}>
        {id.length > 28 ? id.slice(0, 17) + '…' + id.slice(-6) : id}
      </button>)}
    </div>
  )
}

export function DataTable({ label, headers, children }: { label: string; headers: string[]; children: ReactNode }) {
  return (
    <div className="table-scroll" tabIndex={0} role="region" aria-label={label}>
      <table>
        <thead><tr>{headers.map((header) => <th key={header} scope="col">{header}</th>)}</tr></thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  )
}
