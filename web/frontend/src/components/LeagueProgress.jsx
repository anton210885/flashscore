import { useEffect, useMemo, useState } from 'react'
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { api } from '../api'

// Gleiche geprüfte Farben wie im Profit-Verlauf; Farbe bleibt an der Linie bzw. an der Saison
const COLORS = ['#3987e5', '#d95926', '#199e70', '#c98500', '#d55181', '#008300', '#9085e9', '#e66767']
export const OVERS = [
  { key: 'o25', metric: '25', line: 2.5, name: 'Over 2.5', color: COLORS[0] },
  { key: 'o35', metric: '35', line: 3.5, name: 'Over 3.5', color: COLORS[1] },
  { key: 'o45', metric: '45', line: 4.5, name: 'Over 4.5', color: COLORS[2] },
]

export const pct = (v) =>
  v == null ? '—' : `${v.toLocaleString('de-DE', { minimumFractionDigits: 1, maximumFractionDigits: 1 })} %`
export const day = (d) => (d ? `${d.slice(8, 10)}.${d.slice(5, 7)}.${d.slice(0, 4)}` : '')

/** Je Spiel der Stand bis dahin: Anteil Over 2.5/3.5/4.5 aller Spiele der Saison (ältestes zuerst) */
function buildPoints(games) {
  const count = { o25: 0, o35: 0, o45: 0 }
  return games.map((g, i) => {
    const point = { n: i + 1, game: g }
    for (const o of OVERS) {
      if (g.home_score + g.away_score > o.line) count[o.key] += 1
      point[o.key] = (count[o.key] / (i + 1)) * 100
    }
    return point
  })
}

/** „2025/26“, wenn die Saisons der Liga über den Jahreswechsel gehen, sonst „2025“ */
export function seasonNamer(seasons) {
  const crossing = seasons.filter((s) => s.games[0].date.slice(0, 4) !== s.games.at(-1).date.slice(0, 4)).length
  const split = crossing * 2 >= seasons.length
  return (year) => (split ? `${year}/${String(year + 1).slice(2)}` : String(year))
}

function TipBox({ active, payload, lines, head, fmt }) {
  if (!active || !payload?.length) return null
  const row = payload[0].payload
  return (
    <div className="profit-tooltip">
      <div className="profit-tooltip__date">{head(row)}</div>
      {lines.filter((l) => row[l.key] != null).map((l) => (
        <div key={l.key} className="profit-tooltip__row">
          <span className="profit-swatch" style={{ background: l.color }} />
          <span className="profit-tooltip__name">{l.name}</span>
          <strong>{fmt(row[l.key])}</strong>
        </div>
      ))}
    </div>
  )
}

const PERCENT_AXIS = { domain: [0, 100], ticks: [0, 25, 50, 75, 100], unit: '%', width: 48 }

export function PercentChart({ data, x, lines, head, dots = false, xLabel, fmt = pct, yAxis = PERCENT_AXIS }) {
  return (
    <div className="chart-box">
      <ResponsiveContainer width="100%" height={240}>
        <LineChart data={data} margin={{ top: 12, right: 20, bottom: xLabel ? 14 : 4, left: 0 }}>
          <CartesianGrid stroke="#2a3544" strokeDasharray="3 3" vertical={false} />
          <XAxis
            dataKey={x}
            stroke="#8b9bb0"
            fontSize={12}
            minTickGap={24}
            label={xLabel ? { value: xLabel, position: 'insideBottom', offset: -8, fill: '#8b9bb0', fontSize: 12 } : undefined}
          />
          <YAxis stroke="#8b9bb0" fontSize={12} {...yAxis} />
          <Tooltip content={<TipBox lines={lines} head={head} fmt={fmt} />} cursor={{ stroke: '#8b9bb0', strokeDasharray: '3 3' }} />
          {lines.map((l) => (
            <Line
              key={l.key}
              type="linear"
              dataKey={l.key}
              name={l.name}
              stroke={l.color}
              strokeWidth={2}
              dot={dots ? { r: 4, fill: l.color, strokeWidth: 0 } : false}
              activeDot={{ r: 5, stroke: '#161d27', strokeWidth: 2 }}
              isAnimationActive={false}
            />
          ))}
        </LineChart>
      </ResponsiveContainer>
      <div className="profit-legend">
        {lines.map((l) => (
          <span key={l.key}>
            <span className="profit-swatch" style={{ background: l.color }} />
            {l.name}
            {l.last != null ? <strong>{fmt(l.last)}</strong> : null}
          </span>
        ))}
      </div>
    </div>
  )
}

/** Saisons einer Liga mit beendeten Spielen; seasons = null, solange geladen wird */
export function useLeagueSeasons(leagueId, phase) {
  const [seasons, setSeasons] = useState(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let cancelled = false
    setSeasons(null)
    setError('')
    api
      .leagueProgress(leagueId, phase)
      .then((d) => !cancelled && setSeasons(d.seasons.filter((s) => s.games.length)))
      .catch((e) => !cancelled && setError(e.message))
    return () => {
      cancelled = true
    }
  }, [leagueId, phase])
  return { seasons, error }
}

/** Over 2.5/3.5/4.5 einer Liga: Vergleich der Saisons und Verlauf Spiel für Spiel */
export default function LeagueProgress({ leagueId, phase, metric }) {
  const { seasons: raw, error } = useLeagueSeasons(leagueId, phase)
  const [picked, setPicked] = useState(null) // Saisonjahr oder 'all' = Saisons vergleichen; null = neueste
  const [over, setOver] = useState(metric)

  useEffect(() => setOver(metric), [metric])

  useEffect(() => setPicked(null), [leagueId, phase])

  const seasons = useMemo(() => {
    const list = raw || []
    if (!list.length) return []
    const nameOf = seasonNamer(list)
    return list.map((s, i) => {
      const points = buildPoints(s.games)
      return { year: s.year, key: `s${s.year}`, name: nameOf(s.year), points, last: points.at(-1), color: COLORS[i % COLORS.length] }
    })
  }, [raw])

  const overDef = OVERS.find((o) => o.metric === over) || OVERS[0]
  const compare = useMemo(() => {
    const length = Math.max(0, ...seasons.map((s) => s.points.length))
    return Array.from({ length }, (_, i) => {
      const row = { n: i + 1 }
      for (const s of seasons) if (s.points[i]) row[s.key] = s.points[i][overDef.key]
      return row
    })
  }, [seasons, overDef.key])

  if (error) return <p className="error">{error}</p>
  if (!raw) return <p className="loading">Lade Verlauf…</p>
  if (!seasons.length) return <p className="sub">Keine beendeten Spiele in dieser Liga.</p>

  const season = picked === 'all' ? null : seasons.find((s) => s.year === picked) || seasons.at(-1)
  const perSeason = seasons.map((s) => ({ name: s.name, n: s.last.n, o25: s.last.o25, o35: s.last.o35, o45: s.last.o45 }))

  return (
    <div className="league-progress">
      <h3>Pro Saison</h3>
      {seasons.length > 1 ? (
        <PercentChart data={perSeason} x="name" lines={OVERS} dots head={(r) => `Saison ${r.name} · ${r.n} Spiele`} />
      ) : null}
      <div className="table-wrap league-progress__table">
        <table>
          <thead>
            <tr>
              <th>Saison</th>
              <th className="num">Spiele</th>
              {OVERS.map((o) => <th key={o.key} className="num">{o.name}</th>)}
            </tr>
          </thead>
          <tbody>
            {[...seasons].reverse().map((s) => (
              <tr
                key={s.year}
                className={season?.year === s.year ? 'selected' : undefined}
                onClick={() => setPicked(s.year)}
                title="Verlauf dieser Saison unten zeigen"
              >
                <td>{s.name}</td>
                <td className="num">{s.last.n}</td>
                {OVERS.map((o) => <td key={o.key} className="num">{pct(s.last[o.key])}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <h3>Verlauf pro Spiel</h3>
      <p className="sub">
        Anteil aller Spiele seit Saisonbeginn. Die ersten Spiele springen stark, weil noch wenige zählen.
      </p>
      <div className="detail-tabs" role="group" aria-label="Saison">
        {[...seasons].reverse().map((s) => (
          <button key={s.year} type="button" className={season?.year === s.year ? 'active' : ''} onClick={() => setPicked(s.year)}>
            {s.name}
          </button>
        ))}
        {seasons.length > 1 ? (
          <button type="button" className={season ? '' : 'active'} onClick={() => setPicked('all')}>
            Saisons vergleichen
          </button>
        ) : null}
      </div>
      {season ? (
        <PercentChart
          data={season.points}
          x="n"
          xLabel={`Spiel der Saison ${season.name}`}
          lines={OVERS.map((o) => ({ ...o, last: season.last[o.key] }))}
          head={({ n, game: g }) => (
            <>
              Spiel {n} · {day(g.date)}
              <br />
              {g.home} – {g.away} {g.home_score}:{g.away_score}
            </>
          )}
        />
      ) : (
        <>
          <div className="detail-tabs" role="group" aria-label="Linie">
            {OVERS.map((o) => (
              <button key={o.key} type="button" className={o === overDef ? 'active' : ''} onClick={() => setOver(o.metric)}>
                {o.name}
              </button>
            ))}
          </div>
          <PercentChart
            data={compare}
            x="n"
            xLabel="Spiel der Saison"
            lines={seasons.map((s) => ({ key: s.key, name: s.name, color: s.color, last: s.last[overDef.key] }))}
            head={(r) => `${overDef.name} nach ${r.n} Spielen`}
          />
        </>
      )}
    </div>
  )
}
