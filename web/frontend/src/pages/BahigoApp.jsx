import { useCallback, useEffect, useMemo, useState } from 'react'
import { api } from '../api'
import { useAuth } from '../auth'
import SeriesStatus from '../components/SeriesStatus'
import Changelog from '../components/Changelog'
import { APP_VERSION } from '../changelog'
import { fmtKickoff, notStarted, num, pinnacleOdds, readSetting, signed, stats, writeSetting } from '../betAdvice'

/** Handy-App für Bahigo: Tipps von Strategien mit positiver Bilanz oder Telegram-Glocke, Tippen öffnet die Bahigo-Suche,
 * „Gesetzt“ markiert die Wette. Gesetzt wird bei Bahigo selbst; hier nur markieren. Läuft unter /bh. */

const tone = (v) => (v > 0 ? 'pos' : v < 0 ? 'neg' : '')

const SERIES = {
  lauf: { icon: '🟢', label: 'Lauf' },
  normal: { icon: '⚪', label: 'Normal' },
  erhoeht: { icon: '🟡', label: 'Erhöht' },
  kritisch: { icon: '🔴', label: 'Kritisch' },
  rekord: { icon: '⚫', label: 'Rekord' },
}

const BASIS = {
  backtest: 'Backtest',
  verif: 'Verifikation',
  both: 'beides',
}

/** Anstoss in Schweizer Zeit: „Sa 20.12. 16:00“ */
function dayTime(d) {
  const t = new Date(d)
  if (Number.isNaN(t.getTime())) return fmtKickoff(d)
  const opt = { timeZone: 'Europe/Zurich' }
  const wd = t.toLocaleDateString('de-CH', { ...opt, weekday: 'short' }).replace('.', '')
  const dm = t.toLocaleDateString('de-CH', { ...opt, day: '2-digit', month: '2-digit' })
  const hm = t.toLocaleTimeString('de-CH', { ...opt, hour: '2-digit', minute: '2-digit' })
  return `${wd} ${dm.replace(/\.$/, "")}. ${hm}`
}

/** Kleine Profit-Kurve (kumuliert, Backtest) */
function Spark({ pts }) {
  if (!pts || pts.length < 2) return null
  const w = 300
  const h = 44
  const lo = Math.min(0, ...pts)
  const hi = Math.max(0, ...pts)
  const span = hi - lo || 1
  const x = (i) => (i / (pts.length - 1)) * w
  const y = (v) => h - ((v - lo) / span) * h
  const d = pts.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ')
  const last = pts[pts.length - 1]
  return (
    <svg className="bh-spark" viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none">
      <line x1="0" x2={w} y1={y(0)} y2={y(0)} className="bh-spark-zero" />
      <path d={d} className={last >= 0 ? 'bh-spark-pos' : 'bh-spark-neg'} />
    </svg>
  )
}

const med = (v) => (v == null ? '—' : num(v, 1))

function StreakStats({ bt }) {
  const cur = bt.current_winning_streak ? `+${bt.current_winning_streak}` : bt.current_losing_streak ? `−${bt.current_losing_streak}` : '0'
  const g = SERIES[bt.status]
  const res = bt.last10 || bt.last_results || []
  const last = res.map((r) => (r ? '✅' : '❌')).join('')
  return (
    <div className="bh-streaks">
      <div>
        <span>Aktuell</span>
        <b className={bt.current_winning_streak ? 'pos' : bt.current_losing_streak ? 'neg' : ''}>{cur}</b>
        {g ? <small>{g.icon} {g.label}</small> : null}
      </div>
      <div>
        <span>Max − / +</span>
        <b>
          <span className="neg">{bt.max_losing_streak ?? '—'}</span> / <span className="pos">{bt.max_winning_streak ?? '—'}</span>
        </b>
      </div>
      <div>
        <span>Median − / +</span>
        <b>
          {med(bt.median_losing_streak_2)} / {med(bt.median_winning_streak_2)}
        </b>
        <small>Serien ab 2</small>
      </div>
      {last ? (
        <div className="bh-wide">
          <span>Letzte {res.length} (alt → neu)</span>
          <b className="bh-last">{last}</b>
        </div>
      ) : null}
    </div>
  )
}

function LastGames({ rows, open = false }) {
  if (!rows || !rows.length) return null
  return (
    <details className="bh-last-games" open={open}>
      <summary>Letzte {rows.length} Spiele (Verifikation)</summary>
      {rows.map((b) => {
        const res = b.void_reason ? '⚪' : b.won === 1 ? '✅' : '❌'
        return (
          <div key={b.id} className="bh-lg-row">
            <span className="muted">{dayTime(b.date).replace(/^\S+ /, '')}</span>
            <span className="bh-lg-teams">
              {res} {b.home} – {b.away}
              {b.home_score != null ? <b> {b.home_score}:{b.away_score}</b> : null}
            </span>
            <span className={tone(b.profit)}>{b.void_reason ? 'storniert' : signed(b.profit)}</span>
          </div>
        )
      })}
    </details>
  )
}

/** Kommende Spiele einer Strategie, nächstes zuerst; Antippen öffnet die Bahigo-Suche */
function NextGames({ rows }) {
  if (!rows?.length) return <p className="muted bh-next-none">Zurzeit keine kommenden Spiele</p>
  return (
    <details className="bh-last-games" open>
      <summary>Kommende Spiele ({rows.length})</summary>
      {rows.map((b) => (
        <a key={b.id} className="bh-lg-row bh-next-row" href={b.bahigo_url || undefined} target="_blank" rel="noopener noreferrer">
          <span className="muted">{dayTime(b.date)}</span>
          <span className="bh-lg-teams">
            {b.placed ? '✅ ' : ''}
            {b.home} – {b.away}
            <small className="muted"> {b.country} {b.league || ''}</small>
          </span>
          <span>
            <small className="muted">{b.market}</small> <b>{num(pinnacleOdds(b))}</b>
          </span>
        </a>
      ))}
    </details>
  )
}

function StatusResult({ o }) {
  if (!o) return null
  return (
    <div className="bh-st-result">
      <div>
        <span>Backtest bei Status</span>
        <b className={tone(o.btP)}>{o.btN ? signed(o.btP) : '—'}</b>
        <small>
          {o.btN} W.{o.btRoi != null ? ` · ROI ${signed(o.btRoi, 1)}%` : ''}
        </small>
      </div>
      <div>
        <span>Verifikation bei Status</span>
        <b className={tone(o.vP)}>{o.vN ? signed(o.vP) : '—'}</b>
        <small>
          {o.vN} W.{o.vN ? ` · ${o.vW} gew. · ROI ${signed(o.vRoi, 1)}%` : ''}
        </small>
      </div>
    </div>
  )
}

function seriesText(b) {
  const g = SERIES[b.series_status]
  const k = b.series_before
  if (!g) return null
  const run = k > 0 ? `${k}× ✅` : k < 0 ? `${-k}× ❌` : ''
  return `${g.icon} ${g.label}${run ? ` · ${run}` : ''}`
}

function PlaceForm({ bet, defaultStake, onSaved, onCancel }) {
  const [odds, setOdds] = useState(String(bet.placed?.odds ?? pinnacleOdds(bet) ?? ''))
  const [stake, setStake] = useState(String(bet.placed?.stake ?? defaultStake))
  const [err, setErr] = useState('')
  const save = () => {
    api
      .verificationPlaced({
        bet_id: bet.id,
        odds: Number(odds.replace(',', '.')),
        stake: Number(stake.replace(',', '.')),
        note: 'Bahigo',
      })
      .then(onSaved)
      .catch((e) => setErr(e.message))
  }
  return (
    <div className="sl-place">
      <label>
        Bahigo-Quote
        <input inputMode="decimal" value={odds} onChange={(e) => setOdds(e.target.value)} />
      </label>
      <label>
        Einsatz
        <input inputMode="decimal" value={stake} onChange={(e) => setStake(e.target.value)} />
      </label>
      <button type="button" className="sl-btn sl-btn--primary" onClick={save}>
        Speichern
      </button>
      <button type="button" className="sl-btn" onClick={onCancel}>
        Abbrechen
      </button>
      {err ? <div className="neg">{err}</div> : null}
    </div>
  )
}

const postponedText = (b) => b.live?.label || 'verschoben'
const isPostponed = (b) => b.settled_at == null && b.live?.phase === 'postponed'

function playedState(b) {
  if (isPostponed(b)) return 'postponed'
  if (b.settled_at != null) return b.void_reason ? 'void' : b.won === 1 ? 'won' : 'lost'
  if (!notStarted(b)) return 'live'
  return null
}

function TipCard({ b, strat, bell, lastGames, defaultStake, editing, setEditing, reload }) {
  const { isAdmin } = useAuth()
  const open = () => b.bahigo_url && window.open(b.bahigo_url, '_blank', 'noopener')
  const ps = playedState(b)
  const cls = ps ? `bh-card--${ps}` : b.placed ? 'bh-card--placed' : 'sl-card--bet'
  return (
    <div className={`sl-card ${cls}`}>
      <div className="bh-tap" onClick={open} role="link" title="Bei Bahigo suchen">
        <div className="sl-card-top">
          <span className="sl-time">{dayTime(b.date)}</span>
          <span className="sl-league">
            {b.country} {b.league || ''}
          </span>
        </div>
        <div className="sl-teams">
          {b.home} <span className="muted">–</span> {b.away}
        </div>
        <div className="sl-row">
          <span className="sl-market">{b.market}</span>
          <span className="sl-odds">
            {num(pinnacleOdds(b))}
            <small className="muted"> Marktquote</small>
          </span>
        </div>
        <div className="sl-row">
          <span className="muted">
            {bell ? '🔔 ' : ''}
            {b.strategy_name}
            {strat ? <span className={tone(strat.profit)}> · {signed(strat.profit)} E</span> : null}
          </span>
          <span className="muted">{seriesText(b)}</span>
        </div>
        {strat?.bt?.last10 ? (
          <div className="bh-tip-last">
            <span className="muted">Letzte 10:</span> {strat.bt.last10.map((r) => (r ? '✅' : '❌')).join('')}
          </div>
        ) : null}
      </div>
      {strat?.bt ? (
        <details className="bh-last-games">
          <summary>Strategie-Historie</summary>
          <Spark pts={strat.bt.curve} />
          <StreakStats bt={strat.bt} />
          <LastGames rows={lastGames} open />
        </details>
      ) : null}
      {ps ? (
        <div className={`bh-result bh-result--${ps}`}>
          {ps === 'won' ? '✅ Gewonnen' : ps === 'lost' ? '❌ Verloren' : ps === 'void' ? '⚪ Storniert' : ps === 'postponed' ? `⏸ Spiel ${postponedText(b)}, wartet auf neuen Termin` : '⚽ Läuft'}
          {b.home_score != null ? ` ${b.home_score}:${b.away_score}` : b.live?.home != null ? ` ${b.live.home}:${b.live.away}` : ''}
          {ps === 'won' || ps === 'lost' ? ` · ${signed(b.profit)} E` : ''}
          {b.placed ? (
            <span>
              {' '}
              · gesetzt {num(b.placed.odds)} × {num(b.placed.stake)}
              {b.profit_real != null ? ` = ${signed(b.profit_real)}` : ''}
            </span>
          ) : (
            <span className="muted"> · nicht gesetzt</span>
          )}
        </div>
      ) : (
        <div className={`bh-placed ${b.placed ? 'bh-placed--yes' : 'bh-placed--no'}`}>
          {b.placed ? `✅ Gesetzt · ${num(b.placed.odds)} × ${num(b.placed.stake)}` : '⏳ Noch nicht gesetzt'}
        </div>
      )}
      {ps ? null : editing === b.id ? (
        <PlaceForm
          bet={b}
          defaultStake={defaultStake}
          onSaved={() => {
            setEditing(null)
            reload()
          }}
          onCancel={() => setEditing(null)}
        />
      ) : (
        <div className="sl-actions">
          {b.bahigo_url ? (
            <a className="sl-btn" href={b.bahigo_url} target="_blank" rel="noopener noreferrer">
              Bahigo ↗
            </a>
          ) : null}
          {isAdmin ? (
            <button type="button" className="sl-btn sl-btn--primary" onClick={() => setEditing(b.id)}>
              {b.placed ? 'Ändern' : 'Gesetzt'}
            </button>
          ) : null}
          {isAdmin && b.placed ? (
            <button type="button" className="sl-btn" onClick={() => api.verificationUnplaced(b.id).then(reload)}>
              Rückgängig
            </button>
          ) : null}
        </div>
      )}
    </div>
  )
}

export default function BahigoApp() {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [tab, setTab] = useState(() => readSetting('bhTab', 'tips'))
  const [basis, setBasis] = useState(() => readSetting('bhBasis', 'backtest'))
  const [show, setShow] = useState(() => readSetting('bhShow', 'open'))
  const [stSel, setStSel] = useState(() => readSetting('bhStatus', []))
  const [stSort, setStSort] = useState(() => readSetting('bhStSort', 'bt'))
  useEffect(() => writeSetting('bhStatus', stSel), [stSel])
  useEffect(() => writeSetting('bhStSort', stSort), [stSort])
  const toggleSt = (k) => setStSel((cur) => (cur.includes(k) ? cur.filter((x) => x !== k) : [...cur, k]))
  const [editing, setEditing] = useState(null)
  const defaultStake = readSetting('defaultStake', 10)

  useEffect(() => writeSetting('bhTab', tab), [tab])
  useEffect(() => writeSetting('bhBasis', basis), [basis])
  useEffect(() => writeSetting('bhShow', show), [show])

  // Strategien mit Telegram-Glocke: ihre Spiele kommen als Nachricht, also hier auch zeigen
  const [bells, setBells] = useState(() => new Set(readSetting('bhBells', [])))

  const load = useCallback(() => {
    setLoading(true)
    api
      .notify()
      .then((n) => {
        const ids = n.linked ? n.strategies : []
        setBells(new Set(ids))
        writeSetting('bhBells', ids)
      })
      .catch(() => {}) // letzte bekannte Auswahl behalten
    api
      .verification()
      .then((d) => {
        setData(d)
        setError('')
      })
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false))
  }, [])

  useEffect(() => {
    load()
    const t = setInterval(load, 60000)
    const onVisible = () => document.visibilityState === 'visible' && load()
    document.addEventListener('visibilitychange', onVisible)
    return () => {
      clearInterval(t)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [load])

  // Bilanz je Strategie: Backtest (ganze Vergangenheit) und Verifikation (echte Vorwärts-Wetten)
  const strategies = useMemo(
    () =>
      (data?.summary || [])
        .map((s) => ({
          id: s.strategy_id,
          name: s.strategy,
          profit: s.backtest?.profit ?? null,
          roi: s.backtest?.roi_pct ?? null,
          n: s.backtest?.n_bets ?? null,
          vProfit: s.profit ?? null,
          vRoi: s.roi_pct ?? null,
          vN: s.bets ?? 0,
          bt: s.backtest || {},
        }))
        .sort((a, c) => (c.profit ?? -1e9) - (a.profit ?? -1e9)),
    [data],
  )
  // Automatisch: Strategien im Plus und alle mit Telegram-Glocke; ⭐/✕ im Tab Strategien übersteuert das pro Strategie
  const [pick, setPick] = useState(() => readSetting('bhPick', {}))
  useEffect(() => writeSetting('bhPick', pick), [pick])
  const autoPlus = useMemo(() => {
    const ok = (s) =>
      basis === 'backtest'
        ? s.profit > 0
        : basis === 'verif'
          ? s.vProfit > 0
          : s.profit > 0 && s.vProfit > 0
    return new Set(strategies.filter((s) => ok(s) || bells.has(s.id)).map((s) => s.id))
  }, [strategies, basis, bells])
  const positive = useMemo(
    () => new Set(strategies.filter((s) => pick[s.id] ?? autoPlus.has(s.id)).map((s) => s.id)),
    [strategies, pick, autoPlus],
  )
  const togglePick = (id) =>
    setPick((cur) => {
      const now = cur[id] ?? autoPlus.has(id)
      const next = { ...cur }
      if (!now === autoPlus.has(id)) delete next[id]
      else next[id] = !now
      return next
    })
  // Letzte 10 abgerechnete Spiele je Strategie (Verifikation), neueste zuerst
  const lastByStrategy = useMemo(() => {
    const g = {}
    for (const b of data?.bets || []) if (b.settled_at != null) (g[b.strategy_id] ||= []).push(b)
    for (const k of Object.keys(g)) g[k] = g[k].sort((a, c) => String(c.date).localeCompare(String(a.date))).slice(0, 10)
    return g
  }, [data])
  const nextByStrategy = useMemo(() => {
    const g = {}
    for (const b of data?.bets || []) if (notStarted(b)) (g[b.strategy_id] ||= []).push(b)
    for (const rows of Object.values(g)) rows.sort((a, c) => new Date(a.date) - new Date(c.date))
    return g
  }, [data])
  // Ergebnis je Strategie nur für Spiele mit gewähltem Serien-Status (vor dem Spiel)
  const byStatus = useMemo(() => {
    if (!stSel.length) return {}
    const out = {}
    for (const s of strategies) {
      const by = s.bt.by_status || {}
      let n = 0
      let p = 0
      for (const k of stSel) {
        n += by[k]?.n || 0
        p += by[k]?.profit || 0
      }
      out[s.id] = { btN: n, btP: n ? p : null, btRoi: n ? (p / n) * 100 : null, vN: 0, vP: 0, vW: 0 }
    }
    for (const b of data?.bets || []) {
      const o = out[b.strategy_id]
      if (!o || b.settled_at == null || b.void_reason || !stSel.includes(b.series_status)) continue
      o.vN += 1
      o.vP += Number(b.profit) || 0
      if (b.won === 1) o.vW += 1
    }
    for (const o of Object.values(out)) o.vRoi = o.vN ? (o.vP / o.vN) * 100 : null
    return out
  }, [strategies, stSel, data])
  const stratList = useMemo(() => {
    if (!stSel.length) return strategies
    const key = (s) => {
      const o = byStatus[s.id] || {}
      return stSort === 'bt' ? o.btP : stSort === 'btRoi' ? o.btRoi : stSort === 'v' ? (o.vN ? o.vP : null) : o.vRoi
    }
    return [...strategies].sort((a, c) => (key(c) ?? -1e9) - (key(a) ?? -1e9))
  }, [strategies, stSel, byStatus, stSort])
  const stTotal = useMemo(() => {
    const t = { btN: 0, btP: 0, vN: 0, vP: 0 }
    for (const o of Object.values(byStatus)) {
      t.btN += o.btN
      t.btP += o.btP || 0
      t.vN += o.vN
      t.vP += o.vP
    }
    return t
  }, [byStatus])
  const stratById = useMemo(() => Object.fromEntries(strategies.map((s) => [s.id, s])), [strategies])

  const allTips = useMemo(
    () =>
      (data?.bets || [])
        .filter((b) => positive.has(b.strategy_id))
        .filter((b) => notStarted(b) || (b.placed && b.settled_at == null))
        .sort((a, c) => String(a.date).localeCompare(String(c.date))),
    [data, positive],
  )
  // Gespielt: angepfiffen oder abgerechnet, letzte 3 Tage, neueste zuerst
  const played = useMemo(() => {
    const since = new Date(Date.now() - 3 * 86400000).toISOString()
    return (data?.bets || [])
      .filter((b) => positive.has(b.strategy_id) && !notStarted(b) && !isPostponed(b) && String(b.date) >= since.slice(0, 10))
      .sort((a, c) => String(c.date).localeCompare(String(a.date)))
  }, [data, positive])
  const postponed = useMemo(
    () => (data?.bets || []).filter((b) => positive.has(b.strategy_id) && isPostponed(b) && !b.placed),
    [data, positive],
  )
  // Glocke an, aber hier von Hand ausgeschaltet: diese Spiele kommen nur in Telegram
  const hiddenBells = strategies.filter((s) => bells.has(s.id) && !positive.has(s.id))
  const openCount = allTips.filter((b) => !b.placed && notStarted(b)).length
  const placedCount = allTips.filter((b) => b.placed).length
  const playedWon = played.filter((b) => b.won === 1 && !b.void_reason).length
  const playedLost = played.filter((b) => b.settled_at != null && b.won !== 1 && !b.void_reason).length
  const tips =
    show === 'played'
      ? played
      : show === 'all'
        ? [...allTips, ...postponed, ...played.filter((b) => !allTips.some((t) => t.id === b.id))]
        : allTips.filter((b) => (show === 'open' ? !b.placed && notStarted(b) : b.placed))

  const placed = useMemo(
    () => (data?.bets || []).filter((b) => b.placed).sort((a, c) => String(c.date).localeCompare(String(a.date))),
    [data],
  )
  const realStats = useMemo(() => {
    const done = placed.filter((b) => b.profit_real != null && b.void_reason == null)
    const stake = done.reduce((s, b) => s + (Number(b.placed.stake) || 0), 0)
    const st = stats(placed, 'profit_real')
    return { ...st, stake, roi: stake ? (st.profit / stake) * 100 : null }
  }, [placed])

  return (
    <div className="sl-app">
      <header className="sl-header">
        <div className="sl-title">
          Bahigo Tipps{' '}
          <button
            type="button"
            className="cl-open"
            onClick={() => setTab(tab === 'changelog' ? 'tips' : 'changelog')}
            title="Änderungen anzeigen"
          >
            v{APP_VERSION}
          </button>
          {loading ? <span className="muted"> · lädt…</span> : null}
        </div>
        <button type="button" className="sl-btn" onClick={load}>
          ↻
        </button>
      </header>

      {error ? <div className="error-banner">Server nicht erreichbar: {error}</div> : null}

      <main className="sl-main">
        {tab === 'tips' ? (
          <>
            <div className="sl-toolbar bh-toolbar">
              <span>
                ⭐ {positive.size} Strategien
                {bells.size ? <span className="muted"> · 🔔 {bells.size} Telegram</span> : null}
              </span>
              <label>
                Plus im{' '}
                <select value={basis} onChange={(e) => setBasis(e.target.value)}>
                  {Object.entries(BASIS).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <div className="bh-seg">
              <button type="button" className={show === 'open' ? 'active' : ''} onClick={() => setShow('open')}>
                ⏳ Offen <b>{openCount}</b>
              </button>
              <button type="button" className={show === 'placed' ? 'active' : ''} onClick={() => setShow('placed')}>
                ✅ Gesetzt <b>{placedCount}</b>
              </button>
              <button type="button" className={show === 'played' ? 'active' : ''} onClick={() => setShow('played')}>
                Gespielt <b className="pos">{playedWon}</b>/<b className="neg">{playedLost}</b>
              </button>
              <button type="button" className={show === 'all' ? 'active' : ''} onClick={() => setShow('all')}>
                Alle
              </button>
            </div>
            <p className="muted bh-hint">
              {show === 'played'
                ? 'Spiele der letzten 3 Tage: grün gewonnen, rot verloren.'
                : 'Karte antippen → Bahigo-Suche öffnet sich.'}{' '}
              Strategien wählst du unter ∑ Strategien (⭐). 🔔 = kommt auch in Telegram.
            </p>
            {hiddenBells.length ? (
              <p className="muted bh-hint">
                Nur in Telegram, hier ausgeschaltet: {hiddenBells.map((s) => s.name).join(', ')}
              </p>
            ) : null}
            {tips.map((b) => (
              <TipCard
                key={b.id}
                b={b}
                strat={stratById[b.strategy_id]}
                bell={bells.has(b.strategy_id)}
                lastGames={lastByStrategy[b.strategy_id]}
                defaultStake={defaultStake}
                editing={editing}
                setEditing={setEditing}
                reload={load}
              />
            ))}
            {!tips.length && data ? (
              <p className="muted sl-empty">
                {show === 'open' && allTips.length ? 'Alles gesetzt 👍' : show === 'placed' ? 'Noch nichts gesetzt.' : 'Gerade keine Tipps vor Anpfiff.'}
              </p>
            ) : null}
          </>
        ) : null}

        {tab === 'placed' ? (
          <>
            <div className="sl-summary">
              <div className="sl-summary-title">Echt gesetzt</div>
              <div className="sl-summary-grid">
                <div>
                  <b>{realStats.n}</b>
                  <span>Wetten</span>
                </div>
                <div>
                  <b className="pos">{realStats.won}</b>
                  <span>gewonnen</span>
                </div>
                <div>
                  <b className="neg">{realStats.lost}</b>
                  <span>verloren</span>
                </div>
                <div>
                  <b className={tone(realStats.profit)}>{signed(realStats.profit)}</b>
                  <span>Gewinn</span>
                </div>
                <div>
                  <b className={tone(realStats.roi)}>{realStats.roi == null ? '—' : `${signed(realStats.roi, 1)}%`}</b>
                  <span>ROI</span>
                </div>
                <div>
                  <b>{num(realStats.stake)}</b>
                  <span>Einsatz</span>
                </div>
              </div>
            </div>
            {placed.map((b) => (
              <div key={b.id} className={`sl-card ${playedState(b) ? `bh-card--${playedState(b)}` : 'bh-card--placed'}`}>
                <div className="sl-card-top">
                  <span className="sl-time">{dayTime(b.date)}</span>
                  <span className={`bh-status ${b.status === 'gewonnen' ? 'pos' : b.status === 'verloren' ? 'neg' : 'muted'}`}>
                    {b.status === 'gewonnen' ? '✅ gewonnen' : b.status === 'verloren' ? '❌ verloren' : playedState(b) === 'live' ? '⚽ läuft' : playedState(b) === 'postponed' ? `⏸ ${postponedText(b)}` : b.status}
                    {b.home_score != null ? ` ${b.home_score}:${b.away_score}` : ''}
                  </span>
                </div>
                <div className="sl-teams">
                  {b.home} <span className="muted">–</span> {b.away}
                </div>
                <div className="sl-row">
                  <span className="muted">
                    {b.market} · {b.strategy_name}
                  </span>
                  <span>
                    {num(b.placed.odds)} × {num(b.placed.stake)}
                    {b.profit_real != null ? <b className={tone(b.profit_real)}> {signed(b.profit_real)}</b> : null}
                  </span>
                </div>
              </div>
            ))}
            {!placed.length ? (
              <p className="muted sl-empty">Noch nichts als gesetzt markiert. Bei „Tipps“ auf „Gesetzt“ tippen.</p>
            ) : null}
          </>
        ) : null}

        {tab === 'series' ? <SeriesStatus /> : null}
        {tab === 'changelog' ? <Changelog /> : null}

        {tab === 'stats' ? (
          <>
            <div className="bh-stfilter">
              <span className="muted">Serie vorher:</span>
              {Object.entries(SERIES).map(([k, g]) => (
                <button key={k} type="button" className={stSel.includes(k) ? 'active' : ''} onClick={() => toggleSt(k)}>
                  {g.icon} {g.label}
                </button>
              ))}
              {stSel.length ? (
                <button type="button" onClick={() => setStSel([])}>
                  ✕
                </button>
              ) : null}
            </div>
            {stSel.length ? (
              <div className="sl-summary bh-st-total">
                <div className="sl-row">
                  <span>
                    Alle Strategien · Backtest {stTotal.btN} W.{' '}
                    <b className={tone(stTotal.btP)}>{signed(stTotal.btP)}</b>
                    {stTotal.btN ? <> · ROI {signed((stTotal.btP / stTotal.btN) * 100, 1)}%</> : null}
                  </span>
                </div>
                <div className="sl-row muted">
                  <span>
                    Verifikation {stTotal.vN} W. <b className={tone(stTotal.vP)}>{signed(stTotal.vP)}</b>
                    {stTotal.vN ? <> · ROI {signed((stTotal.vP / stTotal.vN) * 100, 1)}%</> : null}
                  </span>
                  <label>
                    Sort.{' '}
                    <select value={stSort} onChange={(e) => setStSort(e.target.value)}>
                      <option value="bt">Backtest-Profit</option>
                      <option value="btRoi">Backtest-ROI</option>
                      <option value="v">Verif.-Profit</option>
                      <option value="vRoi">Verif.-ROI</option>
                    </select>
                  </label>
                </div>
              </div>
            ) : null}
            {stratList.map((s) => (
              <div key={s.id} className={`sl-card ${positive.has(s.id) ? 'sl-card--bet' : ''}`}>
                <div className="sl-row">
                  <button
                    type="button"
                    className={`bh-pick ${positive.has(s.id) ? 'on' : ''}`}
                    onClick={() => togglePick(s.id)}
                    title="In den Tipps anzeigen an/aus"
                  >
                    {positive.has(s.id) ? '⭐' : '☆'} {bells.has(s.id) ? '🔔 ' : ''}<b>{s.name}</b>
                    {s.id in pick ? <small> (eigene Wahl)</small> : null}
                  </button>
                  <b className={tone(s.profit)}>{signed(s.profit)} E</b>
                </div>
                <div className="sl-row muted">
                  <span>
                    Backtest {s.n ?? '—'} W. · ROI {s.roi == null ? '—' : `${signed(s.roi, 1)}%`}
                  </span>
                  <span>
                    Verif. {s.vN} W. · <span className={tone(s.vProfit)}>{signed(s.vProfit)}</span>
                  </span>
                </div>
                {stSel.length ? <StatusResult o={byStatus[s.id]} /> : null}
                <NextGames rows={nextByStrategy[s.id]} />
                <Spark pts={s.bt.curve} />
                <StreakStats bt={s.bt} />
                <LastGames rows={lastByStrategy[s.id]} />
              </div>
            ))}
            <p className="muted sl-empty">
              ⭐ = erscheint bei Tipps. Automatisch alle im Plus ({basis === 'backtest' ? 'Backtest' : basis === 'verif' ? 'Verifikation' : 'beides'}
              ) und alle mit Telegram-Glocke 🔔; Stern antippen schaltet eine Strategie selbst ein oder aus.
              {Object.keys(pick).length ? (
                <>
                  {' '}
                  <button type="button" className="sl-btn" onClick={() => setPick({})}>
                    Eigene Wahl zurücksetzen
                  </button>
                </>
              ) : null}
            </p>
          </>
        ) : null}
      </main>

      <nav className="sl-tabbar sl-tabbar--4">
        <button type="button" className={tab === 'tips' ? 'active' : ''} onClick={() => setTab('tips')}>
          <span className="sl-tab-icon">★</span>
          Tipps{openCount ? <span className="sl-badge">{openCount}</span> : null}
        </button>
        <button type="button" className={tab === 'placed' ? 'active' : ''} onClick={() => setTab('placed')}>
          <span className="sl-tab-icon">✓</span>
          Gesetzt
        </button>
        <button type="button" className={tab === 'stats' ? 'active' : ''} onClick={() => setTab('stats')}>
          <span className="sl-tab-icon">∑</span>
          Strategien
        </button>
        <button type="button" className={tab === 'series' ? 'active' : ''} onClick={() => setTab('series')}>
          <span className="sl-tab-icon">⇅</span>
          Serien
        </button>
      </nav>
    </div>
  )
}
