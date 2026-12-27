import { Fragment, useEffect, useMemo, useState } from 'react'
import { api } from '../api'
import { readSetting, writeSetting } from '../betAdvice'

/** Profit der NÄCHSTEN Wette, nachdem eine Strategie n-mal hintereinander verloren/gewonnen hat. */

const STEPS = ['1×', '2×', '3×', '4×', '5×+']
const CHANCE_N = 30
const VIEWS = [
  ['loss', 'Nach Verlusten'],
  ['win', 'Nach Gewinnen'],
  ['now', 'Aktueller Status'],
]
const BASES = [
  ['backtest', 'Backtest'],
  ['verification', 'Verifikation'],
]

const fmt = (v, d = 1) =>
  v == null ? '—' : Number(v).toLocaleString('de-CH', { minimumFractionDigits: d, maximumFractionDigits: d })
const signed = (v, d = 1) => (v == null ? '—' : `${v > 0 ? '+' : ''}${fmt(v, d)}`)
const tone = (v) => (v > 0 ? 'ss-pos' : v < 0 ? 'ss-neg' : '')
const stepOf = (streak) => Math.min(Math.abs(streak), 5) - 1
const kindOf = (streak) => (streak > 0 ? 'win' : 'loss')
/** Stufe, in der die Strategie gerade steht (oder null, wenn es noch keine Serie gibt) */
const nowStats = (s) => (s.current ? s[`after_${kindOf(s.current)}`][stepOf(s.current)] : null)
const streakText = (n) => (n ? `${Math.abs(n)}× ${n > 0 ? 'gewonnen' : 'verloren'}` : 'noch keine Serie')

function Cell({ c, minN, now }) {
  if (!c || !c.n) return <td className={`ss-cell ${now ? 'ss-now' : ''}`}>–</td>
  const title =
    `${c.n} Wetten · Treffer ${fmt(c.hit_rate)} % · Rendite ${signed(c.roi)} %` +
    (c.n < CHANCE_N ? ` · unter ${CHANCE_N} Wetten: kann reiner Zufall sein` : '')
  return (
    <td className={`ss-cell ${now ? 'ss-now' : ''}`} title={title}>
      <div className={c.n < minN ? 'ss-pale' : ''}>
        <b className={tone(c.profit)}>{signed(c.profit)}</b>
        <small>
          {c.won}–{c.lost}
          {c.n < CHANCE_N ? '*' : ''}
        </small>
      </div>
    </td>
  )
}

function Details({ s, onSplit }) {
  const rows = [
    ...s.after_loss.map((c, i) => [`nach ${STEPS[i]} verloren`, c]),
    ...s.after_win.map((c, i) => [`nach ${STEPS[i]} gewonnen`, c]),
    ['alle Wetten', s.total],
  ]
  return (
    <div className="ss-details">
      <p>
        Jetzt: <b>{streakText(s.current)}</b> · längste Verlustserie <b>{s.max_loss}</b> · längste Gewinnserie{' '}
        <b>{s.max_win}</b>
      </p>
      {onSplit ? (
        <button type="button" className="ss-split" onClick={onSplit}>
          Nach Ligen aufteilen →
        </button>
      ) : null}
      <table>
        <thead>
          <tr>
            <th>Nächste Wette</th>
            <th>Wetten</th>
            <th>Treffer</th>
            <th>Profit</th>
            <th>Rendite</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(([label, c]) => (
            <tr key={label} className={c === s.total ? 'ss-total' : c === nowStats(s) ? 'ss-now' : ''}>
              <td>{label}</td>
              <td title={`${c.won} gewonnen, ${c.lost} verloren, ${c.push} Einsatz zurück`}>
                {c.n}
                {c.n && c.n < CHANCE_N ? '*' : ''}
              </td>
              <td>{c.hit_rate == null ? '—' : `${fmt(c.hit_rate, 0)} %`}</td>
              <td className={tone(c.profit)}>{c.n ? signed(c.profit) : '—'}</td>
              <td className={tone(c.roi)}>{c.roi == null ? '—' : `${signed(c.roi)} %`}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

const NOW_COLS = [
  { key: 'current', label: 'Serie', title: 'Aktuelle Serie', value: (s) => s.current },
  { key: 'next', label: 'Nächste', title: 'Profit früherer Wetten in genau dieser Lage', value: (s) => nowStats(s)?.profit },
  { key: 'max_loss', label: 'Max −', title: 'Längste Verlustserie', value: (s) => s.max_loss },
  { key: 'max_win', label: 'Max +', title: 'Längste Gewinnserie', value: (s) => s.max_win },
  { key: 'total', label: 'Alle', title: 'Ergebnis aller Wetten', value: (s) => (s.total.n ? s.total.profit : null) },
]

export default function SeriesStatus() {
  const [view, setView] = useState(() => readSetting('ssView', 'loss'))
  const [basis, setBasis] = useState(() => readSetting('ssBasis', 'backtest'))
  const [minText, setMinText] = useState(() => String(readSetting('ssMinN', 10)))
  const [market, setMarket] = useState('')
  const [sort, setSort] = useState({ key: 'name', dir: 1 })
  const [split, setSplit] = useState(null) // Strategie, die nach Ligen aufgeteilt ist
  const [showSmall, setShowSmall] = useState(false)
  const [open, setOpen] = useState(null)
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const minN = Math.max(0, parseInt(minText, 10) || 0)

  useEffect(() => writeSetting('ssView', view), [view])
  useEffect(() => writeSetting('ssBasis', basis), [basis])
  useEffect(() => writeSetting('ssMinN', minN), [minN])

  useEffect(() => {
    let alive = true
    setData(null)
    setError('')
    api
      .seriesStatus(basis, split?.id)
      .then((r) => alive && setData(r))
      .catch((e) => alive && setError(e.message))
    return () => {
      alive = false
    }
  }, [basis, split])

  const cols = useMemo(
    () =>
      view === 'now'
        ? NOW_COLS
        : STEPS.map((label, i) => ({
            key: String(i),
            label,
            title: `Profit der nächsten Wette nach ${label} ${view === 'loss' ? 'verloren' : 'gewonnen'} — klicken zum Sortieren`,
            value: (s) => (s[`after_${view}`][i].n ? s[`after_${view}`][i].profit : null),
          })),
    [view],
  )
  const markets = useMemo(() => [...new Set((data?.strategies || []).flatMap((s) => s.markets))].sort(), [data])
  const rows = useMemo(() => {
    const list = (data?.strategies || []).filter((s) =>
      split ? showSmall || s.total.n >= minN : !market || s.markets.includes(market),
    )
    const col = cols.find((c) => c.key === sort.key)
    return list.sort((a, b) => {
      if (col) {
        const x = col.value(a)
        const y = col.value(b)
        if (x == null || y == null) {
          if (x != null || y != null) return x == null ? 1 : -1 // ohne Wetten immer unten
        } else if (x !== y) return (x - y) * sort.dir
      }
      if (!col && sort.key === 'n' && a.total.n !== b.total.n) return b.total.n - a.total.n
      return String(a.name).localeCompare(String(b.name), 'de', { numeric: true }) * (col ? 1 : sort.dir)
    })
  }, [data, market, cols, sort, split, showSmall, minN])
  const hidden = split && !showSmall ? (data?.strategies || []).length - rows.length : 0

  const changeSplit = (s) => {
    setSplit(s)
    setOpen(null)
    setShowSmall(false)
    setSort(s ? { key: 'n', dir: 1 } : { key: 'name', dir: 1 }) // Ligen: meiste Wetten zuerst
  }

  const changeView = (v) => {
    setView(v)
    setSort(split ? { key: 'n', dir: 1 } : { key: 'name', dir: 1 })
  }
  const clickSort = (key) =>
    setSort((s) => (s.key === key ? { key, dir: -s.dir } : { key, dir: key === 'name' ? 1 : -1 }))
  const head = (key, label, title) => (
    <th key={key} title={title} aria-sort={sort.key === key ? (sort.dir > 0 ? 'ascending' : 'descending') : 'none'}>
      <button type="button" onClick={() => clickSort(key)}>
        {label}
        {sort.key === key ? (sort.dir > 0 ? ' ▲' : ' ▼') : ''}
      </button>
    </th>
  )
  const seg = (items, value, set) => (
    <div className="ss-seg">
      {items.map(([k, label]) => (
        <button key={k} type="button" className={value === k ? 'active' : ''} onClick={() => set(k)}>
          {label}
        </button>
      ))}
    </div>
  )

  return (
    <section className="ss">
      {seg(VIEWS, view, changeView)}
      {seg(BASES, basis, setBasis)}
      {split ? (
        <div className="ss-splithead">
          <button type="button" className="ss-split" onClick={() => changeSplit(null)}>
            ← Alle Strategien
          </button>
          <b>{split.name} nach Ligen</b>
        </div>
      ) : null}
      <div className="ss-filter">
        {split ? null : (
          <label>
            Markt{' '}
            <select value={market} onChange={(e) => setMarket(e.target.value)}>
              <option value="">alle</option>
              {markets.map((m) => (
                <option key={m}>{m}</option>
              ))}
            </select>
          </label>
        )}
        <label>
          Mind. Wetten{' '}
          <input type="number" min="0" inputMode="numeric" value={minText} onChange={(e) => setMinText(e.target.value)} />
        </label>
      </div>
      <p className="ss-hint">
        {view === 'now'
          ? '„Nächste“ = Profit aller früheren Wetten in genau der Lage, in der die Strategie jetzt steht.'
          : `Profit der nächsten Wette, nachdem ${split ? 'die Strategie in dieser Liga' : 'die Strategie'} 1×, 2× … hintereinander ${view === 'loss' ? 'verloren' : 'gewonnen'} hat. Blau = hier steht sie jetzt.`}{' '}
        Zeile antippen für Details.
      </p>
      {error ? <div className="error-banner">{error}</div> : null}
      {!data && !error ? <p className="ss-hint">Lade …</p> : null}
      {data ? (
        <table className="ss-table">
          <thead>
            <tr>
              {head('name', split ? 'Liga' : 'Strategie')}
              {cols.map((c) => head(c.key, c.label, c.title))}
            </tr>
          </thead>
          <tbody>
            {rows.map((s) => (
              <Fragment key={s.id}>
                <tr className="ss-row" onClick={() => setOpen((o) => (o === s.id ? null : s.id))}>
                  <th scope="row">
                    <button type="button" aria-expanded={open === s.id}>
                      {s.name}
                      {split ? <small> {s.total.n} W.</small> : null}
                    </button>
                  </th>
                  {view === 'now' ? (
                    <>
                      <td className={`ss-cell ${s.current ? 'ss-now' : ''}`} title={streakText(s.current)}>
                        <b className={tone(s.current)}>{s.current ? `${Math.abs(s.current)}× ${s.current > 0 ? 'G' : 'V'}` : '–'}</b>
                      </td>
                      <Cell c={nowStats(s)} minN={minN} />
                      <td className="ss-cell">{s.total.n ? s.max_loss : '–'}</td>
                      <td className="ss-cell">{s.total.n ? s.max_win : '–'}</td>
                      <Cell c={s.total} minN={minN} />
                    </>
                  ) : (
                    s[`after_${view}`].map((c, i) => (
                      <Cell key={i} c={c} minN={minN} now={!!s.current && kindOf(s.current) === view && stepOf(s.current) === i} />
                    ))
                  )}
                </tr>
                {open === s.id ? (
                  <tr>
                    <td colSpan={cols.length + 1} className="ss-open">
                      <Details s={s} onSplit={split ? null : () => changeSplit({ id: s.id, name: s.name })} />
                    </td>
                  </tr>
                ) : null}
              </Fragment>
            ))}
          </tbody>
        </table>
      ) : null}
      {hidden > 0 || (split && showSmall) ? (
        <button type="button" className="ss-split" onClick={() => setShowSmall((v) => !v)}>
          {showSmall ? 'Kleine Ligen ausblenden' : `${hidden} Ligen mit weniger als ${minN} Wetten zeigen`}
        </button>
      ) : null}
      {data?.pending ? (
        <p className="ss-hint">Die Ligen werden bei der nächsten stündlichen Prüfung gespeichert. Bis dahin „Verifikation“ wählen.</p>
      ) : data && !rows.length && !hidden ? (
        <p className="ss-hint">{split ? 'Noch keine abgerechneten Wetten.' : 'Keine Strategie für diesen Markt.'}</p>
      ) : null}
      <p className="ss-hint">
        <b>* unter {CHANCE_N} Wetten: kann reiner Zufall sein.</b> Blass = weniger als {minN} Wetten. Untere Zahl =
        gewonnen–verloren. Profit in Einheiten bei Einsatz 1. Gezählt werden nur Ergebnisse, die vor dem Anpfiff
        feststanden (Spieldauer {(data?.duration_min ?? 120) / 60} Std.).
      </p>
    </section>
  )
}
