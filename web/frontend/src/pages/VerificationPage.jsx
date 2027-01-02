import { Fragment, useCallback, useEffect, useMemo, useState } from 'react'
import { api } from '../api'
import { useAuth } from '../auth'
import ProfitChart from '../components/ProfitChart'
import SwisslosBadge from '../components/SwisslosBadge'
import StrategyHover, { fromForward, fromHistory } from '../components/StrategyHover'
import { NotifyBell, TelegramBox, useNotify } from '../components/TelegramNotify'
import { fmtDay, historyTitle } from '../strategyChanges'

function num(v, digits = 2) {
  if (v == null || v === '') return '—'
  const n = Number(v)
  return Number.isFinite(n)
    ? n.toLocaleString('de-DE', { maximumFractionDigits: digits, minimumFractionDigits: 0 })
    : '—'
}

function signed(v, digits = 2) {
  if (v == null || !Number.isFinite(Number(v))) return '—'
  const n = Number(v)
  return `${n > 0 ? '+' : ''}${num(n, digits)}`
}

const fmtDate = (d) => String(d || '').slice(0, 16).replace('T', ' ')

const MARKETS = ['Home', 'Draw', 'Away', 'Over 2.5', 'Under 2.5', 'Over 3.5', 'Under 3.5', 'Over 4.5', 'Under 4.5']

/** Gewertet = abgerechnet und nicht storniert (verschoben/abgesagt zählt nicht in Quote/ROI) */
const isCounted = (b) => b.settled_at != null && b.void_reason == null

/** Kennzahlen einer Wetten-Liste; Serie = aktuelle Serie nach Datum (Verlust = Profit <= 0). */
function aggregate(rows) {
  const done = rows.filter(isCounted)
  const voided = rows.filter((b) => b.void_reason != null).length
  const won = done.filter((b) => b.won === 1).length
  const profit = done.reduce((sum, b) => sum + (Number(b.profit) || 0), 0)
  let losing = 0
  let winning = 0
  const losingRuns = []
  const winningRuns = []
  for (const b of [...done].sort((a, c) => String(a.date).localeCompare(String(c.date)))) {
    if (b.won === 1) {
      if (losing) losingRuns.push(losing)
      winning += 1
      losing = 0
    } else {
      if (winning) winningRuns.push(winning)
      losing += 1
      winning = 0
    }
  }
  if (losing) losingRuns.push(losing)
  if (winning) winningRuns.push(winning)
  return {
    bets: rows.length,
    open: rows.length - done.length - voided,
    void: voided,
    won,
    lost: done.length - won,
    win_rate: done.length ? (won / done.length) * 100 : null,
    profit,
    roi_pct: done.length ? (profit / done.length) * 100 : null,
    losing_streak: losing,
    winning_streak: winning,
    max_losing_streak: Math.max(0, ...losingRuns),
    max_winning_streak: Math.max(0, ...winningRuns),
    median_losing_streak: median(losingRuns),
    median_winning_streak: median(winningRuns),
    n_losing_streaks: losingRuns.length,
    n_winning_streaks: winningRuns.length,
  }
}

function median(values) {
  if (!values.length) return null
  const v = [...values].sort((a, b) => a - b)
  const mid = Math.floor(v.length / 2)
  return v.length % 2 ? v[mid] : (v[mid - 1] + v[mid]) / 2
}

/** „2 (5)“ = Median 2 aus 5 Serien */
const medianCell = (m, n) => (m == null ? '—' : `${num(m, 1)} (${n})`)

/** Offene Wette: Live-Stand aus dem Sync (alle 3 Min.) */
function liveText(b) {
  const l = b.live
  if (!l || l.phase === 'scheduled') return 'offen'
  if (l.phase === 'postponed') return `${l.label || 'verschoben'} · wartet auf neuen Termin`
  if (l.phase === 'stale') {
    const s = l.home != null ? ` (zuletzt ${l.minute != null ? `${l.minute}' ` : ''}${l.home}:${l.away})` : ''
    return `kein Endstand von der Datenquelle${s}`
  }
  const score = l.home != null ? ` · ${l.home}:${l.away}` : ''
  if (l.phase === 'finished') return `beendet${score} · wird abgerechnet`
  return `live ${l.minute != null ? `${l.minute}'` : l.label || ''}${score}`
}

function liveTone(b) {
  const l = b.live
  if (!l || l.winning == null || l.phase === 'scheduled' || l.phase === 'stale') return 'muted'
  return l.winning ? 'pos' : 'neg'
}

const tone = (v) => (v > 0 ? 'pos' : v < 0 ? 'neg' : '')

const SORTS = {
  date_asc: (a, b) => String(a.date).localeCompare(String(b.date)),
  date_desc: (a, b) => String(b.date).localeCompare(String(a.date)),
  settled_desc: (a, b) =>
    String(b.settled_at || '').localeCompare(String(a.settled_at || '')) ||
    String(b.date).localeCompare(String(a.date)),
  strategy: (a, b) =>
    String(a.strategy_name).localeCompare(String(b.strategy_name)) ||
    String(a.date).localeCompare(String(b.date)),
}

/** Status „alle“: Tabelle in Live / bevorstehend / beendet gliedern */
const isLive = (b) => b.status === 'offen' && b.live && ['live', 'finished'].includes(b.live.phase)
/** Serien-Status: Serie der Strategie direkt vor dem Spiel, relativ zu ihren eigenen Serien (Backtest) */
const SERIES = [
  { key: 'lauf', icon: '🟢', label: 'Lauf', text: 'nach Gewinn(en)' },
  { key: 'normal', icon: '⚪', label: 'Normal', text: '1 bis Median-Verlustserie (Serien ab 2)' },
  { key: 'erhoeht', icon: '🟡', label: 'Erhöht', text: 'über Median bis ~75 % der Max-Verlustserie' },
  { key: 'kritisch', icon: '🔴', label: 'Kritisch', text: 'ab ~75 % der Max-Verlustserie' },
  { key: 'rekord', icon: '⚫', label: 'Rekord', text: 'länger als die bisherige Max-Verlustserie' },
]
const SERIES_BY = Object.fromEntries(SERIES.map((g) => [g.key, g]))

function seriesCell(b) {
  const g = SERIES_BY[b.series_status]
  const k = b.series_before
  if (!g || !k) return <span className="muted">—</span>
  const txt = k > 0 ? `${k}× ✅` : `${-k}× ❌`
  return (
    <span title={`${g.label}: ${g.text} — Serie der ganzen Strategie (Backtest) vor diesem Spiel`}>
      {g.icon} {txt}
    </span>
  )
}

/** Minus-Status: verlorene Verifikations-Wetten in Folge vor dem Spiel; letzte Stufe = 5 und mehr */
const LOSS_STEPS = [0, 1, 2, 3, 4, 5]
const lossStep = (b) => (b.loss_status == null ? null : Math.min(b.loss_status, 5))
const lossLabel = (k) => (k === 5 ? '5+' : String(k))

function profitCell(x) {
  if (!x || !x.n) return <span className="muted">—</span>
  return (
    <span title={`${x.n} Wetten · ${x.won} gewonnen · ROI ${signed((x.profit / x.n) * 100, 1)}%`}>
      <span className={tone(x.profit)}>{signed(x.profit)}</span> <span className="muted">({x.n})</span>
    </span>
  )
}

function LossBadge({ k }) {
  if (k == null) return <span className="muted">—</span>
  return (
    <span className={`loss-badge loss-badge--${Math.min(k, 3)}`} title={k ? `${k}× hintereinander verloren` : 'letzte Wette gewonnen oder noch keine'}>
      {k}
    </span>
  )
}

/** Spiele, die zum Minus-Status einer Wette geführt haben: die Niederlagen in Folge, bei Status 0 der letzte Gewinn */
function PrevGames({ bet, byId, isSL }) {
  const games = (bet.loss_bets || []).map((id) => byId.get(id)).filter(Boolean)
  return (
    <tr className="prev-row">
      <td colSpan={14}>
        <div className="prev-head">
          {bet.loss_status ? `Diese Spiele führten zu Minus-Status ${bet.loss_status}:` : 'Minus-Status 0, letzter Gewinn davor:'}
        </div>
        {games.length ? (
          <ol className="prev-list">
            {games.map((g) => {
              const profit = isSL ? g.profit_swisslos : g.profit
              return (
                <li key={g.id}>
                  <span className="muted">{fmtDate(g.date)}</span>
                  <span>{g.home} – {g.away}</span>
                  <span className="muted">{g.league || '—'}</span>
                  <span>{g.market} @ {num(isSL ? g.odds_swisslos : g.odds_used)}</span>
                  <strong>{g.home_score == null ? '—' : `${g.home_score}:${g.away_score}`}</strong>
                  <span className={g.won === 1 ? 'pos' : 'neg'}>
                    {g.status}{profit == null ? '' : ` ${signed(profit)}`}
                  </span>
                </li>
              )
            })}
          </ol>
        ) : (
          <span className="muted">Noch kein Ergebnis dieser Strategie vor diesem Spiel.</span>
        )}
      </td>
    </tr>
  )
}

/** Backtest-Kennzahlen, bei gewähltem Serien-Status nur Wetten/Profit/ROI dieser Gruppen */
function btForSeries(bt, sel) {
  bt = bt || {}
  if (!sel.length) return bt
  const by = bt.by_status
  if (!by) return { ...bt, n_bets: null, profit: null, roi_pct: null }
  let n = 0
  let profit = 0
  for (const k of sel) {
    n += by[k]?.n || 0
    profit += by[k]?.profit || 0
  }
  return { ...bt, n_bets: n, profit: n ? profit : null, roi_pct: n ? (profit / n) * 100 : null }
}

function roiCell(x) {
  if (!x || !x.n) return <span className="muted">—</span>
  return (
    <span className={tone(x.roi_pct)} title={`${x.n} Wetten · Profit ${signed(x.profit)}`}>
      {signed(x.roi_pct, 1)}% <span className="muted">({x.n})</span>
    </span>
  )
}

const GROUPS = [
  { key: 'live', label: 'Live', test: isLive, sort: SORTS.date_asc },
  { key: 'upcoming', label: 'Bevorstehend', test: (b) => b.status === 'offen' && !isLive(b), sort: SORTS.date_asc },
  { key: 'done', label: 'Beendet', test: (b) => b.settled_at != null, sort: SORTS.settled_desc },
]

/** „v3 · geändert 27.10.26“ bei geänderten Strategien; Hover = Änderungen pro Version */
function VersionBadge({ s }) {
  const changed = s.version > 1
  if (!changed && !s.outdated_bets) return null
  // Vor der Versionierung geändert: Datum/Änderungen unbekannt, nur die alten Wetten sind erkennbar
  const head = changed ? historyTitle(s.history) : 'Filter vor Beginn der Versionierung geändert'
  const old = s.outdated_bets ? `\n\n${s.outdated_bets} Wetten mit älteren Filtern` : ''
  return (
    <span className="version-badge" title={head + old}>
      {changed ? `v${s.version} · geändert ${fmtDay(s.version_at)}` : 'geändert'}
    </span>
  )
}

export default function VerificationPage() {
  const { isAdmin } = useAuth()
  const [data, setData] = useState(null)
  const notify = useNotify()
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [scanning, setScanning] = useState(false)
  const [msg, setMsg] = useState('')
  const [strategy, setStrategy] = useState('')
  const [status, setStatus] = useState('offen')
  const [market, setMarket] = useState('')
  const [onlySwisslos, setOnlySwisslos] = useState(() => {
    try {
      return localStorage.getItem('verification.onlySwisslos') === '1'
    } catch {
      return false
    }
  })
  // Nur Wetten mit den aktuellen Filtern — sonst mischt die Statistik alte und neue Versionen
  const [onlyCurrent, setOnlyCurrent] = useState(() => {
    try {
      return localStorage.getItem('verification.onlyCurrent') === '1'
    } catch {
      return false
    }
  })
  const [auto, setAuto] = useState(true)
  // Abrechnung mit Pinnacle (wie Backtest) oder mit den echten Swisslos-Quoten
  const [book, setBook] = useState(() => {
    try {
      return localStorage.getItem('verification.book') === 'swisslos' ? 'swisslos' : 'pinnacle'
    } catch {
      return 'pinnacle'
    }
  })
  const isSL = book === 'swisslos'
  // Alle / nur bei Swisslos gesetzte / nicht gesetzte Wetten (Wett-Assistent „Gesetzt“)
  const [placedFilter, setPlacedFilter] = useState('all')
  const [sortBy, setSortBy] = useState('date_asc')
  const [lossSel, setLossSel] = useState([]) // gewählte Minus-Status-Stufen; leer = alle
  const toggleLoss = (k) => {
    setLossSel((cur) => (cur.includes(k) ? cur.filter((x) => x !== k) : [...cur, k].sort()))
    // Gefragt sind die gespielten Wetten mit diesem Status, nicht nur die offenen
    if (!lossSel.length && status === 'offen') {
      setStatus('abgerechnet')
      setSortBy('settled_desc')
    }
  }
  const [showPrev, setShowPrev] = useState(true) // mit Minus-Status-Filter: vorherige Spiele unter jeder Wette
  const [prevOpen, setPrevOpen] = useState({}) // einzeln auf-/zugeklappt: Wett-ID → true/false
  const [seriesSel, setSeriesSel] = useState(() => {
    try {
      return JSON.parse(localStorage.getItem('fs-verif-series') || '[]')
    } catch {
      return []
    }
  })
  const toggleSeries = (k) =>
    setSeriesSel((cur) => {
      const next = cur.includes(k) ? cur.filter((x) => x !== k) : [...cur, k]
      localStorage.setItem('fs-verif-series', JSON.stringify(next))
      return next
    })

  const load = useCallback(() => {
    setLoading(true)
    setError('')
    api
      .verification()
      .then(setData)
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false))
  }, [])

  useEffect(() => {
    load()
  }, [load])

  // Live-Stände: der Sync aktualisiert alle 3 Min. — jede Minute neu laden reicht
  useEffect(() => {
    if (!auto) return undefined
    const t = setInterval(load, 60000)
    return () => clearInterval(t)
  }, [auto, load])

  const scan = () => {
    setScanning(true)
    setError('')
    setMsg('Prüfe alle Strategien auf bevorstehende Spiele… (kann einige Minuten dauern)')
    api
      .verificationScan()
      .then((r) => {
        setMsg(
          `Fertig: ${r.new} neu, ${r.updated} aktualisiert, ${r.no_longer_matching} passen nicht mehr, ` +
            `${r.settled} abgerechnet${r.errors?.length ? ` · Fehler: ${r.errors.join('; ')}` : ''}`,
        )
        load()
      })
      .catch((e) => {
        setMsg('')
        setError(e.message)
      })
      .finally(() => setScanning(false))
  }

  useEffect(() => {
    try {
      localStorage.setItem('verification.onlySwisslos', onlySwisslos ? '1' : '0')
    } catch {
      /* Speicher nicht verfügbar */
    }
  }, [onlySwisslos])

  useEffect(() => {
    try {
      localStorage.setItem('verification.onlyCurrent', onlyCurrent ? '1' : '0')
    } catch {
      /* Speicher nicht verfügbar */
    }
  }, [onlyCurrent])

  useEffect(() => {
    try {
      localStorage.setItem('verification.book', book)
    } catch {
      /* Speicher nicht verfügbar */
    }
  }, [book])

  // Markt- und Swisslos-Filter gelten für alles; Strategie/Status nur für die Wetten-Liste
  const baseBets = useMemo(() => {
    const rows = (data?.bets || []).filter(
      (b) =>
        (!market || b.market === market) &&
        (!onlyCurrent || !b.outdated) &&
        (placedFilter === 'all' || (placedFilter === 'placed') === Boolean(b.placed)) &&
        (!seriesSel.length || seriesSel.includes(b.series_status)),
    )
    if (!isSL) return rows.filter((b) => !onlySwisslos || b.swisslos)
    // Swisslos-Sicht: nur Wetten mit Swisslos-Quote, alles mit dieser Quote gerechnet
    return rows
      .filter((b) => b.swisslos && b.odds_swisslos != null)
      .map((b) => ({ ...b, odds_pinnacle: b.odds_used, odds_used: b.odds_swisslos, profit: b.profit_swisslos }))
  }, [data, market, onlySwisslos, isSL, placedFilter, onlyCurrent, seriesSel])
  // Zusätzlich nach Minus-Status; die Tabelle „Profit je Minus-Status“ zeigt weiter alle Stufen (baseBets)
  const marketBets = useMemo(
    () => (lossSel.length ? baseBets.filter((b) => lossSel.includes(lossStep(b))) : baseBets),
    [baseBets, lossSel],
  )
  const summary = useMemo(() => {
    const backtest = Object.fromEntries((data?.summary || []).map((s) => [s.strategy_id, s]))
    const groups = {}
    for (const b of marketBets) (groups[b.strategy_id] ||= []).push(b)
    // Serien nur aus lückenlosen Wetten: mit Minus-Status-Filter die Serien ohne diesen Filter zeigen
    const streaks = {}
    if (lossSel.length) {
      const full = {}
      for (const b of baseBets) (full[b.strategy_id] ||= []).push(b)
      for (const [id, rows] of Object.entries(full)) {
        streaks[id] = Object.fromEntries(Object.entries(aggregate(rows)).filter(([k]) => k.includes('_streak')))
      }
    }
    // Gespeicherte Strategien ohne Treffer trotzdem zeigen (0 Wetten)
    // Mit Serien-Status-Auswahl alle Strategien zeigen (Backtest-Werte auch ohne passende Verifikations-Wette)
    for (const s of data?.summary || []) if (!s.bets || seriesSel.length || lossSel.length) groups[s.strategy_id] ||= []
    return Object.entries(groups)
      .map(([id, rows]) => ({
        strategy_id: id,
        strategy: rows.length ? rows[rows.length - 1].strategy_name : backtest[id]?.strategy,
        backtest_roi: backtest[id]?.backtest_roi,
        backtest_n: backtest[id]?.backtest_n,
        backtest: backtest[id]?.backtest || null,
        version: backtest[id]?.version,
        version_at: backtest[id]?.version_at,
        history: backtest[id]?.history || [],
        outdated_bets: backtest[id]?.outdated_bets || 0,
        ...aggregate(rows),
        ...streaks[id],
      }))
      .sort((a, b) => String(a.strategy).localeCompare(String(b.strategy)))
  }, [data, marketBets, baseBets, lossSel, seriesSel])
  const total = useMemo(() => aggregate(marketBets), [marketBets])
  const seriesLabel = seriesSel.length
    ? SERIES.filter((g) => seriesSel.includes(g.key)).map((g) => `${g.icon} ${g.label}`).join(', ')
    : ''
  const lossText = lossSel.map(lossLabel).join(', ')
  const betById = useMemo(() => new Map((data?.bets || []).map((b) => [b.id, b])), [data])
  const isPrevOpen = (b) => prevOpen[b.id] ?? Boolean(lossText && showPrev)
  const [stratSort, setStratSort] = useState('name')
  const summarySorted = useMemo(() => {
    if (stratSort === 'name') return summary
    const key = (s) =>
      stratSort === 'bt_profit'
        ? btForSeries(s.backtest, seriesSel).profit
        : stratSort === 'bt_roi'
          ? btForSeries(s.backtest, seriesSel).roi_pct
          : stratSort === 'fw_profit'
            ? s.profit
            : s.roi_pct
    return [...summary].sort((a, b) => (key(b) ?? -1e9) - (key(a) ?? -1e9))
  }, [summary, stratSort, seriesSel])
  // Vergleich auf denselben Wetten: abgerechnet und mit Swisslos-Quote
  const slCompare = useMemo(() => {
    const rows = marketBets.filter((b) => b.profit_swisslos != null)
    const sum = (key) => rows.reduce((acc, b) => acc + (Number(b[key]) || 0), 0)
    const sl = sum('profit_swisslos')
    const pin = sum('profit')
    return { n: rows.length, sl, pin, slRoi: rows.length ? (sl / rows.length) * 100 : null }
  }, [marketBets])
  // Echt gesetzt (Wett-Assistent): tatsächliche Quote und Einsatz
  const real = useMemo(() => {
    const placed = marketBets.filter((b) => b.placed)
    const done = placed.filter((b) => b.profit_real != null && b.void_reason == null)
    const stake = done.reduce((acc, b) => acc + (Number(b.placed.stake) || 0), 0)
    const profit = done.reduce((acc, b) => acc + (Number(b.profit_real) || 0), 0)
    return { n: placed.length, settled: done.length, open: placed.length - done.length, stake, profit, roi: stake ? (profit / stake) * 100 : null }
  }, [marketBets])
  const bets = useMemo(() => {
    const rows = marketBets.filter(
      (b) =>
        (!strategy || b.strategy_id === strategy) &&
        (!status || b.status === status || (status === 'abgerechnet' && isCounted(b))),
    )
    return [...rows].sort(SORTS[sortBy])
  }, [marketBets, strategy, status, sortBy])
  // ROI je Serien-Status: Backtest (ganze Strategie) und Verifikation (abgerechnete Wetten, aktuelle Filter)
  const seriesStats = useMemo(() => {
    const out = {}
    for (const b of marketBets) {
      if (!isCounted(b) || !b.series_status) continue
      const s = ((out[b.strategy_id] ||= {})[b.series_status] ||= { n: 0, profit: 0 })
      s.n += 1
      s.profit += Number(b.profit) || 0
    }
    for (const byG of Object.values(out)) for (const s of Object.values(byG)) s.roi_pct = (s.profit / s.n) * 100
    return out
  }, [marketBets])
  // Profit je Strategie und Minus-Status (abgerechnete Wetten, aktuelle Filter oben); '' = alle Strategien
  const lossStats = useMemo(() => {
    const out = { '': {} }
    for (const b of baseBets) {
      const k = lossStep(b)
      if (!isCounted(b) || k == null) continue
      for (const id of ['', b.strategy_id]) {
        for (const col of [k, 'all']) {
          const s = ((out[id] ||= {})[col] ||= { n: 0, won: 0, profit: 0 })
          s.n += 1
          s.won += b.won === 1 ? 1 : 0
          s.profit += Number(b.profit) || 0
        }
      }
    }
    return out
  }, [baseBets])
  const pickLoss = (id, k) => {
    setStrategy(id)
    setLossSel([k])
    setStatus('abgerechnet')
    setSortBy('settled_desc')
    document.getElementById('verif-list')?.scrollIntoView({ behavior: 'smooth' })
  }
  // Eine Strategie gewählt: live, bevorstehende und beendete Spiele zusammen zeigen
  const pickStrategy = (id) => {
    setStrategy(id)
    if (id) setStatus('')
  }
  const grouped = !status
  const tableRows = useMemo(() => {
    if (!grouped) return bets.map((b) => ({ bet: b }))
    return GROUPS.flatMap((g) => {
      const rows = bets.filter(g.test).sort(g.sort)
      return rows.length ? [{ group: g, count: rows.length }, ...rows.map((b) => ({ bet: b }))] : []
    })
  }, [bets, grouped])
  const selection = useMemo(() => aggregate(bets), [bets])
  // Hover-Text: Kennzahlen der ganzen Strategie (Server-Zusammenfassung, unabhängig von Filtern)
  const summaryById = useMemo(() => Object.fromEntries((data?.summary || []).map((s) => [s.strategy_id, s])), [data])
  // Kennzahlen der aktuellen Ansicht (Pinnacle/Swisslos + Filter) — färben den Namen rot/grün
  const viewById = useMemo(() => Object.fromEntries(summary.map((s) => [s.strategy_id, s])), [summary])
  const fwdTitle = `Verifikation (${isSL ? 'Swisslos-Quoten' : 'Pinnacle'}${placedFilter === 'placed' ? ', nur gesetzte' : placedFilter === 'unplaced' ? ', nicht gesetzte' : ''})`

  return (
    <div className="main strategy-page verification-page">
      <div className="toolbar">
        <div>
          <h1 className="page-title">Verifikation</h1>
          <p className="page-sub">
            Treffer deiner gespeicherten Strategien werden vor dem Spiel festgehalten (stündlich, automatisch)
            und nach dem Spiel abgerechnet — der echte Test ohne Rückblick.
          </p>
        </div>
        <div className="toolbar-actions">
          <label className="chk">
            <input type="checkbox" checked={auto} onChange={(e) => setAuto(e.target.checked)} />
            Live jede Minute
          </label>
          <button type="button" className="nav-btn" onClick={load} disabled={loading || scanning}>
            {loading ? 'Lädt…' : 'Aktualisieren'}
          </button>
          {isAdmin ? (
            <button type="button" className="nav-btn" onClick={scan} disabled={scanning}>
              {scanning ? 'Prüfe…' : 'Jetzt prüfen'}
            </button>
          ) : null}
        </div>
      </div>

      {error ? <div className="error-banner">{error}</div> : null}
      {msg ? <p className="muted">{msg}</p> : null}

      <div className="metric-tabs" style={{ marginTop: '0.5rem' }}>
        <button type="button" className={!isSL ? 'active' : ''} onClick={() => setBook('pinnacle')}>
          Pinnacle (wie Backtest)
        </button>
        <button type="button" className={isSL ? 'active' : ''} onClick={() => setBook('swisslos')}>
          Swisslos (echte Quoten)
        </button>
      </div>
      {isSL ? (
        <p className="muted" style={{ margin: '0.4rem 0 0' }}>
          Nur Wetten aus Swisslos-Ligen mit gespeicherter Swisslos-Quote vor Anpfiff — Profit, ROI, Serien und
          Verlauf mit dieser Quote gerechnet. Die Backtest-Spalten bleiben Pinnacle.
        </p>
      ) : null}

      <div className="toolbar" style={{ marginTop: '0.5rem' }}>
        <label>
          Markt{' '}
          <select value={market} onChange={(e) => setMarket(e.target.value)}>
            <option value="">alle Märkte</option>
            {MARKETS.map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </select>
        </label>
        <label title="Im Wett-Assistenten bzw. in SL Tipps als gesetzt markiert">
          Gesetzt{' '}
          <select value={placedFilter} onChange={(e) => setPlacedFilter(e.target.value)}>
            <option value="all">alle</option>
            <option value="placed">nur gesetzte</option>
            <option value="unplaced">nur nicht gesetzte</option>
          </select>
        </label>
        <span className="series-pick" title="Serie der ganzen Strategie direkt vor dem Spiel — gilt für Gesamt, Pro Strategie, Verlauf und Liste. Nichts gewählt = alle.">
          Serie vorher:
          {SERIES.map((g) => (
            <label key={g.key} className="chk" title={g.text}>
              <input type="checkbox" checked={seriesSel.includes(g.key)} onChange={() => toggleSeries(g.key)} />
              {g.icon} {g.label}
            </label>
          ))}
        </span>
        <span
          className="series-pick"
          title="Verlorene Verifikations-Wetten der Strategie in Folge direkt vor dem Spiel — gilt für Gesamt, Verlauf, Pro Strategie und Liste. Nichts gewählt = alle."
        >
          Minus-Status:
          {LOSS_STEPS.map((k) => (
            <label key={k} className="chk" title={k ? `nach ${lossLabel(k)} Niederlage(n) in Folge` : 'nach einem Gewinn oder ganz am Anfang'}>
              <input type="checkbox" checked={lossSel.includes(k)} onChange={() => toggleLoss(k)} />
              {lossLabel(k)}
            </label>
          ))}
        </span>
        <label
          className="chk"
          title="Wetten ausblenden, die mit älteren Filtern einer seither geänderten Strategie erfasst wurden"
        >
          <input type="checkbox" checked={onlyCurrent} onChange={(e) => setOnlyCurrent(e.target.checked)} />
          nur aktuelle Version
        </label>
        {!isSL ? (
          <label className="chk" title="Nur Spiele aus Ligen, die Swisslos Sporttip anbietet">
            <input type="checkbox" checked={onlySwisslos} onChange={(e) => setOnlySwisslos(e.target.checked)} />
            nur Swisslos
          </label>
        ) : null}
        <span>
          Gesamt: <strong>{total.bets}</strong> Wetten · {total.open} offen ·{' '}
          <span className="pos">{total.won} gewonnen</span> · <span className="neg">{total.lost} verloren</span>
          {' · '}Profit <strong className={tone(total.profit)}>{signed(total.profit)}</strong>
          {' · '}ROI{' '}
          <strong className={tone(total.roi_pct)}>
            {total.roi_pct == null ? '—' : `${signed(total.roi_pct, 1)}%`}
          </strong>
        </span>
        {real.n ? (
          <span title="Wetten, die du im Wett-Assistenten als gesetzt markiert hast — mit tatsächlicher Quote und Einsatz">
            Echt gesetzt: <strong>{real.n}</strong> ({real.open} offen) · Einsatz {num(real.stake)} CHF · Gewinn{' '}
            <strong className={tone(real.profit)}>{signed(real.profit)} CHF</strong>
            {' · '}ROI <strong className={tone(real.roi)}>{real.roi == null ? '—' : `${signed(real.roi, 1)}%`}</strong>
          </span>
        ) : null}
        {slCompare.n && !isSL ? (
          <span title="Nur abgerechnete Wetten, für die eine Swisslos-Quote vor Anpfiff gespeichert ist">
            Mit Swisslos-Quoten ({slCompare.n} W.): Profit{' '}
            <strong className={tone(slCompare.sl)}>{signed(slCompare.sl)}</strong>
            {' · '}ROI <strong className={tone(slCompare.slRoi)}>{signed(slCompare.slRoi, 1)}%</strong>
            {' · '}Pinnacle auf denselben: <strong className={tone(slCompare.pin)}>{signed(slCompare.pin)}</strong>
          </span>
        ) : null}
      </div>

      <h2 className="page-sub" style={{ marginTop: '0.5rem' }}>Profit-Verlauf</h2>
      <ProfitChart bets={marketBets} strategies={data?.summary || []} />

      <h2 className="page-sub" style={{ marginTop: '0.5rem' }}>
        Pro Strategie{seriesLabel ? ` — nur Spiele mit Serie vorher: ${seriesLabel}` : ''}
        {lossText ? ` — nur Minus-Status ${lossText}` : ''}
      </h2>
      <div className="toolbar" style={{ margin: '0 0 0.4rem' }}>
        <label>
          Sortieren{' '}
          <select value={stratSort} onChange={(e) => setStratSort(e.target.value)}>
            <option value="name">Name</option>
            <option value="bt_profit">Backtest-Profit</option>
            <option value="bt_roi">Backtest-ROI</option>
            <option value="fw_profit">Verifikation-Profit</option>
            <option value="fw_roi">Verifikation-ROI</option>
          </select>
        </label>
        {seriesLabel ? (
          <span className="muted">
            Backtest: Wetten/Profit/ROI nur mit diesem Status (Serien-Spalten = ganze Strategie) · Verifikation: nur
            Wetten mit diesem Status
          </span>
        ) : null}
        {lossText ? (
          <span className="muted">
            Der Minus-Status filtert nur die Spalten der Verifikation · Backtest und Serien-Spalten = alle Wetten
          </span>
        ) : null}
      </div>
      <TelegramBox notify={notify} />
      {!summary.length && !loading ? (
        <p className="muted">
          Noch keine Einträge. Die Pipeline prüft stündlich — oder „Jetzt prüfen“ klicken.
        </p>
      ) : (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th rowSpan={2}>Strategie</th>
                <th colSpan={7} className="num" style={{ textAlign: 'center' }} title="Vergangenheit (Backtest der aktuellen Filter)">
                  Backtest{seriesLabel ? ` · ${seriesLabel}` : ''}
                </th>
                <th colSpan={11} className="num" style={{ textAlign: 'center' }} title={`Echte Vorwärts-Wetten ab Start der Verifikation${seriesLabel ? ` — nur ${seriesLabel}` : ''}`}>
                  Verifikation{lossText ? ` · Minus-Status ${lossText}` : ''}
                </th>
              </tr>
              <tr>
                <th className="num">Wetten</th>
                <th className="num">Profit</th>
                <th className="num">ROI %</th>
                <th className="num" title="Längste Niederlagenserie">Max −</th>
                <th className="num" title="Längste Siegesserie">Max +</th>
                <th className="num" title="Typische Niederlagenserie: Median (Anzahl Serien)">Median −</th>
                <th className="num" title="Typische Siegesserie: Median (Anzahl Serien)">Median +</th>
                <th className="num">Wetten</th>
                <th className="num">Offen</th>
                <th className="num">Gew.</th>
                <th className="num">Verl.</th>
                <th className="num">Treffer</th>
                <th className="num">Profit</th>
                <th className="num">ROI %</th>
                <th className="num" title="Längste Niederlagenserie">Max −</th>
                <th className="num" title="Längste Siegesserie">Max +</th>
                <th className="num" title="Typische Niederlagenserie: Median (Anzahl Serien)">Median −</th>
                <th className="num" title="Aktuelle Serie: − verloren / + gewonnen in Folge">Aktuell</th>
              </tr>
            </thead>
            <tbody>
              {summarySorted.map((s) => {
                const bt = btForSeries(s.backtest, seriesSel)
                return (
                  <tr
                    key={s.strategy_id}
                    style={{ cursor: 'pointer' }}
                    onClick={() => pickStrategy(strategy === s.strategy_id ? '' : s.strategy_id)}
                    title="Klick → nur diese Strategie anzeigen"
                  >
                    <td>
                      <NotifyBell notify={notify} strategyId={s.strategy_id} />
                      <StrategyHover
                        name={strategy === s.strategy_id ? <strong>{s.strategy}</strong> : s.strategy}
                        backtest={fromHistory(s.backtest)}
                        forward={fromForward(s)}
                        forwardTitle={fwdTitle}
                      />
                      <VersionBadge s={s} />
                    </td>
                    <td className="num">{num(seriesSel.length ? bt.n_bets : bt.n_bets ?? s.backtest_n, 0)}</td>
                    <td className={`num ${tone(bt.profit)}`}>{signed(bt.profit)}</td>
                    <td className={`num ${tone(seriesSel.length ? bt.roi_pct : bt.roi_pct ?? s.backtest_roi)}`}>
                      {signed(seriesSel.length ? bt.roi_pct : bt.roi_pct ?? s.backtest_roi, 1)}
                    </td>
                    <td className="num neg">{num(bt.max_losing_streak, 0)}</td>
                    <td className="num pos">{num(bt.max_winning_streak, 0)}</td>
                    <td className="num">{medianCell(bt.median_losing_streak, bt.n_losing_streaks)}</td>
                    <td className="num">{medianCell(bt.median_winning_streak, bt.n_winning_streaks)}</td>
                    <td className="num">{s.bets}</td>
                    <td className="num">{s.open}</td>
                    <td className="num pos">{s.won}</td>
                    <td className="num neg">{s.lost}</td>
                    <td className="num">{s.win_rate == null ? '—' : `${num(s.win_rate, 1)}%`}</td>
                    <td className={`num ${tone(s.profit)}`}>{signed(s.profit)}</td>
                    <td className={`num ${tone(s.roi_pct)}`}>{s.roi_pct == null ? '—' : signed(s.roi_pct, 1)}</td>
                    <td className="num neg">{s.max_losing_streak}</td>
                    <td className="num pos">{s.max_winning_streak}</td>
                    <td className="num">{medianCell(s.median_losing_streak, s.n_losing_streaks)}</td>
                    <td className={`num ${s.losing_streak > 0 ? 'neg' : s.winning_streak > 0 ? 'pos' : ''}`}>
                      {s.losing_streak > 0 ? `−${s.losing_streak}` : s.winning_streak > 0 ? `+${s.winning_streak}` : '0'}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      {summary.length ? (
        <>
          <h2 className="page-sub" style={{ marginTop: '0.75rem' }}>Profit je Strategie und Minus-Status</h2>
          <p className="muted" style={{ margin: '0.2rem 0 0.4rem' }}>
            Minus-Status = so viele Verifikations-Wetten hat die Strategie direkt vor dem Spiel hintereinander verloren.
            Nach einem Gewinn wieder 0. In Klammern: Anzahl Wetten. Zahl anklicken zeigt diese Wetten.
          </p>
          <div className="table-wrap">
            <table className="loss-table">
              <thead>
                <tr>
                  <th>Strategie</th>
                  <th className="num" title="Minus-Status für das nächste Spiel, Stand jetzt">Jetzt</th>
                  {LOSS_STEPS.map((k) => (
                    <th key={k} className="num" title={k ? `nach ${lossLabel(k)} Niederlage(n) in Folge` : 'nach einem Gewinn oder ganz am Anfang'}>
                      Status {lossLabel(k)}
                    </th>
                  ))}
                  <th className="num">Alle</th>
                </tr>
              </thead>
              <tbody>
                {[...summary, { strategy_id: '', strategy: 'Alle Strategien' }].map((s) => {
                  const now = s.strategy_id ? summaryById[s.strategy_id]?.losing_streak ?? 0 : null
                  const row = lossStats[s.strategy_id] || {}
                  return (
                    <tr key={s.strategy_id || 'all'} className={s.strategy_id ? undefined : 'loss-total'}>
                      <td>{s.strategy}</td>
                      <td className="num">{now == null ? '' : <LossBadge k={now} />}</td>
                      {LOSS_STEPS.map((k) => (
                        <td key={k} className={`num ${now != null && Math.min(now, 5) === k ? 'loss-now' : ''}`}>
                          {row[k] ? (
                            <button type="button" className="loss-cell" onClick={() => pickLoss(s.strategy_id, k)}>
                              {profitCell(row[k])}
                            </button>
                          ) : (
                            profitCell()
                          )}
                        </td>
                      ))}
                      <td className="num">{profitCell(row.all)}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </>
      ) : null}

      {summary.length ? (
        <details className="series-stats" style={{ marginTop: '0.75rem' }}>
          <summary>
            <strong>Serien-Status</strong> — ROI je Lage vor dem Spiel (Backtest der ganzen Strategie / Verifikation)
          </summary>
          <p className="muted" style={{ margin: '0.4rem 0' }}>
            Status = Serie der ganzen Strategie direkt vor dem Spiel, gemessen an ihren eigenen Serien:{' '}
            {SERIES.map((g) => `${g.icon} ${g.label} (${g.text})`).join(' · ')}. Der Status sagt das nächste Spiel nicht
            voraus — er zeigt, wie ungewöhnlich die aktuelle Pechsträhne ist.
          </p>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th rowSpan={2}>Strategie</th>
                  {SERIES.map((g) => (
                    <th key={g.key} colSpan={2} className="num" style={{ textAlign: 'center' }} title={g.text}>
                      {g.icon} {g.label}
                    </th>
                  ))}
                </tr>
                <tr>
                  {SERIES.map((g) => [
                    <th key={`${g.key}-bt`} className="num" title="Backtest: alle vergangenen Spiele der Strategie">Backtest</th>,
                    <th key={`${g.key}-fw`} className="num" title="Verifikation: abgerechnete Wetten (aktuelle Filter oben)">Verif.</th>,
                  ])}
                </tr>
              </thead>
              <tbody>
                {summary.map((s) => {
                  const bt = summaryById[s.strategy_id]?.backtest?.by_status || {}
                  const fw = seriesStats[s.strategy_id] || {}
                  return (
                    <tr key={s.strategy_id}>
                      <td>{s.strategy}</td>
                      {SERIES.map((g) => [
                        <td key={`${g.key}-bt`} className="num">{roiCell(bt[g.key])}</td>,
                        <td key={`${g.key}-fw`} className="num">{roiCell(fw[g.key])}</td>,
                      ])}
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </details>
      ) : null}

      <div id="verif-list" className="toolbar" style={{ marginTop: '1rem' }}>
        <label>
          Strategie{' '}
          <select
            value={strategy}
            onChange={(e) => pickStrategy(e.target.value)}
          >
            <option value="">alle</option>
            {summary.map((s) => (
              <option key={s.strategy_id} value={s.strategy_id}>
                {s.strategy}
              </option>
            ))}
          </select>
        </label>
        <label>
          Status{' '}
          <select
            value={status}
            onChange={(e) => {
              setStatus(e.target.value)
              if (e.target.value === 'abgerechnet') setSortBy('settled_desc')
            }}
          >
            <option value="">alle</option>
            <option value="offen">offen</option>
            <option value="abgerechnet">abgerechnet (gewonnen + verloren)</option>
            <option value="gewonnen">gewonnen</option>
            <option value="verloren">verloren</option>
            <option value="storniert">storniert (verschoben/abgesagt)</option>
          </select>
        </label>
        {lossText ? (
          <button type="button" className="nav-btn" onClick={() => setLossSel([])} title="Filter aufheben">
            Minus-Status {lossText} ✕
          </button>
        ) : null}
        {lossText ? (
          <label className="chk" title="Unter jeder Wette die Spiele zeigen, die zu ihrem Minus-Status geführt haben">
            <input
              type="checkbox"
              checked={showPrev}
              onChange={(e) => {
                setShowPrev(e.target.checked)
                setPrevOpen({})
              }}
            />
            Spiele davor zeigen
          </label>
        ) : null}
        <label>
          Sortierung{' '}
          <select
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value)}
            disabled={grouped}
            title={grouped ? 'Bei Status „alle“: Live und bevorstehend nach Anpfiff, beendet zuletzt abgerechnet zuerst' : undefined}
          >
            <option value="date_asc">Datum ↑ (älteste zuerst)</option>
            <option value="date_desc">Datum ↓ (neueste zuerst)</option>
            <option value="settled_desc">Zuletzt abgerechnet zuerst</option>
            <option value="strategy">Strategie, dann Datum</option>
          </select>
        </label>
        <span>
          Auswahl: <strong>{selection.bets}</strong> Wetten · {selection.won}/{selection.won + selection.lost} gewonnen
          {' · '}Profit <strong className={tone(selection.profit)}>{signed(selection.profit)}</strong>
          {' · '}ROI{' '}
          <strong className={tone(selection.roi_pct)}>
            {selection.roi_pct == null ? '—' : `${signed(selection.roi_pct, 1)}%`}
          </strong>
        </span>
      </div>

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Datum</th>
              <th>Land</th>
              <th>Liga</th>
              <th>Heim</th>
              <th>Gast</th>
              <th>Markt</th>
              <th className="num" title={isSL ? 'Letzte Swisslos-Quote vor Anpfiff — damit wird abgerechnet' : 'Quote, mit der abgerechnet wird (Opening/Closing laut Strategie)'}>
                {isSL ? 'Swisslos' : 'Quote'}
              </th>
              <th className="num" title={isSL ? 'Pinnacle-Quote laut Strategie (Vergleich)' : 'Letzte Swisslos-Quote vor Anpfiff (stündlich abgeholt)'}>
                {isSL ? 'Pinnacle' : 'Swisslos'}
              </th>
              <th>Strategie</th>
              <th className="num" title="Verlorene Verifikations-Wetten der Strategie in Folge direkt vor diesem Spiel; nach einem Gewinn wieder 0. Zahl anklicken zeigt die Spiele davor">
                Minus-Status
              </th>
              <th title="Serie der ganzen Strategie (Backtest) direkt vor diesem Spiel — Farbe: Lage gemessen an ihren eigenen Serien">
                Serie vorher
              </th>
              <th className="num">Ergebnis</th>
              <th>Status</th>
              <th className="num">Profit</th>
            </tr>
          </thead>
          <tbody>
            {tableRows.map(({ bet: b, group, count }) =>
              group ? (
                <tr key={`g-${group.key}`} className="group-row">
                  <td colSpan={14}>
                    {group.label} ({count})
                  </td>
                </tr>
              ) : (
              <Fragment key={b.id}>
              <tr className={b.outdated ? 'row-outdated' : undefined}>
                <td>{fmtDate(b.date)}</td>
                <td>{b.country || '—'}</td>
                <td>
                  {b.league || '—'}
                  {b.swisslos ? <SwisslosBadge /> : null}
                </td>
                <td>{b.home}</td>
                <td>{b.away}</td>
                <td>{b.market}</td>
                <td className="num">{num(b.odds_used)}</td>
                {isSL ? (
                  <td
                    className="num muted"
                    title={b.odds_pinnacle ? `Swisslos ${signed((b.odds_swisslos / b.odds_pinnacle - 1) * 100, 1)}% gegenüber Pinnacle` : undefined}
                  >
                    {num(b.odds_pinnacle)}
                  </td>
                ) : (
                  <td
                    className={`num ${b.odds_swisslos && b.odds_used && b.odds_swisslos < b.odds_used ? 'muted' : ''}`}
                    title={b.odds_swisslos && b.odds_used ? `${signed((b.odds_swisslos / b.odds_used - 1) * 100, 1)}% gegenüber Pinnacle` : undefined}
                  >
                    {num(b.odds_swisslos)}
                  </td>
                )}
                <td>
                  <StrategyHover
                    name={b.strategy_name}
                    backtest={fromHistory(summaryById[b.strategy_id]?.backtest)}
                    forward={fromForward(viewById[b.strategy_id])}
                    forwardTitle={fwdTitle}
                  />
                  {b.outdated ? (
                    <span
                      className="version-badge version-badge--old"
                      title={`Mit älteren Filtern erfasst${b.strategy_version ? ` (v${b.strategy_version})` : ''} — Strategie seither geändert`}
                    >
                      alte Version
                    </span>
                  ) : null}
                </td>
                <td className="num">
                  {b.loss_status == null ? (
                    <LossBadge k={null} />
                  ) : (
                    <button
                      type="button"
                      className="loss-cell"
                      aria-expanded={isPrevOpen(b)}
                      aria-label={`Minus-Status ${b.loss_status}: Spiele davor zeigen`}
                      onClick={() => setPrevOpen((cur) => ({ ...cur, [b.id]: !isPrevOpen(b) }))}
                    >
                      <LossBadge k={b.loss_status} /> <span className="muted">{isPrevOpen(b) ? '▾' : '▸'}</span>
                    </button>
                  )}
                </td>
                <td>{seriesCell(b)}</td>
                <td className="num">
                  {b.home_score == null ? '—' : `${b.home_score}:${b.away_score}`}
                </td>
                <td
                  className={b.status === 'gewonnen' ? 'pos' : b.status === 'verloren' ? 'neg' : liveTone(b)}
                  title={
                    b.void_reason
                      ? `Storniert am ${fmtDate(b.settled_at)}: ${b.void_reason} — zählt nicht in Trefferquote und ROI`
                      : b.settled_at
                        ? `Abgerechnet: ${fmtDate(b.settled_at)}`
                        : undefined
                  }
                >
                  {b.status === 'offen' ? liveText(b) : b.status === 'storniert' ? `storniert · ${b.void_reason}` : b.status}
                  {b.status === 'offen' && !b.still_matches ? (
                    <span
                      className="muted"
                      title={
                        b.outdated
                          ? 'Passt nicht zu den geänderten Filtern der Strategie — bleibt trotzdem drin'
                          : 'Spiel passt nicht mehr zu den Filtern (z. B. Quote verschoben) — bleibt trotzdem drin'
                      }
                    >
                      {' '}· {b.outdated ? 'passt nicht zur neuen Version' : 'passt nicht mehr'}
                    </span>
                  ) : null}
                </td>
                <td className={`num ${b.profit > 0 ? 'pos' : b.profit < 0 ? 'neg' : ''}`}>
                  {b.profit == null ? '—' : signed(b.profit)}
                </td>
              </tr>
              {isPrevOpen(b) && b.loss_status != null ? <PrevGames bet={b} byId={betById} isSL={isSL} /> : null}
              </Fragment>
              ),
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}
