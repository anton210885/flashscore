import { useMemo, useState } from 'react'

function fmtDiff(v) {
  if (v == null || Number.isNaN(v)) return 'N/A'
  const n = Number(v)
  const cls = n > 0 ? 'diff-pos' : n < 0 ? 'diff-neg' : ''
  const arrow = n > 0 ? '▲' : n < 0 ? '▼' : '·'
  return <span className={cls}>{arrow}{n > 0 ? '+' : ''}{n.toFixed(1)}%</span>
}

function streakCell(v) {
  const n = Number(v) || 0
  if (!n) return <span className="badge empty">0</span>
  // Under-Serie (aktuell): je länger, desto auffälliger
  const cls = n >= 5 ? 'diff-neg' : n >= 3 ? 'diff-pos' : ''
  return <span className={cls}>{n}</span>
}

/** Aktuelle Over-Serie: ab 3 Spielen in Folge grün */
function overStreakCell(v) {
  const n = Number(v) || 0
  if (!n) return <span className="badge empty">0</span>
  return <span className={n >= 3 ? 'diff-pos' : ''}>{n}</span>
}

/** Längste bzw. Median-Serie; rot, wenn die aktuelle Under-Serie sie erreicht */
function streakRefCell(v, current, title) {
  if (v == null) return <span className="badge empty">—</span>
  const reached = v > 0 && Math.abs(Number(current) || 0) >= v
  return (
    <span className={reached ? 'diff-neg' : ''} title={title}>
      {String(v).replace('.', ',')}
    </span>
  )
}

function progCell(row, m) {
  const p = row[`prog${m}`]
  if (p == null) return <span className="badge empty">—</span>
  const tip = [
    `Prognose Over ${label(m)}: ${p.toFixed(1)} %`,
    `90-%-Bereich: ${row[`prog${m}_lo`]} – ${row[`prog${m}_hi`]} %`,
    `Quote-Teil (Saison + Vorjahre gewichtet): ${row[`prog${m}_emp`] ?? '—'} %`,
    `Modell-Teil (λ ${row.fc_lambda ?? '—'} Tore${row.fc_xg ? ', mit xG' : ''}, ${
      row.fc_disp > 1.05 ? `Streuung ${row.fc_disp} → neg. Binomial` : 'Poisson'
    }): ${row[`prog${m}_mod`] ?? '—'} %`,
    `Spiele aktuelle Saison: ${row.fc_n ?? 0}`,
  ].join('\n')
  return (
    <span title={tip}>
      <strong>{p.toFixed(1)}%</strong>
      <span className="prog-range">
        {' '}
        {Math.round(row[`prog${m}_lo`])}–{Math.round(row[`prog${m}_hi`])}
      </span>
    </span>
  )
}

function n2(v) {
  return v == null ? <span className="badge empty">—</span> : Number(v).toFixed(2)
}

function xgTitle(row) {
  const parts = []
  if (row.xg_cov != null) parts.push(`xG-Abdeckung ${String(row.xg_cov).replace('.', ',')} %`)
  if (row.xg_n != null) parts.push(`${row.xg_n} Spiele mit xG${row.xg_n < 10 ? ' (zu wenige, ab 10)' : ''}`)
  if (row.xg_pending > 0) parts.push(`${row.xg_pending} neue Spiele warten noch auf xG (nicht mitgerechnet)`)
  if (row.xg_class === 'partial') parts.push('Liga hat nur teilweise xG — Werte mit Vorsicht')
  return parts.join(' · ')
}

function xgDiffCell(row) {
  if (row.xg_bad)
    return (
      <span className="badge empty" title="xG-Daten dieser Liga unplausibel (Ø xG pro Spiel ausserhalb 1,4–4,5) — nicht gerechnet">
        ?
      </span>
    )
  const d = row.goals_minus_xg
  if (d == null) return <span className="badge empty">—</span>
  const cls = d >= 0.15 ? 'diff-pos' : d <= -0.15 ? 'diff-neg' : ''
  return (
    <span
      className={cls}
      title={`Über ${row.xg_n} Spiele mit xG: ${row.goals_xg_pg} Tore gegen ${row.xg_pg} xG pro Spiel. Positiv = mehr Tore als die Chancen erwarten lassen (Glück, gleicht sich oft aus).`}
    >
      {d > 0 ? '+' : ''}
      {Number(d).toFixed(2)}
    </span>
  )
}

export default function LeagueTable({
  leagues,
  years,
  metric,
  selectedId,
  onSelect,
  onlyToday,
}) {
  const [sortKey, setSortKey] = useState('today')
  const [sortDir, setSortDir] = useState('desc')
  const [q, setQ] = useState('')
  const [xgMode, setXgMode] = useState(() => localStorage.getItem('fs-league-xg') || 'full')
  function changeXgMode(v) {
    setXgMode(v)
    localStorage.setItem('fs-league-xg', v)
  }

  const prefix = metric === '35' ? 'over35' : metric === '45' ? 'over45' : 'over25'
  const streakKey = metric === '35' ? 'streak35_2026' : metric === '45' ? 'streak45_2026' : 'streak25_2026'
  const overStreakKey = `over_streak${metric === '35' ? '35' : metric === '45' ? '45' : '25'}_2026`
  const avgKey = metric === '35' ? 'avg_over35' : metric === '45' ? 'avg_over45' : 'avg_over25'
  const diffKey = metric === '35' ? 'diff_over35' : metric === '45' ? 'diff_over45' : 'diff_over25'
  const m = metric === '35' ? '35' : metric === '45' ? '45' : '25'
  const yearsRev = [...(years || [])].reverse()

  const filtered = useMemo(() => {
    let rows = leagues || []
    const query = q.trim().toLowerCase()
    if (query) {
      rows = rows.filter(
        (r) =>
          String(r.name || '').toLowerCase().includes(query) ||
          String(r.country || '').toLowerCase().includes(query) ||
          String(r.id).includes(query) ||
          String(r.source_id || '').includes(query),
      )
    }
    if (onlyToday) rows = rows.filter((r) => (r.today || 0) > 0)
    if (xgMode === 'full') rows = rows.filter((r) => r.xg_class === 'full')
    else if (xgMode === 'some') rows = rows.filter((r) => r.xg_class === 'full' || r.xg_class === 'partial')

    const dir = sortDir === 'asc' ? 1 : -1
    rows = [...rows].sort((a, b) => {
      let av = a[sortKey]
      let bv = b[sortKey]
      if (sortKey.startsWith('over') || sortKey.startsWith('avg') || sortKey.startsWith('last')) {
        av = parseFloat(String(av || '0').replace('%', '')) || 0
        bv = parseFloat(String(bv || '0').replace('%', '')) || 0
      } else {
        av = typeof av === 'number' ? av : parseFloat(av) || 0
        bv = typeof bv === 'number' ? bv : parseFloat(bv) || 0
      }
      if (av < bv) return -1 * dir
      if (av > bv) return 1 * dir
      return 0
    })
    return rows
  }, [leagues, q, onlyToday, xgMode, sortKey, sortDir])

  function toggleSort(key) {
    if (sortKey === key) setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'))
    else {
      setSortKey(key)
      setSortDir(key === 'name' || key === 'country' ? 'asc' : 'desc')
    }
  }

  return (
    <>
      <div className="toolbar">
        <input
          placeholder="Suche Land / Liga / ID…"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
        <label
          title={`„Immer xG“ = mindestens 90 % der beendeten Spiele (älter als 3 Tage) haben xG. Neue Spiele ohne xG zählen als „ausstehend“, nicht als fehlend.`}
          style={{ display: 'flex', alignItems: 'center', gap: '0.35rem', fontSize: '0.85rem' }}
        >
          xG
          <select value={xgMode} onChange={(e) => changeXgMode(e.target.value)} style={{ width: 'auto' }}>
            <option value="full">Nur Ligen mit immer xG</option>
            <option value="some">Mit xG (auch teilweise)</option>
            <option value="all">Alle Ligen</option>
          </select>
        </label>
        <span style={{ color: 'var(--muted)', fontSize: '0.85rem' }}>
          {filtered.length} Zeilen
        </span>
      </div>

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th onClick={() => toggleSort('country')}>Land</th>
              <th onClick={() => toggleSort('id')}>ID</th>
              <th onClick={() => toggleSort('name')}>Liga</th>
              <th className="num" onClick={() => toggleSort('today')}>Heute</th>
              <th className="num" onClick={() => toggleSort('games_2026')}>Spiele</th>
              <th className="num" onClick={() => toggleSort(streakKey)} title="Aktuelle Under-Serie (Spiele in Folge unter der Linie)">Under-Serie</th>
              <th
                className="num"
                onClick={() => toggleSort(`max_under_streak${m}`)}
                title="Längste Under-Serie über alle angezeigten Saisons. Rot = aktuelle Serie hat sie erreicht."
              >
                U-Max
              </th>
              <th
                className="num"
                onClick={() => toggleSort(`med_under_streak${m}`)}
                title="Median der Under-Serien (nur Serien ab 2 Spielen) über alle angezeigten Saisons. Rot = aktuelle Serie ist mindestens so lang."
              >
                U-Median
              </th>
              <th
                className="num"
                onClick={() => toggleSort(overStreakKey)}
                title="Aktuelle Over-Serie (Spiele in Folge über der Linie)"
              >
                Over-Serie
              </th>
              <th
                className="num"
                onClick={() => toggleSort(`max_over_streak${m}`)}
                title="Längste Over-Serie über alle angezeigten Saisons. Rot = aktuelle Serie hat sie erreicht."
              >
                O-Max
              </th>
              <th
                className="num"
                onClick={() => toggleSort(`med_over_streak${m}`)}
                title="Median der Over-Serien (nur Serien ab 2 Spielen) über alle angezeigten Saisons. Rot = aktuelle Serie ist mindestens so lang."
              >
                O-Median
              </th>
              {yearsRev.map((y) => (
                <th key={y} className="num" onClick={() => toggleSort(`${prefix}_${y}`)}>
                  O{label(metric)} '{String(y).slice(2)}
                </th>
              ))}
              <th className="num" onClick={() => toggleSort(`last10_${prefix}_2026`)}>L10</th>
              <th className="num" onClick={() => toggleSort(avgKey)}>Avg</th>
              <th className="num" onClick={() => toggleSort(diffKey)}>Diff</th>
              <th className="num" onClick={() => toggleSort('goals_pg')} title="Ø Tore pro Spiel, aktuelle Saison">
                Tore/Sp
              </th>
              <th className="num" onClick={() => toggleSort('xg_pg')} title="Ø xG pro Spiel (nur Spiele mit xG)">
                xG/Sp
              </th>
              <th
                className="num"
                onClick={() => toggleSort('goals_minus_xg')}
                title="Tore minus xG pro Spiel (gleiche Spiele). Positiv = Liga trifft über Erwartung"
              >
                Tore−xG
              </th>
              <th
                className="num"
                onClick={() => toggleSort(`prog${m}`)}
                title="Prognose: Saisonquote mit Vorjahren gewichtet + Tor-Modell (xG, Poisson/neg. Binomial), dazu 90-%-Bereich. Maus auf den Wert für Details."
              >
                Prognose
              </th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((row) => {
              const rid = row.id
              const isSel = selectedId === rid
              const isPhase = row.phase && row.phase !== 'all'
              return (
                <tr
                  key={rid}
                  className={`${isSel ? 'selected' : ''} ${row.today ? 'today' : ''}`}
                  onClick={() => onSelect(row)}
                >
                  <td>{row.country}</td>
                  <td className="num">{row.source_id || row.id}</td>
                  <td className={isPhase ? 'phase-indent' : ''}>{row.name}</td>
                  <td className="num">
                    {row.today > 0 ? (
                      <span className="badge today">Ja · {row.today}</span>
                    ) : (
                      <span className="badge empty">—</span>
                    )}
                  </td>
                  <td className="num">{row.games_2026 ?? 0}</td>
                  <td className="num">{streakCell(row[streakKey])}</td>
                  <td className="num">
                    {streakRefCell(
                      row[`max_under_streak${m}`],
                      row[streakKey],
                      `Längste Over-Serie: ${row[`max_over_streak${m}`] ?? '—'}`,
                    )}
                  </td>
                  <td className="num">
                    {streakRefCell(
                      row[`med_under_streak${m}`],
                      row[streakKey],
                      `Median Over-Serie: ${row[`med_over_streak${m}`] ?? '—'}`,
                    )}
                  </td>
                  <td className="num">{overStreakCell(row[overStreakKey])}</td>
                  <td className="num">{streakRefCell(row[`max_over_streak${m}`], row[overStreakKey])}</td>
                  <td className="num">{streakRefCell(row[`med_over_streak${m}`], row[overStreakKey])}</td>
                  {yearsRev.map((y) => (
                    <td key={y} className="num">
                      {row[`${prefix}_${y}`] ?? '0.0%'}
                    </td>
                  ))}
                  <td className="num">{row[`last10_${prefix}_2026`] ?? '0.0%'}</td>
                  <td className="num">{row[avgKey] ?? 'N/A'}</td>
                  <td className="num">{fmtDiff(row[diffKey])}</td>
                  <td className="num">{n2(row.goals_pg)}</td>
                  <td className="num" title={xgTitle(row)}>
                    <span className={row.xg_class === 'partial' ? 'xg-partial' : ''}>{n2(row.xg_pg)}</span>
                    {row.xg_pending > 0 ? <span className="xg-pending"> +{row.xg_pending}</span> : null}
                  </td>
                  <td className="num">{xgDiffCell(row)}</td>
                  <td className="num">{progCell(row, m)}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </>
  )
}

function label(metric) {
  if (metric === '35') return '3.5'
  if (metric === '45') return '4.5'
  return '2.5'
}
