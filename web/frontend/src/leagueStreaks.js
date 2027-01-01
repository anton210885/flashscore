/** Serien in Folge über bzw. unter einer Torlinie. Spiele ältestes zuerst; Serien laufen nicht über Saisongrenzen. */

const isOver = (g, line) => g.home_score + g.away_score > line

/** Alle Serien einer Saison: [{over, n, from, to}] in zeitlicher Folge; die letzte ist die aktuelle. */
export function runsOf(games, line) {
  const runs = []
  for (const g of games) {
    const over = isOver(g, line)
    const last = runs.at(-1)
    if (last && last.over === over) {
      last.n += 1
      last.to = g.date
    } else runs.push({ over, n: 1, from: g.date, to: g.date })
  }
  return runs
}

function median(values) {
  if (!values.length) return null
  const v = [...values].sort((a, b) => a - b)
  const mid = Math.floor(v.length / 2)
  return v.length % 2 ? v[mid] : (v[mid - 1] + v[mid]) / 2
}

export const MAX_LEN = 6 // letzte Spalte der Verteilung = 6 und mehr

/** Kennzahlen der Over- (over = true) oder Under-Serien über mehrere Saisons. Median erst ab 2 Spielen in Folge. */
export function streakStats(seasons, line, over) {
  const bySeason = seasons.map((s) => ({ year: s.year, runs: runsOf(s.games, line) }))
  const runs = bySeason.flatMap((s) => s.runs.filter((r) => r.over === over).map((r) => ({ ...r, year: s.year })))
  const now = bySeason.at(-1)?.runs.at(-1)
  const counts = Array(MAX_LEN).fill(0)
  for (const r of runs) counts[Math.min(r.n, MAX_LEN) - 1] += 1
  return {
    current: now?.over === over ? now.n : 0,
    longest: runs.reduce((best, r) => (!best || r.n > best.n ? r : best), null),
    median: median(runs.filter((r) => r.n >= 2).map((r) => r.n)),
    counts,
  }
}
