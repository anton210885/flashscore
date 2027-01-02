"""API-fähige Liga-Statistiken (ohne Tkinter). Wiederverwendet DB + Euro-Service."""
from __future__ import annotations

import sqlite3
import statistics
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

from services import league_forecast
from services.match_status import SQL_FILTER_STILL_PENDING
from services.european_competition_service import (
    EURO_COMPETITIONS,
    EURO_LEAGUE_IDS,
    EURO_PHASES,
    encode_row_id,
    fetch_today_games,
    stats_for_league_year,
    today_counts_by_phase,
)

DB_PATH = "data/flashscore.db"
DEFAULT_YEARS = ("2022", "2023", "2024", "2025", "2026")
EURO_YEARS = ("2024", "2025", "2026")
CURRENT_YEAR = "2026"

LEAGUE_NAME_FIXES = {
    307: "Saudi Pro League",
    308: "Saudi Division 1",
    303: "UAE Division 1",
    301: "UAE Pro League",
    39: "Premier League",
    40: "Championship",
    41: "League One",
    42: "League Two",
    179: "Scottish Premiership",
    180: "Scottish Championship",
    61: "Ligue 1",
    62: "Ligue 2",
    63: "National 1",
    140: "La Liga",
    141: "Segunda División",
    274: "Liga 1",
    275: "Liga 2",
    190: "A-League Women",
    207: "Swiss Super League",
    208: "Swiss Challenge League",
    218: "Austrian Bundesliga",
    219: "Austrian 2. Liga",
}


def _conn() -> sqlite3.Connection:
    from database import connect

    return connect(DB_PATH)


def _pct(count: int, total: int) -> str:
    if total <= 0:
        return "0.0%"
    return f"{(count / total * 100.0):.1f}%"


def _parse_pct(val: Any) -> Optional[float]:
    if val is None or val in ("", "N/A", "Error", "–", "-"):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().rstrip("%")
    try:
        return float(s)
    except ValueError:
        return None


def liga128_ids() -> set:
    """Kalenderjahr-Meisterschaften (Start+Ende im gleichen Jahr, z. B. 2026)."""
    try:
        import json
        import os

        path = os.path.join("data", "liga128_leagues.json")
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return {int(x) for x in data}
            if isinstance(data, dict) and "league_ids" in data:
                return {int(x) for x in data["league_ids"]}
    except Exception:
        pass
    return {128}


def exclusive_overview_ids() -> set:
    """Aus Meisterschaften (26/27) ausblenden: Liga-128 + European."""
    return set(int(x) for x in EURO_LEAGUE_IDS) | liga128_ids()


def _leagues_from_ids(include_ids: Optional[set] = None, exclude_ids: Optional[set] = None) -> List[Dict[str, Any]]:
    conn = _conn()
    clauses = ["league_id IS NOT NULL"]
    params: List[Any] = []
    if include_ids:
        placeholders = ",".join("?" * len(include_ids))
        clauses.append(f"league_id IN ({placeholders})")
        params.extend(sorted(include_ids))
    if exclude_ids:
        placeholders = ",".join("?" * len(exclude_ids))
        clauses.append(f"league_id NOT IN ({placeholders})")
        params.extend(sorted(exclude_ids))
    where = " AND ".join(clauses)

    rows_games = conn.execute(
        f"""
        SELECT DISTINCT league_id,
               COALESCE(league_name, 'Unknown League') as league_name,
               COALESCE(country_name, 'Unknown') as country_name
        FROM games
        WHERE {where}
        """,
        tuple(params),
    ).fetchall()
    rows_table = conn.execute(
        f"""
        SELECT league_id,
               COALESCE(league_name, 'Unknown League') as league_name,
               COALESCE(country_name, 'Unknown') as country_name
        FROM leagues
        WHERE {where}
        """,
        tuple(params),
    ).fetchall()

    by_id: Dict[int, Any] = {}
    for r in rows_games:
        by_id[int(r["league_id"])] = r
    for r in rows_table:
        lid = int(r["league_id"])
        if lid not in by_id:
            by_id[lid] = r

    # Platzhalter für konfigurierte Liga-128-IDs ohne Spiele
    if include_ids:
        for lid in include_ids:
            if int(lid) not in by_id:
                by_id[int(lid)] = {
                    "league_id": int(lid),
                    "league_name": f"League {lid}",
                    "country_name": "Unknown",
                }

    def _field(row, key, default=""):
        try:
            return row[key] if row[key] is not None else default
        except Exception:
            return (row.get(key) if isinstance(row, dict) else default) or default

    leagues = []
    for lid, r in sorted(
        by_id.items(),
        key=lambda x: (_field(x[1], "country_name"), _field(x[1], "league_name")),
    ):
        name = LEAGUE_NAME_FIXES.get(lid, _field(r, "league_name") or f"League {lid}")
        leagues.append({"id": lid, "name": name, "country": _field(r, "country_name") or "Unknown"})
    return leagues


def list_leagues() -> List[Dict[str, Any]]:
    """Meisterschaften Saison 26/27 (ohne Liga-128 und European), nur aktive Ligen."""
    from services.league_scope import active_league_ids

    active = active_league_ids()
    if active is None:
        return _leagues_from_ids(exclude_ids=exclusive_overview_ids())
    return _leagues_from_ids(include_ids=active - exclusive_overview_ids())


def list_liga128_leagues() -> List[Dict[str, Any]]:
    """Kalenderjahr-Ligen aus liga128_leagues.json."""
    return _leagues_from_ids(include_ids=liga128_ids())


XG_WAIT_DAYS = 3  # so lange darf ein beendetes Spiel noch auf sein xG warten
XG_FULL = 0.9  # ab diesem Anteil gilt eine Liga als „hat immer xG“
XG_PARTIAL = 0.3


def streak_summary(seasons: Sequence[Sequence[float]]) -> Dict[str, Any]:
    """Längste und Median-Serie über alle Saisons, je Linie; Serien laufen nicht über Saisongrenzen.

    Under-Serie = Spiele in Folge unter der Linie, Over-Serie = darüber. Median wie bei den
    Strategien erst ab 2 Spielen in Folge.
    """
    out: Dict[str, Any] = {}
    for line in (2.5, 3.5, 4.5):
        runs: Dict[bool, List[int]] = {True: [], False: []}  # True = Over
        for totals in seasons:
            prev, n = None, 0
            for t in totals:
                over = t > line
                if over == prev:
                    n += 1
                    continue
                if prev is not None:
                    runs[prev].append(n)
                prev, n = over, 1
            if prev is not None:
                runs[prev].append(n)
        key = str(line).replace(".", "")
        for name, lst in (("under", runs[False]), ("over", runs[True])):
            real = [r for r in lst if r >= 2]
            out[f"max_{name}_streak{key}"] = max(lst) if lst else None
            out[f"med_{name}_streak{key}"] = statistics.median(real) if real else None
    return out


def current_over_streak(totals: Sequence[float], line: float) -> int:
    """Aktuelle Over-Serie ab dem neuesten Spiel (totals neueste zuerst); 0, wenn das letzte Spiel Under war."""
    n = 0
    for t in totals:
        if t <= line:
            break
        n += 1
    return n


def league_year_stats(conn, league_id: int, year: int) -> Dict[str, Any]:
    # Nur wirklich beendete Spiele (kein Live 0:0) — neueste zuerst
    games = conn.execute(
        """
        SELECT home_ft_result, away_ft_result, calculated_xg_home, calculated_xg_away,
               julianday('now') - julianday(date) AS age_days
        FROM games
        WHERE league_id=? AND season_year=?
          AND home_ft_result IS NOT NULL AND away_ft_result IS NOT NULL
          AND (
            status IN (7, 8, 9, 10)
            OR lower(COALESCE(status_name, '')) LIKE '%finished%'
            OR lower(COALESCE(status_name, '')) LIKE '%after penalties%'
            OR lower(COALESCE(status_name, '')) LIKE '%after extra time%'
          )
        ORDER BY date DESC, id DESC
        """,
        (league_id, year),
    ).fetchall()
    total_all = len(games)
    totals = []
    xg_totals: List[Optional[float]] = []
    # xG-Abdeckung: Spiele älter als XG_WAIT_DAYS zählen; jüngere ohne xG = „ausstehend“
    xg_old_n = xg_old_with = xg_pending = 0
    for g in games:
        age = g["age_days"]
        has_xg = g["calculated_xg_home"] is not None and g["calculated_xg_away"] is not None
        if age is not None and age <= XG_WAIT_DAYS:
            if not has_xg:
                xg_pending += 1
        else:
            xg_old_n += 1
            xg_old_with += 1 if has_xg else 0
        h, a = g["home_ft_result"], g["away_ft_result"]
        if h is None or a is None:
            continue
        totals.append(float(h) + float(a))
        xh, xa = g["calculated_xg_home"], g["calculated_xg_away"]
        xg_totals.append(float(xh) + float(xa) if xh is not None and xa is not None else None)
    n = len(totals)

    def over_line(line: float) -> Dict[str, Any]:
        over_n = sum(1 for t in totals if t > line)
        last10 = totals[:10]
        last20 = totals[:20]
        # Aktuelle Under-Serie ab dem neuesten Spiel (wie Tkinter: 1,2,3…; 0 wenn letztes Over)
        streak = 0
        for t in totals:
            if t <= line:
                streak += 1
            else:
                break
        key = str(line).replace(".", "")
        return {
            f"over{key}": _pct(over_n, n),
            f"last10_over{key}": _pct(sum(1 for t in last10 if t > line), len(last10)) if last10 else "0.0%",
            f"last20_over{key}": _pct(sum(1 for t in last20 if t > line), len(last20)) if last20 else "0.0%",
            f"streak{key}": streak,
            f"over_streak{key}": current_over_streak(totals, line),
        }

    out: Dict[str, Any] = {
        "total": int(total_all or 0),
        "total_finished": n,
        "n": n,
        "_totals": totals,
        "_xg": xg_totals,
    }
    # Tore und xG pro Spiel (xG nur über Spiele mit xG, Tore zum Vergleich über dieselben Spiele)
    pairs = [(t, x) for t, x in zip(totals, xg_totals) if x is not None]
    out["goals_pg"] = round(sum(totals) / n, 2) if n else None
    out["xg_n"] = len(pairs)
    out["xg_old_n"], out["xg_old_with"], out["xg_pending"] = xg_old_n, xg_old_with, xg_pending
    out["xg_pg"] = out["goals_xg_pg"] = out["goals_minus_xg"] = None
    out["xg_bad"] = False
    if len(pairs) >= 10:  # weniger Spiele mit xG: zu zufällig
        g_pg = sum(t for t, _ in pairs) / len(pairs)
        x_pg = sum(x for _, x in pairs) / len(pairs)
        if 1.4 <= x_pg <= 4.5:
            out["xg_pg"] = round(x_pg, 2)
            out["goals_xg_pg"] = round(g_pg, 2)
            out["goals_minus_xg"] = round(g_pg - x_pg, 2)
        else:  # z. B. sstats liefert in manchen Ligen viel zu tiefe xG-Werte
            out["xg_bad"] = True
    for line in (2.5, 3.5, 4.5):
        out.update(over_line(line))
    return out


def today_pending_counts() -> Dict[int, int]:
    conn = _conn()
    today_str = datetime.now().strftime("%Y-%m-%d")
    pending = SQL_FILTER_STILL_PENDING
    rows = conn.execute(
        f"""
        SELECT league_id, COUNT(*) AS cnt FROM (
            SELECT league_id, id FROM upcoming_games
            WHERE league_id IS NOT NULL AND substr(date, 1, 10) = ? {pending}
            UNION
            SELECT league_id, id FROM games
            WHERE league_id IS NOT NULL AND substr(date, 1, 10) = ? {pending}
        ) AS t
        GROUP BY league_id
        """,
        (today_str, today_str),
    ).fetchall()
    return {int(r["league_id"]): int(r["cnt"] or 0) for r in rows}


def enrich_league(
    league: Dict[str, Any],
    years: Sequence[str],
    today: Dict[int, int],
    conn: Optional[sqlite3.Connection] = None,
) -> Dict[str, Any]:
    own_conn = conn is None
    if own_conn:
        conn = _conn()
    try:
        lid = int(league["id"])
        row = dict(league)
        row["today"] = int(today.get(lid, 0))
        hist_vals_25: List[float] = []
        hist_vals_35: List[float] = []
        hist_vals_45: List[float] = []
        cur_totals: List[float] = []
        cur_xg: List[Optional[float]] = []
        hist_totals: List[List[float]] = []
        cur_st: Dict[str, Any] = {}
        prev_st: Dict[str, Any] = {}

        for y in years:
            st = league_year_stats(conn, lid, int(y))
            if y == CURRENT_YEAR:
                cur_st = st
                cur_totals, cur_xg = st.get("_totals") or [], st.get("_xg") or []
            elif int(y) < int(CURRENT_YEAR) and st.get("_totals"):
                hist_totals.append(st["_totals"])
                if int(y) == int(CURRENT_YEAR) - 1:
                    prev_st = st
            row[f"games_{y}"] = st.get("total", 0)
            for key in (
                "over25",
                "over35",
                "over45",
                "last10_over25",
                "last10_over35",
                "last10_over45",
                "last20_over25",
                "last20_over35",
                "last20_over45",
                "streak25",
                "streak35",
                "streak45",
                "over_streak25",
                "over_streak35",
                "over_streak45",
            ):
                row[f"{key}_{y}"] = st.get(key, "0.0%" if "streak" not in key else 0)
            if y != CURRENT_YEAR:
                for vals, k in (
                    (hist_vals_25, "over25"),
                    (hist_vals_35, "over35"),
                    (hist_vals_45, "over45"),
                ):
                    p = _parse_pct(st.get(k))
                    if p is not None:
                        vals.append(p)

        def avg_and_diff(hist: List[float], current_key: str) -> None:
            metric = current_key.replace("_2026", "").replace("over", "")
            if hist:
                avg = sum(hist) / len(hist)
                row[f"avg_over{metric}"] = f"{avg:.1f}%"
                cur = _parse_pct(row.get(current_key))
                row[f"diff_over{metric}"] = None if cur is None else round(cur - avg, 1)
            else:
                row[f"avg_over{metric}"] = "N/A"
                row[f"diff_over{metric}"] = None

        avg_and_diff(hist_vals_25, "over25_2026")
        avg_and_diff(hist_vals_35, "over35_2026")
        avg_and_diff(hist_vals_45, "over45_2026")
        row.update(league_forecast.forecast(cur_totals, cur_xg, hist_totals))
        row.update(streak_summary([cur_totals, *hist_totals]))
        for k in ("goals_pg", "xg_pg", "goals_xg_pg", "goals_minus_xg", "xg_n", "xg_bad", "xg_pending"):
            row[k] = cur_st.get(k)
        # xG-Abdeckung: aktuelle Saison, bei < 20 Spielen zusätzlich die Vorsaison
        old_n, old_with = cur_st.get("xg_old_n") or 0, cur_st.get("xg_old_with") or 0
        if old_n < 20:
            old_n += prev_st.get("xg_old_n") or 0
            old_with += prev_st.get("xg_old_with") or 0
        cov = old_with / old_n if old_n else None
        row["xg_cov"] = round(cov * 100, 1) if cov is not None else None
        row["xg_class"] = (
            "none" if cov is None or cov < XG_PARTIAL else "full" if cov >= XG_FULL else "partial"
        )
        if row.get("xg_bad"):
            row["xg_class"] = "bad"
        return row
    finally:
        if own_conn and conn is not None:
            try:
                conn.close()
            except Exception:
                pass


_OVERVIEW_CACHE: Dict[str, Any] = {}
_OVERVIEW_CACHE_TTL_SEC = 90.0


def invalidate_overview_cache() -> None:
    _OVERVIEW_CACHE.clear()


def _overview_cached(cache_key: str, builder) -> Dict[str, Any]:
    import time

    now = time.time()
    hit = _OVERVIEW_CACHE.get(cache_key)
    if hit and now - hit["ts"] < _OVERVIEW_CACHE_TTL_SEC:
        return hit["data"]
    data = builder()
    _OVERVIEW_CACHE[cache_key] = {"ts": now, "data": data}
    return data


def overview(years: Optional[Sequence[str]] = None, limit: Optional[int] = None) -> Dict[str, Any]:
    years = list(years or DEFAULT_YEARS)
    cache_key = f"meisterschaften|{','.join(years)}|{limit}"

    def _build() -> Dict[str, Any]:
        leagues = list_leagues()
        if limit:
            leagues = leagues[: int(limit)]
        today = today_pending_counts()
        conn = _conn()
        try:
            # Ein Conn für alle Ligen — vorher öffnete jede Liga eine neue Verbindung (~300×)
            enriched = [enrich_league(l, years, today, conn) for l in leagues]
        finally:
            try:
                conn.close()
            except Exception:
                pass
        return {
            "group": "meisterschaften",
            "label": "Meisterschaften (Saison 26/27)",
            "years": years,
            "current_year": CURRENT_YEAR,
            "leagues": enriched,
            "count": len(enriched),
        }

    return _overview_cached(cache_key, _build)


def liga128_overview(years: Optional[Sequence[str]] = None, limit: Optional[int] = None) -> Dict[str, Any]:
    years = list(years or DEFAULT_YEARS)
    cache_key = f"liga128|{','.join(years)}|{limit}"

    def _build() -> Dict[str, Any]:
        leagues = list_liga128_leagues()
        if limit:
            leagues = leagues[: int(limit)]
        today = today_pending_counts()
        conn = _conn()
        try:
            enriched = [enrich_league(l, years, today, conn) for l in leagues]
        finally:
            try:
                conn.close()
            except Exception:
                pass
        return {
            "group": "liga128",
            "label": "Liga 128 (Kalenderjahr 2026)",
            "years": years,
            "current_year": CURRENT_YEAR,
            "leagues": enriched,
            "count": len(enriched),
        }

    return _overview_cached(cache_key, _build)


def european_overview() -> Dict[str, Any]:
    conn = _conn()
    years = list(EURO_YEARS)
    today_map: Dict[int, Dict[str, int]] = {}
    for lid in EURO_LEAGUE_IDS:
        today_map[int(lid)] = today_counts_by_phase(conn, int(lid))

    rows = []
    for comp in EURO_COMPETITIONS:
        lid = int(comp["id"])
        for phase_key, phase_label in EURO_PHASES:
            indent = "" if phase_key == "all" else "    "
            name = comp["name"] if phase_key == "all" else f"{indent}{phase_label}"
            row: Dict[str, Any] = {
                "id": encode_row_id(lid, phase_key),
                "source_id": lid,
                "phase": phase_key,
                "country": comp["short"],
                "name": name,
                "today": int((today_map.get(lid) or {}).get(phase_key, 0)),
            }
            hist_25: List[float] = []
            seasons: List[List[float]] = []
            cur_totals: List[float] = []
            for y in years:
                st = stats_for_league_year(conn, lid, int(y), phase_key)
                seasons.append(st.pop("_totals", []))
                if str(y) == CURRENT_YEAR:
                    cur_totals = seasons[-1]
                row[f"games_{y}"] = st.get("n", 0)
                for k in ("over25", "over35", "over45", "over55",
                          "last10_over25", "last10_over35", "last10_over45", "last10_over55",
                          "last20_over25", "last20_over35", "last20_over45", "last20_over55",
                          "streak25", "streak35", "streak45", "streak55"):
                    row[f"{k}_{y}"] = st.get(k, "0.0%" if "streak" not in k else 0)
                if y != CURRENT_YEAR:
                    p = _parse_pct(st.get("over25"))
                    if p is not None:
                        hist_25.append(p)
            row.update(streak_summary(seasons))
            for line in (2.5, 3.5, 4.5):
                key = str(line).replace(".", "")
                row[f"over_streak{key}_2026"] = current_over_streak(cur_totals, line)
            if hist_25:
                avg = sum(hist_25) / len(hist_25)
                row["avg_over25"] = f"{avg:.1f}%"
                cur = _parse_pct(row.get("over25_2026"))
                row["diff_over25"] = None if cur is None else round(cur - avg, 1)
            else:
                row["avg_over25"] = "N/A"
                row["diff_over25"] = None
            rows.append(row)

    return {
        "group": "european",
        "label": "European Competitions",
        "years": years,
        "current_year": CURRENT_YEAR,
        "competitions": list(EURO_COMPETITIONS),
        "phases": [{"key": k, "label": lbl} for k, lbl in EURO_PHASES],
        "leagues": rows,
        "count": len(rows),
    }


def _available_season_years(conn: sqlite3.Connection, league_id: int) -> List[int]:
    rows = conn.execute(
        """
        SELECT DISTINCT season_year, COUNT(*) AS cnt
        FROM games
        WHERE league_id = ?
          AND season_year IS NOT NULL
          AND home_ft_result IS NOT NULL
          AND away_ft_result IS NOT NULL
          AND (
            status IN (7, 8, 9, 10)
            OR lower(COALESCE(status_name, '')) LIKE '%finished%'
            OR lower(COALESCE(status_name, '')) LIKE '%after penalties%'
            OR lower(COALESCE(status_name, '')) LIKE '%after extra time%'
          )
        GROUP BY season_year
        ORDER BY season_year DESC
        """,
        (int(league_id),),
    ).fetchall()
    return [int(r[0]) for r in rows if r[0] is not None]


def _finished_games_for_year(
    conn: sqlite3.Connection,
    league_id: int,
    year: int,
    *,
    phase: str = "all",
) -> List[Dict[str, Any]]:
    """Beendete Spiele einer Liga/Saison — wie Tkinter show_games_list."""
    lid = int(league_id)
    yr = int(year)
    # Nur wirklich beendete Spiele (nicht Live mit 0:0)
    finished_sql = """
        AND (
            status IN (7, 8, 9, 10)
            OR lower(COALESCE(status_name, '')) LIKE '%finished%'
            OR lower(COALESCE(status_name, '')) LIKE '%after penalties%'
            OR lower(COALESCE(status_name, '')) LIKE '%after extra time%'
        )
        AND home_ft_result IS NOT NULL
        AND away_ft_result IS NOT NULL
    """
    rows = conn.execute(
        f"""
        SELECT id, date, home_team_name, away_team_name,
               home_ft_result, away_ft_result, status_name, season_year,
               calculated_xg_home, calculated_xg_away, round_name,
               over_25, over_35, over_45, total_goals
        FROM games
        WHERE league_id = ?
          AND season_year = ?
          {finished_sql}
        ORDER BY date DESC, id DESC
        """,
        (lid, yr),
    ).fetchall()
    if not rows:
        rows = conn.execute(
            f"""
            SELECT id, date, home_team_name, away_team_name,
                   home_ft_result, away_ft_result, status_name, season_year,
                   calculated_xg_home, calculated_xg_away, round_name,
                   over_25, over_35, over_45, total_goals
            FROM games
            WHERE league_id = ?
              AND substr(COALESCE(date, ''), 1, 4) = ?
              {finished_sql}
            ORDER BY date DESC, id DESC
            """,
            (lid, str(yr)),
        ).fetchall()

    out: List[Dict[str, Any]] = []
    for r in rows:
        g = dict(r)
        # Euro-Phase optional filtern
        if lid in EURO_LEAGUE_IDS and phase and phase != "all":
            from services.european_competition_service import classify_uefa_phase

            if classify_uefa_phase(g.get("round_name")) != phase:
                continue
        hg = g.get("home_ft_result")
        ag = g.get("away_ft_result")
        # Ergebnis nach 90 Minuten, wie bei Over-Wetten; total_goals enthält auch Tore der Verlängerung
        try:
            total = int(hg) + int(ag)
        except (TypeError, ValueError):
            total = g.get("total_goals")
        out.append(
            {
                "id": g.get("id"),
                "date": g.get("date"),
                "round": g.get("round_name"),
                "home": g.get("home_team_name"),
                "away": g.get("away_team_name"),
                "home_score": hg,
                "away_score": ag,
                "total_goals": total,
                "xg_home": g.get("calculated_xg_home"),
                "xg_away": g.get("calculated_xg_away"),
                "over_25": int(g["over_25"]) if g.get("over_25") is not None else (
                    1 if total is not None and total > 2.5 else (0 if total is not None else None)
                ),
                "over_35": int(g["over_35"]) if g.get("over_35") is not None else (
                    1 if total is not None and total > 3.5 else (0 if total is not None else None)
                ),
                "over_45": int(g["over_45"]) if g.get("over_45") is not None else (
                    1 if total is not None and total > 4.5 else (0 if total is not None else None)
                ),
                "status": g.get("status_name") or "Finished",
                "season_year": g.get("season_year"),
            }
        )

    # Serie bis zu diesem Spiel, zeitlich gezählt: +3 = drittes Over in Folge, -2 = zweites Under in Folge
    run = {2.5: 0, 3.5: 0, 4.5: 0}
    for g in reversed(out):
        total = g.get("total_goals")
        for line, n in run.items():
            if total is None:
                n = 0
            elif float(total) > line:
                n = max(n, 0) + 1
            else:
                n = min(n, 0) - 1
            run[line] = n
            g[f"run{str(line).replace('.', '')}"] = n

    # Under-Streaks „in Folge“ vom Neuesten (wie Tkinter): 1,2,3… / 0 bei Over
    s25 = s35 = s45 = 0
    for g in out:
        total = g.get("total_goals")
        if total is None:
            g["streak25"] = 0
            g["streak35"] = 0
            g["streak45"] = 0
            continue
        t = float(total)
        s25 = s25 + 1 if t <= 2 else 0
        s35 = s35 + 1 if t <= 3 else 0
        s45 = s45 + 1 if t <= 4 else 0
        g["streak25"] = s25
        g["streak35"] = s35
        g["streak45"] = s45
        # Farbstufe für UI (höchste zutreffende Linie)
        if t > 4.5:
            g["goals_band"] = "o45"
        elif t > 3.5:
            g["goals_band"] = "o35"
        elif t > 2.5:
            g["goals_band"] = "o25"
        else:
            g["goals_band"] = "u25"
    return out


def league_progress(league_id: int, phase: str = "all") -> Dict[str, Any]:
    """Alle Saisons einer Liga mit ihren beendeten Spielen, Saison und Spiel jeweils ältestes zuerst."""
    conn = _conn()
    fields = ("date", "home", "away", "home_score", "away_score")
    return {
        "league_id": league_id,
        "phase": phase,
        "seasons": [
            {
                "year": y,
                "games": [
                    {k: g[k] for k in fields}
                    for g in reversed(_finished_games_for_year(conn, league_id, y, phase=phase))
                ],
            }
            for y in reversed(_available_season_years(conn, league_id))
        ],
    }


def league_xg(league_id: int, phase: str = "all", year: Optional[int] = None, source: str = "real") -> Dict[str, Any]:
    from services import real_xg_service

    conn = _conn()
    try:
        return real_xg_service.league_xg(conn, league_id, year=year, phase=phase, source=source)
    finally:
        conn.close()


def sync_league_season(league_id: int, year: Optional[int] = None) -> Dict[str, Any]:
    """Fehlende beendete Spiele einer Liga/Saison von der API nachladen."""
    from config import config as cfg
    from api.sstats_client import SStatsClient
    from database import DatabaseManager
    from services.game_loader_service import GameLoaderService

    yr = int(year) if year is not None else int(CURRENT_YEAR)
    lid = int(league_id)
    db = DatabaseManager(DB_PATH)
    client = SStatsClient(base_url=cfg.BASE_URL, api_key=getattr(cfg, "API_KEY", None))
    loader = GameLoaderService(client, db, rate_limit_ms=300)
    try:
        stats = loader.load_games_for_league(lid, yr, load_details=True, skip_existing=True)
    finally:
        try:
            db.close()
        except Exception:
            pass
    invalidate_overview_cache()
    try:
        from services.form2_service import recompute_league_season

        recompute_league_season(_conn(), lid, yr)
    except Exception:
        pass
    return {
        "ok": True,
        "league_id": lid,
        "year": yr,
        **stats,
    }


def league_detail(
    league_id: int,
    phase: str = "all",
    year: Optional[int] = None,
) -> Dict[str, Any]:
    conn = _conn()
    years = list(EURO_YEARS) if league_id in EURO_LEAGUE_IDS else list(DEFAULT_YEARS)
    available_years = _available_season_years(conn, league_id)
    series = []
    for y in years:
        if league_id in EURO_LEAGUE_IDS:
            st = stats_for_league_year(conn, league_id, int(y), phase)
            st.pop("_totals", None)
        else:
            st = league_year_stats(conn, league_id, int(y))
        series.append(
            {
                "year": y,
                "games": st.get("n") or st.get("total_finished") or 0,
                "over25": _parse_pct(st.get("over25")),
                "over35": _parse_pct(st.get("over35")),
                "over45": _parse_pct(st.get("over45")),
                "over55": _parse_pct(st.get("over55")),
            }
        )
    today_games = []
    if league_id in EURO_LEAGUE_IDS:
        today_games = fetch_today_games(conn, league_id, phase)
    else:
        today_str = datetime.now().strftime("%Y-%m-%d")
        pending = SQL_FILTER_STILL_PENDING
        rows = conn.execute(
            f"""
            SELECT id, date, round_name, home_team_name, away_team_name, status_name
            FROM (
                SELECT id, date, round_name, home_team_name, away_team_name, status_name,
                       status, home_ft_result, away_ft_result
                FROM upcoming_games
                WHERE league_id=? AND substr(date,1,10)=? {pending}
                UNION
                SELECT id, date, round_name, home_team_name, away_team_name, status_name,
                       status, home_ft_result, away_ft_result
                FROM games
                WHERE league_id=? AND substr(date,1,10)=? {pending}
            ) ORDER BY date ASC
            """,
            (league_id, today_str, league_id, today_str),
        ).fetchall()
        today_games = [dict(r) for r in rows]

    # Saison für Spiele-Liste: Query-Jahr, sonst neueste mit Daten, sonst CURRENT_YEAR
    if year is not None:
        games_year = int(year)
    elif available_years:
        games_year = int(available_years[0])
    else:
        games_year = int(CURRENT_YEAR)

    games = _finished_games_for_year(conn, league_id, games_year, phase=phase)

    return {
        "league_id": league_id,
        "phase": phase,
        "years": years,
        "available_years": available_years,
        "games_year": games_year,
        "games": games,
        "games_n": len(games),
        "series": series,
        "today_games": [
            {
                "id": g.get("id"),
                "date": g.get("date"),
                "round": g.get("round_name") or g.get("round"),
                "home": g.get("home_team_name"),
                "away": g.get("away_team_name"),
                "status": g.get("status_name") or "Upcoming",
            }
            for g in today_games
        ],
    }
