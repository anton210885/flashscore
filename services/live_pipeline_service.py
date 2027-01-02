"""Dauerhafter Pipeline-Daemon: Upcoming-Sync → Pre-match Odds → Post-match xG/Glicko.

Jobs mit eigenen Intervallen in einem Prozess:

1. sync    – Today-API + Promotion finished → games
2. results – Endergebnis für Spiele mit vergangenem Anstoß, Match-xG nachladen,
             danach Form2-Tabellen der betroffenen Liga-Saisons neu berechnen
3. odds    – Opening/Closing für anstehende Spiele nachladen
4. enrich  – Glicko/xG für kürzlich beendete Spiele ohne xG
5. catchup – fehlende Spiele der laufenden Saison pro Liga
6. verify  – Treffer gespeicherter Strategien vor dem Spiel festhalten (Verifikation);
             abgerechnet wird nach dem Spiel im results-Job
8. real_xg – nachts echtes xG (expectedGoals) für ältere Spiele nachladen

Erfolglose Abfragen landen in `fetch_attempts` und werden erst nach einer
wachsenden Wartezeit erneut versucht — so blockieren Spiele ohne Daten
nicht jeden Lauf.
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from services.match_status import FINISHED_STATUS_CODES
from services import real_xg_service
from services import strategy_service as strat

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEFAULT_STATUS_PATH = os.path.join(ROOT, "logs", "live_pipeline_status.json")
PINNACLE = 4

ODDS_FINAL_SQL = """
CREATE TABLE IF NOT EXISTS game_odds_final (
    game_id INTEGER PRIMARY KEY,
    status TEXT,
    done_at TEXT
)
"""


def load_final_odds(client, db, game_id: int, *, delay: float = 0.55) -> str:
    """Nach Spielende: endgültige Pinnacle-Closing laden, Opening nur wenn sie fehlt.

    Rückgabe 'ok' / 'empty' (keine Quoten bei der API). API-Fehler werden geworfen.
    """
    conn = db.get_connection()
    r = strat.backfill_closing_odds(client, db, [int(game_id)], bookmaker_id=PINNACLE, delay=0)
    if r.get("errors"):
        raise RuntimeError(f"Closing-Odds {game_id}: API-Fehler")
    has_open = conn.execute(
        "SELECT 1 FROM game_odds WHERE game_id = ? AND opening_value > 0 LIMIT 1", (int(game_id),)
    ).fetchone()
    if not has_open:
        time.sleep(delay)
        strat.backfill_opening_odds(client, db, [int(game_id)], bookmaker_id=PINNACLE, delay=0)
    status = "ok" if r.get("loaded") else "empty"
    conn.execute(
        """
        INSERT INTO game_odds_final (game_id, status, done_at) VALUES (?, ?, ?)
        ON CONFLICT(game_id) DO UPDATE SET status = excluded.status, done_at = excluded.done_at
        """,
        (int(game_id), status, _now_iso()),
    )
    conn.commit()
    return status


FETCH_ATTEMPTS_SQL = """
CREATE TABLE IF NOT EXISTS fetch_attempts (
    game_id INTEGER NOT NULL,
    job TEXT NOT NULL,
    tries INTEGER NOT NULL DEFAULT 0,
    last_try TEXT,
    next_try TEXT,
    PRIMARY KEY (game_id, job)
)
"""

# Stichprobe pro Liga: hat sstats dort xG? (Ligen ohne xG in der laufenden Saison werden sonst nie nachgefragt)
XG_PROBE_SQL = """
CREATE TABLE IF NOT EXISTS xg_league_probe (
    league_id INTEGER PRIMARY KEY,
    has_xg INTEGER NOT NULL,
    game_id INTEGER,
    checked_at TEXT
)
"""
XG_PROBE_DAYS = 7        # Liga ohne xG frühestens nach so vielen Tagen erneut prüfen
XG_PROBE_PER_RUN = 3     # Stichproben pro Ergebnis-Lauf (alle 10 Min) — schont das API-Limit

# Wartezeit in Minuten nach dem n-ten erfolglosen Versuch (letzter Wert gilt danach weiter)
BACKOFF_MINUTES: Dict[str, List[int]] = {
    "result": [15, 15, 30, 60, 120, 360, 720, 1440],
    # sstats liefert xG oft erst Stunden bis Tage nach Spielende nach → über ~10 Tage weiter fragen
    "xg": [30, 60, 180, 360, 720, 1440],
    "glicko": [30, 60, 120, 360, 720],
    "odds_close": [30, 60, 120, 240],
    "odds_open": [30, 60, 120, 240],
}
# Schnell-Scan der Sporttip-Seiten wartender 🔔-Treffer (Telegram), zwischen den stündlichen Voll-Läufen
SWISSLOS_QUICK_INTERVAL = 15 * 60

# Danach wird ein Spiel für diesen Job nicht mehr abgefragt (None = nur Zeitfenster begrenzt)
MAX_TRIES: Dict[str, Optional[int]] = {
    "result": 12,
    "xg": 14,  # 30+60+180+360+720 Min, danach täglich → nach ~10 Tagen aufgeben (Spiel bleibt, nur ohne xG)
    "glicko": 10,
    "odds_close": None,
    "odds_open": None,
}


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _is_finished(status: Any, status_name: Any, home_ft: Any = None, away_ft: Any = None) -> bool:
    """Nur echter Endstand — Live 0:0 / homeResult darf NICHT als Finished gelten."""
    try:
        if status is not None and int(status) in FINISHED_STATUS_CODES:
            return True
    except (TypeError, ValueError):
        pass
    sn = str(status_name or "").lower()
    if "finished" in sn or "after penalties" in sn or "after extra time" in sn:
        return True
    # Scores allein reichen nicht (API liefert oft 0:0 schon in der 1. Halbzeit)
    return False


def _league_id_from_item(item: Dict[str, Any]) -> Optional[int]:
    season = item.get("season") or {}
    if isinstance(season, dict):
        league = season.get("league") or {}
        if isinstance(league, dict) and league.get("id") is not None:
            try:
                return int(league["id"])
            except (TypeError, ValueError):
                pass
    for key in ("leagueId", "league_id"):
        if item.get(key) is not None:
            try:
                return int(item[key])
            except (TypeError, ValueError):
                pass
    return None


def tracked_league_ids(conn, *, scoped: bool = True) -> Set[int]:
    """Verfolgte Ligen + Liga128 + European.

    scoped=True (Catch-up): nur aktive Ligen aus data/tracked_leagues.json.
    scoped=False (Sync): alle Ligen aus der DB — Strategien wetten auch außerhalb der Liste.
    """
    from services.league_scope import active_league_ids

    active = active_league_ids() if scoped else None
    ids: Set[int] = set(active) if active is not None else set()
    if active is None:
        try:
            for r in conn.execute(
                "SELECT DISTINCT league_id FROM games WHERE league_id IS NOT NULL"
            ).fetchall():
                ids.add(int(r[0]))
        except Exception:
            pass
        try:
            for r in conn.execute(
                "SELECT DISTINCT league_id FROM upcoming_games WHERE league_id IS NOT NULL"
            ).fetchall():
                ids.add(int(r[0]))
        except Exception:
            pass
    try:
        from services.web_league_service import liga128_ids

        ids |= {int(x) for x in liga128_ids()}
    except Exception:
        pass
    try:
        from services.european_competition_service import EURO_LEAGUE_IDS

        ids |= {int(x) for x in EURO_LEAGUE_IDS}
    except Exception:
        pass
    return ids


class LivePipelineService:
    def __init__(
        self,
        client,
        db_manager,
        *,
        sync_interval: int = 180,
        odds_interval: int = 900,
        enrich_interval: int = 600,
        api_delay: float = 0.55,
        enrich_lookback_days: int = 5,
        odds_horizon_hours: int = 96,
        enrich_batch: int = 40,
        odds_batch: int = 35,
        catchup_interval: int = 600,
        catchup_leagues_per_tick: int = 3,
        catchup_year: Optional[int] = None,
        results_interval: int = 600,
        results_batch: int = 40,
        result_after_minutes: int = 150,
        xg_lookback_days: int = 14,
        tables_batch: int = 15,
        verify_interval: int = 3600,
        swisslos_interval: int = 3600,
        ahead_days: int = 3,
        ahead_interval: int = 3600,
        odds_refresh_hours: int = 2,
        odds_refresh_batch: int = 60,
        odds_final_batch: int = 40,
        status_path: str = DEFAULT_STATUS_PATH,
        all_leagues: bool = False,
        log: Optional[Callable[[str], None]] = None,
    ):
        self.client = client
        self.db = db_manager
        self.sync_interval = max(60, int(sync_interval))
        self.odds_interval = max(120, int(odds_interval))
        self.enrich_interval = max(120, int(enrich_interval))
        self.catchup_interval = max(300, int(catchup_interval))
        self.catchup_leagues_per_tick = max(1, min(int(catchup_leagues_per_tick), 5))
        self.catchup_year = int(catchup_year) if catchup_year else int(datetime.now().year)
        self.api_delay = max(0.2, float(api_delay))
        self.enrich_lookback_days = max(1, int(enrich_lookback_days))
        self.odds_horizon_hours = max(6, int(odds_horizon_hours))
        self.enrich_batch = max(5, int(enrich_batch))
        self.odds_batch = max(5, int(odds_batch))
        self.results_interval = max(120, int(results_interval))
        self.results_batch = max(5, int(results_batch))
        self.result_after_minutes = max(105, int(result_after_minutes))
        self.xg_lookback_days = max(1, int(xg_lookback_days))
        self.tables_batch = max(1, int(tables_batch))
        self.verify_interval = max(600, int(verify_interval))
        # Spiele der nächsten Tage (Today-Liste reicht nur bis Mitternacht); 0 = aus
        self.ahead_days = max(0, int(ahead_days))
        self.ahead_interval = max(900, int(ahead_interval))
        # 0 = Swisslos-Quoten nicht abholen
        self.swisslos_interval = 0 if not swisslos_interval else max(900, int(swisslos_interval))
        self._swisslos_thread: Optional[threading.Thread] = None
        self._real_xg_thread: Optional[threading.Thread] = None
        self._real_xg_done: Optional[str] = None  # Datum der Nacht, in der alle Lücken geprüft waren
        self.odds_refresh_hours = max(1, int(odds_refresh_hours))
        self.odds_refresh_batch = max(5, int(odds_refresh_batch))
        self.odds_final_batch = max(5, int(odds_final_batch))
        self.status_path = status_path
        self.all_leagues = bool(all_leagues)
        self._log = log or (lambda m: print(m, flush=True))
        self.running = False
        self.started_at: Optional[str] = None
        self._catchup_idx = 0
        self._jobs: Dict[str, Dict[str, Any]] = {
            "sync": {},
            "ahead": {},
            "results": {},
            "odds": {},
            "enrich": {},
            "catchup": {},
            "verify": {},
            "swisslos": {},
        }
        conn = self.db.get_connection()
        conn.execute(FETCH_ATTEMPTS_SQL)
        conn.execute(ODDS_FINAL_SQL)
        conn.execute(XG_PROBE_SQL)
        conn.commit()

    def log(self, msg: str) -> None:
        self._log(f"[{_now_iso()}] {msg}")

    def _sleep_api(self) -> None:
        time.sleep(self.api_delay)

    # ── Wiederholungssperre (fetch_attempts) ──────────────────────────

    def _due_clause(self, id_col: str, job: str) -> Tuple[str, List[Any]]:
        """SQL-Bedingung: Spiel ist für `job` fällig (keine Wartezeit offen, Limit nicht erreicht)."""
        max_tries = MAX_TRIES.get(job) or 1_000_000_000
        sql = (
            "NOT EXISTS (SELECT 1 FROM fetch_attempts fa "
            f"WHERE fa.game_id = {id_col} AND fa.job = ? "
            "AND (fa.next_try > ? OR fa.tries >= ?))"
        )
        return sql, [job, _now_iso(), max_tries]

    def _record_attempt(self, game_id: int, job: str, ok: bool) -> None:
        """Erfolg → Eintrag löschen; sonst Versuch zählen und nächste Abfrage nach hinten schieben."""
        conn = self.db.get_connection()
        if ok:
            conn.execute(
                "DELETE FROM fetch_attempts WHERE game_id = ? AND job = ?", (int(game_id), job)
            )
            conn.commit()
            return
        row = conn.execute(
            "SELECT tries FROM fetch_attempts WHERE game_id = ? AND job = ?", (int(game_id), job)
        ).fetchone()
        tries = (int(row[0]) if row else 0) + 1
        steps = BACKOFF_MINUTES[job]
        wait = steps[min(tries, len(steps)) - 1]
        now = datetime.now()
        conn.execute(
            """
            INSERT INTO fetch_attempts (game_id, job, tries, last_try, next_try)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(game_id, job) DO UPDATE SET
                tries = excluded.tries,
                last_try = excluded.last_try,
                next_try = excluded.next_try
            """,
            (
                int(game_id),
                job,
                tries,
                now.isoformat(timespec="seconds"),
                (now + timedelta(minutes=wait)).isoformat(timespec="seconds"),
            ),
        )
        conn.commit()

    def _write_status(self, extra: Optional[Dict[str, Any]] = None) -> None:
        os.makedirs(os.path.dirname(self.status_path), exist_ok=True)
        payload = {
            "running": self.running,
            "started_at": self.started_at,
            "updated_at": _now_iso(),
            "intervals": {
                "sync_s": self.sync_interval,
                "ahead_s": self.ahead_interval,
                "results_s": self.results_interval,
                "odds_s": self.odds_interval,
                "enrich_s": self.enrich_interval,
                "catchup_s": self.catchup_interval,
                "verify_s": self.verify_interval,
                "swisslos_s": self.swisslos_interval,
            },
            "jobs": self._jobs,
            "queue": self._queue_snapshot(),
        }
        if extra:
            payload.update(extra)
        tmp = self.status_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.status_path)

    def _queue_snapshot(self) -> Dict[str, int]:
        conn = self.db.get_connection()
        out = {
            "missing_xg_recent": 0,
            "upcoming_open": 0,
            "upcoming_no_closing": 0,
            "upcoming_no_opening": 0,
        }
        try:
            since = (datetime.now() - timedelta(days=self.enrich_lookback_days)).strftime(
                "%Y-%m-%d"
            )
            out["missing_xg_recent"] = conn.execute(
                """
                SELECT COUNT(*) FROM games g
                LEFT JOIN game_glicko gl ON gl.game_id = g.id
                WHERE substr(COALESCE(g.date, ''), 1, 10) >= ?
                  AND (
                    gl.game_id IS NULL
                    OR gl.home_xg IS NULL
                    OR gl.away_xg IS NULL
                  )
                """,
                (since,),
            ).fetchone()[0]
        except Exception:
            pass
        try:
            out["upcoming_open"] = conn.execute(
                """
                SELECT COUNT(*) FROM upcoming_games
                WHERE home_ft_result IS NULL OR away_ft_result IS NULL
                """
            ).fetchone()[0]
        except Exception:
            pass
        try:
            out["upcoming_no_closing"] = conn.execute(
                """
                SELECT COUNT(*) FROM upcoming_games u
                WHERE NOT EXISTS (
                    SELECT 1 FROM game_odds o
                    WHERE o.game_id = u.id AND o.value IS NOT NULL
                )
                """
            ).fetchone()[0]
            out["upcoming_no_opening"] = conn.execute(
                """
                SELECT COUNT(*) FROM upcoming_games u
                WHERE EXISTS (
                    SELECT 1 FROM game_odds o
                    WHERE o.game_id = u.id AND o.value IS NOT NULL
                )
                AND NOT EXISTS (
                    SELECT 1 FROM game_odds o
                    WHERE o.game_id = u.id
                      AND o.opening_value IS NOT NULL
                      AND o.opening_value > 0
                )
                """
            ).fetchone()[0]
        except Exception:
            pass
        return out

    # ── Job 1: Sync Today + promote finished ───────────────────────────

    def job_sync(self) -> Dict[str, int]:
        stats = {
            "api_today": 0,
            "upcoming_upsert": 0,
            "finished_promoted": 0,
            "skipped_league": 0,
            "errors": 0,
        }
        conn = self.db.get_connection()
        tracked = set() if self.all_leagues else tracked_league_ids(conn, scoped=False)

        try:
            params: Dict[str, Any] = {"Today": True}
            try:
                from config import config as cfg

                params["TimeZone"] = cfg.timezone_offset()
            except Exception:
                pass
            raw = self.client.get_games(params) or []
        except Exception as e:
            self.log(f"sync: Today-API Fehler: {e}")
            stats["errors"] += 1
            self._jobs["sync"] = {"last_run": _now_iso(), "ok": False, "stats": stats, "error": str(e)}
            return stats

        stats["api_today"] = len(raw)
        for item in raw:
            if not isinstance(item, dict):
                continue
            gid = item.get("id") or item.get("gameId")
            if not gid:
                continue
            try:
                gid = int(gid)
            except (TypeError, ValueError):
                continue

            lid = _league_id_from_item(item)
            if tracked and lid is not None and lid not in tracked:
                stats["skipped_league"] += 1
                continue

            status = item.get("status")
            status_name = item.get("statusName") or item.get("status_name")
            finished = _is_finished(status, status_name)

            try:
                if finished:
                    already = conn.execute(
                        "SELECT id FROM games WHERE id = ?", (gid,)
                    ).fetchone()
                    if already is None:
                        self._sleep_api()
                        full = self.client.get_game(gid)
                        if self.db.save_game(full):
                            stats["finished_promoted"] += 1
                        else:
                            stats["errors"] += 1
                    else:
                        conn.execute("DELETE FROM upcoming_games WHERE id = ?", (gid,))
                        conn.commit()
                else:
                    if self.db.save_upcoming_game(item):
                        stats["upcoming_upsert"] += 1
                    else:
                        stats["errors"] += 1
            except Exception as e:
                stats["errors"] += 1
                if stats["errors"] <= 5:
                    self.log(f"sync: Fehler Spiel {gid}: {e}")

        # Stuck finished rows still in upcoming_games
        try:
            stuck = conn.execute(
                """
                SELECT id FROM upcoming_games
                WHERE status IN (7, 8, 9, 10)
                   OR lower(COALESCE(status_name, '')) LIKE '%finished%'
                   OR lower(COALESCE(status_name, '')) LIKE '%after penalties%'
                   OR lower(COALESCE(status_name, '')) LIKE '%after extra time%'
                LIMIT 30
                """
            ).fetchall()
            for (gid,) in stuck:
                try:
                    exists = conn.execute(
                        "SELECT id FROM games WHERE id = ?", (int(gid),)
                    ).fetchone()
                    if exists:
                        conn.execute("DELETE FROM upcoming_games WHERE id = ?", (int(gid),))
                        conn.commit()
                        continue
                    self._sleep_api()
                    full = self.client.get_game(int(gid))
                    if self.db.save_game(full):
                        stats["finished_promoted"] += 1
                except Exception:
                    stats["errors"] += 1
        except Exception:
            pass

        self.log(
            f"sync: today={stats['api_today']} upcoming+={stats['upcoming_upsert']} "
            f"promoted={stats['finished_promoted']} skip_league={stats['skipped_league']} "
            f"err={stats['errors']}"
        )
        self._jobs["sync"] = {"last_run": _now_iso(), "ok": True, "stats": stats}
        return stats

    # ── Job 1b: Spiele der nächsten Tage ──────────────────────────────

    def job_ahead(self) -> Dict[str, Any]:
        """Spiele von morgen bis in `ahead_days` Tagen nach upcoming_games holen.

        Die Today-Liste kennt nur heute — ohne diesen Job findet die Verifikation Treffer
        erst am Spieltag, wenn die Opening-Quote oft schon gefallen ist.
        """
        stats: Dict[str, Any] = {"days": self.ahead_days, "api": 0, "upcoming_upsert": 0,
                                 "skipped_league": 0, "errors": 0}
        if not self.ahead_days:
            return stats
        conn = self.db.get_connection()
        tracked = set() if self.all_leagues else tracked_league_ids(conn, scoped=False)
        today = datetime.now().date()
        # To ist exklusiv: From=morgen, To=heute+ahead_days+1 → ahead_days Tage
        params: Dict[str, Any] = {
            "From": (today + timedelta(days=1)).isoformat(),
            "To": (today + timedelta(days=self.ahead_days + 1)).isoformat(),
        }
        try:
            from config import config as cfg

            params["TimeZone"] = cfg.timezone_offset()
        except Exception:
            pass
        try:
            raw = self.client.get_games(params) or []
        except Exception as e:
            self.log(f"ahead: API-Fehler: {e}")
            stats["errors"] += 1
            self._jobs["ahead"] = {"last_run": _now_iso(), "ok": False, "stats": stats, "error": str(e)}
            return stats

        stats["api"] = len(raw)
        for item in raw:
            if not isinstance(item, dict):
                continue
            lid = _league_id_from_item(item)
            if tracked and lid is not None and lid not in tracked:
                stats["skipped_league"] += 1
                continue
            if _is_finished(item.get("status"), item.get("statusName") or item.get("status_name")):
                continue
            try:
                if self.db.save_upcoming_game(item):
                    stats["upcoming_upsert"] += 1
                else:
                    stats["errors"] += 1
            except Exception as e:
                stats["errors"] += 1
                if stats["errors"] <= 5:
                    self.log(f"ahead: Fehler Spiel {item.get('id')}: {e}")

        self.log(
            f"ahead: {params['From']}..{params['To']} api={stats['api']} "
            f"upcoming+={stats['upcoming_upsert']} skip_league={stats['skipped_league']} err={stats['errors']}"
        )
        self._jobs["ahead"] = {"last_run": _now_iso(), "ok": True, "stats": stats}
        return stats

    # ── Job 2: Endergebnis + Match-xG, danach Tabellen ────────────────

    @staticmethod
    def _extract_match_xg(full: Dict[str, Any]) -> Tuple[Any, Any]:
        """Match-xG aus /Games/{id} — gleiche Quelle wie DatabaseManager.save_game."""
        data = full.get("data") if isinstance(full.get("data"), dict) else full
        game = data.get("game", data) if isinstance(data, dict) else {}
        stats = data.get("statistics") or (game.get("statistics") if isinstance(game, dict) else None) or {}
        home = stats.get("calculatedXgHome")
        away = stats.get("calculatedXgAway")
        if home is None:
            home = stats.get("expectedGoalsHome")
        if away is None:
            away = stats.get("expectedGoalsAway")
        return home, away

    def _api_error(self, stats: Dict[str, Any], tag: str, gid: int, e: Exception) -> bool:
        """Fehler loggen; True = Rate-Limit (Versuch nicht zählen)."""
        stats["errors"] += 1
        msg = str(e)
        if "429" in msg:
            self.log(f"{tag}: Rate-Limit — 20s Pause")
            time.sleep(20)
            return True
        if stats["errors"] <= 5:
            self.log(f"{tag}: Fehler {gid}: {msg[:80]}")
        return False

    @staticmethod
    def _reset_rescheduled_attempts(conn: Any) -> int:
        """Ergebnis-Versuche löschen, wenn der Anstoß laut upcoming_games nach dem letzten Versuch liegt."""
        rows = conn.execute(
            """
            SELECT fa.game_id, fa.last_try, u.date FROM fetch_attempts fa
            JOIN upcoming_games u ON u.id = fa.game_id
            WHERE fa.job = 'result'
            """
        ).fetchall()
        reset = 0
        for gid, last_try, ko in rows:
            try:
                k = datetime.fromisoformat(str(ko).replace("Z", "+00:00"))
                t = datetime.fromisoformat(str(last_try))
            except (TypeError, ValueError):
                continue
            k = k if k.tzinfo else k.astimezone()
            t = t if t.tzinfo else t.astimezone()
            if k > t:
                conn.execute("DELETE FROM fetch_attempts WHERE game_id = ? AND job = 'result'", (gid,))
                reset += 1
        if reset:
            conn.commit()
        return reset

    def job_results(self) -> Dict[str, Any]:
        """Endergebnis für alle Spiele mit vergangenem Anstoß — auch wenn sie nicht
        mehr in der Today-Liste stehen. Danach fehlendes Match-xG nachladen und
        die Form2-Tabellen (xG/xGA-Schnitte) der betroffenen Liga-Saisons neu berechnen.
        """
        stats: Dict[str, Any] = {
            "cleaned": 0,
            "checked": 0,
            "promoted": 0,
            "not_finished": 0,
            "xg_checked": 0,
            "xg_loaded": 0,
            "tables_refreshed": 0,
            "errors": 0,
        }
        conn = self.db.get_connection()

        # Reste: Spiel steht schon in games, aber noch in upcoming_games
        try:
            cur = conn.execute("DELETE FROM upcoming_games WHERE id IN (SELECT id FROM games)")
            conn.commit()
            stats["cleaned"] = max(0, cur.rowcount)
        except Exception as e:
            self.log(f"results: Aufräumen fehlgeschlagen: {e}")

        # Neu angesetzte Spiele: Versuche galten dem alten Termin → Sperre aufheben
        try:
            stats["rescheduled_reset"] = self._reset_rescheduled_attempts(conn)
        except Exception as e:
            self.log(f"results: Termin-Abgleich fehlgeschlagen: {e}")

        # 1) Anstoß lange genug vorbei → Spiel holen, neueste zuerst
        kickoff_before = (
            datetime.now() - timedelta(minutes=self.result_after_minutes)
        ).strftime("%Y-%m-%dT%H:%M:%S")
        due_sql, due_params = self._due_clause("u.id", "result")
        try:
            result_ids = [
                int(r[0])
                for r in conn.execute(
                    f"""
                    SELECT u.id FROM upcoming_games u
                    WHERE COALESCE(u.date, '') <> ''
                      AND substr(u.date, 1, 19) <= ?
                      AND {due_sql}
                    ORDER BY u.date DESC
                    LIMIT ?
                    """,
                    [kickoff_before, *due_params, self.results_batch],
                ).fetchall()
            ]
        except Exception as e:
            self.log(f"results: Query-Fehler: {e}")
            result_ids = []

        for gid in result_ids:
            stats["checked"] += 1
            self._sleep_api()
            try:
                # nicht beendet → save_game aktualisiert nur upcoming_games (Status/Spielstand)
                saved = self.db.save_game(self.client.get_game(gid))
                done = (
                    conn.execute("SELECT 1 FROM games WHERE id = ?", (gid,)).fetchone()
                    is not None
                )
            except Exception as e:
                if not self._api_error(stats, "results", gid, e):
                    self._record_attempt(gid, "result", False)
                continue
            self._record_attempt(gid, "result", done)
            if done:
                stats["promoted"] += 1
            elif not saved:
                stats["errors"] += 1
            else:
                stats["not_finished"] += 1

        # 2) Fertig, aber Match-xG fehlt noch — nur in Liga-Saisons, die überhaupt xG haben,
        #    oder in Ligen, für die die Stichprobe xG bei sstats gefunden hat
        try:
            stats["xg_probed"] = self._probe_xg_leagues(conn)
        except Exception as e:
            self.log(f"results: xG-Stichprobe fehlgeschlagen: {e}")
        since = (datetime.now() - timedelta(days=self.xg_lookback_days)).strftime("%Y-%m-%d")
        due_sql, due_params = self._due_clause("g.id", "xg")
        try:
            xg_ids = [
                int(r[0])
                for r in conn.execute(
                    f"""
                    SELECT g.id FROM games g
                    WHERE substr(COALESCE(g.date, ''), 1, 10) >= ?
                      AND g.home_ft_result IS NOT NULL
                      AND (g.calculated_xg_home IS NULL OR g.calculated_xg_away IS NULL)
                      AND (EXISTS (
                        SELECT 1 FROM games s
                        WHERE s.league_id = g.league_id
                          AND s.season_year = g.season_year
                          AND s.calculated_xg_home IS NOT NULL
                      ) OR EXISTS (
                        SELECT 1 FROM xg_league_probe p WHERE p.league_id = g.league_id AND p.has_xg = 1
                      ))
                      AND {due_sql}
                    ORDER BY g.date DESC
                    LIMIT ?
                    """,
                    [since, *due_params, self.results_batch],
                ).fetchall()
            ]
        except Exception as e:
            self.log(f"results: xG-Query-Fehler: {e}")
            xg_ids = []

        for gid in xg_ids:
            stats["xg_checked"] += 1
            self._sleep_api()
            try:
                full = self.client.get_game(gid)
                home_xg, away_xg = self._extract_match_xg(full)
            except Exception as e:
                if not self._api_error(stats, "results[xg]", gid, e):
                    self._record_attempt(gid, "xg", False)
                continue
            ok = home_xg is not None and away_xg is not None
            if ok:
                # nur xG-Spalten — Quoten/Events des Spiels bleiben unangetastet
                conn.execute(
                    """
                    UPDATE games
                    SET calculated_xg_home = ?, calculated_xg_away = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (home_xg, away_xg, datetime.now().isoformat(), gid),
                )
                real_xg_service.store(conn, gid, *real_xg_service.extract(full))
                conn.commit()
                stats["xg_loaded"] += 1
            self._record_attempt(gid, "xg", ok)

        # 3) Verifikation: offene Strategie-Wetten mit Endergebnis abrechnen
        try:
            from services import verification_service

            stats["verification_settled"] = verification_service.settle(conn)["settled"]
        except Exception as e:
            stats["errors"] += 1
            self.log(f"results: Verifikation-Abrechnung fehlgeschlagen: {e}")

        # 3b) Telegram: Meldungen zu fertigen Spielen gleich löschen (nicht erst beim stündlichen Lauf)
        try:
            from services import notify_service, telegram_service

            if telegram_service.configured():
                c = notify_service.cleanup(conn, log=self.log)
                if any(c.values()):
                    self.log(f"telegram: aufgeräumt {c}")
        except Exception as e:
            self.log(f"telegram: Aufräumen fehlgeschlagen: {e}")

        # 4) Tabellen nachziehen
        try:
            stats["tables_refreshed"] = self._refresh_tables()
        except Exception as e:
            stats["errors"] += 1
            self.log(f"results: Tabellen-Update fehlgeschlagen: {e}")

        self.log(
            f"results: cleaned={stats['cleaned']} checked={stats['checked']} "
            f"promoted={stats['promoted']} not_finished={stats['not_finished']} "
            f"xg={stats['xg_loaded']}/{stats['xg_checked']} xg_probe={stats.get('xg_probed', 0)} "
            f"tables={stats['tables_refreshed']} err={stats['errors']}"
        )
        self._jobs["results"] = {"last_run": _now_iso(), "ok": True, "stats": stats}
        return stats

    def _probe_xg_leagues(self, conn) -> int:
        """Ligen ohne xG in der laufenden Saison stichprobenartig bei sstats prüfen.

        Ein Spiel, das 2–14 Tage zurückliegt (xG kommt bei sstats oft verspätet). Hat es xG, wird es
        gespeichert und die Liga als „hat xG“ markiert — dann holt der normale xG-Nachlauf den Rest.
        """
        lo = (datetime.now() - timedelta(days=14)).strftime("%Y-%m-%d")
        hi = (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d")
        recheck = (datetime.now() - timedelta(days=XG_PROBE_DAYS)).isoformat(timespec="seconds")
        rows = conn.execute(
            """
            SELECT g.league_id, MAX(g.id) FROM games g
            WHERE substr(COALESCE(g.date, ''), 1, 10) BETWEEN ? AND ?
              AND g.home_ft_result IS NOT NULL AND g.calculated_xg_home IS NULL
              AND g.league_id IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM games s WHERE s.league_id = g.league_id
                              AND s.season_year = g.season_year AND s.calculated_xg_home IS NOT NULL)
              AND NOT EXISTS (SELECT 1 FROM xg_league_probe p WHERE p.league_id = g.league_id
                              AND (p.has_xg = 1 OR p.checked_at > ?))
            GROUP BY g.league_id
            ORDER BY COUNT(*) DESC
            LIMIT ?
            """,
            (lo, hi, recheck, XG_PROBE_PER_RUN),
        ).fetchall()
        done = 0
        for lid, gid in rows:
            self._sleep_api()
            try:
                full = self.client.get_game(int(gid))
                home_xg, away_xg = self._extract_match_xg(full)
            except Exception as e:
                if "429" in str(e):
                    break
                continue
            has = home_xg is not None and away_xg is not None
            if has:
                conn.execute(
                    "UPDATE games SET calculated_xg_home = ?, calculated_xg_away = ?, updated_at = ? WHERE id = ?",
                    (home_xg, away_xg, datetime.now().isoformat(), int(gid)),
                )
                real_xg_service.store(conn, int(gid), *real_xg_service.extract(full))
            conn.execute(
                """INSERT INTO xg_league_probe (league_id, has_xg, game_id, checked_at) VALUES (?, ?, ?, ?)
                   ON CONFLICT(league_id) DO UPDATE SET has_xg = excluded.has_xg, game_id = excluded.game_id,
                   checked_at = excluded.checked_at""",
                (int(lid), int(has), int(gid), datetime.now().isoformat(timespec="seconds")),
            )
            conn.commit()
            done += 1
            if has:
                self.log(f"results: xG-Stichprobe Liga {lid}: sstats hat xG — wird nachgeladen")
        return done

    def _refresh_tables(self) -> int:
        """Form2 für Liga-Saisons neu berechnen, deren Spiele neuer sind als ihre Form2-Werte.

        Vergleicht Zeitstempel statt sich Änderungen zu merken — erfasst so auch
        Spiele, die Backfills, GUI oder Catch-up geschrieben haben.
        """
        from services.form2_service import (
            is_form2_league,
            recompute_league_season,
            upsert_upcoming_for_league_season,
        )

        conn = self.db.get_connection()
        since = (datetime.now() - timedelta(days=14)).strftime("%Y-%m-%d")
        rows = conn.execute(
            """
            WITH recent AS (
                SELECT league_id, season_year, MAX(updated_at) AS last_game
                FROM games
                WHERE substr(COALESCE(date, ''), 1, 10) >= ?
                  AND league_id IS NOT NULL AND season_year IS NOT NULL
                GROUP BY league_id, season_year
            )
            SELECT r.league_id, r.season_year FROM recent r
            WHERE COALESCE((
                SELECT MAX(f.updated_at) FROM games g
                JOIN game_form2 f ON f.game_id = g.id
                WHERE g.league_id = r.league_id AND g.season_year = r.season_year
            ), '') < r.last_game
            ORDER BY r.last_game DESC
            """,
            (since,),
        ).fetchall()
        stale = [(int(a), int(b)) for a, b in rows if is_form2_league(a)][: self.tables_batch]
        for lid, yr in stale:
            recompute_league_season(conn, lid, yr)
            upsert_upcoming_for_league_season(conn, lid, yr)
        if stale:
            try:
                from services.web_league_service import invalidate_overview_cache

                invalidate_overview_cache()
            except Exception:
                pass
        return len(stale)

    # ── Job 3: Pre-match odds ─────────────────────────────────────────

    def job_odds(self) -> Dict[str, int]:
        stats = {"closing_loaded": 0, "opening_loaded": 0, "empty": 0, "errors": 0, "checked": 0}
        conn = self.db.get_connection()
        horizon = (
            datetime.now() + timedelta(hours=self.odds_horizon_hours)
        ).strftime("%Y-%m-%dT%H:%M:%S")
        past = (datetime.now() - timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%S")

        # Closing zuerst (fehlt ganz)
        due_sql, due_params = self._due_clause("u.id", "odds_close")
        try:
            missing_close = [
                int(r[0])
                for r in conn.execute(
                    f"""
                    SELECT u.id FROM upcoming_games u
                    WHERE COALESCE(u.date, '') >= ?
                      AND COALESCE(u.date, '') <= ?
                      AND NOT EXISTS (
                        SELECT 1 FROM game_odds o
                        WHERE o.game_id = u.id AND o.value IS NOT NULL
                      )
                      AND {due_sql}
                    ORDER BY u.date ASC
                    LIMIT ?
                    """,
                    [past, horizon, *due_params, self.odds_batch],
                ).fetchall()
            ]
        except Exception:
            missing_close = []

        for gid in missing_close:
            stats["checked"] += 1
            self._sleep_api()
            try:
                r = strat.backfill_closing_odds(
                    self.client, self.db, [gid], bookmaker_id=PINNACLE, delay=0
                )
                stats["closing_loaded"] += r.get("loaded", 0)
                stats["empty"] += r.get("empty", 0)
                stats["errors"] += r.get("errors", 0)
                if not r.get("errors"):
                    self._record_attempt(gid, "odds_close", bool(r.get("loaded")))
            except Exception:
                stats["errors"] += 1

        # Opening für Spiele mit Closing
        due_sql, due_params = self._due_clause("u.id", "odds_open")
        try:
            missing_open = [
                int(r[0])
                for r in conn.execute(
                    f"""
                    SELECT u.id FROM upcoming_games u
                    WHERE COALESCE(u.date, '') >= ?
                      AND COALESCE(u.date, '') <= ?
                      AND EXISTS (
                        SELECT 1 FROM game_odds o
                        WHERE o.game_id = u.id AND o.value IS NOT NULL
                      )
                      AND NOT EXISTS (
                        SELECT 1 FROM game_odds o
                        WHERE o.game_id = u.id
                          AND o.opening_value IS NOT NULL
                          AND o.opening_value > 0
                      )
                      AND {due_sql}
                    ORDER BY u.date ASC
                    LIMIT ?
                    """,
                    [past, horizon, *due_params, self.odds_batch],
                ).fetchall()
            ]
        except Exception:
            missing_open = []

        for gid in missing_open:
            stats["checked"] += 1
            self._sleep_api()
            try:
                r = strat.backfill_opening_odds(
                    self.client, self.db, [gid], bookmaker_id=PINNACLE, delay=0
                )
                stats["opening_loaded"] += r.get("loaded", 0)
                stats["empty"] += r.get("empty", 0)
                stats["errors"] += r.get("errors", 0)
                if not r.get("errors"):
                    self._record_attempt(gid, "odds_open", bool(r.get("loaded")))
            except Exception:
                stats["errors"] += 1

        # Closing kurz vor Anpfiff auffrischen — einmal geladene Quoten wurden sonst nie aktualisiert
        stats["refreshed"] = 0
        soon = (datetime.now() + timedelta(hours=self.odds_refresh_hours)).strftime("%Y-%m-%dT%H:%M:%S")
        now_local = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        try:
            refresh_ids = [
                int(r[0])
                for r in conn.execute(
                    """
                    SELECT u.id FROM upcoming_games u
                    WHERE substr(COALESCE(u.date, ''), 1, 19) >= ?
                      AND substr(COALESCE(u.date, ''), 1, 19) <= ?
                      AND EXISTS (
                        SELECT 1 FROM game_odds o WHERE o.game_id = u.id AND o.value IS NOT NULL
                      )
                    ORDER BY u.date ASC
                    LIMIT ?
                    """,
                    (now_local, soon, self.odds_refresh_batch),
                ).fetchall()
            ]
        except Exception:
            refresh_ids = []
        for gid in refresh_ids:
            self._sleep_api()
            try:
                r = strat.backfill_closing_odds(
                    self.client, self.db, [gid], bookmaker_id=PINNACLE, delay=0
                )
                stats["refreshed"] += r.get("loaded", 0)
                stats["errors"] += r.get("errors", 0)
            except Exception:
                stats["errors"] += 1

        # Nach Spielende: endgültige Pinnacle-Closing (+ fehlende Opening), einmal pro Spiel
        stats["final"] = 0
        utc = datetime.now(timezone.utc)
        try:
            final_ids = [
                int(r[0])
                for r in conn.execute(
                    """
                    SELECT g.id FROM games g
                    WHERE substr(COALESCE(g.date, ''), 1, 19) >= ?
                      AND substr(COALESCE(g.date, ''), 1, 19) <= ?
                      AND NOT EXISTS (SELECT 1 FROM game_odds_final f WHERE f.game_id = g.id)
                    ORDER BY g.date DESC
                    LIMIT ?
                    """,
                    (
                        (utc - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%S"),
                        (utc - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S"),
                        self.odds_final_batch,
                    ),
                ).fetchall()
            ]
        except Exception:
            final_ids = []
        for gid in final_ids:
            self._sleep_api()
            try:
                if load_final_odds(self.client, self.db, gid, delay=self.api_delay) == "ok":
                    stats["final"] += 1
            except Exception:
                stats["errors"] += 1

        self.log(
            f"odds: checked={stats['checked']} close+={stats['closing_loaded']} "
            f"open+={stats['opening_loaded']} refreshed={stats['refreshed']} "
            f"final={stats['final']} empty={stats['empty']} err={stats['errors']}"
        )
        self._jobs["odds"] = {"last_run": _now_iso(), "ok": True, "stats": stats}
        return stats

    # ── Job 3: Glicko / xG (Upcoming zuerst, dann fertige) ────────────

    def _fetch_glicko_ids(self, ids: List[int], stats: Dict[str, int], *, tag: str) -> None:
        conn = self.db.get_connection()
        for gid in ids:
            stats["checked"] += 1
            self._sleep_api()
            try:
                glicko_data = self.client.get_game_glicko(str(gid))
                if self.db.save_glicko(gid, glicko_data):
                    row = conn.execute(
                        """
                        SELECT home_xg, away_xg FROM game_glicko WHERE game_id = ?
                        """,
                        (gid,),
                    ).fetchone()
                    ok = bool(row and row[0] is not None and row[1] is not None)
                else:
                    ok = False
            except Exception as e:
                if not self._api_error(stats, f"enrich[{tag}]", gid, e):
                    self._record_attempt(gid, "glicko", False)
                continue
            self._record_attempt(gid, "glicko", ok)
            if ok:
                stats["loaded"] += 1
                if tag == "upcoming":
                    stats["upcoming_xg"] += 1
            else:
                stats["no_data"] += 1

    def job_enrich(self) -> Dict[str, int]:
        """Parallel zum Historien-Backfill: Upcoming + kürzlich fertige ohne xG."""
        stats = {
            "loaded": 0,
            "no_data": 0,
            "errors": 0,
            "checked": 0,
            "upcoming_xg": 0,
            "finished_checked": 0,
            "upcoming_checked": 0,
        }
        conn = self.db.get_connection()
        since = (datetime.now() - timedelta(days=self.enrich_lookback_days)).strftime(
            "%Y-%m-%d"
        )
        # Upcoming: nächste Tage ohne Glicko/xG — unabhängig von Historien-Backfill
        horizon = (
            datetime.now() + timedelta(hours=self.odds_horizon_hours)
        ).strftime("%Y-%m-%dT%H:%M:%S")
        past = (datetime.now() - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%S")
        # Hälfte Batch für Upcoming priorisieren
        up_limit = max(10, self.enrich_batch // 2 + self.enrich_batch % 2)
        fin_limit = max(10, self.enrich_batch // 2)

        due_sql, due_params = self._due_clause("u.id", "glicko")
        try:
            upcoming_ids = [
                int(r[0])
                for r in conn.execute(
                    f"""
                    SELECT u.id FROM upcoming_games u
                    LEFT JOIN game_glicko gl ON gl.game_id = u.id
                    WHERE COALESCE(u.date, '') >= ?
                      AND COALESCE(u.date, '') <= ?
                      AND (u.home_ft_result IS NULL OR u.away_ft_result IS NULL)
                      AND IFNULL(u.status, 0) NOT IN (7, 8, 9, 10)
                      AND (
                        gl.game_id IS NULL
                        OR gl.home_xg IS NULL
                        OR gl.away_xg IS NULL
                        -- letzter Stand vor dem Einfrieren: in den 3 h vor Anpfiff einmal nachladen
                        OR (
                          datetime(u.date) > datetime('now')
                          AND datetime(u.date) <= datetime('now', '+3 hours')
                          AND datetime(gl.created_at) < datetime(u.date, '-3 hours')
                        )
                      )
                      AND {due_sql}
                    ORDER BY u.date ASC
                    LIMIT ?
                    """,
                    [past, horizon, *due_params, up_limit],
                ).fetchall()
            ]
        except Exception as e:
            self.log(f"enrich: Upcoming-Query-Fehler: {e}")
            upcoming_ids = []

        due_sql, due_params = self._due_clause("g.id", "glicko")
        try:
            finished_ids = [
                int(r[0])
                for r in conn.execute(
                    f"""
                    SELECT g.id FROM games g
                    LEFT JOIN game_glicko gl ON gl.game_id = g.id
                    WHERE substr(COALESCE(g.date, ''), 1, 10) >= ?
                      AND (
                        gl.game_id IS NULL
                        OR gl.home_xg IS NULL
                        OR gl.away_xg IS NULL
                      )
                      AND {due_sql}
                    ORDER BY g.date DESC
                    LIMIT ?
                    """,
                    [since, *due_params, fin_limit],
                ).fetchall()
            ]
        except Exception as e:
            self.log(f"enrich: Finished-Query-Fehler: {e}")
            finished_ids = []

        stats["upcoming_checked"] = len(upcoming_ids)
        stats["finished_checked"] = len(finished_ids)

        self._fetch_glicko_ids(upcoming_ids, stats, tag="upcoming")
        self._fetch_glicko_ids(finished_ids, stats, tag="finished")
        # Form2 rechnet mit Match-xG aus games — das zieht job_results nach, nicht Glicko

        self.log(
            f"enrich: checked={stats['checked']} "
            f"upcoming={stats['upcoming_checked']} finished={stats['finished_checked']} "
            f"xg_ok={stats['loaded']} (upcoming_xg={stats['upcoming_xg']}) "
            f"no_xg_yet={stats['no_data']} err={stats['errors']}"
        )
        self._jobs["enrich"] = {"last_run": _now_iso(), "ok": True, "stats": stats}
        return stats

    # ── Job 4: Saison-Catch-up (fehlende Finished jenseits von Today) ─

    def _catchup_league_ids(self) -> List[int]:
        """Meisterschaften (+ Liga128), ohne UEFA/WM — Round-Robin."""
        conn = self.db.get_connection()
        ids = set(tracked_league_ids(conn))
        try:
            from services.european_competition_service import EURO_LEAGUE_IDS
            from services.world_cup_service import WORLD_CUP_LEAGUE_ID

            ids -= set(int(x) for x in EURO_LEAGUE_IDS)
            ids.discard(int(WORLD_CUP_LEAGUE_ID))
        except Exception:
            pass
        return sorted(ids)

    def job_catchup(self) -> Dict[str, Any]:
        """Lädt fehlende beendete Spiele der laufenden Saison pro Liga nach.

        Today-Sync allein sieht nur Spiele von heute — deshalb periodisch
        leagueid+year nachladen (skip existing).
        """
        from services.game_loader_service import GameLoaderService

        stats: Dict[str, Any] = {
            "year": self.catchup_year,
            "leagues": [],
            "loaded": 0,
            "already_exists": 0,
            "errors": 0,
            "total_found": 0,
        }
        leagues = self._catchup_league_ids()
        if not leagues:
            self._jobs["catchup"] = {"last_run": _now_iso(), "ok": True, "stats": stats}
            return stats

        n = len(leagues)
        start = self._catchup_idx % n
        batch = [leagues[(start + i) % n] for i in range(min(self.catchup_leagues_per_tick, n))]
        self._catchup_idx = (start + len(batch)) % n

        loader = GameLoaderService(
            self.client,
            self.db,
            rate_limit_ms=max(250, int(self.api_delay * 1000)),
        )
        for lid in batch:
            try:
                r = loader.load_games_for_league(
                    int(lid),
                    int(self.catchup_year),
                    load_details=True,
                    skip_existing=True,
                )
                loaded = int(r.get("loaded") or 0)
                stats["loaded"] += loaded
                stats["already_exists"] += int(r.get("already_exists") or 0)
                stats["errors"] += int(r.get("errors") or 0)
                stats["total_found"] += int(r.get("total_found") or 0)
                stats["leagues"].append(
                    {
                        "league_id": int(lid),
                        "loaded": loaded,
                        "found": int(r.get("total_found") or 0),
                    }
                )
                if loaded > 0:
                    try:
                        from services.form2_service import recompute_league_season

                        recompute_league_season(
                            self.db.get_connection(), int(lid), int(self.catchup_year)
                        )
                    except Exception:
                        pass
                    try:
                        from services.web_league_service import invalidate_overview_cache

                        invalidate_overview_cache()
                    except Exception:
                        pass
            except Exception as e:
                stats["errors"] += 1
                stats["leagues"].append({"league_id": int(lid), "error": str(e)[:120]})
                self.log(f"catchup: Liga {lid} Fehler: {e}")

        self.log(
            f"catchup: year={self.catchup_year} leagues={batch} "
            f"loaded={stats['loaded']} exists={stats['already_exists']} "
            f"err={stats['errors']} next_idx={self._catchup_idx}/{n}"
        )
        self._jobs["catchup"] = {"last_run": _now_iso(), "ok": True, "stats": stats}
        return stats

    # ── Job 6: Verifikation — Strategie-Treffer vor dem Spiel festhalten ─

    def job_verify(self) -> Dict[str, Any]:
        from services import strategy_presets_service, verification_service

        presets = strategy_presets_service.load_presets()
        conn = self.db.get_connection()
        try:  # Zusatz-Parameter (xG pro Tor, Finishing, SoT-Tempo …) höchstens stündlich neu
            from services import team_features_service

            team_features_service.refresh_if_due(conn, log=self.log)
        except Exception as e:
            self.log(f"features: Fehler: {e}")
        try:  # Wetter: Vorhersage alle 3 h, Messwerte täglich, neue Stadien wöchentlich
            from services import weather_service

            weather_service.refresh_if_due(conn, log=self.log)
        except Exception as e:
            self.log(f"wetter: Fehler: {e}")
        stats = verification_service.record_upcoming(conn, presets)
        stats["settled"] = verification_service.settle(conn)["settled"]
        self.log(
            f"verify: strategien={stats['strategies']} neu={stats['new']} "
            f"aktualisiert={stats['updated']} passt_nicht_mehr={stats['no_longer_matching']} "
            f"abgerechnet={stats['settled']} fehler={len(stats['errors'])}"
        )
        self._jobs["verify"] = {"last_run": _now_iso(), "ok": not stats["errors"], "stats": stats}
        self._notify(conn)
        return stats

    def _notify(self, conn: Any) -> None:
        """Telegram: neu bei Swisslos eröffnete Treffer abonnierter Strategien melden."""
        try:
            from services import notify_service

            n = notify_service.run(conn, log=self.log)
            if n["sent"] or n["errors"]:
                self.log(f"telegram: gesendet={n['sent']} fehler={n['errors']} offen={n['due'] - n['sent']}")
        except Exception as e:
            self.log(f"telegram: Fehler: {e}")

    # ── Job 7: Swisslos-Quoten (eigener Thread, ein Lauf dauert einige Minuten) ─

    def start_swisslos(self) -> bool:
        if self._swisslos_thread is not None and self._swisslos_thread.is_alive():
            return False
        self._swisslos_thread = threading.Thread(target=self.job_swisslos, name="swisslos-odds", daemon=True)
        self._swisslos_thread.start()
        return True

    def start_swisslos_quick(self) -> bool:
        """Schnell-Scan: nur die Sporttip-Seiten der 🔔-Treffer, die noch auf eine Quote warten."""
        if self._swisslos_thread is not None and self._swisslos_thread.is_alive():
            return False
        from services import notify_service

        conn = self.db.get_connection()
        try:
            pages = notify_service.waiting_pages(conn)
        except Exception as e:
            self.log(f"swisslos-schnell: Fehler: {e}")
            return False
        if not pages:
            return False
        self._swisslos_thread = threading.Thread(
            target=self.job_swisslos, kwargs={"only_pages": pages}, name="swisslos-quick", daemon=True
        )
        self._swisslos_thread.start()
        return True

    def job_swisslos(self, only_pages: Optional[List[str]] = None) -> Dict[str, Any]:
        from database import connect
        from services import swisslos_odds_service

        conn = connect(os.path.join(ROOT, "data", "flashscore.db"))
        try:
            stats = swisslos_odds_service.run(conn, log=self.log, only_pages=only_pages)
            tag = "swisslos" if only_pages is None else f"swisslos-schnell[{','.join(only_pages)}]"
            self.log(
                f"{tag}: spiele={stats['events']} zugeordnet={stats['matched']} "
                f"gespeichert={stats['written']} nicht_zugeordnet={stats['unmatched']} "
                f"dauer={stats['seconds']}s"
            )
            self._jobs["swisslos" if only_pages is None else "swisslos_quick"] = {
                "last_run": _now_iso(), "ok": True, "stats": stats,
            }
            self._notify(conn)
        except Exception as e:
            stats = {"error": str(e)}
            self.log(f"swisslos: Fehler: {e}")
            self._jobs["swisslos"] = {"last_run": _now_iso(), "ok": False, "error": str(e)}
        finally:
            conn.close()
        return stats

    # ── Job 8: echtes xG für ältere Spiele (nachts, eigener Thread) ───

    def start_real_xg(self) -> bool:
        now = datetime.now()
        if now.hour not in real_xg_service.NIGHT_HOURS or self._real_xg_done == now.strftime("%Y-%m-%d"):
            return False
        if self._real_xg_thread is not None and self._real_xg_thread.is_alive():
            return False
        self._real_xg_thread = threading.Thread(target=self.job_real_xg, name="real-xg", daemon=True)
        self._real_xg_thread.start()
        return True

    def job_real_xg(self) -> Dict[str, Any]:
        from api.sstats_client import SStatsClient
        from database import connect

        conn = connect(os.path.join(ROOT, "data", "flashscore.db"))

        def keep_going() -> bool:
            return self.running and datetime.now().hour in real_xg_service.NIGHT_HOURS

        try:
            # eigener Client: die HTTP-Session des Haupt-Threads wird nicht geteilt
            client = SStatsClient(base_url=self.client.base_url, api_key=self.client.api_key)
            self.log(f"echtes xG: Start, {real_xg_service.missing_count(conn)} Spiele offen")
            stats: Dict[str, Any] = real_xg_service.load_missing(client, conn, keep_going=keep_going, log=self.log)
            stats["open"] = real_xg_service.missing_count(conn)
            self.log(
                f"echtes xG: geprüft={stats['checked']} geladen={stats['loaded']} ohne={stats['without']} "
                f"fehler={stats['errors']} offen={stats['open']}"
            )
            self._jobs["real_xg"] = {"last_run": _now_iso(), "ok": True, "stats": stats}
        except Exception as e:
            stats = {"error": str(e)}
            self.log(f"echtes xG: Fehler: {e}")
            self._jobs["real_xg"] = {"last_run": _now_iso(), "ok": False, "error": str(e)}
        finally:
            conn.close()
        if keep_going():  # fertig oder Fehler: erst in der nächsten Nacht wieder
            self._real_xg_done = datetime.now().strftime("%Y-%m-%d")
        return stats

    # ── Main loop ─────────────────────────────────────────────────────

    def run_forever(self) -> None:
        self.running = True
        self.started_at = _now_iso()
        self.log(
            f"Live-Pipeline gestartet | sync={self.sync_interval}s "
            f"results={self.results_interval}s "
            f"odds={self.odds_interval}s enrich={self.enrich_interval}s "
            f"catchup={self.catchup_interval}s year={self.catchup_year} "
            f"delay={self.api_delay}s all_leagues={self.all_leagues}"
        )
        next_sync = 0.0
        next_ahead = 0.0
        next_results = 0.0
        next_odds = 0.0
        next_enrich = 0.0
        next_catchup = 0.0
        # Verifikation ist teuer (Analyse aller Strategien) — erst nach den anderen Jobs
        next_verify = time.time() + 120
        next_swisslos = time.time() + 60
        next_swisslos_quick = time.time() + SWISSLOS_QUICK_INTERVAL
        self._write_status()

        try:
            while self.running:
                now = time.time()
                try:
                    if now >= next_sync:
                        self.job_sync()
                        next_sync = time.time() + self.sync_interval
                        self._write_status()
                    if self.ahead_days and now >= next_ahead:
                        self.job_ahead()
                        next_ahead = time.time() + self.ahead_interval
                        self._write_status()
                    if now >= next_results:
                        self.job_results()
                        next_results = time.time() + self.results_interval
                        self._write_status()
                    if now >= next_odds:
                        self.job_odds()
                        next_odds = time.time() + self.odds_interval
                        self._write_status()
                    if now >= next_enrich:
                        self.job_enrich()
                        next_enrich = time.time() + self.enrich_interval
                        self._write_status()
                    if now >= next_catchup:
                        self.job_catchup()
                        next_catchup = time.time() + self.catchup_interval
                        self._write_status()
                    if now >= next_verify:
                        self.job_verify()
                        next_verify = time.time() + self.verify_interval
                        self._write_status()
                    self.start_real_xg()
                    if self.swisslos_interval and now >= next_swisslos:
                        if self.start_swisslos():
                            next_swisslos = time.time() + self.swisslos_interval
                            next_swisslos_quick = time.time() + SWISSLOS_QUICK_INTERVAL
                    elif self.swisslos_interval and now >= next_swisslos_quick:
                        self.start_swisslos_quick()
                        next_swisslos_quick = time.time() + SWISSLOS_QUICK_INTERVAL
                except Exception as e:
                    self.log(f"Loop-Fehler: {e}")
                    self._write_status({"last_error": str(e)})
                    time.sleep(10)
                time.sleep(5)
        except KeyboardInterrupt:
            self.log("Stop (KeyboardInterrupt)")
        finally:
            self.running = False
            self._write_status()
            self.log("Live-Pipeline beendet")

    def stop(self) -> None:
        self.running = False
