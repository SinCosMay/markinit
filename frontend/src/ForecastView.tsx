import { ChartNoAxesCombined, Gauge } from 'lucide-react'
import type { Forecast } from './contracts'
import { DataTable, Empty, Metric, Notice, Panel, date, number, percent, score, timestamp } from './ui'

export default function ForecastView({ forecast, history, pending }: {
  forecast?: Forecast
  history: Forecast[]
  pending: boolean
}) {
  if (!forecast) return (
    <Panel title="Benchmark outperformance">
      <Empty icon={Gauge} title={pending ? 'Forecast pending' : 'No forecast snapshot'} detail="Run company research to view the benchmark-relative estimate and its validation history." />
    </Panel>
  )
  const ordered = [...history].sort((a, b) => b.created_at.localeCompare(a.created_at))
  const validation = [...forecast.validation].sort((a, b) => b.date.localeCompare(a.date))
  const coinScore = forecast.validation_count ? 0.25 : null
  const trailingLoss = forecast.brier_score !== null && forecast.baseline_brier !== null
    && forecast.brier_score > Math.min(0.25, forecast.baseline_brier)
  return (
    <div className="stack">
      <Panel title="Benchmark outperformance" detail={forecast.event} action={<span className="tag">{forecast.horizon_sessions} sessions</span>}>
        {forecast.warning && <Notice text={forecast.warning} />}
        <div className="metric-grid four">
          <Metric label="Model probability" value={percent(forecast.probability)} detail={forecast.probability === null ? 'No estimate issued' : `As of ${date(forecast.as_of)}`} />
          <Metric label="Estimated interval" value={forecast.interval ? forecast.interval.map(percent).join(' – ') : 'Unavailable'} />
          <Metric label="Benchmark" value={forecast.benchmark} detail={forecast.symbol} />
          <Metric label="Training samples" value={number(forecast.samples)} />
        </div>
        <div className="method-note"><strong>Forecast method</strong><p>{forecast.method}</p><code>{forecast.id}</code></div>
      </Panel>
      <Panel title="Calibration" detail="Compare predicted probabilities with observed outcomes in each validation bin.">
        {trailingLoss && <Notice text="A simple baseline achieved a lower Brier score over these validation windows." />}
        <div className="metric-grid four">
          <Metric label="Model Brier score" value={score(forecast.brier_score)} detail="Lower is better" />
          <Metric label="Rolling frequency Brier" value={score(forecast.baseline_brier)} />
          <Metric label="Fixed 50% Brier" value={score(coinScore)} />
          <Metric label="Validation observations" value={number(forecast.validation_count)} />
        </div>
        {forecast.calibration.length ? (
          <DataTable label="Calibration bins" headers={['Probability bin', 'Mean prediction', 'Observed rate', 'Count']}>
            {forecast.calibration.map((bin) => (
              <tr key={`${bin.lower}-${bin.upper}`}>
                <td>{percent(bin.lower)} – {percent(bin.upper)}</td>
                <td><div className="cell-meter"><span>{percent(bin.mean_probability)}</span><meter aria-label="Mean prediction" min={0} max={1} value={bin.mean_probability} /></div></td>
                <td><div className="cell-meter observed"><span>{percent(bin.observed_rate)}</span><meter aria-label="Observed rate" min={0} max={1} value={bin.observed_rate} /></div></td>
                <td>{number(bin.count)}</td>
              </tr>
            ))}
          </DataTable>
        ) : <Empty icon={ChartNoAxesCombined} title="No calibration bins" detail="Calibration is available when the run supplies validation outcomes." />}
        {validation.length > 0 && (
          <details className="expandable">
            <summary>Validation observations ({validation.length})</summary>
            <DataTable label="Validation observations" headers={['Date', 'Probability', 'Outcome']}>
              {validation.map((point) => (
                <tr key={point.date}>
                  <td>{date(point.date)}</td><td>{percent(point.probability)}</td>
                  <td>{point.outcome === null ? 'Unavailable' : point.outcome ? 'Outperformed' : 'Did not outperform'}</td>
                </tr>
              ))}
            </DataTable>
          </details>
        )}
      </Panel>
      <Panel title="Forecast history" detail="Snapshots returned for this company, newest first.">
        {ordered.length ? (
          <DataTable label="Forecast history" headers={['Market as of', 'Created', 'Probability', 'Interval', 'Forecast ID']}>
            {ordered.map((item) => (
              <tr key={item.id}>
                <td>{date(item.as_of)}</td><td>{timestamp(item.created_at)}</td><td>{percent(item.probability)}</td>
                <td>{item.interval ? item.interval.map(percent).join(' – ') : 'Unavailable'}</td><td><code>{item.id}</code></td>
              </tr>
            ))}
          </DataTable>
        ) : <Empty title="No forecast history in this snapshot" />}
      </Panel>
    </div>
  )
}
