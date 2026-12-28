"""Serien-Status: python -m pytest tests/test_series_status.py"""
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services import series_status_service as s  # noqa: E402

H = 3600
RESULT = {"V": -1.0, "G": 1.0, "P": 0.0}  # Quote 2.0, Einsatz 1


def seq(text, gap=24 * H):
    return [(i * gap, RESULT[c], 1.0) for i, c in enumerate(text.split())]


def step(res, kind, n):
    return res[f"after_{kind}"][n - 1]


def test_beispiel_vvggv():
    r = s.series_stats(seq("V V G G V"))
    assert step(r, "loss", 1)["profit"] == -1
    assert step(r, "loss", 2)["profit"] == 1
    assert step(r, "win", 1)["profit"] == 1
    assert step(r, "win", 2)["profit"] == -1
    assert sum(x["n"] for x in r["after_loss"] + r["after_win"]) == 4  # die erste hat keine Serie
    assert (r["current"], r["max_win"], r["max_loss"]) == (-1, 2, 2)
    assert r["total"]["profit"] == -1 and r["total"]["roi"] == -20.0


def test_push_aendert_serie_nicht():
    assert s.streaks_before(seq("V V P G")) == [0, -1, -2, -2]
    assert s.streaks_before(seq("G P P G")) == [0, 1, 1, 1]
    r = s.series_stats(seq("V V P G"))
    assert step(r, "loss", 2)["push"] == 1 and step(r, "loss", 2)["won"] == 1
    assert r["max_loss"] == 2


def test_push_am_anfang_ist_keine_serie():
    assert s.streaks_before(seq("P V G")) == [0, 0, -1]


def test_gleichzeitige_spiele_kennen_sich_nicht():
    bets = [(0, -1.0, 1.0), (24 * H, -1.0, 1.0), (24 * H, 1.0, 1.0)]
    assert s.streaks_before(bets) == [0, -1, -1]


def test_ueberlappung_und_grenze_der_spieldauer():
    d = s.GAME_DURATION_SEC
    assert s.streaks_before([(0, -1.0, 1.0), (d - 1, 1.0, 1.0)]) == [0, 0]
    assert s.streaks_before([(0, -1.0, 1.0), (d, 1.0, 1.0)]) == [0, -1]


def test_ab_5x_sammelt_alle_laengeren_serien():
    r = s.series_stats(seq("V V V V V V V G"))
    assert [x["n"] for x in r["after_loss"]] == [1, 1, 1, 1, 3]
    assert step(r, "loss", 5)["won"] == 1 and step(r, "loss", 5)["lost"] == 2


def test_reihenfolge_und_einsatz():
    r = s.series_stats([(48 * H, 3.0, 2.0), (0, -2.0, 2.0)])  # unsortiert geliefert
    assert step(r, "loss", 1)["profit"] == 3 and step(r, "loss", 1)["roi"] == 150.0


def test_leer():
    r = s.series_stats([])
    assert r["current"] == 0 and r["total"]["n"] == 0 and r["total"]["roi"] is None


def test_report_beide_datenbasen():
    from services import verification_service as v

    conn = sqlite3.connect(":memory:")
    v.ensure_schema(conn)
    conn.execute(
        "INSERT INTO verification_strategy_stats (strategy_id, seq_json) VALUES ('a', ?)",
        ("[[0, -1], [86400, 1.5]]",),
    )
    ins = """INSERT INTO verification_bets (strategy_id, game_id, market, date, won, profit, settled_at, void_reason)
             VALUES ('a', ?, 'Home', ?, ?, ?, ?, ?)"""
    conn.execute(ins, (1, "2026-01-01T15:00:00+00:00", 0, -1.0, "x", None))
    conn.execute(ins, (2, "2026-01-02T15:00:00+00:00", None, 0.0, "x", "abgesagt"))
    conn.execute(ins, (3, "2026-01-03T15:00:00+00:00", 1, 0.8, "x", None))
    conn.execute(ins, (4, "2026-01-04T15:00:00+00:00", None, None, None, None))  # offen: zählt nicht
    presets = [{"id": "a", "name": "A", "filters": {"market_home": True}}, {"id": "b", "name": "B"}]
    bt = s.report(conn, presets)["strategies"]
    assert bt[0]["markets"] == ["Home"] and bt[0]["after_loss"][0]["profit"] == 1.5
    assert bt[1]["total"]["n"] == 0
    fw = s.report(conn, presets, "verification")["strategies"][0]
    assert fw["total"]["n"] == 3 and fw["total"]["push"] == 1
    assert fw["after_loss"][0]["profit"] == 0.8 and fw["current"] == 1
    with pytest.raises(ValueError):
        s.report(conn, presets, "quatsch")


def _league_db():
    from services import verification_service as v

    conn = sqlite3.connect(":memory:")
    v.ensure_schema(conn)
    day = lambda d: f"2026-01-0{d}T15:00:00+00:00"  # noqa: E731
    results = [  # unsortiert; die Wette ohne Profit zählt nirgends
        {"date": day(3), "profit": 1.0, "country": "Schweiz", "league": "Super League"},
        {"date": day(1), "profit": -1.0, "country": "Schweiz", "league": "Super League"},
        {"date": day(2), "profit": 0.5, "country": "Italien", "league": "Serie B"},
        {"date": day(4), "profit": None, "country": "Italien", "league": "Serie B"},
    ]
    seq, _ = v._seq_and_status_stats(results)
    return conn, seq, v._seq_leagues(results)


def _save(conn, seq, leagues):
    import json

    conn.execute(
        "INSERT INTO verification_strategy_stats (strategy_id, seq_json, leagues_json) VALUES ('a', ?, ?)",
        (json.dumps(seq), json.dumps(leagues) if leagues else None),
    )


def test_serie_laeuft_nur_innerhalb_der_liga():
    conn, seq, leagues = _league_db()
    _save(conn, seq, leagues)
    r = s.league_report(conn, {"id": "a", "name": "A"})
    assert [(x["name"], x["total"]["n"]) for x in r["strategies"]] == [("Schweiz · Super League", 2), ("Italien · Serie B", 1)]
    # Der Gewinn in Italien dazwischen unterbricht die Serie in der Schweiz nicht
    assert r["strategies"][0]["after_loss"][0]["profit"] == 1.0
    assert r["strategies"][1]["total"]["profit"] == 0.5
    whole = s.report(conn, [{"id": "a"}])["strategies"][0]
    assert whole["total"]["n"] == sum(x["total"]["n"] for x in r["strategies"])


def test_ligen_noch_nicht_gespeichert():
    conn, seq, _ = _league_db()
    _save(conn, seq, None)
    r = s.league_report(conn, {"id": "a"})
    assert r["pending"] and r["strategies"] == []


def test_minus_status_zaehlt_hoch_und_nach_gewinn_auf_null():
    bets = seq("V V G V P V")
    t = [b[0] for b in bets]
    # letzter Wert: offene Wette danach
    assert s.losses_before(t + [6 * 24 * H], [(b[0], b[1]) for b in bets]) == [0, 1, 2, 0, 1, 1, 2]


def test_minus_status_kennt_nur_beendete_spiele():
    done = [(0, -1.0), (0, -1.0), (H, 1.0)]
    assert s.losses_before([0, H, 2 * H, 3 * H, None], done) == [0, 0, 2, 0, None]


def test_spiele_die_zum_minus_status_gefuehrt_haben():
    bets = seq("V G V P V V")
    t = [b[0] for b in bets] + [9 * 24 * H, None]
    chains = s.loss_chains(t, [(b[0], b[1]) for b in bets])
    # Status 0 zeigt den letzten Gewinn, Push (Index 3) zählt nicht mit
    assert chains == [(0, []), (1, [0]), (0, [1]), (1, [2]), (1, [2]), (2, [2, 4]), (3, [2, 4, 5]), None]
