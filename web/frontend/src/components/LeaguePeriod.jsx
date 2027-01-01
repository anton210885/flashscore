import { useMemo, useState } from 'react'
import { addDays, comparePeriods, latestPeriod, periodStats, todayIso } from '../leaguePeriod'
import { OVERS, PercentChart, day, pct, seasonNamer, useLeagueSeasons } from './LeagueProgress'

const MODES = [
  { key: 'last', label: 'Letzte 30 Tage', range: (t) => [addDays(t, -29), t] },
  { key: 'next', label: 'Nächste 30 Tage', range: (t) => [t, addDays(t, 29)] },
  { key: 'start', label: 'Saisonstart bis heute', range: (t) => [null, t] },
  { key: 'custom', label: 'Von–bis' },
]

const goalsText = (v) =>
  v == null ? '—' : v.toLocaleString('de-DE', { minimumFractionDigits: 2, maximumFractionDigits: 2 })

function band(g) {
  const t = g.home_score + g.away_score
  return t > 4.5 ? 'band-o45' : t > 3.5 ? 'band-o35' : t > 2.5 ? 'band-o25' : 'band-u25'
}

function StatCells({ row }) {
  return (
    <>
      <td className="num">{row.n}</td>
      <td className="num">{goalsText(row.goals)}</td>
      {OVERS.map((o) => <td key={o.key} className="num">{pct(row[o.key])}</td>)}
    </>
  )
}

/** Wie liefen die Spiele der Liga im gleichen Zeitraum der vergangenen Saisons? */
export default function LeaguePeriod({ leagueId, phase }) {
  const { seasons, error } = useLeagueSeasons(leagueId, phase)
  const [today] = useState(todayIso)
  const [mode, setMode] = useState('last')
  const [from, setFrom] = useState(() => addDays(today, -29))
  const [to, setTo] = useState(today)
  const [picked, setPicked] = useState(null) // Ende des gewählten Zeitraums (eindeutig je Zeile)

  // Jahr ab 2000: beim Tippen liefert das Datumsfeld kurz Jahre wie „0002“
  const valid = mode !== 'custom' || (from >= '2000' && to >= from && from > addDays(to, -365))
  const [a, b] =
    mode !== 'custom' ? MODES.find((m) => m.key === mode).range(today) : valid ? latestPeriod(from, to, today) : [null, null]
  const rows = useMemo(() => {
    if (!seasons?.length || !valid) return []
    const nameOf = seasonNamer(seasons)
    return comparePeriods(seasons, a, b).map((r) => ({ ...r, name: nameOf(r.year) }))
  }, [seasons, a, b, valid])

  if (error) return <p className="error">{error}</p>
  if (!seasons) return <p className="loading">Lade Spiele…</p>
  if (!seasons.length) return <p className="sub">Keine beendeten Spiele in dieser Liga.</p>

  const played = rows.filter((r) => r.n)
  const past = rows.filter((r) => !r.current)
  const pooled = periodStats(past.flatMap((r) => r.games))
  const open = played.find((r) => r.to === picked) || played.at(-1)
  const span = (r) => `${day(r.from)} – ${day(r.to)}`

  return (
    <div className="league-progress">
      <h3>Gleicher Zeitraum in jeder Saison</h3>
      <div className="detail-tabs" role="group" aria-label="Zeitraum">
        {MODES.map((m) => (
          <button key={m.key} type="button" className={mode === m.key ? 'active' : ''} onClick={() => setMode(m.key)}>
            {m.label}
          </button>
        ))}
        {mode === 'custom' ? (
          <span className="profit-chart__dates">
            <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} aria-label="Von" />
            –
            <input type="date" value={to} onChange={(e) => setTo(e.target.value)} aria-label="Bis" />
          </span>
        ) : null}
      </div>
      {!valid ? <p className="sub">Bitte „von“ vor „bis“ wählen, höchstens ein Jahr.</p> : null}
      {valid && !played.length ? <p className="sub">In diesem Zeitraum gab es in keiner Saison Spiele.</p> : null}
      {played.length ? (
        <>
          {played.length > 1 ? (
            <PercentChart
              data={played}
              x="name"
              lines={OVERS}
              dots
              head={(r) => (
                <>
                  Saison {r.name} · {r.n} Spiele
                  <br />
                  {span(r)}
                </>
              )}
            />
          ) : null}
          <div className="table-wrap league-progress__table">
            <table>
              <thead>
                <tr>
                  <th>Saison</th>
                  <th>Zeitraum</th>
                  <th className="num">Spiele</th>
                  <th className="num">Tore/Sp</th>
                  {OVERS.map((o) => <th key={o.key} className="num">{o.name}</th>)}
                </tr>
              </thead>
              <tbody>
                {[...rows].reverse().map((r) => (
                  <tr
                    key={r.to}
                    className={open?.to === r.to ? 'selected' : undefined}
                    onClick={r.n ? () => setPicked(r.to) : undefined}
                    title={r.n ? 'Spiele dieses Zeitraums unten zeigen' : 'Noch keine gespielten Spiele'}
                  >
                    <td>{r.name}{r.current ? ' (aktuell)' : ''}</td>
                    <td className="muted">{span(r)}</td>
                    <StatCells row={r} />
                  </tr>
                ))}
                {past.length > 1 ? (
                  <tr className="league-progress__sum">
                    <td colSpan={2}>Frühere Saisons zusammen</td>
                    <StatCells row={pooled} />
                  </tr>
                ) : null}
              </tbody>
            </table>
          </div>
          <p className="sub">Wenige Spiele schwanken stark. Die Zeile „zusammen“ ist am verlässlichsten.</p>

          <h3>Spiele {open.name} · {span(open)}</h3>
          <div className="league-games-wrap">
            <table className="league-games-table">
              <thead>
                <tr><th>Datum</th><th>Heim</th><th>Gast</th><th>Erg.</th></tr>
              </thead>
              <tbody>
                {[...open.games].reverse().map((g) => (
                  <tr key={`${g.date}-${g.home}-${g.away}`} className={band(g)}>
                    <td className="mono">{day(g.day)}</td>
                    <td>{g.home}</td>
                    <td>{g.away}</td>
                    <td className="mono num">{g.home_score}:{g.away_score}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      ) : null}
    </div>
  )
}
