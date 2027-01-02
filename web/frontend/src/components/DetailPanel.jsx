import { useEffect, useState } from 'react'
import { api } from '../api'
import { useAuth } from '../auth'
import LeaguePeriod from './LeaguePeriod'
import LeagueProgress from './LeagueProgress'
import LeagueStreaks from './LeagueStreaks'
import LeagueXg from './LeagueXg'

function goalsBandClass(band) {
  if (band === 'u25') return 'band-u25'
  if (band === 'o25') return 'band-o25'
  if (band === 'o35') return 'band-o35'
  if (band === 'o45') return 'band-o45'
  return ''
}

/** Serie bis zu diesem Spiel: ▲3 = drittes Over in Folge, ▼2 = zweites Under in Folge */
function RunCell({ n, line }) {
  if (!n) return <td className="num muted">–</td>
  const k = Math.abs(n)
  return (
    <td className={`num ${n > 0 ? 'diff-pos' : 'muted'}`} title={`${k}. Spiel in Folge ${n > 0 ? 'Over' : 'Under'} ${line}`}>
      {n > 0 ? '▲' : '▼'}{k}
    </td>
  )
}

export default function DetailPanel({ selection, metric, onClose }) {
  const { isAdmin } = useAuth()
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [syncing, setSyncing] = useState(false)
  const [syncMsg, setSyncMsg] = useState('')
  const [year, setYear] = useState(null)
  const [tab, setTab] = useState('spiele')

  useEffect(() => {
    if (!selection) {
      setData(null)
      setYear(null)
      setSyncMsg('')
      return
    }
    setYear(null)
    setTab('spiele')
    setSyncMsg('')
  }, [selection?.id, selection?.source_id, selection?.phase])

  // Esc schliesst das Fenster (nicht, während ein Eingabefeld oder Auswahlmenü offen ist)
  useEffect(() => {
    if (!selection || !onClose) return undefined
    const onKey = (e) => {
      if (e.key === 'Escape' && !/^(INPUT|SELECT|TEXTAREA)$/.test(e.target?.tagName || '')) onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [selection, onClose])

  // Kopfzeile bleibt beim Scrollen unter der Menüleiste stehen (am Handy ist die Leiste höher)
  useEffect(() => {
    const bar = document.querySelector('header')
    if (!bar || !selection) return undefined
    const ro = new ResizeObserver(() =>
      document.documentElement.style.setProperty('--header-h', `${Math.round(bar.getBoundingClientRect().height)}px`),
    )
    ro.observe(bar)
    return () => ro.disconnect()
  }, [selection])

  async function loadDetail(y) {
    if (!selection) return
    setLoading(true)
    setError('')
    const id = selection.source_id || selection.id
    const phase = selection.phase || 'all'
    try {
      const d = await api.leagueDetail(id, phase, y)
      setData(d)
      if (y == null && d?.games_year != null) setYear(d.games_year)
    } catch (e) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    if (!selection) {
      setData(null)
      return
    }
    let cancelled = false
    ;(async () => {
      setLoading(true)
      setError('')
      try {
        const id = selection.source_id || selection.id
        const phase = selection.phase || 'all'
        const d = await api.leagueDetail(id, phase, year)
        if (cancelled) return
        setData(d)
        if (year == null && d?.games_year != null) setYear(d.games_year)
      } catch (e) {
        if (!cancelled) setError(e.message)
      } finally {
        if (!cancelled) setLoading(false)
      }
    })()
    return () => {
      cancelled = true
    }
  }, [selection, year])

  async function handleSync() {
    if (!selection || syncing) return
    const id = selection.source_id || selection.id
    const y = year ?? data?.games_year
    setSyncing(true)
    setSyncMsg('Lade fehlende Spiele von API…')
    try {
      const r = await api.leagueSync(id, y)
      const loaded = r.loaded ?? 0
      const found = r.total_found ?? 0
      setSyncMsg(
        loaded > 0
          ? `+${loaded} Spiele nachgeladen (${found} fertig in API)`
          : `Aktuell — keine neuen Spiele (${found} in API, bereits in DB)`,
      )
      await loadDetail(y)
    } catch (e) {
      setSyncMsg(`Fehler: ${e.message}`)
    } finally {
      setSyncing(false)
    }
  }

  if (!selection) {
    return (
      <aside className="detail">
        <p className="empty">Liga auswählen → alle Spiele (wie in Python)</p>
      </aside>
    )
  }

  const yearOptions =
    data?.available_years?.length > 0
      ? data.available_years
      : (data?.years || []).map((y) => Number(y)).filter((y) => Number.isFinite(y))

  return (
    <aside className="detail detail-wide">
      <div className="detail-head">
        <h2>{selection.name?.trim()}</h2>
        {onClose ? (
          <button type="button" className="nav-btn" onClick={onClose} title="Fenster schliessen (Esc)">
            ✕ Schliessen
          </button>
        ) : null}
      </div>
      <div className="sub">
        {selection.country} · ID {selection.source_id || selection.id}
        {selection.phase && selection.phase !== 'all' ? ` · ${selection.phase}` : ''}
      </div>

      <div className="detail-tabs">
        <button type="button" className={tab === 'spiele' ? 'active' : ''} onClick={() => setTab('spiele')}>
          Spiele {data?.games_n != null ? `(${data.games_n})` : ''}
        </button>
        <button type="button" className={tab === 'heute' ? 'active' : ''} onClick={() => setTab('heute')}>
          Heute ({data?.today_games?.length || 0})
        </button>
        <button type="button" className={tab === 'chart' ? 'active' : ''} onClick={() => setTab('chart')}>
          Chart
        </button>
        <button
          type="button"
          className={tab === 'zeitraum' ? 'active' : ''}
          onClick={() => setTab('zeitraum')}
          title="Gleicher Zeitraum in den vergangenen Saisons"
        >
          Zeitraum
        </button>
        <button
          type="button"
          className={tab === 'serien' ? 'active' : ''}
          onClick={() => setTab('serien')}
          title="Spiele in Folge über oder unter 2.5, 3.5 und 4.5 Toren"
        >
          Serien
        </button>
        <button
          type="button"
          className={tab === 'xg' ? 'active' : ''}
          onClick={() => setTab('xg')}
          title="xG und xGA beider Teams vor jedem Spiel"
        >
          xG / xGA
        </button>
      </div>

      {loading && <p className="loading">Lade Spiele…</p>}
      {error && <p className="error">{error}</p>}

      {data && tab === 'spiele' && (
        <>
          <div className="toolbar" style={{ marginBottom: '0.6rem' }}>
            <label>
              Saison{' '}
              <select
                value={year ?? data.games_year ?? ''}
                onChange={(e) => setYear(Number(e.target.value))}
              >
                {yearOptions.map((y) => (
                  <option key={y} value={y}>
                    {y}
                  </option>
                ))}
              </select>
            </label>
            {isAdmin ? (
              <button type="button" className="nav-btn" disabled={syncing} onClick={handleSync}>
                {syncing ? 'Lädt…' : 'Spiele nachladen'}
              </button>
            ) : null}
            <span className="sub" style={{ margin: 0 }}>
              beendet · neueste zuerst
            </span>
          </div>
          {syncMsg && <p className="sub sync-msg">{syncMsg}</p>}
          <div className="band-legend">
            <span className="band-u25">≤2.5</span>
            <span className="band-o25">Over 2.5</span>
            <span className="band-o35">Over 3.5</span>
            <span className="band-o45">Over 4.5</span>
          </div>
          {data.games?.length ? (
            <div className="league-games-wrap">
              <table className="league-games-table">
                <thead>
                  <tr>
                    <th>Datum</th>
                    <th>Heim</th>
                    <th>Gast</th>
                    <th>Erg.</th>
                    {['2.5', '3.5', '4.5'].map((l) => (
                      <th key={l} className="num" title={`Serie bis zu diesem Spiel: ▲ = Over ${l} in Folge, ▼ = Under ${l} in Folge`}>
                        Serie {l}
                      </th>
                    ))}
                    <th>Runde</th>
                  </tr>
                </thead>
                <tbody>
                  {data.games.map((g) => (
                    <tr key={g.id} className={goalsBandClass(g.goals_band)}>
                      <td className="mono">{(g.date || '').slice(0, 10)}</td>
                      <td>{g.home}</td>
                      <td>{g.away}</td>
                      <td className="mono num">
                        {g.home_score ?? '–'}:{g.away_score ?? '–'}
                      </td>
                      <RunCell n={g.run25} line="2.5" />
                      <RunCell n={g.run35} line="3.5" />
                      <RunCell n={g.run45} line="4.5" />
                      <td className="muted">{g.round || '–'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="sub">
              Keine beendeten Spiele für Saison {year ?? data.games_year}.{' '}
              {isAdmin ? (
                <button type="button" className="linkish" onClick={handleSync}>
                  Nachladen
                </button>
              ) : null}
            </p>
          )}
        </>
      )}

      {data && tab === 'heute' && (
        <>
          {data.today_games?.length ? (
            <ul className="today-list">
              {data.today_games.map((g) => (
                <li key={g.id}>
                  <div>
                    {g.home} – {g.away}
                  </div>
                  <div className="meta">
                    {(g.date || '').slice(0, 16)} · {g.round || '–'} · {g.status}
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <p className="sub">Keine offenen Spiele heute</p>
          )}
        </>
      )}

      {data && tab === 'zeitraum' && (
        <LeaguePeriod leagueId={selection.source_id || selection.id} phase={selection.phase || 'all'} />
      )}

      {data && tab === 'serien' && (
        <LeagueStreaks leagueId={selection.source_id || selection.id} phase={selection.phase || 'all'} />
      )}

      {data && tab === 'xg' && (
        <LeagueXg leagueId={selection.source_id || selection.id} phase={selection.phase || 'all'} />
      )}

      {data && tab === 'chart' && (
        <LeagueProgress
          leagueId={selection.source_id || selection.id}
          phase={selection.phase || 'all'}
          metric={metric}
        />
      )}
    </aside>
  )
}
