"""Serien-Status: Was bringt die NÄCHSTE Wette, nachdem eine Strategie n-mal verloren/gewonnen hat?

Datenbasis (beides schon vorhanden, nichts wird neu erfunden):
  backtest     Abfolge [[Anpfiff, Profit], …] aus verification_strategy_stats.seq_json (1 Einheit je Wette)
  verification vor dem Spiel festgehaltene und abgerechnete Wetten aus verification_bets

Für jede Wette zählen nur Spiele, deren Ergebnis vor ihrem Anpfiff feststand:
Anpfiff des früheren Spiels + GAME_DURATION_SEC <= Anpfiff dieser Wette.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

GAME_DURATION_SEC = 2 * 3600  # Fussball: 90 Min. + Pause + Nachspielzeit
MAX_STEP = 5  # letzte Stufe = „ab 5x“
BASES = ("backtest", "verification")

# Wette: (Anpfiff als Unix-Zeit, Profit, Einsatz). Profit 0 = Push / Einsatz zurück.
Bet = Tuple[float, float, float]


def _next_streak(streak: int, profit: float) -> int:
    """> 0 Gewinne in Folge, < 0 Niederlagen in Folge. Push ändert nichts."""
    if profit > 0:
        return streak + 1 if streak > 0 else 1
    if profit < 0:
        return streak - 1 if streak < 0 else -1
    return streak


def streaks_before(bets: Sequence[Bet], duration: float = GAME_DURATION_SEC) -> List[int]:
    """Serie direkt vor jeder Wette (bets nach Anpfiff sortiert); 0 = noch keine Serie."""
    out: List[int] = []
    known = streak = 0
    for kickoff, _, _ in bets:
        while known < len(bets) and bets[known][0] + duration <= kickoff:
            streak = _next_streak(streak, bets[known][1])
            known += 1
        out.append(streak)
    return out


def _stats(bets: Iterable[Bet]) -> Dict[str, Any]:
    rows = list(bets)
    won = sum(1 for b in rows if b[1] > 0)
    lost = sum(1 for b in rows if b[1] < 0)
    profit = sum(b[1] for b in rows)
    stake = sum(b[2] for b in rows)
    return {
        "n": len(rows),
        "won": won,
        "lost": lost,
        "push": len(rows) - won - lost,
        "hit_rate": round(won / (won + lost) * 100, 1) if won + lost else None,
        "profit": round(profit, 2),
        "roi": round(profit / stake * 100, 1) if stake else None,
    }


def series_stats(bets: Iterable[Bet], duration: float = GAME_DURATION_SEC) -> Dict[str, Any]:
    """Kennzahlen je Stufe („nach n-mal verloren/gewonnen“) plus aktuelle, längste Serien und Gesamt."""
    rows = sorted(bets, key=lambda b: b[0])  # stabil: gleiche Zeit behält die gelieferte Reihenfolge
    steps: Dict[str, List[List[Bet]]] = {k: [[] for _ in range(MAX_STEP)] for k in ("loss", "win")}
    for bet, before in zip(rows, streaks_before(rows, duration)):
        if before:
            steps["win" if before > 0 else "loss"][min(abs(before), MAX_STEP) - 1].append(bet)
    streak = max_win = max_loss = 0
    for _, profit, _ in rows:
        streak = _next_streak(streak, profit)
        max_win, max_loss = max(max_win, streak), max(max_loss, -streak)
    return {
        "after_loss": [_stats(s) for s in steps["loss"]],
        "after_win": [_stats(s) for s in steps["win"]],
        "current": streak,
        "max_win": max_win,
        "max_loss": max_loss,
        "total": _stats(rows),
        "first": rows[0][0] if rows else None,
        "last": rows[-1][0] if rows else None,
    }


def _backtest_bets(conn: sqlite3.Connection) -> Tuple[Dict[str, List[Bet]], Dict[str, Optional[str]]]:
    bets: Dict[str, List[Bet]] = {}
    updated: Dict[str, Optional[str]] = {}
    for sid, seq, at in conn.execute("SELECT strategy_id, seq_json, updated_at FROM verification_strategy_stats"):
        bets[sid] = [(float(t), float(p), 1.0) for t, p in json.loads(seq or "null") or []]
        updated[sid] = at
    return bets, updated


def _verification_bets(conn: sqlite3.Connection) -> Dict[str, List[Bet]]:
    from services.verification_service import _epoch

    bets: Dict[str, List[Bet]] = {}
    for sid, date, profit, void in conn.execute(
        """SELECT strategy_id, date, profit, void_reason FROM verification_bets
           WHERE settled_at IS NOT NULL ORDER BY date, game_id"""
    ):
        t = _epoch(date)
        if t is None or (profit is None and void is None):
            continue
        bets.setdefault(sid, []).append((t, 0.0 if void is not None else float(profit), 1.0))
    return bets


def report(conn: sqlite3.Connection, presets: Sequence[Dict[str, Any]], basis: str = "backtest") -> Dict[str, Any]:
    from services import strategy_service as strat
    from services.verification_service import ensure_schema

    if basis not in BASES:
        raise ValueError(f"Unbekannte Datenbasis: {basis}")
    ensure_schema(conn)
    updated: Dict[str, Optional[str]] = {}
    if basis == "backtest":
        by_id, updated = _backtest_bets(conn)
    else:
        by_id = _verification_bets(conn)
    rows = [
        {
            "id": p.get("id"),
            "name": p.get("name"),
            "markets": strat.selected_markets_from_filters(p.get("filters") or {}),
            "updated_at": updated.get(p.get("id")),
            **series_stats(by_id.get(p.get("id")) or []),
        }
        for p in presets
        if p.get("id")
    ]
    return {"ok": True, "basis": basis, "duration_min": GAME_DURATION_SEC // 60, "strategies": rows}
