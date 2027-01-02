import { useEffect, useMemo, useState } from 'react'
import { api } from '../api'
import { PercentChart, day } from './LeagueProgress'

const KINDS = [['med', 'Median'], ['avg', 'Durchschnitt']]
const SCOPES = [['all', 'Alle Spiele'], ['venue', 'Heim / Auswärts']]
const SOURCES = [['real', 'Echtes xG'], ['alt', 'Altes xG']]
const LINES = [
  { key: 'xg', name: 'xG (eigene Chancen)', color: '#3987e5' },
  { key: 'xga', name: 'xGA (zugelassene Chancen)', color: '#d95926' },
]
const PAGE = 60

const num = (v) =>
  v == null ? '–' : v.toLocaleString('de-DE', { minimumFractionDigits: 2, maximumFractionDigits: 2 })

function Pick({ label, options, value, onChange }) {
  return (
    <div className="detail-tabs" role="group" aria-label={label}>
      {options.map(([key, name]) => (
        <button key={key} type="button" className={value === key ? 'active' : ''} aria-pressed={value === key} onClick={() => onChange(key)}>
          {name}
        </button>
      ))}
    </div>
  )
}

/** xG, xGA und wie viele Spiele darin stecken; Median und Durchschnitt stehen beide im Hinweis */
function FormCells({ form, kind }) {
  const tip = form.n
    ? `xG: Median ${num(form.xg_med)}, Durchschnitt ${num(form.xg_avg)}\nxGA: Median ${num(form.xga_med)}, Durchschnitt ${num(form.xga_avg)}\n${form.n} von ${form.played} Spielen mit xG`
    : `Kein Spiel mit xG davor (${form.played} gespielt)`
  return (
    <>
      <td className="num" title={tip}>{num(form[`xg_${kind}`])}</td>
      <td className="num" title={tip}>{num(form[`xga_${kind}`])}</td>
      <td className="num muted" title={tip}>{form.n}</td>
    </>
  )
}

function GameRows({ games, scope, kind, team, onTeam }) {
  const name = (id, label) => (
    <button type="button" className={`linkish${team === id ? ' is-picked' : ''}`} onClick={() => onTeam(id)}>{label}</button>
  )
  return (
    <div className="table-wrap league-xg__table">
      <table>
        <thead>
          <tr>
            <th rowSpan={2}>Datum</th>
            <th rowSpan={2}>Heim – Gast</th>
            <th rowSpan={2} className="num" title="Erwartete Tore: (eigenes xG + xGA des Gegners) ÷ 2">Prognose</th>
            <th rowSpan={2} className="num">Ergebnis</th>
            <th rowSpan={2} className="num" title="xG in diesem Spiel, erst nach dem Spiel bekannt">xG im Spiel</th>
            <th colSpan={3} className="num">Heim vor dem Spiel</th>
            <th colSpan={3} className="num">Gast vor dem Spiel</th>
          </tr>
          <tr>
            {['h', 'a'].map((s) => [
              <th key={`${s}1`} className="num">xG</th>,
              <th key={`${s}2`} className="num">xGA</th>,
              <th key={`${s}3`} className="num" title="Spiele mit xG, die im Wert stecken">Sp.</th>,
            ])}
          </tr>
        </thead>
        <tbody>
          {games.map((g) => {
            const f = g[scope][kind]
            return (
              <tr key={g.id}>
                <td className="mono">{day(g.date)}</td>
                <td>{name(g.home_id, g.home)} – {name(g.away_id, g.away)}</td>
                <td className="num"><strong>{f ? `${num(f[0])} : ${num(f[1])}` : '–'}</strong></td>
                <td className="num mono">{g.home_goals == null ? 'offen' : `${g.home_goals}:${g.away_goals}`}</td>
                <td className="num">{g.xg_home == null ? '–' : `${num(g.xg_home)} : ${num(g.xg_away)}`}</td>
                <FormCells form={g[scope].home} kind={kind} />
                <FormCells form={g[scope].away} kind={kind} />
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

/** xG und xGA beider Teams vor jedem Spiel, heutiger Stand aller Teams und Verlauf eines Teams */
export default function LeagueXg({ leagueId, phase }) {
  const [year, setYear] = useState(null)
  const [source, setSource] = useState('real')
  const [kind, setKind] = useState('med')
  const [scope, setScope] = useState('all')
  const [team, setTeam] = useState(null)
  const [limit, setLimit] = useState(PAGE)
  const [data, setData] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    setYear(null)
    setTeam(null)
    setData(null)
  }, [leagueId, phase])

  useEffect(() => {
    let cancelled = false
    setError('')
    api
      .leagueXg(leagueId, { phase, year, source })
      .then((d) => !cancelled && setData(d))
      .catch((e) => !cancelled && setError(e.message))
    return () => {
      cancelled = true
    }
  }, [leagueId, phase, year, source])

  const picked = data?.teams.find((t) => t.id === team) || null
  const { next, past, points } = useMemo(() => {
    const games = (data?.games || []).filter((g) => !picked || g.home_id === picked.id || g.away_id === picked.id)
    const form = (g) => g.all[g.home_id === picked?.id ? 'home' : 'away']
    return {
      next: games.filter((g) => g.home_goals == null),
      past: games.filter((g) => g.home_goals != null).reverse(),
      points: picked
        ? games.map((g) => ({ n: form(g).played + 1, game: g, xg: form(g)[`xg_${kind}`], xga: form(g)[`xga_${kind}`] })).filter((p) => p.xg != null)
        : [],
    }
  }, [data, picked, kind])

  const teams = useMemo(
    () => [...(data?.teams || [])].sort((a, b) =>
      (b.all[`xg_${kind}`] ?? -99) - (b.all[`xga_${kind}`] ?? 0) - ((a.all[`xg_${kind}`] ?? -99) - (a.all[`xga_${kind}`] ?? 0)) || a.name.localeCompare(b.name)),
    [data, kind],
  )

  if (error) return <p className="error">{error}</p>
  if (!data) return <p className="loading">Lade xG…</p>
  if (!data.year) return <p className="sub">Keine beendeten Spiele in dieser Liga.</p>

  const pickTeam = (id) => {
    setTeam(id === team ? null : id)
    setLimit(PAGE)
  }
  const share = data.finished ? Math.round((100 * data.with_xg) / data.finished) : 0

  return (
    <div className="league-progress league-xg">
      <div className="toolbar">
        <label>
          Saison{' '}
          <select value={data.year} onChange={(e) => { setYear(Number(e.target.value)); setTeam(null); setLimit(PAGE) }}>
            {data.years.map((y) => <option key={y} value={y}>{y}</option>)}
          </select>
        </label>
        <label>
          Team{' '}
          <select value={picked?.id ?? ''} onChange={(e) => { setTeam(Number(e.target.value) || null); setLimit(PAGE) }}>
            <option value="">Alle Teams</option>
            {[...data.teams].sort((a, b) => a.name.localeCompare(b.name)).map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
          </select>
        </label>
      </div>
      <Pick label="Berechnung" options={KINDS} value={kind} onChange={setKind} />
      <Pick label="Welche Spiele zählen" options={SCOPES} value={scope} onChange={setScope} />
      <Pick label="Quelle" options={SOURCES} value={source} onChange={setSource} />
      <p className="sub">
        {source === 'real' ? 'Echtes xG' : 'Altes xG (calculatedXg, bei älteren Spielen fast gleich wie das Ergebnis)'} bei{' '}
        <strong>{data.with_xg} von {data.finished}</strong> beendeten Spielen ({share} %). Spiele ohne xG zählen nicht mit.
      </p>

      {picked ? (
        <>
          <h3>Verlauf {picked.name}</h3>
          {points.length ? (
            <PercentChart
              data={points}
              x="n"
              xLabel="Stand vor dem … Spiel der Saison"
              lines={LINES.map((l) => ({ ...l, last: picked.all[`${l.key}_${kind}`] }))}
              fmt={num}
              yAxis={{ domain: [0, 'auto'], width: 36 }}
              head={({ n, game: g }) => <>Vor Spiel {n} · {day(g.date)}<br />{g.home} – {g.away}</>}
            />
          ) : (
            <p className="sub">Noch kein Spiel mit xG in dieser Saison.</p>
          )}
        </>
      ) : null}

      {next.length ? (
        <>
          <h3>Kommende Spiele</h3>
          <GameRows games={next} scope={scope} kind={kind} team={team} onTeam={pickTeam} />
        </>
      ) : null}

      <h3>Vergangene Spiele</h3>
      <p className="sub">Stand beider Teams vor dem Anpfiff, nur mit früheren Spielen dieser Saison. Team antippen zeigt seinen Verlauf.</p>
      <GameRows games={past.slice(0, limit)} scope={scope} kind={kind} team={team} onTeam={pickTeam} />
      {past.length > limit ? (
        <button type="button" className="nav-btn" onClick={() => setLimit(past.length)}>Alle {past.length} Spiele zeigen</button>
      ) : null}

      <h3>Teams, Stand nach dem letzten Spiel</h3>
      <div className="table-wrap league-xg__table">
        <table>
          <thead>
            <tr>
              <th>Team</th>
              <th className="num">xG</th>
              <th className="num">xGA</th>
              <th className="num" title="Spiele mit xG, die im Wert stecken">Sp.</th>
              <th className="num">xG zu Hause</th>
              <th className="num">xGA zu Hause</th>
              <th className="num">xG auswärts</th>
              <th className="num">xGA auswärts</th>
            </tr>
          </thead>
          <tbody>
            {teams.map((t) => (
              <tr key={t.id} className={t.id === team ? 'selected' : undefined}>
                <td><button type="button" className="linkish" onClick={() => pickTeam(t.id)}>{t.name}</button></td>
                <FormCells form={t.all} kind={kind} />
                {[t.home, t.away].map((f) => [f[`xg_${kind}`], f[`xga_${kind}`]].map((v, i) => <td key={`${f === t.home}${i}`} className="num">{num(v)}</td>))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
