import { useState } from 'react'
import { MAX_LEN, streakStats } from '../leagueStreaks'
import { OVERS, day, seasonNamer, useLeagueSeasons } from './LeagueProgress'

const LENGTHS = Array.from({ length: MAX_LEN }, (_, i) => i)
const KINDS = [
  { over: true, label: 'Over-Serien', lineLabel: (o) => o.name },
  { over: false, label: 'Under-Serien', lineLabel: (o) => o.name.replace('Over', 'Under') },
]

/** Wie viele Spiele in Folge endeten über (oder unter) 2.5/3.5/4.5 Toren? */
export default function LeagueStreaks({ leagueId, phase }) {
  const { seasons, error } = useLeagueSeasons(leagueId, phase)
  const [picked, setPicked] = useState('all')
  const [over, setOver] = useState(true)

  if (error) return <p className="error">{error}</p>
  if (!seasons) return <p className="loading">Lade Spiele…</p>
  if (!seasons.length) return <p className="sub">Keine beendeten Spiele in dieser Liga.</p>

  const nameOf = seasonNamer(seasons)
  const chosen = seasons.filter((s) => s.year === picked)
  const scope = chosen.length ? chosen : seasons
  const kind = KINDS.find((k) => k.over === over)
  const rows = OVERS.map((o) => ({ ...o, label: kind.lineLabel(o), ...streakStats(scope, o.line, over) }))
  const running = scope.at(-1) === seasons.at(-1)

  return (
    <div className="league-progress">
      <div className="detail-tabs" role="group" aria-label="Art der Serie">
        {KINDS.map((k) => (
          <button key={k.label} type="button" className={over === k.over ? 'active' : ''} onClick={() => setOver(k.over)}>
            {k.label}
          </button>
        ))}
      </div>
      <div className="detail-tabs" role="group" aria-label="Saison">
        <button type="button" className={chosen.length ? '' : 'active'} onClick={() => setPicked('all')}>
          Alle Saisons
        </button>
        {[...seasons].reverse().map((s) => (
          <button key={s.year} type="button" className={picked === s.year ? 'active' : ''} onClick={() => setPicked(s.year)}>
            {nameOf(s.year)}
          </button>
        ))}
      </div>

      <h3>{over ? 'Over' : 'Under'} in Folge</h3>
      <div className="table-wrap league-streaks__table">
        <table>
          <thead>
            <tr>
              <th>Linie</th>
              <th className="num" title="Serie am Ende der gewählten Saison; 0 = das letzte Spiel lag auf der anderen Seite">
                {running ? 'Aktuell' : 'Saisonende'}
              </th>
              <th className="num">Längste</th>
              <th title="Erstes und letztes Spiel der längsten Serie">Wann</th>
              <th className="num" title="Median der Serien ab 2 Spielen in Folge">Median</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.key}>
                <td>{r.label}</td>
                <td className="num"><strong>{r.current}</strong></td>
                <td className="num">{r.longest?.n ?? '—'}</td>
                <td className="muted">{r.longest ? `${day(r.longest.from)} – ${day(r.longest.to)}` : '—'}</td>
                <td className="num">{r.median == null ? '—' : String(r.median).replace('.', ',')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <h3>So oft kam eine Serie dieser Länge vor</h3>
      <div className="table-wrap league-streaks__table">
        <table>
          <thead>
            <tr>
              <th>Spiele in Folge</th>
              {LENGTHS.map((i) => <th key={i} className="num">{i + 1 === MAX_LEN ? `${MAX_LEN}+` : i + 1}</th>)}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.key}>
                <td>{r.label}</td>
                {LENGTHS.map((i) => (
                  <td key={i} className="num">{r.counts[i] || <span className="muted">0</span>}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="sub">
        Gezählt werden alle Spiele der Liga nach Anpfiff, nicht die Spiele einer Mannschaft. Jede Saison beginnt neu.
      </p>
    </div>
  )
}
