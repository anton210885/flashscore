"""Zusatz-Parameter je Spiel aus den Spielen VOR dem Spiel (gleiche Liga + Saison).

Idee: Der Markt reagiert stark auf echte Tore; xG und Torschüsse zeigen die Leistung
besser. Wo Tore und xG auseinanderlaufen, gleicht es sich später oft aus.

Parameter (Home = Heimteam dieses Spiels, Away = Gast):
  sot_tempo            Ø Torschüsse aufs Tor für + gegen, beider Teams zusammen
  xg_per_goal_*        xG pro erzieltem Tor (hoch = Pech beim Abschluss)
  finishing_*          Ø (Tore − xG) pro Spiel (hoch = trifft über Erwartung)
  defluck_*            Ø (Gegentore − xGA) pro Spiel (hoch = kassiert über Erwartung)
  trend5_*             Ø (xG − xGA) der letzten 5 minus Saison-Ø (positiv = formstark)
  rest_*               Ruhetage seit dem letzten Spiel (alle Wettbewerbe)
  team_over_rate       Anteil Over-2,5-Spiele beider Teams in der Saison (Ø)
  team_draw_rate       Anteil Remis beider Teams in der Saison (Ø)

Vollständig neu berechnet (Tabelle game_features), für fertige und bevorstehende Spiele.
"""
from __future__ import annotations

import sqlite3
import time
from collections import defaultdict
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

MIN_GAMES = 5        # so viele Spiele mit Daten braucht ein Team mindestens
MIN_TREND = 10       # Trend erst ab so vielen Saisonspielen mit xG
MAX_REST = 60        # längere Pausen (Saisonstart) zählen nicht als Ruhetage
REFRESH_SEC = 3600   # Pipeline: höchstens stündlich neu rechnen

FEATURE_KEYS = (
    "sot_tempo",
    "xg_per_goal_home", "xg_per_goal_away", "xg_per_goal_sum",
    "finishing_home", "finishing_away", "finishing_sum", "finishing_diff",
    "defluck_home", "defluck_away", "defluck_sum",
    "trend5_home", "trend5_away", "trend5_diff",
    "rest_home", "rest_away", "rest_diff",
    "team_over_rate", "team_draw_rate",
)

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS game_features (game_id INTEGER PRIMARY KEY, "
    + ", ".join(f"{k} REAL" for k in FEATURE_KEYS)
    + ", computed_at TEXT)"
)
META = "CREATE TABLE IF NOT EXISTS game_features_meta (k TEXT PRIMARY KEY, v TEXT)"

# Für SELECTs der Strategie-Analyse: tf.<key>
SELECT_SQL = ", ".join(f"tf.{k}" for k in FEATURE_KEYS)


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(SCHEMA)
    conn.execute(META)
    have = {r[1] for r in conn.execute("PRAGMA table_info(game_features)")}
    for k in FEATURE_KEYS:
        if k not in have:
            conn.execute(f"ALTER TABLE game_features ADD COLUMN {k} REAL")
    conn.commit()


def _parse(d: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(d)[:19].replace(" ", "T"))
    except Exception:
        return None


def _team(h: List[Dict[str, Any]]) -> Dict[str, Optional[float]]:
    out: Dict[str, Optional[float]] = {}
    xs = [x for x in h if x["xg"] is not None and x["xga"] is not None]
    if len(xs) >= MIN_GAMES:
        out["fin"] = sum(x["gf"] - x["xg"] for x in xs) / len(xs)
        out["defl"] = sum(x["ga"] - x["xga"] for x in xs) / len(xs)
        goals = sum(x["gf"] for x in xs)
        out["xpg"] = sum(x["xg"] for x in xs) / goals if goals > 0 else None
    if len(xs) >= MIN_TREND:
        season = sum(x["xg"] - x["xga"] for x in xs) / len(xs)
        out["trend"] = sum(x["xg"] - x["xga"] for x in xs[-5:]) / 5 - season
    sots = [x for x in h if x["sot"] is not None and x["sota"] is not None]
    if len(sots) >= MIN_GAMES:
        out["sot"] = sum(x["sot"] + x["sota"] for x in sots) / len(sots)
    if len(h) >= MIN_GAMES:
        out["over"] = sum(1 for x in h if x["gf"] + x["ga"] > 2.5) / len(h)
        out["draw"] = sum(1 for x in h if x["gf"] == x["ga"]) / len(h)
    return out


def _combine(th: Dict[str, Optional[float]], ta: Dict[str, Optional[float]], rest_h: Optional[int], rest_a: Optional[int]) -> Dict[str, Optional[float]]:
    def pair(k: str) -> Tuple[Optional[float], Optional[float]]:
        return th.get(k), ta.get(k)

    def both(a: Optional[float], b: Optional[float], fn: Callable[[float, float], float]) -> Optional[float]:
        return None if a is None or b is None else fn(a, b)

    f: Dict[str, Optional[float]] = {}
    sh, sa = pair("sot")
    f["sot_tempo"] = both(sh, sa, lambda a, b: a + b)
    xh, xa = pair("xpg")
    f["xg_per_goal_home"], f["xg_per_goal_away"] = xh, xa
    f["xg_per_goal_sum"] = both(xh, xa, lambda a, b: a + b)
    fh, fa = pair("fin")
    f["finishing_home"], f["finishing_away"] = fh, fa
    f["finishing_sum"] = both(fh, fa, lambda a, b: a + b)
    f["finishing_diff"] = both(fh, fa, lambda a, b: a - b)
    dh, da = pair("defl")
    f["defluck_home"], f["defluck_away"] = dh, da
    f["defluck_sum"] = both(dh, da, lambda a, b: a + b)
    th5, ta5 = pair("trend")
    f["trend5_home"], f["trend5_away"] = th5, ta5
    f["trend5_diff"] = both(th5, ta5, lambda a, b: a - b)
    rh = float(rest_h) if rest_h is not None and 0 <= rest_h <= MAX_REST else None
    ra = float(rest_a) if rest_a is not None and 0 <= rest_a <= MAX_REST else None
    f["rest_home"], f["rest_away"] = rh, ra
    f["rest_diff"] = both(rh, ra, lambda a, b: a - b)
    oh, oa = pair("over")
    f["team_over_rate"] = both(oh, oa, lambda a, b: (a + b) / 2)
    dh2, da2 = pair("draw")
    f["team_draw_rate"] = both(dh2, da2, lambda a, b: (a + b) / 2)
    return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in f.items()}


def compute_all(conn: sqlite3.Connection) -> Dict[str, Any]:
    """Alle Spiele chronologisch durchgehen und Parameter aus der Vorgeschichte speichern."""
    t0 = time.time()
    ensure_schema(conn)
    hist: Dict[Tuple[Any, Any, Any], List[Dict[str, Any]]] = defaultdict(list)
    last: Dict[Any, datetime] = {}
    out: List[Tuple[Any, ...]] = []
    now = datetime.now().isoformat(timespec="seconds")
    finished = set()
    q = """SELECT g.id, g.date, g.league_id, g.season_year, g.home_team_id, g.away_team_id,
                  g.home_ft_result, g.away_ft_result, g.calculated_xg_home, g.calculated_xg_away,
                  st.shots_on_goal_home, st.shots_on_goal_away
           FROM games g LEFT JOIN game_statistics st ON st.game_id = g.id
           WHERE g.home_ft_result IS NOT NULL AND g.away_ft_result IS NOT NULL
           ORDER BY g.date, g.id"""
    for gid, date, lid, sy, ht, at, hg, ag, xh, xa, soth, sota in conn.execute(q):
        d = _parse(date)
        if d is None or ht is None or at is None:
            continue
        finished.add(gid)
        kh, ka = (ht, lid, sy), (at, lid, sy)
        rest_h = (d - last[ht]).days if ht in last else None
        rest_a = (d - last[at]).days if at in last else None
        f = _combine(_team(hist[kh]), _team(hist[ka]), rest_h, rest_a)
        out.append((gid, *[f[k] for k in FEATURE_KEYS], now))
        hist[kh].append({"gf": hg, "ga": ag, "xg": xh, "xga": xa, "sot": soth, "sota": sota})
        hist[ka].append({"gf": ag, "ga": hg, "xg": xa, "xga": xh, "sot": sota, "sota": soth})
        last[ht] = last[at] = d
    n_finished = len(out)
    # Bevorstehende Spiele: Stand nach allen fertigen Spielen
    for gid, date, lid, sy, ht, at in conn.execute(
        """SELECT id, COALESCE(date, date_utc), league_id, season_year, home_team_id, away_team_id
           FROM upcoming_games WHERE home_ft_result IS NULL OR away_ft_result IS NULL"""
    ):
        if gid in finished or ht is None or at is None:
            continue
        d = _parse(date)
        rest_h = (d - last[ht]).days if d and ht in last else None
        rest_a = (d - last[at]).days if d and at in last else None
        f = _combine(_team(hist[(ht, lid, sy)]), _team(hist[(at, lid, sy)]), rest_h, rest_a)
        out.append((gid, *[f[k] for k in FEATURE_KEYS], now))
    cols = ", ".join(("game_id", *FEATURE_KEYS, "computed_at"))
    marks = ", ".join("?" * (len(FEATURE_KEYS) + 2))
    conn.executemany(f"INSERT OR REPLACE INTO game_features ({cols}) VALUES ({marks})", out)
    conn.execute("INSERT OR REPLACE INTO game_features_meta (k, v) VALUES ('last_run', ?)", (str(time.time()),))
    conn.commit()
    return {"finished": n_finished, "upcoming": len(out) - n_finished, "sec": round(time.time() - t0, 1)}


def refresh_if_due(conn: sqlite3.Connection, log: Optional[Callable[[str], None]] = None) -> Optional[Dict[str, Any]]:
    """Für die Pipeline: höchstens alle REFRESH_SEC neu rechnen."""
    ensure_schema(conn)
    row = conn.execute("SELECT v FROM game_features_meta WHERE k = 'last_run'").fetchone()
    if row and time.time() - float(row[0]) < REFRESH_SEC:
        return None
    stats = compute_all(conn)
    if log:
        log(f"features: fertig={stats['finished']} bevorstehend={stats['upcoming']} in {stats['sec']}s")
    return stats


def attach(conn: sqlite3.Connection, rows: List[Dict[str, Any]]) -> None:
    """Parameter an Zeilen mit game_id hängen (für Wege ohne SQL-Join)."""
    ids = [r.get("game_id") for r in rows if r.get("game_id") is not None]
    if not ids:
        return
    try:
        ensure_schema(conn)
    except Exception:
        return
    found: Dict[Any, Tuple[Any, ...]] = {}
    if len(ids) > 20000:  # Backtest über alles: ganze Tabelle in einem Rutsch
        for r in conn.execute(f"SELECT game_id, {', '.join(FEATURE_KEYS)} FROM game_features"):
            found[r[0]] = tuple(r[1:])
        ids = []
    for i in range(0, len(ids), 800):
        chunk = ids[i:i + 800]
        ph = ",".join("?" * len(chunk))
        for r in conn.execute(f"SELECT game_id, {', '.join(FEATURE_KEYS)} FROM game_features WHERE game_id IN ({ph})", chunk):
            found[r[0]] = tuple(r[1:])
    for r in rows:
        vals = found.get(r.get("game_id"))
        for i, k in enumerate(FEATURE_KEYS):
            r[k] = vals[i] if vals else None


if __name__ == "__main__":
    c = sqlite3.connect("data/flashscore.db")
    print(compute_all(c))
