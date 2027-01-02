"""Verifikation: Strategie-Treffer vor dem Spiel festhalten und nach dem Spiel abrechnen.

Ab dem ersten Scan wird jedes bevorstehende Spiel, das zu einer gespeicherten Strategie
passt, mit Quote und Strategie-Einstellungen gespeichert (wie eine platzierte Wette).
Passt es später nicht mehr (z. B. Quote verschoben), bleibt es drin — still_matches = 0.
Nach dem Spiel kommt das Endergebnis aus `games`; abgerechnet wird mit der Quote,
die die Strategie verwendet (odds_type opening/closing).
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from services import series_status_service
from services import strategy_presets_service as presets_svc
from services import strategy_service as strat
from services import swisslos_odds_service
from services import swisslos_service as swisslos

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS verification_bets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_id TEXT NOT NULL,
    strategy_name TEXT,
    filters_json TEXT,
    game_id INTEGER NOT NULL,
    market TEXT NOT NULL,
    date TEXT,
    country TEXT,
    league TEXT,
    home TEXT,
    away TEXT,
    odds_type TEXT,
    odds_first REAL,
    odds_opening REAL,
    odds_closing REAL,
    first_seen_at TEXT,
    last_seen_at TEXT,
    still_matches INTEGER NOT NULL DEFAULT 1,
    home_score INTEGER,
    away_score INTEGER,
    won INTEGER,
    profit REAL,
    settled_at TEXT,
    UNIQUE(strategy_id, game_id, market)
);
CREATE INDEX IF NOT EXISTS idx_verification_open ON verification_bets(settled_at, game_id);
CREATE TABLE IF NOT EXISTS placed_bets (
    bet_id INTEGER PRIMARY KEY,
    odds REAL NOT NULL,
    stake REAL NOT NULL,
    note TEXT,
    placed_at TEXT
);
CREATE TABLE IF NOT EXISTS verification_strategy_stats (
    strategy_id TEXT PRIMARY KEY,
    strategy_name TEXT,
    backtest_n INTEGER,
    backtest_roi REAL,
    updated_at TEXT
);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_SQL)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(verification_strategy_stats)")}
    if "history_json" not in cols:
        conn.execute("ALTER TABLE verification_strategy_stats ADD COLUMN history_json TEXT")
    if "seq_json" not in cols:  # Backtest-Abfolge [[Zeit, Profit], …] für den Serien-Status
        conn.execute("ALTER TABLE verification_strategy_stats ADD COLUMN seq_json TEXT")
    if "leagues_json" not in cols:  # Liga je Eintrag von seq_json (gleiche Reihenfolge)
        conn.execute("ALTER TABLE verification_strategy_stats ADD COLUMN leagues_json TEXT")
    bet_cols = {r[1] for r in conn.execute("PRAGMA table_info(verification_bets)")}
    if "strategy_version" not in bet_cols:
        conn.execute("ALTER TABLE verification_bets ADD COLUMN strategy_version INTEGER")
    # Storniert (verschoben ohne neuen Termin, kein Endergebnis): settled_at gesetzt, won NULL, profit 0
    if "void_reason" not in bet_cols:
        conn.execute("ALTER TABLE verification_bets ADD COLUMN void_reason TEXT")
    conn.commit()


# ── Serien-Status: Serie der Strategie direkt vor einem Spiel, relativ zu ihren eigenen Serien ──
STATUS_GROUPS = (
    ("lauf", "🟢 Lauf", "nach Gewinn(en)"),
    ("normal", "⚪ Normal", "1 bis Median-Verlustserie"),
    ("erhoeht", "🟡 Erhöht", "über Median bis ~75 % der Max-Serie"),
    ("kritisch", "🔴 Kritisch", "ab ~75 % der Max-Serie"),
    ("rekord", "⚫ Rekord", "länger als die bisherige Max-Serie"),
)
STATUS_LABEL = {k: lab for k, lab, _ in STATUS_GROUPS}
SEQ_KEEP = 3000


def status_group(streak: Optional[int], med_loss: Any, max_loss: Any) -> Optional[str]:
    """streak > 0: Gewinne in Folge, < 0: Niederlagen in Folge (vor dem Spiel)."""
    import math

    if not streak:
        return None
    if streak > 0:
        return "lauf"
    k = -int(streak)
    m = float(med_loss) if med_loss else 2.0
    mx = int(max_loss or 0)
    if mx and k > mx:
        return "rekord"
    if k <= m:
        return "normal"
    if k <= max(m, math.ceil(0.75 * mx)):
        return "erhoeht"
    return "kritisch"


def _epoch(d: Any) -> Optional[float]:
    try:
        x = datetime.fromisoformat(str(d).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if x.tzinfo is None:
        x = x.replace(tzinfo=timezone.utc)
    return x.timestamp()


def _seq_and_status_stats(results: List[Dict[str, Any]], med_loss: Any = None, max_loss: Any = None) -> Tuple[List, Dict[str, Any]]:
    """Abfolge (Zeit, Profit) + ROI je Status-Gruppe über den ganzen Backtest.

    Ohne Rückblick: Für jedes Spiel gelten Median/Max nur aus den Serien, die davor schon
    abgeschlossen waren (sonst endet jede „kritische“ Serie zwangsläufig bald — geschönt).
    """
    import statistics

    seq = sorted(
        ((t, float(r["profit"])) for r in results if r.get("profit") is not None and (t := _epoch(r.get("date"))) is not None),
        key=lambda x: x[0],
    )
    agg: Dict[str, List[float]] = {}
    streak = 0
    losing_runs: List[int] = []  # abgeschlossene Verlustserien bis hierher
    i = 0
    while i < len(seq):  # Spiele zur gleichen Zeit kennen ihre Ergebnisse gegenseitig nicht
        j = i
        while j < len(seq) and seq[j][0] == seq[i][0]:
            j += 1
        if len(losing_runs) >= 5:  # erst ab ein paar Serien ist Median/Max aussagekräftig
            real = [x for x in losing_runs if x >= 2]
            g = status_group(streak, statistics.median(real) if real else None, max(losing_runs))
            if g:
                for _, p in seq[i:j]:
                    agg.setdefault(g, []).append(p)
        for _, p in seq[i:j]:
            win = p > 0
            if win and streak < 0:
                losing_runs.append(-streak)
            streak = (streak + 1 if streak > 0 else 1) if win else (streak - 1 if streak < 0 else -1)
        i = j
    by = {
        g: {"n": len(v), "profit": round(sum(v), 2), "roi_pct": round(sum(v) / len(v) * 100, 2)}
        for g, v in agg.items()
    }
    return [[int(t), round(p, 3)] for t, p in seq[-SEQ_KEEP:]], by


def league_name(country: Any, league: Any) -> str:
    return " · ".join(str(x) for x in (country, league) if x) or "ohne Liga"


def _seq_leagues(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Liga je Wette, gleiche Auswahl und Reihenfolge wie die Abfolge aus _seq_and_status_stats."""
    rows = sorted(
        ((t, league_name(r.get("country"), r.get("league"))) for r in results if r.get("profit") is not None and (t := _epoch(r.get("date"))) is not None),
        key=lambda x: x[0],
    )[-SEQ_KEEP:]
    names = sorted({n for _, n in rows})
    pos = {n: i for i, n in enumerate(names)}
    return {"names": names, "idx": [pos[n] for _, n in rows]}


def _streak_index(seq: List[List[float]]) -> Tuple[List[float], List[int]]:
    """Zeiten + Serie nach jedem Spiel (für schnelles Nachschlagen)."""
    ts, after, streak = [], [], 0
    for t, p in seq:
        win = p > 0
        streak = (streak + 1 if streak > 0 else 1) if win else (streak - 1 if streak < 0 else -1)
        ts.append(t)
        after.append(streak)
    return ts, after


def _streak_before(index: Tuple[List[float], List[int]], t: Optional[float]) -> int:
    """Serie aus allen Backtest-Spielen, die vor Zeitpunkt t angepfiffen wurden."""
    import bisect

    ts, after = index
    i = len(ts) if t is None else bisect.bisect_left(ts, t)
    return after[i - 1] if i else 0


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _not_started(date: Any) -> bool:
    try:
        ko = datetime.fromisoformat(str(date))
    except (TypeError, ValueError):
        return False
    if ko.tzinfo is None:
        return ko >= datetime.now()
    return ko >= datetime.now(timezone.utc)


def _ts(value: Any) -> Optional[datetime]:
    """ISO-Zeit -> zeitzonenbewusst (ohne Zone = Serverzeit)."""
    if not value:
        return None
    try:
        t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.astimezone()


# Ohne Endergebnis so lange nach Anstoss -> Wette storniert (Gewinn 0, zaehlt nicht in Quote/ROI)
VOID_AFTER_DAYS = 14
# Laeuft laut Datenquelle noch, Anstoss aber laenger her -> Stand ist veraltet
STALE_LIVE_HOURS = 4


def _void_reason(status_name: Any) -> str:
    sn = str(status_name or "").lower()
    if "postpon" in sn:
        return "verschoben, kein neuer Termin"
    if "cancel" in sn:
        return "abgesagt"
    if "abandon" in sn or "suspend" in sn or "interrupt" in sn:
        return "abgebrochen"
    return "kein Endergebnis von der Datenquelle"


def refresh_open(conn: sqlite3.Connection) -> Dict[str, int]:
    """Offene Wetten an verschobene/abgesagte Spiele anpassen.

    - Neuer Termin in upcoming_games -> Datum der Wette uebernehmen (bleibt offen).
    - Laenger als VOID_AFTER_DAYS ohne Endergebnis -> storniert (mit Grund).
    - Storniert, aber spaeter doch Endergebnis oder neuer Termin in der Zukunft -> wieder offen.
    """
    stats = {"rescheduled": 0, "voided": 0, "reopened": 0}
    now = datetime.now(timezone.utc)
    rows = conn.execute(
        """
        SELECT v.id, v.date, v.void_reason, u.date, u.status_name,
               EXISTS (SELECT 1 FROM games g WHERE g.id = v.game_id
                       AND g.home_ft_result IS NOT NULL AND g.away_ft_result IS NOT NULL)
        FROM verification_bets v
        LEFT JOIN upcoming_games u ON u.id = v.game_id
        WHERE v.settled_at IS NULL OR v.void_reason IS NOT NULL
        """
    ).fetchall()
    for vid, bet_date, void_reason, up_date, status_name, has_result in rows:
        bet_ko, up_ko = _ts(bet_date), _ts(up_date)
        future = up_ko is not None and up_ko > now
        if void_reason is not None:
            if has_result or future:
                conn.execute(
                    """UPDATE verification_bets SET settled_at = NULL, won = NULL, profit = NULL,
                       void_reason = NULL, date = COALESCE(?, date) WHERE id = ?""",
                    (up_date if future else None, vid),
                )
                stats["reopened"] += 1
            continue
        if up_ko is not None and bet_ko is not None and up_ko != bet_ko:
            conn.execute("UPDATE verification_bets SET date = ? WHERE id = ?", (up_date, vid))
            bet_ko = up_ko
            stats["rescheduled"] += 1
        if has_result or bet_ko is None or now - bet_ko < timedelta(days=VOID_AFTER_DAYS):
            continue
        conn.execute(
            """UPDATE verification_bets SET won = NULL, profit = 0, settled_at = ?, void_reason = ?
               WHERE id = ?""",
            (_now(), _void_reason(status_name), vid),
        )
        stats["voided"] += 1
    conn.commit()
    return stats


def assign_versions(conn: sqlite3.Connection, presets: List[Dict[str, Any]]) -> None:
    """Wetten ohne Version (vor der Versionierung erfasst) einmalig zuordnen.

    Gleiche Filter wie die Strategie jetzt → aktuelle Version, sonst 0 (ältere Version).
    """
    by_id = {p.get("id"): p for p in presets or [] if p.get("id")}
    rows = conn.execute(
        "SELECT id, strategy_id, filters_json FROM verification_bets WHERE strategy_version IS NULL"
    ).fetchall()
    for bet_id, sid, filters_json in rows:
        p = by_id.get(sid)
        if p is None:
            continue
        try:
            bet_filters = json.loads(filters_json or "{}")
        except ValueError:
            bet_filters = {}
        same = not presets_svc.filter_changes(bet_filters, p.get("filters"))
        conn.execute(
            "UPDATE verification_bets SET strategy_version = ? WHERE id = ?",
            (int(p.get("version") or 1) if same else 0, bet_id),
        )
    if rows:
        conn.commit()


def record_upcoming(conn: sqlite3.Connection, presets: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Bevorstehende Treffer aller Strategien eintragen bzw. Quoten aktualisieren."""
    from services import web_strategy_service as web_strat

    ensure_schema(conn)
    assign_versions(conn, presets)
    stats: Dict[str, Any] = {"strategies": 0, "new": 0, "updated": 0, "no_longer_matching": 0, "errors": []}
    now = _now()
    for p in presets or []:
        sid, name, filters = p.get("id"), p.get("name"), p.get("filters") or {}
        version = int(p.get("version") or 1)
        if not sid:
            continue
        buf: List[Dict[str, Any]] = []
        try:
            a = web_strat.analyze(filters, limit_results=200, collect_results_out=buf)
        except Exception as e:
            stats["errors"].append(f"{name}: {e}")
            continue
        if not a.get("ok"):
            stats["errors"].append(f"{name}: {a.get('error')}")
            continue
        stats["strategies"] += 1
        m = a.get("metrics") or {}
        hist = web_strat.history_stats(m)
        seq, by_status = _seq_and_status_stats(buf, hist.get("median_losing_streak_2"), hist.get("max_losing_streak"))
        hist["by_status"] = by_status
        conn.execute(
            """
            INSERT INTO verification_strategy_stats
                (strategy_id, strategy_name, backtest_n, backtest_roi, history_json, seq_json, leagues_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(strategy_id) DO UPDATE SET
                strategy_name = excluded.strategy_name,
                backtest_n = excluded.backtest_n,
                backtest_roi = excluded.backtest_roi,
                history_json = excluded.history_json,
                seq_json = excluded.seq_json,
                leagues_json = excluded.leagues_json,
                updated_at = excluded.updated_at
            """,
            (
                sid, name, int(m.get("n") or 0), m.get("roi_pct"),
                json.dumps(hist), json.dumps(seq), json.dumps(_seq_leagues(buf), ensure_ascii=False), now,
            ),
        )
        up = a.get("upcoming") or {}
        if up.get("skipped"):
            continue
        odds_type = str(filters.get("odds_type") or "closing")
        filters_json = json.dumps(filters, ensure_ascii=False, sort_keys=True)
        seen = set()
        for x in up.get("matches") or []:
            if not _not_started(x.get("date")) or x.get("game_id") is None:
                continue
            key = (int(x["game_id"]), str(x.get("market")))
            seen.add(key)
            known = conn.execute(
                "SELECT 1 FROM verification_bets WHERE strategy_id = ? AND game_id = ? AND market = ?",
                (sid, key[0], key[1]),
            ).fetchone()
            cur = conn.execute(
                """
                INSERT INTO verification_bets (
                    strategy_id, strategy_name, filters_json, game_id, market, date, country,
                    league, home, away, odds_type, odds_first, odds_opening, odds_closing,
                    first_seen_at, last_seen_at, still_matches, strategy_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                ON CONFLICT(strategy_id, game_id, market) DO UPDATE SET
                    date = excluded.date,
                    -- Passt das offene Spiel auch zur neuen Version, gehört es zu ihr
                    filters_json = excluded.filters_json,
                    strategy_version = excluded.strategy_version,
                    odds_opening = COALESCE(excluded.odds_opening, verification_bets.odds_opening),
                    odds_closing = COALESCE(excluded.odds_closing, verification_bets.odds_closing),
                    last_seen_at = excluded.last_seen_at,
                    still_matches = 1
                WHERE verification_bets.settled_at IS NULL
                """,
                (
                    sid, name, filters_json, key[0], key[1], x.get("date"), x.get("country"),
                    x.get("league"), x.get("home"), x.get("away"), odds_type, x.get("odds"),
                    x.get("odds_opening"), x.get("odds_closing"), now, now, version,
                ),
            )
            if cur.rowcount:
                stats["updated" if known else "new"] += 1
        # Noch offene, nicht angepfiffene Einträge, die diesmal nicht mehr passen: behalten, markieren
        for gid, market, date in conn.execute(
            """
            SELECT game_id, market, date FROM verification_bets
            WHERE strategy_id = ? AND settled_at IS NULL AND still_matches = 1
            """,
            (sid,),
        ).fetchall():
            if (int(gid), str(market)) not in seen and _not_started(date):
                conn.execute(
                    "UPDATE verification_bets SET still_matches = 0 WHERE strategy_id = ? AND game_id = ? AND market = ?",
                    (sid, gid, market),
                )
                stats["no_longer_matching"] += 1
        conn.commit()
    return stats


def settle(conn: sqlite3.Connection) -> Dict[str, int]:
    """Offene Einträge mit Endergebnis aus `games` abrechnen (vorher Verschiebungen nachziehen)."""
    ensure_schema(conn)
    changes = refresh_open(conn)
    rows = conn.execute(
        """
        SELECT v.id, v.market, v.odds_type, v.odds_first, v.odds_opening, v.odds_closing,
               g.home_ft_result, g.away_ft_result
        FROM verification_bets v
        JOIN games g ON g.id = v.game_id
        WHERE v.settled_at IS NULL
          AND g.home_ft_result IS NOT NULL AND g.away_ft_result IS NOT NULL
        """
    ).fetchall()
    settled = 0
    now = _now()
    for vid, market, odds_type, o_first, o_open, o_close, h, a in rows:
        odds = (o_open if odds_type == "opening" else o_close) or o_first
        profit = strat.settle_market(market, h, a, odds)
        if profit is None:
            continue
        conn.execute(
            """
            UPDATE verification_bets
            SET home_score = ?, away_score = ?, won = ?, profit = ?, settled_at = ?
            WHERE id = ?
            """,
            (int(h), int(a), 1 if profit > 0 else 0, float(profit), now, vid),
        )
        settled += 1
    conn.commit()
    return {"settled": settled, "open_with_result": len(rows), **changes}


def _live_info(conn: sqlite3.Connection, bet: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Stand eines offenen Spiels: läuft (Minute, Zwischenstand) oder beendet, aber noch nicht abgerechnet.

    Quelle: upcoming_games (Sync alle 3 Min.) bzw. games nach Spielende — keine API-Abfrage.
    """
    from services.match_status import FINISHED_STATUS_CODES, LIVE_STATUS_CODES

    gid = bet["game_id"]
    g = conn.execute(
        "SELECT home_ft_result, away_ft_result FROM games WHERE id = ?", (gid,)
    ).fetchone()
    if g and g[0] is not None and g[1] is not None:
        h, a, phase, minute, label = int(g[0]), int(g[1]), "finished", None, "beendet"
    else:
        u = conn.execute(
            """
            SELECT status, status_name, elapsed, home_result, away_result
            FROM upcoming_games WHERE id = ?
            """,
            (gid,),
        ).fetchone()
        if not u:
            return None
        status, status_name, elapsed, h, a = u
        try:
            code = int(status) if status is not None else None
        except (TypeError, ValueError):
            code = None
        if "postpon" in str(status_name or "").lower():
            return {"phase": "postponed", "label": "verschoben"}
        # Findet nicht (mehr) statt: wartet auf Nachholtermin oder Storno, ist also kein kommendes Spiel
        if any(w in str(status_name or "").lower() for w in ("abandon", "cancel")):
            return {"phase": "postponed", "label": _void_reason(status_name)}
        # Statuscode allein ist unzuverlässig (Code 2 kommt auch als „Not Started“)
        if _not_started(bet.get("date")) or "not started" in str(status_name or "").lower():
            return {"phase": "scheduled", "label": status_name or None}
        if code in FINISHED_STATUS_CODES:
            phase = "finished"
        elif code in LIVE_STATUS_CODES:
            phase = "live"
        else:
            return {"phase": "scheduled", "label": status_name or None}
        minute, label = elapsed, status_name
        ko = _ts(bet.get("date"))
        if phase == "live" and ko is not None and datetime.now(timezone.utc) - ko > timedelta(hours=STALE_LIVE_HOURS):
            # Datenquelle liefert seit Stunden denselben Live-Stand -> kein verlässlicher Endstand
            return {"phase": "stale", "label": "kein Endstand", "minute": elapsed, "home": h, "away": a}
        if h is None or a is None:
            return {"phase": phase, "label": label, "minute": minute}
    odds = bet.get("odds_used") or 2.0
    profit = strat.settle_market(bet["market"], h, a, odds)
    return {
        "phase": phase,
        "label": label,
        "minute": minute,
        "home": h,
        "away": a,
        "winning": None if profit is None else profit > 0,
    }


def _forward_stats(done: List[Dict[str, Any]]) -> Dict[str, Any]:
    st = strat.compute_streaks(done)
    return {
        "losing_streak": st["current_losing_streak"],
        "winning_streak": st["current_winning_streak"],
        "max_losing_streak": st["max_losing_streak"],
        "max_winning_streak": st["max_winning_streak"],
        "median_losing_streak": st["median_losing_streak"],
        "median_winning_streak": st["median_winning_streak"],
        "n_losing_streaks": st["n_losing_streaks"],
        "n_winning_streaks": st["n_winning_streaks"],
    }


def report(
    conn: sqlite3.Connection,
    strategy_id: Optional[str] = None,
    presets: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Alle Einträge + Zusammenfassung pro Strategie.

    Mit `presets` stehen auch gespeicherte Strategien ohne Treffer in der Zusammenfassung
    (0 Wetten) — sonst taucht eine neue Strategie erst nach ihrem ersten Treffer auf.
    """
    ensure_schema(conn)
    assign_versions(conn, presets or [])
    conn.row_factory = sqlite3.Row
    where, params = ("WHERE strategy_id = ?", [strategy_id]) if strategy_id else ("", [])
    bets = [
        {k: r[k] for k in r.keys() if k != "filters_json"}
        for r in conn.execute(f"SELECT * FROM verification_bets {where} ORDER BY date ASC, strategy_name ASC", params)
    ]
    league_of = swisslos.league_ids_for_games(conn, (b["game_id"] for b in bets))
    placed = {r["bet_id"]: dict(r) for r in conn.execute("SELECT * FROM placed_bets")}
    status_info: Dict[str, Dict[str, Any]] = {}
    for sid_, hj, sj in conn.execute("SELECT strategy_id, history_json, seq_json FROM verification_strategy_stats"):
        try:
            h, sq = json.loads(hj or "null") or {}, json.loads(sj or "null") or []
        except ValueError:
            continue
        if sq:
            status_info[sid_] = {"idx": _streak_index(sq), "med": h.get("median_losing_streak_2"), "max": h.get("max_losing_streak")}
            # Profit-Verlauf (kumuliert, ~60 Punkte) für kleine Kurven, z.B. in der Handy-App
            cum, run = [], 0.0
            for _, p in sq:
                run += float(p)
                cum.append(run)
            step = max(1, len(cum) // 60)
            curve = cum[::step]
            if curve[-1] != cum[-1]:
                curve.append(cum[-1])
            status_info[sid_]["curve"] = [round(x, 2) for x in curve]
            status_info[sid_]["last10"] = [1 if float(p) > 0 else 0 for _, p in sq[-10:]]
    sl_odds = swisslos_odds_service.odds_for_games(conn, (b["game_id"] for b in bets))
    by_preset = {p.get("id"): p for p in presets or [] if p.get("id")}
    for b in bets:
        cur_version = int((by_preset.get(b["strategy_id"]) or {}).get("version") or 1)
        # Mit älteren Filtern erfasst (Strategie seither geändert)
        b["outdated"] = b["strategy_version"] is not None and b["strategy_version"] < cur_version
        b["swisslos"] = swisslos.is_swisslos(league_of.get(int(b["game_id"])))
        # Letzte Swisslos-Quote vor Anpfiff (Prototyp) und Profit, wenn dort gewettet
        col = swisslos_odds_service.MARKET_COL.get(b["market"])
        b["odds_swisslos"] = (sl_odds.get(int(b["game_id"])) or {}).get(col) if col else None
        void = b.get("void_reason") is not None
        b["profit_swisslos"] = (
            None if b["settled_at"] is None or void or not b["odds_swisslos"]
            else (b["odds_swisslos"] - 1.0 if b["won"] == 1 else -1.0)
        )
        b["odds_used"] = (
            (b["odds_opening"] if b["odds_type"] == "opening" else b["odds_closing"]) or b["odds_first"]
        )
        b["status"] = (
            "offen" if b["settled_at"] is None
            else "storniert" if void
            else ("gewonnen" if b["won"] == 1 else "verloren")
        )
        b["live"] = _live_info(conn, b) if b["settled_at"] is None else None
        st = status_info.get(b["strategy_id"])
        if st:
            streak = _streak_before(st["idx"], _epoch(b["date"]))
            b["series_before"] = streak
            b["series_status"] = status_group(streak, st["med"], st["max"])
        else:
            b["series_before"] = b["series_status"] = None
        page = (sl_odds.get(int(b["game_id"])) or {}).get("sporttip_page")
        b["sporttip_url"] = f"{SPORTTIP_URL}/{page}" if page else None
        # Selbst bei Swisslos gesetzt: echte Quote + Einsatz → echter Gewinn/Verlust
        pb = placed.get(b["id"])
        b["placed"] = pb
        b["profit_real"] = (
            None if not pb or b["settled_at"] is None
            else 0.0 if void  # storniert: Einsatz zurück
            else (pb["stake"] * (pb["odds"] - 1.0) if b["won"] == 1 else -pb["stake"])
        )
    backtest = {
        r["strategy_id"]: dict(r) for r in conn.execute("SELECT * FROM verification_strategy_stats")
    }
    by_strategy: Dict[str, List[Dict[str, Any]]] = {}
    for b in bets:
        by_strategy.setdefault(b["strategy_id"], []).append(b)
    # Minus-Status: verlorene Verifikations-Wetten in Folge direkt vor dem Spiel (0 = keine)
    for items in by_strategy.values():
        times = [_epoch(b["date"]) for b in items]
        done = [(t, b) for t, b in zip(times, items) if t is not None and b["settled_at"] is not None]
        settled = [(t, 0.0 if b.get("void_reason") is not None else float(b["profit"] or 0)) for t, b in done]
        for b, chain in zip(items, series_status_service.loss_chains(times, settled)):
            b["loss_status"] = chain[0] if chain else None
            # Wetten, die zu diesem Status geführt haben (bei 0 der letzte Gewinn)
            b["loss_bets"] = [done[i][1]["id"] for i in chain[1]] if chain else []
    names = {sid: items[-1]["strategy_name"] for sid, items in by_strategy.items()}
    for p in presets or []:
        sid = p.get("id")
        if sid and sid not in by_strategy and (not strategy_id or sid == strategy_id):
            by_strategy[sid] = []
            names[sid] = p.get("name")
    summary = []
    for sid, items in by_strategy.items():
        voided = sum(1 for b in items if b["settled_at"] is not None and b.get("void_reason") is not None)
        done = [b for b in items if b["settled_at"] is not None and b.get("void_reason") is None]
        wins = sum(1 for b in done if b["won"] == 1)
        profit = sum(float(b["profit"] or 0) for b in done)
        bt = backtest.get(sid) or {}
        try:
            history = json.loads(bt.get("history_json") or "null")
        except ValueError:
            history = None
        preset = by_preset.get(sid) or {}
        if isinstance(history, dict):
            si = status_info.get(sid) or {}
            history["curve"] = si.get("curve")
            history["last10"] = si.get("last10")
            streak = (history.get("current_winning_streak") or 0) or -(history.get("current_losing_streak") or 0)
            history["status"] = status_group(streak, history.get("median_losing_streak_2"), history.get("max_losing_streak"))
        summary.append(
            {
                "strategy_id": sid,
                "strategy": names[sid],
                "version": preset.get("version") or (1 if preset else None),
                "version_at": preset.get("versionAt"),
                "history": preset.get("history") or [],
                "outdated_bets": sum(1 for b in items if b["outdated"]),
                "bets": len(items),
                "open": len(items) - len(done) - voided,
                "void": voided,
                "settled": len(done),
                "won": wins,
                "lost": len(done) - wins,
                "win_rate": (wins / len(done) * 100.0) if done else None,
                "profit": profit,
                "roi_pct": (profit / len(done) * 100.0) if done else None,
                "backtest_n": bt.get("backtest_n"),
                "backtest_roi": bt.get("backtest_roi"),
                "backtest": history,
                **_forward_stats(done),
            }
        )
    summary.sort(key=lambda s: str(s["strategy"] or ""))
    return {"ok": True, "bets": bets, "summary": summary}


SPORTTIP_URL = "https://www.swisslos.ch/de/sporttip/sportwetten/fussball"


def set_placed(conn: sqlite3.Connection, bet_id: int, odds: float, stake: float, note: Optional[str] = None) -> None:
    """Wette als bei Swisslos gesetzt markieren (oder Quote/Einsatz korrigieren)."""
    ensure_schema(conn)
    if not conn.execute("SELECT 1 FROM verification_bets WHERE id = ?", (int(bet_id),)).fetchone():
        raise ValueError("Unbekannte Wette.")
    if float(odds) <= 1.0 or float(stake) <= 0:
        raise ValueError("Quote muss über 1 und Einsatz über 0 liegen.")
    conn.execute(
        """
        INSERT INTO placed_bets (bet_id, odds, stake, note, placed_at) VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(bet_id) DO UPDATE SET odds = excluded.odds, stake = excluded.stake, note = excluded.note
        """,
        (int(bet_id), float(odds), float(stake), note, _now()),
    )
    conn.commit()


def unset_placed(conn: sqlite3.Connection, bet_id: int) -> None:
    ensure_schema(conn)
    conn.execute("DELETE FROM placed_bets WHERE bet_id = ?", (int(bet_id),))
    conn.commit()
