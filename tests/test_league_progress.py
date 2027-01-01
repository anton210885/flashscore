"""Liga-Verlauf: python -m pytest tests/test_league_progress.py"""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services import web_league_service as svc  # noqa: E402


def test_saisons_und_spiele_aeltestes_zuerst(monkeypatch):
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        """CREATE TABLE games (id INTEGER, league_id INTEGER, season_year INTEGER, date TEXT, status INTEGER,
        status_name TEXT, home_team_name TEXT, away_team_name TEXT, home_ft_result INTEGER, away_ft_result INTEGER,
        calculated_xg_home REAL, calculated_xg_away REAL, round_name TEXT,
        over_25 INTEGER, over_35 INTEGER, over_45 INTEGER, total_goals INTEGER)"""
    )
    rows = [
        (1, 9999, 2025, "2025-08-02", 8, 2, 1),
        (2, 9999, 2025, "2025-08-01", 8, 0, 0),
        (3, 9999, 2024, "2024-08-01", 8, 3, 2),
        (4, 9999, 2025, "2025-08-03", 3, 1, 0),  # läuft noch
        (5, 8888, 2025, "2025-08-01", 8, 1, 0),  # andere Liga
    ]
    conn.executemany(
        "INSERT INTO games (id, league_id, season_year, date, status, home_ft_result, away_ft_result) VALUES (?,?,?,?,?,?,?)",
        rows,
    )
    monkeypatch.setattr(svc, "_conn", lambda: conn)
    r = svc.league_progress(9999)
    assert [s["year"] for s in r["seasons"]] == [2024, 2025]
    assert [(g["date"], g["home_score"]) for g in r["seasons"][1]["games"]] == [("2025-08-01", 0), ("2025-08-02", 2)]


def test_aktuelle_over_serie_ab_neuestem_spiel():
    # neueste zuerst: 3, 4, 5 Tore, davor ein Spiel mit 2
    assert [svc.current_over_streak([3, 4, 5, 2, 6], x) for x in (2.5, 3.5, 4.5)] == [3, 0, 0]
    assert svc.current_over_streak([], 2.5) == 0
