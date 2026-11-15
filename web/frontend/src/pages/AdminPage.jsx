import { useCallback, useEffect, useState } from 'react'
import { api } from '../api'
import { useAuth } from '../auth'

const when = (s) => (s ? new Date(s).toLocaleString('de-CH', { dateStyle: 'short', timeStyle: 'short' }) : '—')

export default function AdminPage() {
  const { user: me } = useAuth()
  const [users, setUsers] = useState([])
  const [invites, setInvites] = useState([])
  const [note, setNote] = useState('')
  const [fresh, setFresh] = useState(null)
  const [error, setError] = useState('')
  const [copied, setCopied] = useState(false)

  const load = useCallback(() => {
    Promise.all([api.adminUsers(), api.adminInvites()])
      .then(([u, i]) => {
        setUsers(u.users)
        setInvites(i.invites)
        setError('')
      })
      .catch((e) => setError(e.message))
  }, [])
  useEffect(load, [load])

  const create = () => {
    api
      .adminInviteCreate(note)
      .then((r) => {
        setFresh(r)
        setNote('')
        setCopied(false)
        load()
      })
      .catch((e) => setError(e.message))
  }
  const link = fresh ? `${window.location.origin}/?invite=${fresh.code}` : ''
  const copy = () =>
    navigator.clipboard
      ?.writeText(link)
      .then(() => setCopied(true))
      .catch(() => {})

  const toggle = (u) =>
    api
      .adminSetDisabled(u.id, !u.disabled)
      .then(load)
      .catch((e) => setError(e.message))
  const revoke = (id) =>
    api
      .adminInviteRevoke(id)
      .then(load)
      .catch((e) => setError(e.message))

  return (
    <div className="ml-page">
      <div className="toolbar">
        <div>
          <h2>Konten</h2>
          <p className="page-sub">Wer Zugang hat, und Einladungen für neue Konten.</p>
        </div>
      </div>
      {error ? <div className="error-banner">{error}</div> : null}

      <section className="strat-card">
        <h3>Neue Einladung</h3>
        <p className="muted">
          Ein Code gilt 7 Tage und für genau ein Konto. Er wird nur jetzt angezeigt — schick den Link direkt der Person.
        </p>
        <div className="admin-row">
          <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Für wen? (nur für dich)" />
          <button type="button" className="nav-btn" onClick={create}>
            Einladung erstellen
          </button>
        </div>
        {fresh ? (
          <div className="admin-fresh">
            <div>
              Code: <b>{fresh.code}</b>
            </div>
            <div className="admin-link">
              <code>{link}</code>
              <button type="button" className="nav-btn nav-btn--muted" onClick={copy}>
                {copied ? 'Kopiert' : 'Link kopieren'}
              </button>
            </div>
          </div>
        ) : null}
      </section>

      <section className="stat-section">
        <h2>Konten</h2>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Name</th>
                <th>Rolle</th>
                <th>Erstellt</th>
                <th>Zuletzt angemeldet</th>
                <th className="num">Strategien</th>
                <th>Status</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {users.map((u) => (
                <tr key={u.id}>
                  <td>{u.username}</td>
                  <td>{u.role === 'admin' ? 'Admin' : 'Bekannte/r'}</td>
                  <td className="muted">{when(u.created_at)}</td>
                  <td className="muted">{when(u.last_login)}</td>
                  <td className="num">{u.strategies}</td>
                  <td>
                    <span className={`dq-chip ${u.disabled ? 'dq-warn' : 'dq-ok'}`}>{u.disabled ? 'gesperrt' : 'aktiv'}</span>
                  </td>
                  <td>
                    {u.role !== 'admin' && u.id !== me.id ? (
                      <button type="button" className="nav-btn nav-btn--muted" onClick={() => toggle(u)}>
                        {u.disabled ? 'Entsperren' : 'Sperren'}
                      </button>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="muted ml-legend">Gesperrte Konten werden sofort abgemeldet; ihre Strategien bleiben erhalten.</p>
      </section>

      <section className="stat-section">
        <h2>Einladungen</h2>
        {invites.length ? (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Code endet auf</th>
                  <th>Für</th>
                  <th>Erstellt</th>
                  <th>Gültig bis</th>
                  <th>Status</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {invites.map((i) => (
                  <tr key={i.id}>
                    <td>…{i.hint}</td>
                    <td>{i.note || '—'}</td>
                    <td className="muted">{when(i.created_at)}</td>
                    <td className="muted">{when(i.expires_at)}</td>
                    <td>
                      {i.status}
                      {i.used_by ? ` von ${i.used_by}` : ''}
                    </td>
                    <td>
                      {i.status === 'offen' ? (
                        <button type="button" className="nav-btn nav-btn--muted" onClick={() => revoke(i.id)}>
                          Zurückziehen
                        </button>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="muted">Noch keine Einladungen.</p>
        )}
      </section>
    </div>
  )
}
