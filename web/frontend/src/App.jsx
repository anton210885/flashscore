import { useEffect, useState } from 'react'
import { NavLink, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { api } from './api'
import LeaguesPage from './pages/LeaguesPage'
import SstatsParamsPage from './pages/SstatsParamsPage'
import GamesPage from './pages/GamesPage'
import StatsPage from './pages/StatsPage'
import StrategyPage from './pages/StrategyPage'
import AutoStrategyPage from './pages/AutoStrategyPage'
import FeaturesPage from './pages/FeaturesPage'
import SettingsPage from './pages/SettingsPage'
import VerificationPage from './pages/VerificationPage'
import SeriesPage from './pages/SeriesPage'
import ChangelogPage from './pages/ChangelogPage'
import { APP_VERSION } from './changelog'
import AssistantPage from './pages/AssistantPage'
import MLPage from './pages/MLPage'
import SwisslosApp from './pages/SwisslosApp'
import BahigoApp from './pages/BahigoApp'
import AdminPage from './pages/AdminPage'
import { AccountMenu, useAuth } from './auth'
import './App.css'

export default function App() {
  const { pathname } = useLocation()
  const [health, setHealth] = useState(null)
  const { isAdmin } = useAuth()

  useEffect(() => {
    api
      .health()
      .then((h) => setHealth(h))
      .catch(() => setHealth(false))
  }, [])

  // Eigene Handy-App ohne Kopfleiste (eigenes Symbol auf dem Home-Bildschirm)
  if (pathname.startsWith('/sl')) return <SwisslosApp />
  if (pathname.startsWith('/bh')) return <BahigoApp />

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          Flashscore <span>Analytics</span>
        </div>
        <nav className="nav">
          <NavLink to="/ligen">Ligen</NavLink>
          <NavLink to="/games">Spiele</NavLink>
          <NavLink to="/strategy">Strategie</NavLink>
          <NavLink to="/auto-strategy">Auto-Strategie</NavLink>
          <NavLink to="/verification">Verifikation</NavLink>
          <NavLink to="/serien">Serien</NavLink>
          <NavLink to="/assistant">Wett-Assistent</NavLink>
          <NavLink to="/ml">Machine Learning</NavLink>
          <NavLink to="/features">Features</NavLink>
          <NavLink to="/stats">DB Statistik</NavLink>
          {isAdmin ? <NavLink to="/sstats">SStats Params</NavLink> : null}
          {isAdmin ? <NavLink to="/admin">Konten</NavLink> : null}
          {isAdmin ? <NavLink to="/settings">Einstellungen</NavLink> : null}
          <NavLink to="/changelog">Änderungen</NavLink>
        </nav>
        <div className={`status ${health ? 'ok' : ''}`}>
          {health === null ? 'API…' : health ? 'API online' : 'API offline – Backend starten'}
          <NavLink
            to="/changelog"
            className="app-version"
            title={`Änderungen anzeigen · Build ${health?.version || '—'} · Stand ${health?.commit_date || '—'}`}
          >
            {' · '}v{APP_VERSION}
          </NavLink>
        </div>
        <AccountMenu />
      </header>

      <Routes>
        <Route path="/" element={<Navigate to="/ligen/meisterschaften" replace />} />
        <Route path="/ligen/*" element={<LeaguesPage />} />
        <Route path="/games" element={<GamesPage />} />
        <Route path="/strategy" element={<StrategyPage />} />
        <Route path="/auto-strategy" element={<AutoStrategyPage />} />
        <Route path="/verification" element={<VerificationPage />} />
        <Route path="/serien" element={<SeriesPage />} />
        <Route path="/assistant" element={<AssistantPage />} />
        <Route path="/ml" element={<MLPage />} />
        <Route path="/past" element={<Navigate to="/strategy" replace />} />
        <Route path="/features" element={<FeaturesPage />} />
        <Route path="/changelog" element={<ChangelogPage />} />
        <Route path="/stats" element={<StatsPage />} />
        <Route path="/european" element={<Navigate to="/ligen/european" replace />} />
        <Route path="/sstats" element={isAdmin ? <SstatsParamsPage /> : <Navigate to="/" replace />} />
        <Route path="/admin" element={isAdmin ? <AdminPage /> : <Navigate to="/" replace />} />
        <Route path="/settings" element={isAdmin ? <SettingsPage /> : <Navigate to="/" replace />} />
      </Routes>
    </div>
  )
}
