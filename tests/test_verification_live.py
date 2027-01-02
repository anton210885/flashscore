"""Stand offener Wetten: python -m pytest tests/test_verification_live.py"""
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services import verification_service as v  # noqa: E402


@pytest.mark.parametrize(
    "status_name, phase, label",
    [
        ("Postponed", "postponed", "verschoben"),
        ("Abandoned", "postponed", "abgebrochen"),
        ("Cancelled", "postponed", "abgesagt"),
        ("Not Started", "scheduled", "Not Started"),
    ],
)
def test_ausgefallene_spiele_sind_nicht_bevorstehend(status_name, phase, label):
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE games (id, home_ft_result, away_ft_result)")
    conn.execute("CREATE TABLE upcoming_games (id, status, status_name, elapsed, home_result, away_result)")
    conn.execute("INSERT INTO upcoming_games VALUES (1, 16, ?, NULL, 1, 0)", (status_name,))
    info = v._live_info(conn, {"game_id": 1, "date": "2026-12-19T20:30:00+01:00", "market": "Away"})
    assert (info["phase"], info["label"]) == (phase, label)
