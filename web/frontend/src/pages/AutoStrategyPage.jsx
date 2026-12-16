import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import AutoStrategyPanel from '../components/AutoStrategyPanel'
import { loadStrategyResults } from '../strategyResultsStore'
import { STRATEGY_DEFAULTS, STRATEGY_APPLY_KEY } from './StrategyPage'

const BASE_KEY = 'fs-auto-base'

const BASIC = {
  odds_type: 'closing',
  gender_filter: 'men',
  country_filter: '',
  league_filter: '',
  date_from: '',
  date_to: '',
}

function loadBase() {
  try {
    return { ...BASIC, ...(JSON.parse(localStorage.getItem(BASE_KEY) || '{}') || {}) }
  } catch {
    return { ...BASIC }
  }
}

/** Eigenes Tab: alle Quotenband-Kombinationen auswerten, Treffer als Strategie übernehmen. */
export default function AutoStrategyPage() {
  const navigate = useNavigate()
  const [basic, setBasic] = useState(loadBase)
  const last = useMemo(() => loadStrategyResults()?.filters || null, [])
  const [useLast, setUseLast] = useState(false)

  const setB = (k, v) =>
    setBasic((b) => {
      const next = { ...b, [k]: v }
      localStorage.setItem(BASE_KEY, JSON.stringify(next))
      return next
    })

  // Basis: Standard-Filter (oder die der letzten Strategie-Analyse) + die Grundfilter hier
  const filters = useMemo(() => {
    const start = useLast && last ? { ...STRATEGY_DEFAULTS, ...last } : { ...STRATEGY_DEFAULTS }
    return useLast && last ? start : { ...start, ...basic }
  }, [useLast, last, basic])

  const apply = (patch) => {
    sessionStorage.setItem(STRATEGY_APPLY_KEY, JSON.stringify({ ...filters, ...patch }))
    navigate('/strategy')
  }

  return (
    <div className="page auto-page">
      <h1>Auto-Strategie</h1>
      <p className="muted">
        Wertet alle Kombinationen von Quotenbändern aus (z. B. Home 1,5–1,6 × Over 1,7–1,8) und zeigt Profit, ROI, xROI und
        Anzahl Spiele je Kombination. Gute Kombinationen auswählen → „Als Strategie übernehmen“ öffnet die Strategie-Seite
        mit diesen Filtern.
      </p>

      <section className="strat-card auto-config" style={{ marginBottom: '1rem' }}>
        <div className="auto-row">
          <strong>Basis</strong>
          <label className="auto-check">
            <input type="radio" checked={!useLast} onChange={() => setUseLast(false)} />
            Grundfilter hier
          </label>
          <label className="auto-check" title={last ? '' : 'Noch keine Analyse auf der Strategie-Seite in dieser Sitzung'}>
            <input type="radio" checked={useLast} disabled={!last} onChange={() => setUseLast(true)} />
            Alle Filter der letzten Strategie-Analyse{last ? '' : ' (keine vorhanden)'}
          </label>
        </div>
        {!useLast ? (
          <div className="auto-row">
            <label className="auto-check">
              Quote
              <select value={basic.odds_type} onChange={(e) => setB('odds_type', e.target.value)}>
                <option value="closing">Closing</option>
                <option value="opening">Opening</option>
              </select>
            </label>
            <label className="auto-check">
              Geschlecht
              <select value={basic.gender_filter} onChange={(e) => setB('gender_filter', e.target.value)}>
                <option value="men">Männer</option>
                <option value="women">Frauen</option>
                <option value="all">Beide</option>
              </select>
            </label>
            <label className="auto-check">
              Land
              <input
                className="auto-text"
                value={basic.country_filter}
                placeholder="alle"
                onChange={(e) => setB('country_filter', e.target.value)}
              />
            </label>
            <label className="auto-check">
              Liga
              <input
                className="auto-text"
                value={basic.league_filter}
                placeholder="alle"
                onChange={(e) => setB('league_filter', e.target.value)}
              />
            </label>
            <label className="auto-check">
              Von
              <input type="date" value={basic.date_from} onChange={(e) => setB('date_from', e.target.value)} />
            </label>
            <label className="auto-check">
              Bis
              <input type="date" value={basic.date_to} onChange={(e) => setB('date_to', e.target.value)} />
            </label>
          </div>
        ) : (
          <p className="muted" style={{ margin: 0 }}>
            Liga, Saison, Glicko, xG, Wetter … wie zuletzt auf der Strategie-Seite analysiert — nur die Quotengrenzen der
            gewählten Dimensionen werden ersetzt.
          </p>
        )}
      </section>

      <AutoStrategyPanel filters={filters} onApply={apply} />
    </div>
  )
}
