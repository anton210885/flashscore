/** Anzeige-Namen der Metriken. Interne Schlüssel (z. B. xg_form2_home) bleiben unverändert,
 * damit gespeicherte Strategien weiter funktionieren. Gleiches Schema im Backend:
 * services/strategy_service.py → METRIC_DISPLAY_NAMES.
 *
 * Home/Away = Heimteam bzw. Gast dieses Spiels; Klammer = Datenbasis.
 */
export const METRIC_NAMES = {
  // Glicko-Rating
  rating_home: 'Rating Home',
  rating_away: 'Rating Away',
  rating_avg: 'Rating Ø (Home + Away) ÷ 2',
  rating_sum: 'Rating Home + Away',
  rating_diff: 'Rating Home − Away',
  glicko_diff: 'Rating Home − Away',
  rating_ratio: 'Rating Home ÷ Away',
  glicko_rating: 'Rating Ø (Home + Away) ÷ 2',
  // xG Glicko (Vorhersage sstats)
  xg_glicko_home: 'xG Glicko Home',
  xg_glicko_away: 'xG Glicko Away',
  xg_home_glicko: 'xG Glicko Home',
  xg_away_glicko: 'xG Glicko Away',
  xg_glicko_sum: 'xG Glicko Home + Away',
  glicko_xg: 'xG Glicko Home + Away',
  xg_glicko_diff: 'xG Glicko Home − Away',
  xg_glicko_ratio: 'xG Glicko Home ÷ Away',
  // xG Saison (eigene Vorhersage: Ø xG + Gegner Ø xGA, alle Saisonspiele) — früher „Form2“
  xg_form2_home: 'xG Saison Home',
  xg_form2_away: 'xG Saison Away',
  xg_form2_sum: 'xG Saison Home + Away',
  xg_form2_diff: 'xG Saison Home − Away',
  xg_form2_ratio: 'xG Saison Home ÷ Away',
  // xG Venue (wie Saison, aber Home nur Heimspiele, Away nur Auswärtsspiele)
  hometeam_pred_xg: 'xG Venue Home',
  awayteam_pred_xg: 'xG Venue Away',
  // Saison-Durchschnitte (alle Spiele)
  form2_avg_xg_home: 'Ø xG Home (Saison)',
  form2_avg_xg_away: 'Ø xG Away (Saison)',
  form2_avg_xga_home: 'Ø xGA Home (Saison)',
  form2_avg_xga_away: 'Ø xGA Away (Saison)',
  form2_avg_gf_home: 'Ø Tore Home (Saison)',
  form2_avg_gf_away: 'Ø Tore Away (Saison)',
  form2_avg_ga_home: 'Ø Gegentore Home (Saison)',
  form2_avg_ga_away: 'Ø Gegentore Away (Saison)',
  // Durchschnitte nach Spielort
  hometeam_home_xg: 'Ø xG Home (Heimspiele)',
  hometeam_home_xga: 'Ø xGA Home (Heimspiele)',
  hometeam_home_gf: 'Ø Tore Home (Heimspiele)',
  hometeam_home_ga: 'Ø Gegentore Home (Heimspiele)',
  hometeam_away_xg: 'Ø xG Home (Auswärtsspiele)',
  hometeam_away_xga: 'Ø xGA Home (Auswärtsspiele)',
  hometeam_away_gf: 'Ø Tore Home (Auswärtsspiele)',
  hometeam_away_ga: 'Ø Gegentore Home (Auswärtsspiele)',
  awayteam_home_xg: 'Ø xG Away (Heimspiele)',
  awayteam_home_xga: 'Ø xGA Away (Heimspiele)',
  awayteam_home_gf: 'Ø Tore Away (Heimspiele)',
  awayteam_home_ga: 'Ø Gegentore Away (Heimspiele)',
  awayteam_away_xg: 'Ø xG Away (Auswärtsspiele)',
  awayteam_away_xga: 'Ø xGA Away (Auswärtsspiele)',
  awayteam_away_gf: 'Ø Tore Away (Auswärtsspiele)',
  awayteam_away_ga: 'Ø Gegentore Away (Auswärtsspiele)',
  // tatsächlich erzieltes xG (nach dem Spiel)
  xg_match_home: 'xG Match Home',
  xg_match_away: 'xG Match Away',
  xg_match_sum: 'xG Match Home + Away',
  xg_match_diff: 'xG Match Home − Away',
  xg_match_ratio: 'xG Match Home ÷ Away',
  // Glicko-Details
  rd_home: 'Rating-Unsicherheit (RD) Home',
  rd_away: 'Rating-Unsicherheit (RD) Away',
  vol_home: 'Rating-Volatilität Home',
  vol_away: 'Rating-Volatilität Away',
  // Power = Ø xG ÷ Ø xGA, Tempo = Ø xG + Ø xGA (Saison bzw. nur Heim-/Auswärtsspiele)
  power_home: 'Power Home (Saison) xG ÷ xGA',
  power_away: 'Power Away (Saison) xG ÷ xGA',
  power_diff: 'Power Home − Away (Saison)',
  tempo_home: 'Tempo Home (Saison) xG + xGA',
  tempo_away: 'Tempo Away (Saison) xG + xGA',
  tempo_sum: 'Tempo Home + Away (Saison)',
  power_home_venue: 'Power Home (Heimspiele) xG ÷ xGA',
  power_away_venue: 'Power Away (Auswärtsspiele) xG ÷ xGA',
  power_diff_venue: 'Power Home − Away (Venue)',
  tempo_home_venue: 'Tempo Home (Heimspiele) xG + xGA',
  tempo_away_venue: 'Tempo Away (Auswärtsspiele) xG + xGA',
  xg_ratio: 'xG Home ÷ xG Away (Saison)',
  xga_ratio: 'xGA Home ÷ xGA Away (Saison)',
  xg_ratio_venue: 'xG Home ÷ xG Away (Venue)',
  xga_ratio_venue: 'xGA Home ÷ xGA Away (Venue)',
  tempo_sum_venue: 'Tempo Home + Away (Venue)',
  // Zusatz-Parameter (aus Spielen vor dem Spiel, gleiche Liga + Saison)
  sot_tempo: 'SoT-Tempo (Torschüsse aufs Tor beider Teams)',
  xg_per_goal_home: 'xG pro Tor Home',
  xg_per_goal_away: 'xG pro Tor Away',
  xg_per_goal_sum: 'xG pro Tor Home + Away',
  finishing_home: 'Finishing-Glück Home (Tore − xG)',
  finishing_away: 'Finishing-Glück Away (Tore − xG)',
  finishing_sum: 'Finishing-Glück Home + Away',
  finishing_diff: 'Finishing-Glück Home − Away',
  defluck_home: 'Abwehr-Glück Home (Gegentore − xGA)',
  defluck_away: 'Abwehr-Glück Away (Gegentore − xGA)',
  defluck_sum: 'Abwehr-Glück Home + Away',
  trend5_home: 'Trend letzte 5 Home (xG − xGA vs. Saison)',
  trend5_away: 'Trend letzte 5 Away (xG − xGA vs. Saison)',
  trend5_diff: 'Trend letzte 5 Home − Away',
  rest_home: 'Ruhetage Home',
  rest_away: 'Ruhetage Away',
  rest_diff: 'Ruhetage Home − Away',
  team_over_rate: 'Over-2,5-Anteil der Teams (Saison)',
  team_draw_rate: 'Remis-Anteil der Teams (Saison)',
  // Wetter beim Anpfiff (Stadion des Heimteams; vergangen gemessen, bevorstehend Vorhersage)
  wx_temp: 'Wetter: Temperatur (°C)',
  wx_wind: 'Wetter: Wind (km/h)',
  wx_gust: 'Wetter: Böen (km/h)',
  wx_rain: 'Wetter: Regen während Spiel (mm)',
  wx_rain24: 'Wetter: Regen 24 h vorher (mm)',
  wx_rhum: 'Wetter: Luftfeuchtigkeit (%)',
}

/** Zusatz-Parameter als Auswahl-Einträge (Vergleich, Percentile, Grafik) */
export const TEAM_FEATURE_KEYS = [
  'sot_tempo',
  'xg_per_goal_home', 'xg_per_goal_away', 'xg_per_goal_sum',
  'finishing_home', 'finishing_away', 'finishing_sum', 'finishing_diff',
  'defluck_home', 'defluck_away', 'defluck_sum',
  'trend5_home', 'trend5_away', 'trend5_diff',
  'rest_home', 'rest_away', 'rest_diff',
  'team_over_rate', 'team_draw_rate',
  'wx_temp', 'wx_wind', 'wx_gust', 'wx_rain', 'wx_rain24', 'wx_rhum',
]

export function metricName(key, fallback) {
  return METRIC_NAMES[key] || fallback || key
}

/** Listen-Einträge { value, label } mit den Anzeige-Namen versehen. */
export function withMetricNames(list) {
  return list.map((a) => ({ ...a, label: metricName(a.value, a.label) }))
}
