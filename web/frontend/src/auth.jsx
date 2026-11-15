import { createContext, useCallback, useContext, useEffect, useState } from 'react'
import { api } from './api'

const AuthContext = createContext({ user: null, isAdmin: false, logout: () => {}, setUser: () => {} })

export function useAuth() {
  return useContext(AuthContext)
}

export function AuthProvider({ children }) {
  const [state, setState] = useState({ loading: true, user: null, needsAdmin: false })

  const refresh = useCallback(() => {
    api
      .me()
      .then((d) => setState({ loading: false, user: d.user, needsAdmin: d.needs_admin }))
      .catch(() => setState((s) => ({ ...s, loading: false, user: null })))
  }, [])

  useEffect(() => {
    refresh()
    const onExpired = () => setState((s) => ({ ...s, user: null }))
    window.addEventListener('fs-auth-expired', onExpired)
    return () => window.removeEventListener('fs-auth-expired', onExpired)
  }, [refresh])

  const logout = () => api.logout().finally(() => setState((s) => ({ ...s, user: null })))
  const setUser = (user) => setState((s) => ({ ...s, user }))

  if (state.loading) return <div className="auth-screen muted">Laden…</div>
  if (!state.user) return <LoginScreen needsAdmin={state.needsAdmin} onDone={setUser} />
  return (
    <AuthContext.Provider value={{ user: state.user, isAdmin: state.user.role === 'admin', logout, setUser }}>
      {children}
    </AuthContext.Provider>
  )
}

function LoginScreen({ needsAdmin, onDone }) {
  const params = new URLSearchParams(window.location.search)
  const [mode, setMode] = useState(params.get('invite') ? 'register' : 'login')
  const [form, setForm] = useState({ username: '', password: '', password2: '', invite: params.get('invite') || '' })
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const set = (k, v) => setForm((f) => ({ ...f, [k]: v }))

  const submit = (e) => {
    e.preventDefault()
    setError('')
    if (mode === 'register' && form.password !== form.password2) {
      setError('Die beiden Passwörter stimmen nicht überein.')
      return
    }
    setBusy(true)
    const req =
      mode === 'login'
        ? api.login(form.username, form.password)
        : api.register(form.invite, form.username, form.password)
    req
      .then((d) => {
        // Einladungscode nicht in der Adresszeile stehen lassen
        if (params.get('invite')) window.history.replaceState(null, '', window.location.pathname)
        onDone(d.user)
      })
      .catch((err) => setError(err.message))
      .finally(() => setBusy(false))
  }

  return (
    <div className="auth-screen">
      <form className="auth-card" onSubmit={submit}>
        <div className="brand">
          Flashscore <span>Analytics</span>
        </div>
        <div className="ml-seg">
          <button
            type="button"
            className={`nav-btn ${mode === 'login' ? '' : 'nav-btn--muted'}`}
            onClick={() => setMode('login')}
          >
            Anmelden
          </button>
          <button
            type="button"
            className={`nav-btn ${mode === 'register' ? '' : 'nav-btn--muted'}`}
            onClick={() => setMode('register')}
          >
            Konto erstellen
          </button>
        </div>
        {needsAdmin ? (
          <p className="muted">
            Noch kein Admin-Konto. Auf dem Server anlegen:{' '}
            <code>python -m services.accounts_cli create-admin NAME</code>
          </p>
        ) : null}
        {mode === 'register' ? (
          <label className="strat-field">
            Einladungscode
            <input
              value={form.invite}
              onChange={(e) => set('invite', e.target.value)}
              placeholder="XXXX-XXXX-XXXX"
              autoComplete="off"
              required
            />
          </label>
        ) : null}
        <label className="strat-field">
          Name
          <input
            value={form.username}
            onChange={(e) => set('username', e.target.value)}
            autoComplete="username"
            autoCapitalize="none"
            required
          />
        </label>
        <label className="strat-field">
          Passwort
          <input
            type="password"
            value={form.password}
            onChange={(e) => set('password', e.target.value)}
            autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
            required
          />
        </label>
        {mode === 'register' ? (
          <>
            <label className="strat-field">
              Passwort wiederholen
              <input
                type="password"
                value={form.password2}
                onChange={(e) => set('password2', e.target.value)}
                autoComplete="new-password"
                required
              />
            </label>
            <p className="muted">Mindestens 10 Zeichen. Ein Satz aus mehreren Wörtern ist sicher und gut zu merken.</p>
          </>
        ) : null}
        {error ? <div className="error-banner">{error}</div> : null}
        <button type="submit" className="nav-btn ml-start" disabled={busy}>
          {busy ? '…' : mode === 'login' ? 'Anmelden' : 'Konto erstellen'}
        </button>
        {mode === 'register' ? (
          <p className="muted">Ein Konto gibt es nur mit Einladungscode vom Betreiber.</p>
        ) : null}
      </form>
    </div>
  )
}

export function AccountMenu() {
  const { user, logout } = useAuth()
  const [open, setOpen] = useState(false)
  const [pw, setPw] = useState({ old: '', new: '', new2: '' })
  const [msg, setMsg] = useState('')

  const change = (e) => {
    e.preventDefault()
    if (pw.new !== pw.new2) {
      setMsg('Die neuen Passwörter stimmen nicht überein.')
      return
    }
    api
      .changePassword(pw.old, pw.new)
      .then(() => {
        setMsg('Passwort geändert.')
        setPw({ old: '', new: '', new2: '' })
      })
      .catch((err) => setMsg(err.message))
  }

  return (
    <div className="account">
      <button type="button" className="nav-btn nav-btn--muted account-btn" onClick={() => setOpen((o) => !o)}>
        {user.username}
        {user.role === 'admin' ? ' · Admin' : ''}
      </button>
      {open ? (
        <div className="account-pop strat-card">
          <form onSubmit={change}>
            <h3>Passwort ändern</h3>
            <input
              type="password"
              placeholder="Bisheriges Passwort"
              autoComplete="current-password"
              value={pw.old}
              onChange={(e) => setPw({ ...pw, old: e.target.value })}
            />
            <input
              type="password"
              placeholder="Neues Passwort (mind. 10 Zeichen)"
              autoComplete="new-password"
              value={pw.new}
              onChange={(e) => setPw({ ...pw, new: e.target.value })}
            />
            <input
              type="password"
              placeholder="Neues Passwort wiederholen"
              autoComplete="new-password"
              value={pw.new2}
              onChange={(e) => setPw({ ...pw, new2: e.target.value })}
            />
            {msg ? <p className="muted">{msg}</p> : null}
            <button type="submit" className="nav-btn">
              Ändern
            </button>
          </form>
          <button type="button" className="nav-btn nav-btn--muted account-logout" onClick={logout}>
            Abmelden
          </button>
        </div>
      ) : null}
    </div>
  )
}
