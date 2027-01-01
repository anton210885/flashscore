/** Gleicher Kalender-Zeitraum in jeder Saison einer Liga. Tage sind ISO-Texte „2026-12-31“. */

const isoDay = (d) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`

export function addDays(day, delta) {
  const d = new Date(`${day}T12:00:00`)
  d.setDate(d.getDate() + delta)
  return isoDay(d)
}

export const todayIso = () => isoDay(new Date())

// Der 29.02. wird in Nicht-Schaltjahren zu „02-29“: als Text liegt er richtig zwischen 28.02. und 01.03.
const shiftYears = (day, k) => `${Number(day.slice(0, 4)) - k}${day.slice(4)}`

/** Gleiche Tage im neuesten Jahr, das schon begonnen hat: so fehlt auch bei einem alten Datum keine Saison */
export function latestPeriod(from, to, today) {
  let [a, b] = [from, to]
  while (shiftYears(a, -1) <= today) [a, b] = [shiftYears(a, -1), shiftYears(b, -1)]
  return [a, b]
}

export function periodStats(games) {
  const n = games.length
  const share = (line) => (n ? (games.filter((g) => g.home_score + g.away_score > line).length / n) * 100 : null)
  return {
    n,
    goals: n ? games.reduce((sum, g) => sum + g.home_score + g.away_score, 0) / n : null,
    o25: share(2.5),
    o35: share(3.5),
    o45: share(4.5),
  }
}

/**
 * seasons: [{year, games}] ältestes zuerst. Ergebnis ebenso: [{year, from, to, current, games, ...Kennzahlen}].
 * from = null: ab dem ersten Spiel der jeweiligen Saison.
 * Mit from zählt allein das Datum, damit ein Zeitraum auch kurz vor oder nach dem Saisonwechsel stimmt.
 */
export function comparePeriods(seasons, from, to) {
  const list = seasons.filter((s) => s.games.length)
  if (!list.length || !to) return []
  const latest = list.at(-1).year
  const all = list.flatMap((s) => s.games.map((g) => ({ ...g, year: s.year, day: g.date.slice(0, 10) })))
  const rows = []
  if (from == null) {
    for (const s of list) {
      const end = shiftYears(to, latest - s.year)
      const games = all.filter((g) => g.year === s.year && g.day <= end)
      rows.push({ year: s.year, from: s.games[0].date.slice(0, 10), to: end, current: s.year === latest, games })
    }
  } else {
    const first = all.reduce((min, g) => (g.day < min ? g.day : min), all[0].day)
    for (let k = 0; shiftYears(to, k) >= first; k += 1) {
      const a = shiftYears(from, k)
      const b = shiftYears(to, k)
      const games = all.filter((g) => g.day >= a && g.day <= b)
      rows.unshift({ year: games.at(-1)?.year ?? latest - k, from: a, to: b, current: k === 0, games })
    }
  }
  return rows.filter((r) => r.games.length || r.current).map((r) => ({ ...r, ...periodStats(r.games) }))
}
