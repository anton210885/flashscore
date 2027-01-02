"""Echtes xG (`expectedGoals` von sstats): Lücken nachladen und Team-Form vor jedem Spiel berechnen.

`games.calculated_xg_*` ist ein Rechenwert des Anbieters, der bei älteren Spielen fast das Ergebnis
wiedergibt (Korrelation mit den Toren über 0.9). Das echte xG steht in
`game_statistics.expected_goals_*`. Beide bleiben erhalten, hier wird nichts überschrieben.

xGA eines Teams = xG seines Gegners im selben Spiel.
"""
from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timedelta
from statistics import fmean, median
from typing import Any, Callable, Dict, List, Optional, Tuple

JOB = "real_xg"
FIRST_DATE = "2023-01-01"    # davor liefert sstats kein echtes xG
NIGHT_HOURS = range(0, 8)    # Ortszeit des Servers; tagsüber haben Quoten und Ergebnisse Vorrang
DELAY_SECONDS = 1.0
RECENT_DAYS = 14             # bei neuen Spielen kommt xG oft verspätet → erneut fragen
MAX_TRIES = 5
NEVER = "9999-12-31"

FINISHED_SQL = """(g.status IN (7, 8, 9, 10)
    OR lower(COALESCE(g.status_name, '')) LIKE '%finished%'
    OR lower(COALESCE(g.status_name, '')) LIKE '%after penalties%'
    OR lower(COALESCE(g.status_name, '')) LIKE '%after extra time%')
    AND g.home_ft_result IS NOT NULL AND g.away_ft_result IS NOT NULL"""


# ── Laden ─────────────────────────────────────────────────────────────

def extract(full: Dict[str, Any]) -> Tuple[Optional[float], Optional[float]]:
    """Echtes xG aus /Games/{id}; ohne Ausweichen auf calculatedXg."""
    data = full.get("data") if isinstance(full.get("data"), dict) else full
    stats = data.get("statistics") or (data.get("game") or {}).get("statistics") or {}
    try:
        return float(stats["expectedGoalsHome"]), float(stats["expectedGoalsAway"])
    except (KeyError, TypeError, ValueError):
        return None, None


def store(conn: sqlite3.Connection, game_id: int, home: Any, away: Any) -> bool:
    """Lücke füllen; vorhandene Werte bleiben stehen. Commit macht der Aufrufer."""
    if home is None or away is None:
        return False
    conn.execute(
        """INSERT INTO game_statistics (game_id, expected_goals_home, expected_goals_away) VALUES (?, ?, ?)
           ON CONFLICT(game_id) DO UPDATE SET
             expected_goals_home = excluded.expected_goals_home,
             expected_goals_away = excluded.expected_goals_away
           WHERE expected_goals_home IS NULL OR expected_goals_away IS NULL""",
        (int(game_id), float(home), float(away)),
    )
    return True


_MISSING_SQL = f"""
    FROM games g LEFT JOIN game_statistics s ON s.game_id = g.id
    WHERE g.date >= '{FIRST_DATE}' AND {FINISHED_SQL}
      AND g.calculated_xg_home IS NOT NULL
      AND (s.expected_goals_home IS NULL OR s.expected_goals_away IS NULL)
      AND NOT EXISTS (SELECT 1 FROM fetch_attempts fa WHERE fa.game_id = g.id AND fa.job = '{JOB}'
                      AND (fa.next_try > ? OR fa.tries >= {MAX_TRIES}))
"""


def missing_count(conn: sqlite3.Connection) -> int:
    return int(conn.execute(f"SELECT COUNT(*) {_MISSING_SQL}", (datetime.now().isoformat(),)).fetchone()[0])


def _missing(conn: sqlite3.Connection, limit: int) -> List[Tuple[int, str]]:
    return [
        (int(r[0]), str(r[1]))
        for r in conn.execute(
            f"SELECT g.id, g.date {_MISSING_SQL} ORDER BY g.date DESC LIMIT ?",
            (datetime.now().isoformat(), int(limit)),
        )
    ]


def _postpone(conn: sqlite3.Connection, game_id: int, next_try: str) -> None:
    conn.execute(
        """INSERT INTO fetch_attempts (game_id, job, tries, last_try, next_try) VALUES (?, ?, 1, ?, ?)
           ON CONFLICT(game_id, job) DO UPDATE SET tries = tries + 1,
             last_try = excluded.last_try, next_try = excluded.next_try""",
        (int(game_id), JOB, datetime.now().isoformat(timespec="seconds"), next_try),
    )


def load_missing(
    client: Any,
    conn: sqlite3.Connection,
    *,
    keep_going: Callable[[], bool],
    log: Callable[[str], None] = print,
    sleep: Callable[[float], None] = time.sleep,
) -> Dict[str, int]:
    """Lücken füllen, neueste Spiele zuerst. Jedes Spiel wird einzeln gespeichert → jederzeit abbrechbar."""
    stats = {"checked": 0, "loaded": 0, "without": 0, "errors": 0}
    limited = 0  # Rate-Limits in Folge: 1, 2, … höchstens 5 Minuten Pause
    while keep_going():
        batch = _missing(conn, 200)
        if not batch:
            break
        for gid, date in batch:
            if not keep_going():
                break
            sleep(DELAY_SECONDS)
            tomorrow = (datetime.now() + timedelta(hours=20)).isoformat(timespec="seconds")
            try:
                home, away = extract(client.get_game(gid))
            except Exception as e:
                stats["errors"] += 1
                if "429" in str(e):  # Anbieter bremst: Spiel bleibt fällig
                    limited += 1
                    pause = 60 * min(limited, 5)
                    log(f"echtes xG: Rate-Limit — {pause // 60} Min Pause")
                    sleep(pause)
                else:
                    _postpone(conn, gid, tomorrow)
                    conn.commit()
                continue
            limited = 0
            stats["checked"] += 1
            if store(conn, gid, home, away):
                stats["loaded"] += 1
                conn.execute("DELETE FROM fetch_attempts WHERE game_id = ? AND job = ?", (gid, JOB))
            else:
                stats["without"] += 1
                recent = date[:10] >= (datetime.now() - timedelta(days=RECENT_DAYS)).strftime("%Y-%m-%d")
                _postpone(conn, gid, tomorrow if recent else NEVER)
            conn.commit()
            if stats["checked"] % 1000 == 0:
                log(f"echtes xG: {stats['checked']} geprüft, {stats['loaded']} geladen")
    return stats


# ── Team-Form vor jedem Spiel ─────────────────────────────────────────

SOURCES = {
    "real": ("s.expected_goals_home", "s.expected_goals_away"),
    "alt": ("g.calculated_xg_home", "g.calculated_xg_away"),
}


def _r(v: Optional[float]) -> Optional[float]:
    return None if v is None else round(v, 3)


def _form(entries: List[Tuple[float, float]], played: int) -> Dict[str, Any]:
    """entries = (xG, xGA) der früheren Spiele; played = frühere Spiele insgesamt, auch ohne xG."""
    out: Dict[str, Any] = {"n": len(entries), "played": played}
    for i, key in enumerate(("xg", "xga")):
        values = [e[i] for e in entries]
        out[f"{key}_avg"] = _r(fmean(values)) if values else None
        out[f"{key}_med"] = _r(median(values)) if values else None
    return out


def _forecast(home: Dict[str, Any], away: Dict[str, Any], kind: str) -> Optional[List[float]]:
    """Erwartete Tore: Mittel aus eigenem xG und xGA des Gegners."""
    if not home["n"] or not away["n"]:
        return None
    return [
        _r((home[f"xg_{kind}"] + away[f"xga_{kind}"]) / 2),
        _r((away[f"xg_{kind}"] + home[f"xga_{kind}"]) / 2),
    ]


class _Team:
    """Spiele eines Teams in dieser Saison, getrennt nach Heim (h) und Auswärts (a)."""

    def __init__(self) -> None:
        self.entries: List[Tuple[str, float, float]] = []
        self.played = {"h": 0, "a": 0}

    def form(self, venue: Optional[str] = None) -> Dict[str, Any]:
        played = self.played[venue] if venue else sum(self.played.values())
        return _form([(x, y) for v, x, y in self.entries if venue in (None, v)], played)


def snapshots(games: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[int, _Team]]:
    """Je Spiel der Stand beider Teams VOR dem Anpfiff. games: ältestes zuerst, ohne Ergebnis = kommend."""
    teams: Dict[int, _Team] = {}
    out = []
    for g in games:
        home, away = teams.setdefault(g["home_id"], _Team()), teams.setdefault(g["away_id"], _Team())
        row = dict(g)
        for scope, hv, av in (("all", None, None), ("venue", "h", "a")):
            h, a = home.form(hv), away.form(av)
            row[scope] = {"home": h, "away": a, "avg": _forecast(h, a, "avg"), "med": _forecast(h, a, "med")}
        out.append(row)
        if g["home_goals"] is None:
            continue
        home.played["h"] += 1
        away.played["a"] += 1
        if g["xg_home"] is not None:
            home.entries.append(("h", g["xg_home"], g["xg_away"]))
            away.entries.append(("a", g["xg_away"], g["xg_home"]))
    return out, teams


def _season_games(conn: sqlite3.Connection, league_id: int, year: int, source: str) -> List[Dict[str, Any]]:
    xh, xa = SOURCES[source]
    keys = ("id", "date", "home_id", "away_id", "home", "away", "home_goals", "away_goals", "round", "xg_home", "xg_away")
    rows = conn.execute(
        f"""SELECT g.id, g.date, g.home_team_id, g.away_team_id, g.home_team_name, g.away_team_name,
                   g.home_ft_result, g.away_ft_result, g.round_name, {xh}, {xa}
            FROM games g LEFT JOIN game_statistics s ON s.game_id = g.id
            WHERE g.league_id = ? AND g.season_year = ? AND {FINISHED_SQL}
              AND g.home_team_id IS NOT NULL AND g.away_team_id IS NOT NULL
            ORDER BY g.date, g.id""",
        (int(league_id), int(year)),
    ).fetchall()
    games = [dict(zip(keys, tuple(r))) for r in rows]
    for g in games:
        # 0:0 xG heisst beim Anbieter „keine Daten“
        if g["xg_home"] is None or g["xg_away"] is None or not (g["xg_home"] or g["xg_away"]):
            g["xg_home"] = g["xg_away"] = None
    return games


def _upcoming(conn: sqlite3.Connection, league_id: int, year: int, known: set) -> List[Dict[str, Any]]:
    rows = conn.execute(
        """SELECT id, date, home_team_id, away_team_id, home_team_name, away_team_name, round_name
           FROM upcoming_games
           WHERE league_id = ? AND season_year = ? AND date >= ?
             AND home_team_id IS NOT NULL AND away_team_id IS NOT NULL
             AND (home_ft_result IS NULL OR away_ft_result IS NULL)
             AND IFNULL(status, 0) NOT IN (7, 8, 9, 10, 15)
           ORDER BY date, id""",
        (int(league_id), int(year), (datetime.utcnow() - timedelta(hours=3)).isoformat()),
    ).fetchall()
    return [
        {"id": r[0], "date": r[1], "home_id": r[2], "away_id": r[3], "home": r[4], "away": r[5], "round": r[6],
         "home_goals": None, "away_goals": None, "xg_home": None, "xg_away": None}
        for r in rows if r[0] not in known
    ]


def league_xg(
    conn: sqlite3.Connection, league_id: int, year: Optional[int] = None, phase: str = "all", source: str = "real"
) -> Dict[str, Any]:
    """xG/xGA beider Teams vor jedem Spiel einer Saison, dazu der heutige Stand aller Teams."""
    from services.european_competition_service import phase_matches

    if source not in SOURCES:
        raise ValueError(f"Unbekannte Quelle: {source}")
    years = [
        int(r[0])
        for r in conn.execute(
            f"SELECT DISTINCT g.season_year FROM games g WHERE g.league_id = ? AND g.season_year IS NOT NULL AND {FINISHED_SQL} ORDER BY 1 DESC",
            (int(league_id),),
        )
    ]
    if year is None and years:
        year = years[0]
    if year is None:
        return {"league_id": league_id, "year": None, "years": [], "source": source, "games": [], "teams": [], "with_xg": 0, "finished": 0}
    games = _season_games(conn, league_id, year, source)
    games += _upcoming(conn, league_id, year, {g["id"] for g in games})
    rows, states = snapshots(games)
    names = {}
    for g in games:
        names[g["home_id"]], names[g["away_id"]] = g["home"], g["away"]
    # Phase erst jetzt filtern: in der K.-o.-Runde zählen die Gruppenspiele zur Form
    rows = [g for g in rows if phase_matches(g["round"], phase)]
    finished = [g for g in rows if g["home_goals"] is not None]
    return {
        "league_id": league_id,
        "year": year,
        "years": years,
        "source": source,
        "finished": len(finished),
        "with_xg": sum(g["xg_home"] is not None for g in finished),
        "games": rows,
        "teams": [
            {"id": tid, "name": names[tid], "all": t.form(), "home": t.form("h"), "away": t.form("a")}
            for tid, t in states.items()
        ],
    }
