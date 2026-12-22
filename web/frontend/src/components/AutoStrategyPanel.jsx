import { useEffect, useMemo, useState } from 'react'
import { api } from '../api'

/** Auto-Strategie: alle Kombinationen von Quotenbändern mit den aktuellen Strategie-Filtern auswerten. */

const MARKETS = ['Home', 'Draw', 'Away', 'Over 2.5', 'Under 2.5', 'Over 3.5', 'Under 3.5']
const MARKET_KEYS = {
  Home: 'market_home',
  Draw: 'market_draw',
  Away: 'market_away',
  'Over 2.5': 'market_over',
  'Under 2.5': 'market_under',
  'Over 3.5': 'market_over_35',
  'Under 3.5': 'market_under_35',
}
const ODDS = [
  { key: 'home', label: 'Home-Quote', min: 'odds_home_min', max: 'odds_home_max' },
  { key: 'draw', label: 'Remis-Quote', min: 'odds_draw_min', max: 'odds_draw_max' },
  { key: 'away', label: 'Auswärts-Quote', min: 'odds_away_min', max: 'odds_away_max' },
  { key: 'over', label: 'Over-2.5-Quote', min: 'odds_over_min', max: 'odds_over_max' },
  { key: 'under', label: 'Under-2.5-Quote', min: 'odds_under_min', max: 'odds_under_max' },
]
const ODDS_BY_KEY = Object.fromEntries(ODDS.map((o) => [o.key, o]))
const BANDS_1X2 =
  '1.01-1.3, 1.31-1.5, 1.51-1.7, 1.71-1.9, 1.91-2.1, 2.11-2.5, 2.51-3, 3.01-3.5, 3.51-4, 4.01-4.5, 4.51-5, 5.01-5.5, 5.51-6'
const BANDS_OU = '1.01-1.3, 1.31-1.5, 1.51-1.7, 1.71-1.9, 1.91-2.1, 2.11-2.3, 2.31-2.5, 2.51-3'
const defaultBands = (odds) => (odds === 'over' || odds === 'under' ? BANDS_OU : BANDS_1X2)
const defaultRange = (odds) => (odds === 'over' || odds === 'under' ? ['1', '3'] : ['1', '6'])

const STORE_KEY = 'fs-auto-strategy'
const DEFAULT_CFG = {
  markets: ['Home'],
  dims: [
    { odds: 'home', from: '1', to: '6', text: BANDS_1X2 },
    { odds: 'over', from: '1', to: '3', text: BANDS_OU },
  ],
  useDim2: true,
  minN: 30,
}

function loadStore() {
  try {
    const s = JSON.parse(localStorage.getItem(STORE_KEY) || '{}')
    return { cfg: { ...DEFAULT_CFG, ...(s.cfg || {}) }, groups: Array.isArray(s.groups) ? s.groups : [] }
  } catch {
    return { cfg: DEFAULT_CFG, groups: [] }
  }
}

function saveStore(cfg, groups) {
  try {
    localStorage.setItem(STORE_KEY, JSON.stringify({ cfg, groups }))
  } catch {
    /* privat / voll – egal */
  }
}

export function parseBands(text) {
  const out = []
  const re = /(\d+(?:[.,]\d+)?)\s*[-–]\s*(\d+(?:[.,]\d+)?)/g
  let m
  while ((m = re.exec(String(text || '')))) {
    out.push([parseFloat(m[1].replace(',', '.')), parseFloat(m[2].replace(',', '.'))])
  }
  return out
}

function bandsInRange(odds, from, to) {
  const lo = parseFloat(String(from).replace(',', '.'))
  const hi = parseFloat(String(to).replace(',', '.'))
  return parseBands(defaultBands(odds))
    .filter(([a, b]) => (Number.isNaN(lo) || a >= lo - 1e-9) && (Number.isNaN(hi) || b <= hi + 1e-9))
    .map(([a, b]) => `${a}-${b}`)
    .join(', ')
}

const cellId = (key) => key.join('-')
const fmt = (v, d = 1) => (v == null || Number.isNaN(v) ? '—' : Number(v).toFixed(d))
const signed = (v, d = 1) => (v == null ? '—' : `${v > 0 ? '+' : ''}${Number(v).toFixed(d)}`)
const cls = (v) => (v == null ? '' : v > 0 ? 'pos' : v < 0 ? 'neg' : '')
const stable = (r) => r.roi_h1 != null && r.roi_h2 != null && r.roi_h1 > 0 && r.roi_h2 > 0 && r.n_h1 >= 10 && r.n_h2 >= 10

function heat(roi, n, minN) {
  if (roi == null || n < minN) return 'transparent'
  const a = Math.min(Math.abs(roi) / 25, 1) * 0.55 + 0.08
  return roi >= 0 ? `rgba(52, 211, 153, ${a})` : `rgba(248, 113, 113, ${a})`
}

/** zusammenhängende Läufe: [0,1,2,5] → "1.01–1.7, 2.51–3" */
function bandRuns(idxs, bands) {
  const s = [...new Set(idxs)].sort((a, b) => a - b)
  const runs = []
  for (const i of s) {
    const last = runs[runs.length - 1]
    if (last && i === last[1] + 1) last[1] = i
    else runs.push([i, i])
  }
  return runs.map(([a, b]) => `${bands[a][0]}–${bands[b][1]}`).join(', ')
}

function describe(keys, res) {
  if (!keys.length || !res) return ''
  const markets = [...new Set(keys.map((k) => res.markets[k[0]]))]
  const parts = [markets.join('/')]
  res.dims.forEach((d, i) => {
    parts.push(`${ODDS_BY_KEY[d.odds]?.label || d.odds} ${bandRuns(keys.map((k) => k[i + 1]), d.bands)}`)
  })
  return parts.join(' · ')
}

/** Strategie-Filter, wenn die Auswahl ein zusammenhängendes Rechteck in einem Markt ist */
function toFilters(keys, res) {
  if (!keys.length) return null
  const markets = new Set(keys.map((k) => k[0]))
  if (markets.size !== 1) return null
  const ranges = res.dims.map((_, i) => [...new Set(keys.map((k) => k[i + 1]))].sort((a, b) => a - b))
  let size = 1
  for (const r of ranges) {
    if (r[r.length - 1] - r[0] + 1 !== r.length) return null
    size *= r.length
  }
  if (size !== new Set(keys.map(cellId)).size) return null
  const market = res.markets[keys[0][0]]
  const patch = {}
  Object.values(MARKET_KEYS).forEach((k) => {
    patch[k] = false
  })
  patch.market_over_45 = false
  patch.market_under_45 = false
  patch[MARKET_KEYS[market]] = true
  res.dims.forEach((d, i) => {
    const o = ODDS_BY_KEY[d.odds]
    patch[o.min] = String(d.bands[ranges[i][0]][0])
    patch[o.max] = String(d.bands[ranges[i][ranges[i].length - 1]][1])
  })
  return patch
}

const COLS = [
  { key: 'n', label: 'Spiele', title: 'Anzahl Wetten' },
  { key: 'win_rate', label: 'Treffer %', fmt: (v) => fmt(v) },
  { key: 'break_even', label: 'Break-even %', title: 'Nötige Trefferquote bei dieser Ø Quote (100 ÷ Quote)', fmt: (v) => fmt(v) },
  { key: 'avg_odds', label: 'Ø Quote', fmt: (v) => fmt(v, 2) },
  { key: 'profit', label: 'Profit', title: 'Einheiten bei 1 pro Wette', fmt: (v) => signed(v, 1), color: true },
  { key: 'roi', label: 'ROI %', fmt: (v) => signed(v), color: true },
  { key: 'xroi', label: 'xROI %', title: 'Ø Opening- gegen Closing-Quote (CLV)', fmt: (v) => signed(v, 2), color: true },
  { key: 'max_dd', label: 'Max DD', title: 'Grösster Verlust vom Höchststand', fmt: (v) => fmt(v, 1) },
  { key: 'roi_h1', label: 'ROI 1. Hälfte', title: 'ältere Hälfte der Spiele', fmt: (v) => signed(v), color: true },
  { key: 'roi_h2', label: 'ROI 2. Hälfte', title: 'neuere Hälfte der Spiele', fmt: (v) => signed(v), color: true },
]

function MetricCells({ r }) {
  return COLS.map((c) => (
    <td key={c.key} className={`num ${c.color ? cls(r[c.key]) : ''}`}>
      {c.fmt ? c.fmt(r[c.key]) : r[c.key] ?? '—'}
    </td>
  ))
}

const num2 = (v) => String(v).replace('.', ',')
const bestText = (b) => `${b.label} ${b.op === '>=' ? '≥' : '≤'} ${num2(b.value)}`
const bestTitle = (b) =>
  `${bestText(b)}\n` +
  `Gesucht in der 1. Hälfte: ROI ${signed(b.h1_base.roi)} → ${signed(b.h1.roi)} % (${b.h1.n} von ${b.h1_base.n} Wetten)\n` +
  `Geprüft in der 2. Hälfte: ROI ${signed(b.h2_base.roi)} → ${signed(b.h2.roi)} % (${b.h2.n} von ${b.h2_base.n} Wetten)\n` +
  `Gesamt mit Parameter: ${b.all.n} Wetten · Profit ${signed(b.all.profit)} · ROI ${signed(b.all.roi)} %` +
  (b.others?.length ? `\nWeitere: ${b.others.map(bestText).join(' · ')}` : '')

/** Bester Zusatz-Parameter (kompakt in der Tabelle) */
function BestCell({ b }) {
  if (!b) return <td className="muted">—</td>
  return (
    <td className="auto-best" title={bestTitle(b)}>
      {b.confirmed ? '✓ ' : ''}
      {bestText(b)}
      <span className={`auto-best-roi ${cls(b.h2.roi - b.h2_base.roi)}`}>
        {' '}
        2. H. {signed(b.h2_base.roi)} → {signed(b.h2.roi)} %
      </span>
    </td>
  )
}

/** Vergleichs-Filter der Strategie-Seite um den Parameter ergänzen */
function withParam(patch, best, filters) {
  if (!patch || !best) return patch
  const cmp = { ...best.cmp, comparison_value: String(best.cmp.comparison_value) }
  if (filters.use_xg_comparison) {
    return { ...patch, xg_comparisons: [...(filters.xg_comparisons || []), cmp] }
  }
  return {
    ...patch,
    use_xg_comparison: true,
    xg_attr1: cmp.attr1,
    xg_operation: cmp.operation,
    xg_attr2: cmp.attr2,
    xg_comparison_operator: cmp.comparison_operator,
    xg_comparison_value: cmp.comparison_value,
    xg_comparisons: [],
  }
}

export default function AutoStrategyPanel({ filters, onApply }) {
  const initial = useMemo(loadStore, [])
  const [cfg, setCfg] = useState(initial.cfg)
  const [groups, setGroups] = useState(initial.groups)
  const [res, setRes] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [view, setView] = useState('list')
  const [sort, setSort] = useState({ key: 'roi', dir: -1 })
  const [onlyStable, setOnlyStable] = useState(false)
  const [onlyPlus, setOnlyPlus] = useState(false)
  const [matrixMarket, setMatrixMarket] = useState(0)
  const [matrixMetric, setMatrixMetric] = useState('roi')
  const [selected, setSelected] = useState(() => new Set())
  const [groupRes, setGroupRes] = useState(null)

  useEffect(() => saveStore(cfg, groups), [cfg, groups])

  const setDim = (i, patch) =>
    setCfg((c) => ({ ...c, dims: c.dims.map((d, j) => (j === i ? { ...d, ...patch } : d)) }))
  const changeOdds = (i, odds) => {
    const [from, to] = defaultRange(odds)
    setDim(i, { odds, from, to, text: bandsInRange(odds, from, to) })
  }
  const toggleMarket = (m) =>
    setCfg((c) => ({ ...c, markets: c.markets.includes(m) ? c.markets.filter((x) => x !== m) : [...c.markets, m] }))

  const activeDims = cfg.useDim2 ? cfg.dims : cfg.dims.slice(0, 1)
  const nCombos = cfg.markets.length * activeDims.reduce((p, d) => p * parseBands(d.text).length, 1)

  const compute = () => {
    setLoading(true)
    setError('')
    setSelected(new Set())
    setGroupRes(null)
    api
      .strategyAutoGrid({
        filters,
        markets: MARKETS.filter((m) => cfg.markets.includes(m)),
        dims: activeDims.map((d) => ({ odds: d.odds, bands: parseBands(d.text) })),
      })
      .then((r) => {
        setRes(r)
        setMatrixMarket(0)
      })
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false))
  }

  const selKeys = useMemo(() => [...selected].map((s) => s.split('-').map(Number)), [selected])

  useEffect(() => {
    if (!res || !selKeys.length) {
      setGroupRes(null)
      return
    }
    const t = setTimeout(() => {
      api
        .strategyAutoGroup(res.token, selKeys)
        .then(setGroupRes)
        .catch((e) => setError(e.message))
    }, 250)
    return () => clearTimeout(t)
  }, [res, selKeys])

  const toggleCells = (keys) =>
    setSelected((s) => {
      const ids = keys.map(cellId)
      const allIn = ids.every((id) => s.has(id))
      const next = new Set(s)
      ids.forEach((id) => (allIn ? next.delete(id) : next.add(id)))
      return next
    })

  const minN = Number(cfg.minN) || 0
  const sortRows = (rows) =>
    [...rows].sort((a, b) => {
      const av = a[sort.key] ?? -Infinity
      const bv = b[sort.key] ?? -Infinity
      return av < bv ? -sort.dir : av > bv ? sort.dir : 0
    })
  const filterRows = (rows) =>
    rows.filter((r) => r.n >= minN && (!onlyStable || stable(r)) && (!onlyPlus || r.roi > 0))

  const bandLabel = (dimIdx, bi) => {
    const b = res?.dims[dimIdx]?.bands[bi]
    return b ? `${b[0]}–${b[1]}` : '—'
  }

  const headers = (lead, withBest = true) => (
    <tr>
      {lead}
      {COLS.map((c) => (
        <th
          key={c.key}
          className="num"
          title={c.title}
          onClick={() => setSort((s) => ({ key: c.key, dir: s.key === c.key ? -s.dir : -1 }))}
        >
          {c.label}
          {sort.key === c.key ? (sort.dir < 0 ? ' ▼' : ' ▲') : ''}
        </th>
      ))}
      <th title="ROI in beiden Hälften positiv (je ≥ 10 Spiele)">Stabil</th>
      {withBest ? (
        <th title="Parameter, der den ROI dieser Kombination am meisten verbessert. Schwelle aus der 1. Hälfte, geprüft in der 2. Hälfte. ✓ = auch in der 2. Hälfte besser (≥ 30 Wetten).">
          Bester Zusatz-Parameter
        </th>
      ) : null}
    </tr>
  )

  const cellsByKey = useMemo(() => {
    const m = new Map()
    ;(res?.cells || []).forEach((c) => m.set(cellId(c.key), c))
    return m
  }, [res])

  const applyKeys = (keys) => {
    const patch = toFilters(keys, res)
    if (patch) onApply(patch)
  }

  const saveGroup = () => {
    if (!groupRes) return
    const desc = describe(selKeys, res)
    const name = window.prompt('Name der Gruppe:', desc)
    if (name == null) return
    setGroups((g) => [
      { id: Date.now(), name: name || desc, desc, odds_type: res.odds_type, patch: toFilters(selKeys, res), m: groupRes },
      ...g,
    ])
  }

  const renderList = () => {
    const rows = sortRows(filterRows(res.cells))
    return (
      <div className="table-wrap">
        <table>
          <thead>
            {headers(
              <>
                <th />
                <th>Markt</th>
                {res.dims.map((d, i) => (
                  <th key={i}>{ODDS_BY_KEY[d.odds]?.label}</th>
                ))}
              </>,
            )}
          </thead>
          <tbody>
            {rows.map((r) => {
              const id = cellId(r.key)
              return (
                <tr key={id} className={selected.has(id) ? 'selected' : ''} onClick={() => toggleCells([r.key])}>
                  <td>
                    <input type="checkbox" readOnly checked={selected.has(id)} />
                  </td>
                  <td>{res.markets[r.key[0]]}</td>
                  {res.dims.map((_, i) => (
                    <td key={i}>{bandLabel(i, r.key[i + 1])}</td>
                  ))}
                  <MetricCells r={r} />
                  <td>{stable(r) ? '✓' : ''}</td>
                  <BestCell b={r.best} />
                </tr>
              )
            })}
          </tbody>
        </table>
        {!rows.length ? <p className="muted">Keine Kombination erfüllt die Anzeige-Filter.</p> : null}
      </div>
    )
  }

  const renderGrouped = (dimIdx) => {
    const src = dimIdx === 'market' ? res.by_market : res.by_dim[dimIdx]
    const rows = sortRows(filterRows(src))
    const cellsOf = (r) =>
      res.cells
        .filter((c) => c.key[0] === r.key[0] && (dimIdx === 'market' || c.key[dimIdx + 1] === r.key[1]))
        .map((c) => c.key)
    return (
      <div className="table-wrap">
        <p className="muted">Zeile anklicken = alle ihre Kombinationen auswählen.</p>
        <table>
          <thead>
            {headers(
              <>
                <th>Markt</th>
                {dimIdx === 'market' ? null : <th>{ODDS_BY_KEY[res.dims[dimIdx].odds]?.label}</th>}
              </>,
            )}
          </thead>
          <tbody>
            {rows.map((r) => {
              const keys = cellsOf(r)
              const on = keys.length && keys.every((k) => selected.has(cellId(k)))
              return (
                <tr key={r.key.join('-')} className={on ? 'selected' : ''} onClick={() => toggleCells(keys)}>
                  <td>{res.markets[r.key[0]]}</td>
                  {dimIdx === 'market' ? null : <td>{bandLabel(dimIdx, r.key[1])}</td>}
                  <MetricCells r={r} />
                  <td>{stable(r) ? '✓' : ''}</td>
                  <BestCell b={r.best} />
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    )
  }

  const renderMatrix = () => {
    const d0 = res.dims[0]
    const d1 = res.dims[1]
    const cols = d1 ? d1.bands.map((_, j) => j) : [null]
    const metric = COLS.find((c) => c.key === matrixMetric) || COLS[5]
    return (
      <>
        <div className="auto-row">
          {res.markets.length > 1 ? (
            <label>
              Markt{' '}
              <select value={matrixMarket} onChange={(e) => setMatrixMarket(Number(e.target.value))}>
                {res.markets.map((m, i) => (
                  <option key={m} value={i}>
                    {m}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          <label>
            Wert{' '}
            <select value={matrixMetric} onChange={(e) => setMatrixMetric(e.target.value)}>
              {COLS.map((c) => (
                <option key={c.key} value={c.key}>
                  {c.label}
                </option>
              ))}
            </select>
          </label>
          <span className="muted">
            Farbe = ROI (grün Plus, rot Minus; grau = weniger als {minN} Spiele) · Klick = auswählen
          </span>
        </div>
        <div className="table-wrap">
          <table className="auto-matrix">
            <thead>
              <tr>
                <th>
                  {ODDS_BY_KEY[d0.odds]?.label}
                  {d1 ? ` ↓ / ${ODDS_BY_KEY[d1.odds]?.label} →` : ''}
                </th>
                {cols.map((j) => (
                  <th key={j ?? 'x'} className="num">
                    {j == null ? 'alle' : bandLabel(1, j)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {d0.bands.map((_, i) => (
                <tr key={i}>
                  <th>{bandLabel(0, i)}</th>
                  {cols.map((j) => {
                    const key = j == null ? [matrixMarket, i] : [matrixMarket, i, j]
                    const c = cellsByKey.get(cellId(key))
                    const sel = selected.has(cellId(key))
                    return (
                      <td
                        key={j ?? 'x'}
                        className={`num auto-cell ${sel ? 'auto-cell--sel' : ''}`}
                        style={{ background: c ? heat(c.roi, c.n, minN) : 'transparent' }}
                        onClick={() => c && toggleCells([key])}
                        title={
                          c
                            ? `${c.n} Spiele · ROI ${signed(c.roi)} % · Profit ${signed(c.profit)} · 1./2. Hälfte ${signed(
                                c.roi_h1,
                              )} / ${signed(c.roi_h2)} %`
                            : 'keine Spiele'
                        }
                      >
                        {c ? (
                          <>
                            {metric.fmt ? metric.fmt(c[metric.key]) : c[metric.key]}
                            <span className="auto-n">{c.n}</span>
                          </>
                        ) : (
                          <span className="muted">·</span>
                        )}
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </>
    )
  }

  const applicable = res && selKeys.length ? toFilters(selKeys, res) : null

  return (
    <div className="auto-strategy">
      <p className="muted">
        Nutzt die Basis-Filter oben — nur die Quotengrenzen der gewählten Dimensionen werden ersetzt. Quote: <strong>{filters.odds_type === 'opening' ? 'Opening' : 'Closing'}</strong>.
      </p>

      <section className="strat-card auto-config">
        <div className="auto-row">
          <strong>Märkte</strong>
          {MARKETS.map((m) => (
            <label key={m} className="auto-check">
              <input type="checkbox" checked={cfg.markets.includes(m)} onChange={() => toggleMarket(m)} /> {m}
            </label>
          ))}
        </div>
        {cfg.dims.map((d, i) => (
          <div key={i} className={`auto-dim ${i === 1 && !cfg.useDim2 ? 'auto-dim--off' : ''}`}>
            <div className="auto-row">
              {i === 1 ? (
                <label className="auto-check">
                  <input
                    type="checkbox"
                    checked={cfg.useDim2}
                    onChange={(e) => setCfg((c) => ({ ...c, useDim2: e.target.checked }))}
                  />{' '}
                  <strong>Dimension 2</strong>
                </label>
              ) : (
                <strong>Dimension 1</strong>
              )}
              <select value={d.odds} onChange={(e) => changeOdds(i, e.target.value)}>
                {ODDS.map((o) => (
                  <option key={o.key} value={o.key} disabled={cfg.dims[1 - i]?.odds === o.key}>
                    {o.label}
                  </option>
                ))}
              </select>
              <label>
                Bereich{' '}
                <input className="auto-num" value={d.from} onChange={(e) => setDim(i, { from: e.target.value })} /> –{' '}
                <input className="auto-num" value={d.to} onChange={(e) => setDim(i, { to: e.target.value })} />
              </label>
              <button
                type="button"
                className="nav-btn nav-btn--muted"
                onClick={() => setDim(i, { text: bandsInRange(d.odds, d.from, d.to) })}
              >
                Standard-Bänder im Bereich
              </button>
              <span className="muted">{parseBands(d.text).length} Bänder</span>
            </div>
            <textarea
              className="auto-bands"
              rows={2}
              value={d.text}
              onChange={(e) => setDim(i, { text: e.target.value })}
              placeholder="z. B. 1.01-1.3, 1.31-1.5, …"
            />
          </div>
        ))}
        <div className="auto-row">
          <button type="button" className="nav-btn" disabled={loading || !cfg.markets.length} onClick={compute}>
            {loading ? 'Rechne … (bis ~1 Min.)' : `Alle ${nCombos} Kombinationen berechnen`}
          </button>
          <label>
            Min. Spiele{' '}
            <input
              className="auto-num"
              value={cfg.minN}
              onChange={(e) => setCfg((c) => ({ ...c, minN: e.target.value }))}
            />
          </label>
          <label className="auto-check">
            <input type="checkbox" checked={onlyStable} onChange={(e) => setOnlyStable(e.target.checked)} /> nur stabile
          </label>
          <label className="auto-check">
            <input type="checkbox" checked={onlyPlus} onChange={(e) => setOnlyPlus(e.target.checked)} /> nur ROI &gt; 0
          </label>
        </div>
        {error ? <div className="error-banner">{error}</div> : null}
      </section>

      {res ? (
        <>
          <p className="muted">
            {res.total.n} Wetten in den Bändern ({res.outside} ausserhalb) · {res.total.first} bis {res.total.last} ·
            gesamt ROI <span className={cls(res.total.roi)}>{signed(res.total.roi)} %</span> · Hälften-Grenze{' '}
            {res.split_date}. <strong>Achtung:</strong> Bei {res.cells.length} Kombinationen sind einige rein zufällig im
            Plus — auf genug Spiele und ROI in <em>beiden</em> Hälften achten.
          </p>

          {selKeys.length ? (
            <section className="strat-card auto-group">
              <div className="auto-row">
                <strong>Auswahl ({selKeys.length})</strong>
                <span>{describe(selKeys, res)}</span>
              </div>
              {groupRes ? (
                <div className="table-wrap">
                  <table>
                    <thead>{headers(null)}</thead>
                    <tbody>
                      <tr>
                        <MetricCells r={groupRes} />
                        <td>{stable(groupRes) ? '✓' : ''}</td>
                        <BestCell b={groupRes.best} />
                      </tr>
                    </tbody>
                  </table>
                  {groupRes.best ? (
                    <div className="auto-best-box">
                      <strong>Bester Zusatz-Parameter:</strong> {bestText(groupRes.best)}{' '}
                      {groupRes.best.confirmed ? (
                        <span className="pos">✓ auch in der 2. Hälfte besser</span>
                      ) : (
                        <span className="neg">nur in der 1. Hälfte besser — eher Zufall</span>
                      )}
                      <br />
                      <span className="muted">
                        1. Hälfte ROI {signed(groupRes.best.h1_base.roi)} → {signed(groupRes.best.h1.roi)} % · 2. Hälfte ROI{' '}
                        {signed(groupRes.best.h2_base.roi)} → {signed(groupRes.best.h2.roi)} % ({groupRes.best.h2.n} Wetten) ·
                        gesamt {groupRes.best.all.n} Wetten, Profit {signed(groupRes.best.all.profit)}
                        {groupRes.best.others?.length ? ` · weitere: ${groupRes.best.others.map(bestText).join(' · ')}` : ''}
                      </span>
                    </div>
                  ) : selKeys.length ? (
                    <p className="muted">Kein Zusatz-Parameter verbessert diese Auswahl (oder zu wenige Wetten).</p>
                  ) : null}
                </div>
              ) : (
                <p className="muted">Rechne Gruppe …</p>
              )}
              <div className="auto-row">
                <button type="button" className="nav-btn" disabled={!groupRes} onClick={saveGroup}>
                  Gruppe merken
                </button>
                <button
                  type="button"
                  className="nav-btn"
                  disabled={!applicable}
                  onClick={() => applyKeys(selKeys)}
                  title={
                    applicable
                      ? 'Quotenbereich und Markt in die Strategie-Filter übernehmen und analysieren'
                      : 'Nur möglich bei einem Markt und zusammenhängenden Bändern (Rechteck)'
                  }
                >
                  Als Strategie übernehmen
                </button>
                {groupRes?.best ? (
                  <button
                    type="button"
                    className="nav-btn"
                    disabled={!applicable}
                    onClick={() => onApply(withParam(applicable, groupRes.best, filters))}
                    title="Wie „Als Strategie übernehmen“, plus Vergleichs-Filter mit dem besten Zusatz-Parameter"
                  >
                    Mit Zusatz-Parameter übernehmen
                  </button>
                ) : null}
                <button type="button" className="nav-btn nav-btn--muted" onClick={() => setSelected(new Set())}>
                  Auswahl leeren
                </button>
              </div>
            </section>
          ) : null}

          <div className="metric-tabs auto-views">
            {[
              ['list', 'Alle Kombinationen'],
              ['matrix', 'Matrix'],
              ['dim0', `nach ${ODDS_BY_KEY[res.dims[0].odds]?.label}`],
              ...(res.dims[1] ? [['dim1', `nach ${ODDS_BY_KEY[res.dims[1].odds]?.label}`]] : []),
              ['market', 'nach Markt'],
            ].map(([k, l]) => (
              <button key={k} type="button" className={view === k ? 'active' : ''} onClick={() => setView(k)}>
                {l}
              </button>
            ))}
          </div>
          {view === 'list' ? renderList() : null}
          {view === 'matrix' ? renderMatrix() : null}
          {view === 'dim0' ? renderGrouped(0) : null}
          {view === 'dim1' && res.dims[1] ? renderGrouped(1) : null}
          {view === 'market' ? renderGrouped('market') : null}
        </>
      ) : null}

      {groups.length ? (
        <section className="strat-card auto-saved">
          <h3>Gemerkte Gruppen</h3>
          <div className="table-wrap">
            <table>
              <thead>
                {headers(
                  <>
                    <th>Name</th>
                    <th>Quote</th>
                  </>,
                  false,
                )}
              </thead>
              <tbody>
                {groups.map((g) => (
                  <tr key={g.id}>
                    <td title={g.desc}>{g.name}</td>
                    <td>{g.odds_type === 'opening' ? 'Opening' : 'Closing'}</td>
                    <MetricCells r={g.m} />
                    <td>
                      {stable(g.m) ? '✓ ' : ''}
                      {g.patch ? (
                        <button type="button" className="nav-btn nav-btn--muted" onClick={() => onApply(g.patch)}>
                          Übernehmen
                        </button>
                      ) : null}{' '}
                      <button
                        type="button"
                        className="nav-btn nav-btn--muted"
                        onClick={() => setGroups((x) => x.filter((y) => y.id !== g.id))}
                      >
                        ✕
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="muted">Werte vom Zeitpunkt des Merkens, mit den damaligen Filtern.</p>
        </section>
      ) : null}
    </div>
  )
}
