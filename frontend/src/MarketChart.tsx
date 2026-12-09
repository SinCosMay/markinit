import { ChartNoAxesCombined } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useResource } from './api'
import type { Bar, Forecast, MarketSeries, Portfolio } from './contracts'
import { PortfolioDetails, StressTable } from './PortfolioView'
import { Empty, Panel, SourceLink, date, number, percent, points, price, timestamp } from './ui'

type Range = '1M' | '3M' | '1Y' | 'All'
const ranges: Range[] = ['1M', '3M', '1Y', 'All']
const days = { '1M': 31, '3M': 92, '1Y': 366 }
const day = 86_400_000
const margins = { left: 9, right: 72, top: 19, bottom: 32 }
const axisDate = new Intl.DateTimeFormat('en-IN', { month: 'short', day: 'numeric', timeZone: 'UTC' })

function useCanvasWidth() {
  const canvas = useRef<HTMLCanvasElement>(null)
  const [width, setWidth] = useState(0)
  useEffect(() => {
    const element = canvas.current
    if (!element) return
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width))
    observer.observe(element)
    return () => observer.disconnect()
  }, [])
  return { canvas, width }
}

function PriceCanvas({ bars }: { bars: Bar[] }) {
  const { canvas, width } = useCanvasWidth()
  const [active, setActive] = useState<number | null>(null)
  const height = 244
  const first = Date.parse(bars[0].date)
  const last = Date.parse(bars[bars.length - 1].date)
  const span = Math.max(last - first, day)
  const x = (bar: Bar) => margins.left + (Date.parse(bar.date) - first) / span * (width - margins.left - margins.right)
  const selected = active === null ? null : bars[active]

  useEffect(() => {
    const element = canvas.current
    if (!element || width <= margins.left + margins.right) return
    const ratio = window.devicePixelRatio || 1
    element.width = Math.round(width * ratio)
    element.height = Math.round(height * ratio)
    const context = element.getContext('2d')
    if (!context) return
    context.scale(ratio, ratio)
    const right = width - margins.right
    const bottom = height - margins.bottom
    const closes = bars.map((bar) => bar.close)
    const minimum = Math.min(...closes)
    const maximum = Math.max(...closes)
    const padding = (maximum - minimum || maximum * 0.02) * 0.16
    const lower = Math.max(0, minimum - padding)
    const upper = maximum + padding
    const y = (value: number) => bottom - (value - lower) / (upper - lower) * (bottom - margins.top)
    const barX = (bar: Bar) => margins.left + (Date.parse(bar.date) - first) / span * (right - margins.left)

    context.font = '11px "IBM Plex Mono", monospace'
    context.textBaseline = 'middle'
    for (let tick = 0; tick <= 4; tick++) {
      const value = lower + tick / 4 * (upper - lower)
      const line = Math.round(y(value)) + 0.5
      context.strokeStyle = '#e7ebe4'
      context.beginPath()
      context.moveTo(margins.left, line)
      context.lineTo(right, line)
      context.stroke()
      context.fillStyle = '#647168'
      context.fillText(number(value), right + 10, line)
    }

    const tickCount = width > 560 ? 5 : width > 360 ? 4 : 2
    for (let tick = 0; tick < tickCount; tick++) {
      const fraction = tick / (tickCount - 1)
      const label = axisDate.format(new Date(first + (last - first) * fraction))
      context.textAlign = tick === 0 ? 'left' : tick === tickCount - 1 ? 'right' : 'center'
      context.fillText(label, margins.left + (right - margins.left) * fraction, height - 10)
      if (first === last) break
    }

    const trace = () => {
      context.beginPath()
      context.moveTo(barX(bars[0]), y(bars[0].close))
      for (const bar of bars.slice(1)) context.lineTo(barX(bar), y(bar.close))
    }

    if (bars.length > 1) {
      trace()
      context.lineTo(barX(bars[bars.length - 1]), bottom)
      context.lineTo(barX(bars[0]), bottom)
      context.closePath()
      const gradient = context.createLinearGradient(0, margins.top, 0, bottom)
      gradient.addColorStop(0, 'rgba(89, 163, 117, .22)')
      gradient.addColorStop(1, 'rgba(89, 163, 117, .015)')
      context.fillStyle = gradient
      context.fill()
      trace()
      context.lineWidth = 2
      context.lineJoin = 'round'
      context.strokeStyle = '#2b7956'
      context.stroke()
    }

    const highlighted = selected ?? bars[bars.length - 1]
    if (selected) {
      context.beginPath()
      context.setLineDash([4, 4])
      context.lineWidth = 1
      context.strokeStyle = '#728478'
      context.moveTo(barX(selected), margins.top)
      context.lineTo(barX(selected), bottom)
      context.stroke()
      context.setLineDash([])
    }
    context.beginPath()
    context.arc(barX(highlighted), y(highlighted.close), 4, 0, 2 * Math.PI)
    context.fillStyle = '#266d4f'
    context.fill()
  }, [bars, canvas, first, height, last, selected, span, width])

  function select(position: number) {
    let nearest = 0
    for (let index = 1; index < bars.length; index++) {
      if (Math.abs(x(bars[index]) - position) < Math.abs(x(bars[nearest]) - position)) nearest = index
    }
    setActive(nearest)
  }

  return (
    <div className="chart-canvas">
      <div className="chart-readout" aria-live="polite">
        {selected ? <><time dateTime={selected.date}>{date(selected.date)}</time><strong>{price(selected.close)}</strong>{selected.volume !== null && <span>{number(selected.volume)} volume</span>}</> : 'Price in INR'}
      </div>
      <canvas
        ref={canvas}
        style={{ width: '100%', height }}
        tabIndex={0}
        aria-label="Closing price chart. Use the left and right arrow keys to inspect trading sessions."
        onPointerMove={(event) => select(event.clientX - event.currentTarget.getBoundingClientRect().left)}
        onPointerLeave={() => setActive(null)}
        onFocus={() => setActive(bars.length - 1)}
        onBlur={() => setActive(null)}
        onKeyDown={(event) => {
          if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
          event.preventDefault()
          const direction = event.key === 'ArrowLeft' ? -1 : 1
          setActive((previous) => Math.max(0, Math.min(bars.length - 1, (previous ?? bars.length - 1) + direction)))
        }}
      />
    </div>
  )
}

export default function MarketChart({ market: recorded, pending, symbol }: {
  market: MarketSeries | null; pending: boolean; symbol?: string
}) {
  const [range, setRange] = useState<Range>('3M')
  const [showSynthetic, setShowSynthetic] = useState(false)
  const latestApproved = useResource<MarketSeries | null>(!recorded && symbol ? 'market/latest/' + encodeURIComponent(symbol) : null)
  const market = recorded ?? latestApproved.data ?? null
  const sourceLabel = market?.source_url.startsWith('https://finance.yahoo.com/') ? 'Yahoo Finance' : 'Market source'
  const synthetic = useResource<{ input: 'synthetic'; forecast: Forecast; portfolio: Portfolio }>(
    showSynthetic && !market && (!symbol || latestApproved.data === null) ? 'synthetic-demo' : null,
  )
  const bars = useMemo(() => (market?.bars ?? []).slice().sort((a, b) => a.date.localeCompare(b.date)), [market])
  const latest = bars.at(-1)
  const visible = useMemo(() => {
    if (range === 'All' || !latest) return bars
    const cutoff = Date.parse(latest.date) - day * days[range]
    return bars.filter((bar) => Date.parse(bar.date) >= cutoff)
  }, [bars, latest, range])
  const move = latest && visible.length > 1 ? (latest.close / visible[0].close - 1) * 100 : null

  return (
    <Panel title="Price history" detail={market ? market.symbol + ' · Market closing prices' : 'Market closing prices'} className="market-panel"
      action={latest && <div className="segments" aria-label="Price history range">
        {ranges.map((item) => <button key={item} type="button" aria-pressed={range === item} onClick={() => setRange(item)}>{item}</button>)}
      </div>}
    >
      {latest && market ? (
        <>
          <div className="chart-headline">
            <strong>{price(latest.close)}</strong>
            {move !== null && <span className="change" data-direction={move < 0 ? 'down' : 'up'}>{points(move)} in range</span>}
          </div>
          <PriceCanvas key={range + latest.date + market.symbol} bars={visible} />
          <div className="chart-footer">
            <span>{market.price_type === 'adjusted_close' ? 'Adjusted close' : 'Close'} · {number(visible.length)} sessions · Through {date(latest.date)}</span>
            <SourceLink url={market.source_url} label={sourceLabel} />
          </div>
          <p className="market-retrieved muted">
            Retrieved {timestamp(market.retrieved_at)} · Latest completed observation {date(latest.date)}
            {Math.floor((Date.now() - Date.parse(latest.date)) / 86400000) > 4 ? ' · Stale snapshot' : ' · Recent snapshot'}
          </p>
          {!!market.incomplete_sessions?.length && <p className="muted">
            The source returned a row without a usable close for {market.incomplete_sessions.map(date).join(', ')}.
          </p>}
          {!recorded && <p className="muted">Latest published snapshot. Recorded forecasts keep their original inputs.</p>}
        </>
      ) : (
        <div className="no-market">
          <Empty icon={ChartNoAxesCombined} title={pending ? 'Retrieving market data' : 'No market series available'} detail={pending ? 'Closing prices will appear when the run returns a market series.' : market ? 'The provider returned no closing prices for this snapshot.' : 'Price history requires a run with closing prices from a market source.'} />
          {market && <SourceLink url={market.source_url} label={sourceLabel} />}
          {!market && !pending && <div className="muted">
            No authorized closing-price snapshot is available for this view.
          </div>}
          {!market && !pending && (!symbol || latestApproved.data === null) && <button className="button secondary" type="button" aria-expanded={showSynthetic}
            onClick={() => setShowSynthetic(value => !value)}> {showSynthetic ? 'Hide synthetic example' : 'View synthetic example'}</button>}
          {showSynthetic && synthetic.error && <p role="status">{synthetic.error}</p>}
          {synthetic.data && <section aria-label="Synthetic price and risk example">
            <h3>Synthetic demonstration</h3>
            <p>Fictional instruments and generated closing prices. These results are separate from this research run.</p>
            <p><strong>{percent(synthetic.data.forecast.probability)}</strong> chance of fictional Example A beating its synthetic benchmark over {synthetic.data.forecast.horizon_sessions} sessions.</p>
            <PortfolioDetails portfolio={synthetic.data.portfolio} />
            <StressTable portfolio={synthetic.data.portfolio} />
          </section>}
        </div>
      )}
    </Panel>
  )
}
