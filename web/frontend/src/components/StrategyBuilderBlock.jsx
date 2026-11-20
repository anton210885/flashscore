import { useCallback, useEffect, useState } from 'react'
import { api } from '../api'
import { useAuth } from '../auth'

const num = (v, d = 1) =>
  v == null || Number.isNaN(v) ? '—' : Number(v).toLocaleString('de-CH', { minimumFractionDigits: d, maximumFractionDigits: d })
const signed = (v, d = 1) => (v == null ? '—' : `${v > 0 ? '+' : ''}${num(v, d)} %`)
const cls = (v) => (v == null ? '' : v > 0 ? 'diff-pos' : v < 0 ? 'diff-neg' : '')
const when = (s) => (s ? s.replace('T', ' ').slice(0, 16) : '')
const span = (s) => (s?.roi_lo != null ? `${signed(s.roi_lo)} … ${signed(s.roi_hi)}` : '')
const KIND = { Home: 'diff', Away: 'diff', Draw: 'diff', 'Over 2.5': 'sum', 'Under 2.5': 'sum' }
/** „1.01-1.3, 1.31-1.5“ oder „1,01–1,3; 1,31–1,5“ → [[1.01, 1.3], [1.31, 1.5]] */
const parseBands = (text) =>
  [...String(text || '').matchAll(/(\d+(?:[.,]\d+)?)\s*[-–]\s*(\d+(?:[.,]\d+)?)/g)].map((m) => [
    Number(m[1].replace(',', '.')),
    Number(m[2].replace(',', '.')),
  ])
const bandsText = (list) => (list || []).map(([a, b]) => `${a}-${b}`).join(', ')

/** Automatische Strategie-Suche: lernen bis Stichtag, prüfen danach — und Treffer als Strategie speichern */
export default function StrategyBuilderBlock() {
  const { isAdmin } = useAuth()
  const [catalog, setCatalog] = useState(null)
  const [data, setData] = useState({ runs: [], running: {} })
  const [error, setError] = useState('')
  const [msg, setMsg] = useState('')
  const [selected, setSelected] = useState(null)
  const [detail, setDetail] = useState(null)
  const [cfg, setCfg] = useState({
    markets: ['Home', 'Away', 'Draw', 'Over 2.5', 'Under 2.5'],
    odds_type: 'opening',
    autoSplit: true,
    split: '2026-09-01',
    min_bets: 50,
    include_glicko: false,
    scope_only: false,
    bands: {},
    metrics: [],
    only_metric: false,
    season_min: 0,
    ml_model: '',
    ml_top: 10,
  })

  const load = useCallback(() => {
    api
      .builderRuns()
      .then((d) => {
        setData(d)
        setError('')
      })
      .catch((e) => setError(e.message))
  }, [])

  useEffect(() => {
    api.builderCatalog().then(setCatalog).catch((e) => setError(e.message))
    load()
  }, [load])

  const running = !!data.running?.running
  useEffect(() => {
    if (!running) return undefined
    const t = setInterval(load, 2000)
    return () => clearInterval(t)
  }, [running, load])

  const [waitFor, setWaitFor] = useState(null)
  useEffect(() => {
    if (waitFor && !running && data.runs.some((r) => r.id === waitFor)) {
      setSelected(waitFor)
      setWaitFor(null)
    }
  }, [waitFor, running, data.runs])

  useEffect(() => {
    if (!selected) {
      setDetail(null)
      return
    }
    api.builderRun(selected).then(setDetail).catch((e) => setError(e.message))
  }, [selected])

  const set = (k, v) => setCfg((x) => ({ ...x, [k]: v }))
  const toggleMarket = (m) =>
    setCfg((x) => ({ ...x, markets: x.markets.includes(m) ? x.markets.filter((y) => y !== m) : [...x.markets, m] }))

  const toggleMetric = (id) =>
    setCfg((x) => ({ ...x, metrics: x.metrics.includes(id) ? x.metrics.filter((y) => y !== id) : [...x.metrics, id] }))
  const kinds = new Set(cfg.markets.map((m) => KIND[m]))
  const metricChoices = (catalog?.metrics || []).filter((m) => kinds.has(m.kind) && (cfg.include_glicko || !m.glicko))

  const start = () => {
    setMsg('')
    const bands = {}
    for (const m of cfg.markets) {
      const t = cfg.bands[m]
      if (t && t.trim()) {
        const list = parseBands(t)
        if (!list.length) {
          setError(`Quotenbänder für ${m} nicht lesbar — Beispiel: 1.01-1.3, 1.31-1.5`)
          return
        }
        bands[m] = list
      }
    }
    const metrics = cfg.metrics.filter((id) => metricChoices.some((m) => m.id === id))
    api
      .builderStart({
        markets: cfg.markets,
        odds_type: cfg.odds_type,
        split: cfg.autoSplit ? null : cfg.split,
        min_bets: Number(cfg.min_bets) || 50,
        include_glicko: cfg.include_glicko,
        scope_only: cfg.scope_only,
        bands,
        metrics,
        only_metric: cfg.only_metric && metrics.length > 0,
        season_min: Number(cfg.season_min) || 0,
        ml_model: cfg.ml_model || null,
        ml_top: Number(cfg.ml_top) || 10,
      })
      .then((r) => {
        if (!r.started) setError(r.error || 'Konnte nicht starten')
        else {
          setError('')
          setWaitFor(r.run_id)
        }
        load()
      })
      .catch((e) => setError(e.message))
  }

  const remove = (id, e) => {
    e.stopPropagation()
    api.builderDelete(id).then(() => {
      if (selected === id) setSelected(null)
      load()
    })
  }

  const save = (i, row) => {
    const name = window.prompt('Name der neuen Strategie:', `builder_${row.combo.market}_${row.combo.odds_band.join('-')}`)
    if (name == null) return
    api
      .builderSave(detail.id, i, name)
      .then((r) => setMsg(`Gespeichert als Strategie „${r.name}“ — die Verifikation zeichnet ab jetzt ihre Wetten auf.`))
      .catch((e) => setError(e.message))
  }

  const res = detail?.result
  const s = res?.summary

  return (
    <>
      <div className="ml-grid">
        <section className="strat-card">
          <h3>Neue Suche</h3>
          <p className="muted ml-help">
            Pro Markt nur passende Metriken (Heim/Remis/Auswärts: Differenzen, Über/Unter: Summen) mit groben Schwellen.
            Ausgewählt wird nur, was im Lern- und im Auswahlzeitraum im Plus ist; der Prüfzeitraum bleibt unberührt.
          </p>
          <div className="strat-field">
            Märkte
            <div className="ml-checks ml-checks-row">
              {(catalog?.markets || []).map((m) => (
                <label key={m}>
                  <input type="checkbox" checked={cfg.markets.includes(m)} onChange={() => toggleMarket(m)} />
                  {m}
                </label>
              ))}
            </div>
          </div>
          <label className="strat-field">
            Quote
            <select value={cfg.odds_type} onChange={(e) => set('odds_type', e.target.value)}>
              <option value="opening">Opening (früh wetten)</option>
              <option value="closing">Closing (kurz vor Anpfiff)</option>
            </select>
          </label>
          {cfg.markets.map((m) => (
            <label className="strat-field" key={`b-${m}`}>
              Quotenbänder {m} (leer = Standard)
              <input
                type="text"
                placeholder={bandsText(catalog?.bands?.[m])}
                value={cfg.bands[m] || ''}
                onChange={(e) => setCfg((x) => ({ ...x, bands: { ...x.bands, [m]: e.target.value } }))}
              />
            </label>
          ))}
          <div className="strat-field">
            Parameter (keiner gewählt = alle passenden)
            <div className="ml-checks">
              {metricChoices.map((m) => (
                <label key={m.id}>
                  <input type="checkbox" checked={cfg.metrics.includes(m.id)} onChange={() => toggleMetric(m.id)} />
                  {m.label}
                  {m.glicko ? ' (Glicko)' : ''}
                </label>
              ))}
              {cfg.metrics.length ? (
                <label title="Sonst wird auch das reine Quotenband ohne Bedingung bewertet">
                  <input type="checkbox" checked={cfg.only_metric} onChange={(e) => set('only_metric', e.target.checked)} />
                  Nur mit Bedingung (Quotenband allein nicht zeigen)
                </label>
              ) : null}
            </div>
          </div>
          <label className="strat-field">
            Saison-Spiel-Nr. ab (beide Teams, 0 = egal)
            <input
              type="number"
              min={0}
              max={30}
              title="Z. B. 6: Saison-Durchschnitte erst ab dem 6. Liga-Spiel jedes Teams — vorher zu wackelig"
              value={cfg.season_min}
              onChange={(e) => set('season_min', e.target.value)}
            />
          </label>
          <label className="strat-field">
            ML-Prüfung der besten Treffer
            <select value={cfg.ml_model} onChange={(e) => set('ml_model', e.target.value)}>
              <option value="">keine</option>
              {(catalog?.ml_models || []).map((m) => (
                <option key={m.id} value={m.id}>
                  {m.label}
                </option>
              ))}
            </select>
          </label>
          {cfg.ml_model ? (
            <label className="strat-field">
              Wie viele Treffer mit ML prüfen (je ca. 25 s)
              <input type="number" min={1} max={20} value={cfg.ml_top} onChange={(e) => set('ml_top', e.target.value)} />
            </label>
          ) : null}
          <label className="strat-field">
            Mindestens Wetten im Lernzeitraum
            <input
              type="number"
              min={30}
              step={10}
              title="Weniger als 50 erhöht die Zahl der Zufallstreffer"
              value={cfg.min_bets}
              onChange={(e) => set('min_bets', e.target.value)}
            />
          </label>
          <div className="ml-checks">
            <label>
              <input type="checkbox" checked={cfg.autoSplit} onChange={(e) => set('autoSplit', e.target.checked)} />
              Zeiträume automatisch (60 % lernen, 20 % auswählen, 20 % prüfen)
            </label>
            {!cfg.autoSplit ? (
              <label className="strat-field">
                Prüfung ab (davor: Lernen, letztes Viertel = Auswahl)
                <input type="date" value={cfg.split} onChange={(e) => set('split', e.target.value)} />
              </label>
            ) : null}
            <label title="Glicko-Werte der Vergangenheit wurden oft erst nach Anpfiff geholt">
              <input
                type="checkbox"
                checked={cfg.include_glicko}
                onChange={(e) => set('include_glicko', e.target.checked)}
              />
              Glicko-Metriken einbeziehen (Achtung: Look-ahead in alten Daten)
            </label>
            <label>
              <input type="checkbox" checked={cfg.scope_only} onChange={(e) => set('scope_only', e.target.checked)} />
              Nur beobachtete Ligen
            </label>
          </div>
          {isAdmin ? (
            <button type="button" className="nav-btn ml-start" onClick={start} disabled={running || !cfg.markets.length}>
              {running ? `Sucht… ${data.running?.step || ''}` : 'Suche starten'}
            </button>
          ) : (
            <p className="muted admin-only-note">Suchen starten kann nur der Admin (der Server hat wenig Rechenleistung). Ergebnisse ansehen geht.</p>
          )}
        </section>

        <section className="strat-card ml-explain">
          <h3>Drei Zeitabschnitte</h3>
          <ul>
            <li>
              Wer viele Kombinationen auf denselben Daten ausprobiert, findet <b>immer</b> welche mit tollem ROI — durch
              Zufall. Darum drei Abschnitte:
            </li>
            <li>
              <b>Lernen</b>: alle Kombinationen bewerten. <b>Auswahl</b>: nur was auch hier im Plus ist, gilt als{' '}
              <b>stabil</b>. Rangfolge nach der unteren Grenze des ROI über beide zusammen.
            </li>
            <li>
              <b>Prüfung</b>: wird bei der Auswahl nie angeschaut. Erst hier zeigt sich, was hält. Würde man nach der Prüfung
              auswählen, wäre sie nur ein weiterer Lernzeitraum.
            </li>
            <li>
              <b>xROI</b> = Opening gegen Closing (wie auf der Strategie-Seite). Positiv heisst: der Markt ist danach in deine
              Richtung gegangen — ein guter früher Hinweis.
            </li>
            <li>
              <b>ML-Prüfung</b>: Für die besten Treffer lernt ein Modell auf allen Wetten vor dem Prüfzeitraum, welche
              Wetten man besser weglässt, und sortiert dann die Wetten im Prüfzeitraum. <b>Besteht</b> heisst: die
              Strategie ist im Prüfzeitraum im Plus, die vom Modell bevorzugten Wetten sind besser als alle und die
              aussortierten schlechter.
            </li>
            <li>
              <b>Speichern</b> legt die Kombination als Strategie an. Ab dann zeichnet die Verifikation ihre echten Wetten auf —
              der ehrlichste Test.
            </li>
          </ul>
        </section>
      </div>

      {error ? <div className="error-banner">{error}</div> : null}
      {msg ? <div className="ml-ok">{msg}</div> : null}

      <section className="stat-section">
        <h2>Bisherige Suchen</h2>
        {data.runs.length ? (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Zeit</th>
                  <th>Märkte</th>
                  <th>Quote</th>
                  <th>Stichtag</th>
                  <th className="num">Kombinationen</th>
                  <th className="num">stabil</th>
                  <th className="num">Top: Lern-ROI Ø</th>
                  <th className="num">Top: Prüf-ROI Ø</th>
                  <th className="num">im Plus (Prüfung)</th>
                  <th className="num">ML besteht</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {data.runs.map((r) => (
                  <tr
                    key={r.id}
                    className={`dq-row ${selected === r.id ? 'ml-sel' : ''}`}
                    onClick={() => setSelected(selected === r.id ? null : r.id)}
                  >
                    <td className="muted">{when(r.created_at)}</td>
                    <td>{(r.config?.markets || []).join(', ')}</td>
                    <td>{r.config?.odds_type}</td>
                    <td>{r.split || (r.status === 'error' ? <span className="diff-neg">{r.error}</span> : '—')}</td>
                    <td className="num">{r.summary?.n_tested ?? '—'}</td>
                    <td className="num">{r.summary?.n_stable ?? '—'}</td>
                    <td className={`num ${cls(r.summary?.top_train_roi_avg)}`}>{signed(r.summary?.top_train_roi_avg)}</td>
                    <td className={`num ${cls(r.summary?.top_test_roi_weighted ?? r.summary?.top_test_roi_avg)}`}>
                      {signed(r.summary?.top_test_roi_weighted ?? r.summary?.top_test_roi_avg)}
                    </td>
                    <td className="num">
                      {r.summary ? `${r.summary.top_test_positive} / ${r.summary.top_test_n}` : '—'}
                    </td>
                    <td className="num">
                      {r.config?.ml_model && r.summary ? `${r.summary.ml_passed ?? 0} / ${r.summary.ml_checked ?? 0}` : '—'}
                    </td>
                    <td>
                      {isAdmin ? (
                        <button type="button" className="ml-del" title="Suche löschen" onClick={(e) => remove(r.id, e)}>
                          ×
                        </button>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="muted">Noch keine Suche. Starte oben die erste.</p>
        )}
      </section>

      {res ? (
        <section className="strat-card ml-detail">
          <div className="toolbar">
            <div>
              <h2>Ergebnis der Suche</h2>
              <p className="page-sub">
                {when(detail.created_at)} · {detail.seconds}s · Lernen {res.train_from} – {res.valid_from || res.split} (
                {res.train_games} Spiele)
                {res.valid_from ? ` · Auswahl bis ${res.split} (${res.valid_games})` : ''} · Prüfung ab {res.split} bis{' '}
                {res.test_to} ({res.test_games})
              </p>
            </div>
            <button type="button" className="nav-btn nav-btn--muted" onClick={() => setSelected(null)}>
              Schliessen
            </button>
          </div>
          <div className="ml-verdict">
            {s.n_tested.toLocaleString('de-CH')} Kombinationen getestet
            {s.n_stable != null ? `, davon ${s.n_stable} stabil (Lernen und Auswahl im Plus)` : ''}. Die besten{' '}
            {s.top_test_n} im Prüfzeitraum:{' '}
            <b className={cls(s.top_test_roi_weighted ?? s.top_test_roi_avg)}>
              {signed(s.top_test_roi_weighted ?? s.top_test_roi_avg)}
            </b>
            {s.top_test_bets ? ` über ${s.top_test_bets} Wetten (gewichtet)` : ''}, {s.top_test_positive} von {s.top_test_n}{' '}
            im Plus
            {s.top_test_xroi_avg != null ? `, xROI Ø ${signed(s.top_test_xroi_avg, 2)}` : ''}.{' '}
            {(s.top_test_roi_weighted ?? s.top_test_roi_avg) > 0
              ? 'Ein Teil hält — Kandidaten als Strategie speichern und in der Verifikation beobachten.'
              : 'Im Prüfzeitraum kein Vorteil — das meiste war Zufall.'}
            {detail.config?.ml_model
              ? ` ML-Prüfung: ${s.ml_passed ?? 0} von ${s.ml_checked ?? 0} geprüften Strategien bestehen.`
              : ''}
          </div>
          <div className="table-wrap">
            <table className="data-table ml-small">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Kombination</th>
                  <th className="num">Lern: Wetten</th>
                  <th className="num">Lern: ROI</th>
                  <th className="num">Lern: Spanne</th>
                  <th className="num">Auswahl: Wetten</th>
                  <th className="num">Auswahl: ROI</th>
                  <th className="num">Prüf: Wetten</th>
                  <th className="num">Prüf: ROI</th>
                  <th className="num">Prüf: Treffer</th>
                  <th className="num">Prüf: xROI</th>
                  {detail.config?.ml_model ? <th>ML: alle → bevorzugt / aussortiert</th> : null}
                  <th />
                </tr>
              </thead>
              <tbody>
                {res.top.map((r, i) => (
                  <tr key={r.label}>
                    <td className="muted">{i + 1}</td>
                    <td>
                      {r.label}
                      {r.glicko ? <span className="dq-chip dq-warn ml-tag">Glicko</span> : null}
                      {r.stable === false ? <span className="dq-chip dq-info ml-tag">nicht stabil</span> : null}
                    </td>
                    <td className="num">{r.train.n}</td>
                    <td className={`num ${cls(r.train.roi)}`}>{signed(r.train.roi)}</td>
                    <td className="num muted">{span(r.train)}</td>
                    <td className="num">{r.valid?.n ?? '—'}</td>
                    <td className={`num ${cls(r.valid?.roi)}`}>{signed(r.valid?.roi)}</td>
                    <td className="num">{r.test.n ?? 0}</td>
                    <td className={`num ${cls(r.test.roi)}`}>{signed(r.test.roi)}</td>
                    <td className="num">{r.test.hit != null ? `${num(r.test.hit, 0)} %` : '—'}</td>
                    <td className={`num ${cls(r.test.xroi)}`}>{signed(r.test.xroi, 2)}</td>
                    {detail.config?.ml_model ? <MlCell ml={r.ml} /> : null}
                    <td>
                      {isAdmin ? (
                        <button type="button" className="nav-btn nav-btn--muted ml-save" onClick={() => save(i, r)}>
                          Als Strategie speichern
                        </button>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="muted ml-legend">
            Spanne = 95 %-Bereich des ROI. Im Prüfzeitraum sind es meist nur wenige Wetten pro Kombination — einzelne
            Werte schwanken stark, aussagekräftig ist der Durchschnitt über alle.
          </p>
        </section>
      ) : detail?.error ? (
        <div className="error-banner">{detail.error}</div>
      ) : null}
    </>
  )
}

/** ML-Prüfung einer Kombination: ROI aller Wetten → vom Modell bevorzugte Hälfte / aussortierte Hälfte */
function MlCell({ ml }) {
  if (!ml) return <td className="muted">nicht geprüft</td>
  if (ml.error)
    return (
      <td className="muted" title={ml.error}>
        zu wenig Wetten
      </td>
    )
  const tip = [
    `Gelernt auf ${ml.n_train} Wetten, geprüft auf ${ml.n_test}.`,
    ml.importance?.length ? `Wichtigste Merkmale: ${ml.importance.map((x) => x.feature).join(', ')}` : '',
    ...(ml.notes || []),
  ]
    .filter(Boolean)
    .join('\n')
  return (
    <td title={tip}>
      <span className={cls(ml.all?.roi_pct)}>{signed(ml.all?.roi_pct)}</span>
      {' → '}
      <b className={cls(ml.better?.roi_pct)}>{signed(ml.better?.roi_pct)}</b>
      {' / '}
      <span className={cls(ml.worse?.roi_pct)}>{signed(ml.worse?.roi_pct)}</span>
      {ml.passed ? (
        <span className="dq-chip dq-ok ml-tag">besteht</span>
      ) : !ml.learned ? (
        <span className="dq-chip dq-info ml-tag">nichts gelernt</span>
      ) : ml.separates ? (
        <span className="dq-chip dq-info ml-tag">trennt, aber Minus</span>
      ) : (
        <span className="dq-chip dq-warn ml-tag">trennt nicht</span>
      )}
    </td>
  )
}
