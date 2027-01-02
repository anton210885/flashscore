"""Echtes xG: python -m pytest tests/test_real_xg.py"""
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services import real_xg_service as rx  # noqa: E402


def game(i, home, away, xh=None, xa=None, goals=(1, 0)):
    return {"id": i, "date": f"2025-08-{i:02d}", "home_id": home, "away_id": away, "home": str(home), "away": str(away),
            "round": None, "home_goals": goals and goals[0], "away_goals": goals and goals[1], "xg_home": xh, "xg_away": xa}


def test_stand_vor_anpfiff_ohne_das_spiel_selbst():
    rows, teams = rx.snapshots([
        game(1, 1, 2, 0.8, 0.5), game(2, 3, 1, 1.0, 1.1), game(3, 1, 3, 3.2, 0.6),
        game(4, 1, 2),  # beendet, aber ohne xG
        game(5, 1, 2, goals=None),
    ])
    assert rows[0]["all"]["home"] == {"n": 0, "played": 0, "xg_avg": None, "xg_med": None, "xga_avg": None, "xga_med": None}
    assert rows[0]["all"]["med"] is None
    h = rows[4]["all"]["home"]
    assert (h["n"], h["played"], h["xg_avg"], h["xg_med"]) == (3, 4, 1.7, 1.1)
    assert (h["xga_avg"], h["xga_med"]) == (0.7, 0.6)  # xGA = xG der Gegner: 0.5, 1.0, 0.6
    # nur Heimspiele von Team 1, nur Auswärtsspiele von Team 2
    v = rows[4]["venue"]
    assert (v["home"]["xg_med"], v["away"]["xg_med"], v["away"]["xga_med"]) == (2.0, 0.5, 0.8)
    assert v["med"] == [1.4, 0.525]  # (2.0+0.8)/2 und (0.5+0.55)/2
    assert teams[1].form()["n"] == 3  # kommendes Spiel zählt nicht


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript("""
        CREATE TABLE games (id INTEGER PRIMARY KEY, date TEXT, status INTEGER, status_name TEXT, home_ft_result INTEGER,
            away_ft_result INTEGER, calculated_xg_home REAL);
        CREATE TABLE game_statistics (game_id INTEGER PRIMARY KEY, total_shots_home INTEGER, expected_goals_home REAL, expected_goals_away REAL);
        CREATE TABLE fetch_attempts (game_id INTEGER, job TEXT, tries INTEGER DEFAULT 0, last_try TEXT, next_try TEXT, PRIMARY KEY (game_id, job));
        INSERT INTO games VALUES (1,'2024-01-01',8,'',1,0,0.9), (2,'2024-02-01',8,'',1,0,0.9), (3,'2024-03-01',8,'',1,0,0.9),
            (4,'2022-09-01',8,'',1,0,0.9), (5,'2024-04-01',3,'',1,0,0.9), (6,'2024-05-01',8,'',1,0,0.9);
        INSERT INTO game_statistics VALUES (1, 12, NULL, NULL), (6, 9, 1.5, 0.4);
    """)
    return c


class Client:
    def __init__(self, xg):
        self.xg, self.asked = xg, []

    def get_game(self, gid):
        self.asked.append(gid)
        v = self.xg[gid]
        if isinstance(v, Exception):
            raise v
        return {"data": {"statistics": {"calculatedXgHome": 9, "calculatedXgAway": 9, "expectedGoalsHome": v and v[0], "expectedGoalsAway": v and v[1]}}}


def test_luecken_laden(conn):
    client = Client({1: (1.2, 0.3), 2: None, 3: (0.0, 0.7)})
    stats = rx.load_missing(client, conn, keep_going=lambda: True, log=lambda m: None, sleep=lambda s: None)
    assert client.asked == [3, 2, 1]  # neueste zuerst; 2022, laufende und vorhandene Spiele nicht
    assert (stats["loaded"], stats["without"]) == (2, 1)
    rows = dict((r[0], r[1:]) for r in conn.execute("SELECT * FROM game_statistics"))
    assert rows == {1: (12, 1.2, 0.3), 3: (None, 0.0, 0.7), 6: (9, 1.5, 0.4)}  # Schüsse und alte Werte bleiben
    assert rx.missing_count(conn) == 0  # Spiel 2 wird nicht jede Nacht neu gefragt


def test_rate_limit_laesst_spiel_offen(conn):
    left = iter([True, True, True, False, False])
    slept = []
    client = Client({i: Exception("429 Too Many Requests") for i in (1, 2, 3)})
    rx.load_missing(client, conn, keep_going=lambda: next(left), log=lambda m: None, sleep=slept.append)
    assert client.asked == [3, 2] and slept == [1.0, 60, 1.0, 120] and rx.missing_count(conn) == 3
