import { BriefcaseBusiness, ShieldAlert } from 'lucide-react'
import type { Portfolio } from './contracts'
import { Badge, DataTable, Empty, Metric, Notice, Panel, percent, points } from './ui'

export function PortfolioDetails({ portfolio }: { portfolio: Portfolio }) {
  const positions = [...portfolio.positions].sort((a, b) => b.weight - a.weight)
  const bySector = new Map<string, number>()
  positions.forEach((item) => bySector.set(item.sector, (bySector.get(item.sector) ?? 0) + item.weight))
  const sectors = [...bySector].sort((a, b) => b[1] - a[1])

  return (
    <>
      {portfolio.drawdown_triggered && <Notice text="The drawdown guard is active for this snapshot." />}
      <div className="metric-grid four">
        <Metric label="Cash allocation" value={percent(portfolio.cash_weight)} />
        <Metric label="Position cap" value={percent(portfolio.max_position)} />
        <Metric label="Sector cap" value={percent(portfolio.max_sector)} />
        <Metric label="Drawdown" value={percent(portfolio.drawdown)} detail={`Limit ${percent(portfolio.drawdown_limit)}`} />
      </div>
      <DataTable label="Portfolio allocations" headers={['Holding', 'Sector', 'Allocation']}>
        {positions.map((item) => (
          <tr key={item.symbol}>
            <th scope="row">{item.symbol}</th><td>{item.sector}</td>
            <td><div className="cell-meter"><span>{percent(item.weight)}</span><meter aria-label={item.symbol + ' allocation'} value={item.weight} /></div></td>
          </tr>
        ))}
        <tr><th scope="row">Cash</th><td>—</td><td><div className="cell-meter"><span>{percent(portfolio.cash_weight)}</span><meter aria-label="Cash allocation" value={portfolio.cash_weight} /></div></td></tr>
      </DataTable>
      {sectors.length > 0 && <div className="ref-block"><h3>Sector exposure</h3>
        <ul className="sector-list">
          {sectors.map(([name, weight]) => <li key={name}>
            <span>{name}</span><meter aria-label={name + ' portfolio weight'} value={weight} /><strong>{percent(weight)}</strong>
          </li>)}
        </ul>
      </div>}
      {portfolio.notes.length > 0 && <ul className="content-list">{portfolio.notes.map((note, index) => <li key={index}>{note}</li>)}</ul>}
      <div className="record-id">Portfolio <code>{portfolio.id}</code></div>
    </>
  )
}

export function StressTable({ portfolio }: { portfolio: Portfolio }) {
  if (!portfolio.stress.length) return <Empty icon={ShieldAlert} title="No stress results in this snapshot" />
  return <DataTable label="Portfolio stress tests" headers={['Stress test', 'Portfolio return']}>
    {portfolio.stress.map((item, index) => <tr key={index}><th scope="row">{item.name}</th><td className="stress-return" data-direction={item.return_pct < 0 ? 'down' : undefined}>{points(item.return_pct)}</td></tr>)}
  </DataTable>
}

export default function PortfolioView({ portfolio, pending }: { portfolio?: Portfolio; pending: boolean }) {
  return (
    <div className="stack">
      <Panel title="Paper allocation" detail="Modeled positions and risk limits for the research snapshot." action={<Badge value="paper" />}>
        {portfolio ? <PortfolioDetails portfolio={portfolio} /> : (
          <Empty icon={BriefcaseBusiness} title={pending ? 'Allocation pending' : 'No paper portfolio yet'} detail="Complete a research run to see allocations and portfolio risk limits." />
        )}
      </Panel>
      {portfolio && <Panel title="Stress tests" detail="Estimated portfolio return under each scenario."><StressTable portfolio={portfolio} /></Panel>}
    </div>
  )
}
