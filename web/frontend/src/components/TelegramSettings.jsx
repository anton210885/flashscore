import { useEffect, useState } from 'react'
import { api } from '../api'

/** Admin: Telegram-Bot-Token hinterlegen (wird geprüft und in der Server-.env gespeichert). */
export default function TelegramSettings() {
  const [status, setStatus] = useState(null)
  const [token, setToken] = useState('')
  const [msg, setMsg] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const run = (p, ok) => {
    setBusy(true)
    setMsg('')
    setError('')
    p.then((s) => {
      setStatus(s)
      if (ok) setMsg(ok)
    })
      .catch((e) => setError(String(e.message || e)))
      .finally(() => setBusy(false))
  }

  useEffect(() => {
    run(api.settingsTelegram())
  }, [])

  const save = () => {
    const t = token.trim()
    if (!t) return
    setToken('')
    run(api.settingsTelegramSave(t), 'Token geprüft und gespeichert — sofort aktiv.')
  }

  const clear = () => {
    if (!window.confirm('Telegram-Token vom Server entfernen? Benachrichtigungen stoppen dann.')) return
    run(api.settingsTelegramClear(), 'Token entfernt.')
  }

  return (
    <section className="settings-card">
      <h2 className="settings-h">Telegram (Swisslos-Benachrichtigung)</h2>
      <p className="muted" style={{ marginTop: 0 }}>
        In Telegram <strong>@BotFather</strong> öffnen → <code>/newbot</code> → Namen wählen → den Token hier einfügen.
        Er wird geprüft und nur auf dem Server gespeichert (<code>.env</code>, nicht in Git).
      </p>

      {error ? <p className="error">{error}</p> : null}
      {msg ? <p className="muted">{msg}</p> : null}

      <div className="settings-status">
        <span className={`pill ${status?.bot ? 'pill-live' : 'pill-muted'}`}>
          {status?.bot ? `Bot @${status.bot} aktiv` : status?.configured ? 'Token hinterlegt' : 'Kein Bot'}
        </span>
        {status?.token_masked ? <code className="settings-masked">{status.token_masked}</code> : null}
        {status?.error ? <span className="error">{status.error}</span> : null}
      </div>

      <label className="strat-field">
        <span>Bot-Token</span>
        <input
          type="password"
          autoComplete="off"
          placeholder={status?.configured ? 'Neuen Token einfügen (ersetzt den alten)' : '123456789:ABC… hier einfügen'}
          value={token}
          onChange={(e) => setToken(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && save()}
        />
      </label>

      <div className="settings-actions">
        <button type="button" className="nav-btn" onClick={save} disabled={busy || !token.trim()}>
          {busy ? 'Prüfe…' : 'Speichern'}
        </button>
        <button type="button" className="nav-btn nav-btn--muted" onClick={clear} disabled={busy || !status?.configured}>
          Token löschen
        </button>
      </div>

      <p className="muted">
        Danach unter <strong>Verifikation → Pro Strategie</strong> Telegram verbinden und bei den gewünschten Strategien
        die Glocke 🔔 einschalten.
      </p>
    </section>
  )
}
