import { useCallback, useEffect, useState } from 'react'
import { api } from '../api'

/** Telegram-Status laden; liefert auch die abonnierten Strategien für die Glocken. */
export function useNotify() {
  const [state, setState] = useState(null)
  const [error, setError] = useState('')
  const load = useCallback(() => {
    api
      .notify()
      .then((s) => {
        setState(s)
        setError('')
      })
      .catch((e) => setError(e.message))
  }, [])
  useEffect(load, [load])

  const toggle = (strategyId) => {
    if (!state) return
    const on = !state.strategies.includes(strategyId)
    setState({
      ...state,
      strategies: on ? [...state.strategies, strategyId] : state.strategies.filter((s) => s !== strategyId),
    })
    api.notifySubscribe(strategyId, on).catch((e) => {
      setError(e.message)
      load()
    })
  }
  return { state, error, setError, load, toggle }
}

/** Glocke in der Strategie-Zeile: an = Telegram-Meldung, sobald Swisslos ein passendes Spiel eröffnet */
export function NotifyBell({ notify, strategyId }) {
  const s = notify.state
  if (!s || !s.configured || !s.own.includes(strategyId)) return null
  const on = s.strategies.includes(strategyId)
  return (
    <button
      type="button"
      className={`notify-bell ${on ? 'notify-bell--on' : ''}`}
      onClick={(e) => {
        e.stopPropagation()
        notify.toggle(strategyId)
      }}
      title={
        on
          ? 'Telegram-Meldung an — klicken zum Abschalten'
          : 'Telegram-Meldung, sobald Swisslos ein Spiel dieser Strategie mit Quote eröffnet'
      }
      aria-pressed={on}
    >
      {on ? '🔔' : '🔕'}
    </button>
  )
}

/** Kasten: Telegram verbinden / testen / trennen */
export function TelegramBox({ notify }) {
  const { state, error, setError, load } = notify
  const [link, setLink] = useState(null)
  const [busy, setBusy] = useState(false)
  const [info, setInfo] = useState('')

  if (!state) return error ? <div className="error-banner">{error}</div> : null
  if (!state.configured) {
    return (
      <p className="muted notify-box">
        Telegram-Meldungen: noch kein Bot eingerichtet (Admin: Token unter <strong>Einstellungen</strong> einfügen).
      </p>
    )
  }

  const run = (p, done) => {
    setBusy(true)
    setError('')
    setInfo('')
    p.then(done)
      .catch((e) => setError(e.message))
      .finally(() => setBusy(false))
  }
  const connect = () => run(api.notifyLink(), (r) => setLink(r))
  const check = () =>
    run(api.notifyLinkCheck(), (r) => {
      if (r.linked) {
        setLink(null)
        load()
      } else
        setInfo(
          `Noch kein gültiger Code beim Bot angekommen — in Telegram dem Bot @${link?.bot || ''} den Code ${link?.code || ''} senden, dann nochmals prüfen.`,
        )
    })
  const test = () => run(api.notifyTest(), () => setInfo('Testnachricht gesendet.'))
  const setAllHits = (on) =>
    run(api.notifyPrefs(on), () => {
      setInfo(on ? 'Ab jetzt kommen auch neue Treffer ohne Swisslos.' : 'Nur noch Swisslos-Meldungen.')
      load()
    })
  const unlink = () => run(api.notifyUnlink(), () => load())

  const n = state.strategies.length
  return (
    <div className="notify-box">
      <strong>Telegram</strong>{' '}
      {state.linked ? (
        <>
          <span className="pos">verbunden</span>
          <span className="muted">
            {' '}
            · {n ? `${n} Strategie${n === 1 ? '' : 'n'} mit Glocke 🔔` : 'Glocke 🔕 bei einer Strategie anklicken'}
          </span>{' '}
          <label
            className="notify-allhits"
            title="Aus: nur Meldung, wenn Swisslos ein Spiel mit Quote eröffnet. An: zusätzlich jeder neue Treffer deiner 🔔-Strategien, auch in Ligen ohne Swisslos."
          >
            <input type="checkbox" checked={!!state.all_hits} disabled={busy} onChange={(e) => setAllHits(e.target.checked)} />{' '}
            auch Treffer ohne Swisslos
          </label>{' '}
          <button type="button" className="nav-btn nav-btn--muted" disabled={busy} onClick={test}>
            Testnachricht
          </button>{' '}
          <button type="button" className="nav-btn nav-btn--muted" disabled={busy} onClick={unlink}>
            Trennen
          </button>
        </>
      ) : link ? (
        <>
          <span className="muted">1.</span>{' '}
          <a href={link.url} target="_blank" rel="noreferrer">
            Bot @{link.bot} in Telegram öffnen
          </a>{' '}
          <span className="muted">und „Start“ tippen — oder dem Bot diesen Code senden:</span>{' '}
          <code className="notify-code" title={`${link.minutes} Minuten gültig`}>
            {link.code}
          </code>{' '}
          <span className="muted">· 2.</span>{' '}
          <button type="button" className="nav-btn" disabled={busy} onClick={check}>
            Verbindung prüfen
          </button>
        </>
      ) : (
        <>
          <span className="muted">nicht verbunden</span>{' '}
          <button type="button" className="nav-btn" disabled={busy} onClick={connect}>
            Telegram verbinden
          </button>
        </>
      )}
      {info ? <span className="muted"> · {info}</span> : null}
      {error ? <span className="neg"> · {error}</span> : null}
    </div>
  )
}
