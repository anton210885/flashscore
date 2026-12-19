"""Telegram-Benachrichtigung: Swisslos hat ein Spiel eröffnet, das zu einer abonnierten Strategie passt.

Pro Konto: Telegram-Chat verknüpfen und Strategien mit der Glocke abonnieren.
Gemeldet wird jedes (Konto, Strategie, Spiel, Markt) genau einmal — sobald das Spiel als
offener Strategie-Treffer in der Verifikation steht UND Swisslos eine Quote für den Markt hat.
"""
from __future__ import annotations

import html
import os
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional
from zoneinfo import ZoneInfo

from services import swisslos_odds_service as sl_odds
from services import telegram_service as tg

TZ = ZoneInfo("Europe/Zurich")
LINK_MINUTES = 15
MAX_PER_RUN = 30  # Schutz vor einer Nachrichtenflut (Rest kommt beim nächsten Lauf)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS notify_telegram (
    user_id INTEGER PRIMARY KEY,
    chat_id INTEGER NOT NULL,
    linked_at TEXT
);
CREATE TABLE IF NOT EXISTS notify_subscriptions (
    user_id INTEGER NOT NULL,
    strategy_id TEXT NOT NULL,
    created_at TEXT,
    PRIMARY KEY (user_id, strategy_id)
);
CREATE TABLE IF NOT EXISTS notify_prefs (
    user_id INTEGER PRIMARY KEY,
    all_hits INTEGER NOT NULL DEFAULT 0,   -- 1 = auch Treffer ohne Swisslos-Quote melden
    all_since TEXT                         -- erst Treffer ab diesem Zeitpunkt (sonst Flut beim Einschalten)
);
CREATE TABLE IF NOT EXISTS notify_sent_hits (
    user_id INTEGER NOT NULL,
    strategy_id TEXT NOT NULL,
    game_id INTEGER NOT NULL,
    market TEXT NOT NULL,
    sent_at TEXT,
    PRIMARY KEY (user_id, strategy_id, game_id, market)
);
CREATE TABLE IF NOT EXISTS notify_link_codes (
    code TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS notify_sent (
    user_id INTEGER NOT NULL,
    strategy_id TEXT NOT NULL,
    game_id INTEGER NOT NULL,
    market TEXT NOT NULL,
    sent_at TEXT,
    PRIMARY KEY (user_id, strategy_id, game_id, market)
);
"""

_lock = threading.Lock()


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_SQL)
    # Für das Aufräumen nach dem Spiel: wohin gesendet, welche Nachricht, wann erledigt
    for table in ("notify_sent", "notify_sent_hits"):
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for col, typ in (("chat_id", "INTEGER"), ("message_id", "INTEGER"), ("cleaned_at", "TEXT"), ("text", "TEXT")):
            if col not in cols:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
    conn.commit()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ── Konto ↔ Telegram ───────────────────────────────────────────────────

def chat_of(conn: sqlite3.Connection, user_id: int) -> Optional[int]:
    ensure_schema(conn)
    row = conn.execute("SELECT chat_id FROM notify_telegram WHERE user_id = ?", (int(user_id),)).fetchone()
    return int(row[0]) if row else None


_CODE_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # ohne 0/O, 1/I — gut abtippbar


def start_link(conn: sqlite3.Connection, user_id: int) -> Dict[str, Any]:
    """Einmal-Code (15 Min gültig) — als Link t.me/<bot>?start=<code> oder zum Abtippen im Bot.

    Liegt in der Datenbank, damit ein Neustart des Servers laufende Verknüpfungen nicht verwirft.
    """
    ensure_schema(conn)
    bot = tg.bot_username()
    if not bot:
        raise tg.TelegramError("Kein Telegram-Bot eingerichtet (TELEGRAM_BOT_TOKEN fehlt).")
    code = "".join(secrets.choice(_CODE_CHARS) for _ in range(8))
    now = time.time()
    conn.execute("DELETE FROM notify_link_codes WHERE expires_at < ? OR user_id = ?", (now, int(user_id)))
    conn.execute("INSERT INTO notify_link_codes (code, user_id, expires_at) VALUES (?, ?, ?)",
                 (code, int(user_id), now + LINK_MINUTES * 60))
    conn.commit()
    return {"url": f"https://t.me/{bot}?start={code}", "bot": bot, "code": code, "minutes": LINK_MINUTES}


def check_link(conn: sqlite3.Connection, user_id: int) -> bool:
    """Neue Nachrichten an den Bot lesen und passende Codes verknüpfen; True = dieses Konto verbunden."""
    ensure_schema(conn)
    with _lock:
        messages = tg.read_private_messages()
        now = time.time()
        for chat_id, text in messages:
            code = tg.code_from_text(text)
            row = conn.execute("SELECT user_id FROM notify_link_codes WHERE code = ? AND expires_at >= ?",
                               (code, now)).fetchone() if code else None
            if not row:
                reply = ("Hallo! Um Meldungen zu bekommen, in der Flashscore-App unter Verifikation → "
                         "„Telegram verbinden“ klicken und den angezeigten Code hier senden.")
                if code:
                    reply = "❌ Code unbekannt oder abgelaufen. In der App einen neuen Code erzeugen und hier senden."
                try:
                    tg.send(chat_id, reply)
                except tg.TelegramError:
                    pass
                continue
            conn.execute("DELETE FROM notify_link_codes WHERE code = ?", (code,))
            conn.execute(
                """INSERT INTO notify_telegram (user_id, chat_id, linked_at) VALUES (?, ?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET chat_id = excluded.chat_id, linked_at = excluded.linked_at""",
                (int(row[0]), int(chat_id), _now()),
            )
            try:
                tg.send(chat_id, "✅ Verbunden. Du bekommst hier Meldungen, sobald Swisslos ein Spiel deiner Strategien eröffnet.")
            except tg.TelegramError:
                pass
        conn.commit()
    return chat_of(conn, user_id) is not None


def unlink(conn: sqlite3.Connection, user_id: int) -> None:
    ensure_schema(conn)
    conn.execute("DELETE FROM notify_telegram WHERE user_id = ?", (int(user_id),))
    conn.commit()


def send_test(conn: sqlite3.Connection, user_id: int) -> None:
    chat = chat_of(conn, user_id)
    if chat is None:
        raise tg.TelegramError("Telegram ist für dein Konto noch nicht verbunden.")
    tg.send(chat, "🔔 Testnachricht von Flashscore — die Benachrichtigung funktioniert.")


# ── Abos ───────────────────────────────────────────────────────────────

def subscriptions(conn: sqlite3.Connection, user_id: int) -> List[str]:
    ensure_schema(conn)
    return [r[0] for r in conn.execute(
        "SELECT strategy_id FROM notify_subscriptions WHERE user_id = ? ORDER BY strategy_id", (int(user_id),)
    )]


def set_subscription(conn: sqlite3.Connection, user_id: int, strategy_id: str, on: bool) -> None:
    ensure_schema(conn)
    if on:
        conn.execute(
            "INSERT OR IGNORE INTO notify_subscriptions (user_id, strategy_id, created_at) VALUES (?, ?, ?)",
            (int(user_id), str(strategy_id), _now()),
        )
    else:
        conn.execute(
            "DELETE FROM notify_subscriptions WHERE user_id = ? AND strategy_id = ?", (int(user_id), str(strategy_id))
        )
    conn.commit()


def prefs(conn: sqlite3.Connection, user_id: int) -> Dict[str, Any]:
    ensure_schema(conn)
    row = conn.execute("SELECT all_hits, all_since FROM notify_prefs WHERE user_id = ?", (int(user_id),)).fetchone()
    return {"all_hits": bool(row and row[0]), "all_since": row[1] if row else None}


def set_all_hits(conn: sqlite3.Connection, user_id: int, on: bool) -> None:
    """Auch Treffer ohne Swisslos melden. Beim Einschalten zählen nur Treffer ab jetzt."""
    ensure_schema(conn)
    since = datetime.now().isoformat(timespec="seconds") if on else None
    conn.execute(
        """INSERT INTO notify_prefs (user_id, all_hits, all_since) VALUES (?, ?, ?)
           ON CONFLICT(user_id) DO UPDATE SET all_hits = excluded.all_hits,
           all_since = CASE WHEN excluded.all_hits = 1 THEN excluded.all_since ELSE notify_prefs.all_since END""",
        (int(user_id), int(bool(on)), since),
    )
    conn.commit()


# ── Versand ────────────────────────────────────────────────────────────

def _fmt_time(value: Any) -> str:
    try:
        t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return str(value or "")
    if t.tzinfo is None:
        t = t.astimezone()
    days = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
    t = t.astimezone(TZ)
    ahead = (t.date() - datetime.now(TZ).date()).days
    when = "heute" if ahead <= 0 else "morgen" if ahead == 1 else f"in {ahead} Tagen"
    return f"{days[t.weekday()]} {t:%d.%m. %H:%M} ({when})"


def _copy_line(row: Dict[str, Any]) -> str:
    """Teamnamen als Code — in Telegram kopiert ein Antippen sie (für die Suche beim Buchmacher)."""
    teams = " ".join(str(row.get(k) or "") for k in ("home", "away")).strip()
    return f"🔎 <code>{html.escape(teams)}</code>"


def _odds(v: Any) -> str:
    return "—" if v is None else f"{float(v):.2f}".replace(".", ",")


def _weather_line(row: Dict[str, Any]) -> Optional[str]:
    """z. B. „🌡 6 °C · 💨 Wind 32 km/h (Böen 55) · 🌧 1,2 mm“ — nur wenn Wetter bekannt."""
    t = row.get("wx_temp")
    if t is None:
        return None
    def n(v: Any) -> str:
        return f"{float(v):.0f}"
    parts = [f"🌡 {n(t)} °C"]
    if row.get("wx_wind") is not None:
        w = f"💨 Wind {n(row['wx_wind'])} km/h"
        if row.get("wx_gust") is not None:
            w += f" (Böen {n(row['wx_gust'])})"
        if float(row["wx_wind"]) >= 30 or float(row.get("wx_gust") or 0) >= 45:
            w += " ⚠️"
        parts.append(w)
    if (row.get("wx_rain") or 0) >= 0.1:
        parts.append(f"🌧 {float(row['wx_rain']):.1f} mm".replace(".", ","))
    src = " (Vorhersage)" if row.get("wx_source") == "fc" else ""
    return " · ".join(parts) + src


def strategy_form(conn: sqlite3.Connection, strategy_ids: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    """Ganze Strategie (Backtest über alle vergangenen Spiele, bei jeder Verifikationsrunde aktualisiert):
    Wetten, Profit, ROI, laufende Serie, Max-Serie, Median-Serie (ab 2 Spielen), letzte 5."""
    import json

    ids = sorted({str(s) for s in strategy_ids if s})
    out: Dict[str, Dict[str, Any]] = {}
    if not ids:
        return out
    ph = ",".join("?" * len(ids))
    for sid, hist in conn.execute(
        f"SELECT strategy_id, history_json FROM verification_strategy_stats WHERE strategy_id IN ({ph})", ids
    ):
        try:
            h = json.loads(hist or "null") or {}
        except ValueError:
            continue
        if not h:
            continue
        cw, cl = int(h.get("current_winning_streak") or 0), int(h.get("current_losing_streak") or 0)
        out[sid] = {
            "n": int(h.get("n_bets") or 0),
            "profit": float(h.get("profit") or 0.0),
            "roi": h.get("roi_pct"),
            "streak": cw if cw else -cl,
            "max_win": int(h.get("max_winning_streak") or 0),
            "max_loss": int(h.get("max_losing_streak") or 0),
            "med_win": h.get("median_winning_streak_2"),
            "med_loss": h.get("median_losing_streak_2"),
            "last5": "".join("✅" if x else "❌" for x in (h.get("last_results") or [])),
        }
        from services import verification_service as verif

        g = verif.status_group(out[sid]["streak"], out[sid]["med_loss"], out[sid]["max_loss"])
        out[sid]["status"] = verif.STATUS_LABEL.get(g) if g else None
    return out


def _form_line(row: Dict[str, Any]) -> Optional[str]:
    """Strategie gesamt (Backtest): Profit, ROI, laufende Serie, Max- und Median-Serie, letzte 5."""
    f = row.get("form")
    if not f or not f.get("n"):
        return None

    def num(v: Any, d: int = 1) -> str:
        return "—" if v is None else f"{float(v):+.{d}f}".replace(".", ",")

    def m(v: Any) -> str:
        return "—" if v is None else f"{float(v):g}".replace(".", ",")

    icon = "📈" if f["profit"] > 0 else "📉"
    s = f["streak"]
    serie = f"Serie {s}× ✅ positiv" if s > 0 else f"Serie {-s}× ❌ negativ" if s < 0 else "Serie —"
    last = f" · letzte {len(f['last5'])}: {f['last5']}" if f.get("last5") else ""
    if f.get("status"):
        serie += f" · Status <b>{f['status']}</b>"
    return (
        f"{icon} Strategie gesamt: {f['n']} Wetten · Profit <b>{num(f['profit'], 2)} E</b> (ROI {num(f['roi'])} %)\n"
        f"{serie}{last}\n"
        f"Max-Serie ✅ {f['max_win']} / ❌ {f['max_loss']} · Median (ab 2) ✅ {m(f['med_win'])} / ❌ {m(f['med_loss'])}"
    )


def _with_weather(conn: sqlite3.Connection, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Wetter + bisherige Form der Strategie an die Treffer hängen."""
    try:
        from services import weather_service

        weather_service.attach(conn, rows)
    except Exception:
        pass
    try:
        form = strategy_form(conn, (r.get("strategy_id") for r in rows))
        for r in rows:
            r["form"] = form.get(str(r.get("strategy_id")))
    except Exception:
        pass
    return rows


# ── Bahigo ──────────────────────────────────────────────────────────
# Bahigos Spiel-Seiten haben interne Kennungen, die nur über die (bot-geschützte) Schnittstelle zu bekommen
# sind. Darum nur ein Link auf Bahigos eigene Suche mit dem markantesten Wort der Teamnamen — der Server
# ruft Bahigo dabei nie auf, du öffnest den Link selbst. Adresse wechselt ab und zu → BAHIGO_URL in der .env.
_BAHIGO_STOP = {
    "fc", "sc", "ac", "afc", "cf", "cd", "ud", "sd", "sv", "fk", "nk", "sk", "if", "bk", "ik", "ff", "aik", "hjk",
    "club", "city", "united", "town", "real", "sporting", "athletic", "atletico", "deportivo", "olympique",
    "racing", "dinamo", "dynamo", "union", "spvgg", "borussia", "rovers", "wanderers", "women", "reserves",
    "calcio", "football", "futbol", "clube", "esporte", "sport", "sports", "kickers",
    "hapoel", "maccabi", "ironi", "beitar", "bnei",
}


def _ascii(w: str) -> str:
    """Göteborg → Goteborg, Kasımpaşa → Kasimpasa (Wettanbieter schreiben Namen oft ohne Akzente)."""
    import unicodedata

    w = w.replace("ı", "i").replace("ø", "o").replace("Ø", "O").replace("ß", "ss").replace("æ", "ae").replace("đ", "d")
    return "".join(ch for ch in unicodedata.normalize("NFKD", w) if not unicodedata.combining(ch))


def bahigo_term(home: str, away: str) -> str:
    """Längstes markantes Wort beider Teams (ohne Kürzel wie FC/SV und Allerweltswörter), bei Gleichstand Heim."""
    best = ""
    for name in (home or "", away or ""):
        for w in re.findall(r"[^\W\d_]+", name):
            w = _ascii(w)
            if len(w) >= 4 and w.lower() not in _BAHIGO_STOP and len(w) > len(best):
                best = w
    return best or _ascii(((home or away or "").split() or [""])[0])


def bahigo_url(home: str, away: str) -> str:
    from urllib.parse import quote

    base = (os.environ.get("BAHIGO_URL") or "https://m.bahigo69.com").rstrip("/")
    return f"{base}/#de/sports/search/{quote(bahigo_term(home, away))}"


def _bahigo_link(row: Dict[str, Any]) -> str:
    return f'<a href="{html.escape(bahigo_url(row.get("home"), row.get("away")))}">Bei Bahigo suchen</a>'


def message(row: Dict[str, Any]) -> str:
    e = html.escape
    our = (row["odds_opening"] if row["odds_type"] == "opening" else row["odds_closing"]) or row["odds_first"]
    lines = [
        f"🆕 <b>Swisslos eröffnet:</b> {e(row['home'] or '')} – {e(row['away'] or '')}",
        f"{_fmt_time(row['date'])} · {e(row['country'] or '')} {e(row['league'] or '')}".strip(),
        f"Strategie <b>{e(row['strategy_name'] or row['strategy_id'])}</b> · {e(row['market'])}",
        _form_line(row),
        f"Swisslos <b>{_odds(row['sl_odds'])}</b> (Strategie-Quote {_odds(our)})",
        _weather_line(row),
        _copy_line(row),
    ]
    lines = [l for l in lines if l]
    links = [_bahigo_link(row)]
    if row.get("sporttip_page"):
        links.insert(0, f'<a href="{e(sl_odds_url(row["sporttip_page"]))}">Bei Sporttip öffnen</a>')
    lines.append(" · ".join(links))
    return "\n".join(lines)


def hit_message(row: Dict[str, Any]) -> str:
    """Neuer Strategie-Treffer (Spiel ist nicht oder noch nicht bei Swisslos eröffnet)."""
    e = html.escape
    our = (row["odds_opening"] if row["odds_type"] == "opening" else row["odds_closing"]) or row["odds_first"]
    lines = [
        f"🎯 <b>Neuer Treffer:</b> {e(row['home'] or '')} – {e(row['away'] or '')}",
        f"{_fmt_time(row['date'])} · {e(row['country'] or '')} {e(row['league'] or '')}".strip(),
        f"Strategie <b>{e(row['strategy_name'] or row['strategy_id'])}</b> · {e(row['market'])}",
        _form_line(row),
        f"Quote <b>{_odds(our)}</b> ({'Opening' if row['odds_type'] == 'opening' else 'Closing'}, Marktquote)",
        "Swisslos: noch keine Quote" if row.get("in_swisslos") else "Swisslos: Liga nicht im Angebot",
        _weather_line(row),
        _copy_line(row),
        _bahigo_link(row),
    ]
    lines = [l for l in lines if l]
    return "\n".join(lines)


def due_hits(conn: sqlite3.Connection, active_users: Optional[Iterable[int]] = None) -> List[Dict[str, Any]]:
    """Neue offene Treffer abonnierter Strategien ohne Swisslos-Quote (für Konten mit „alle Treffer“)."""
    from services import swisslos_service

    ensure_schema(conn)
    if not conn.execute("SELECT 1 FROM notify_prefs WHERE all_hits = 1 LIMIT 1").fetchone():
        return []
    sl_odds.ensure_schema(conn)
    cases = " ".join(f"WHEN '{m}' THEN s.{col}" for m, col in sl_odds.MARKET_COL.items())
    conn.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in conn.execute(
            f"""
            SELECT ns.user_id, t.chat_id, v.strategy_id, v.strategy_name, v.game_id, v.market, v.date,
                   v.country, v.league, v.home, v.away, v.odds_type, v.odds_first, v.odds_opening,
                   v.odds_closing, u.league_id
            FROM notify_subscriptions ns
            JOIN notify_telegram t ON t.user_id = ns.user_id
            JOIN notify_prefs pr ON pr.user_id = ns.user_id AND pr.all_hits = 1
            JOIN verification_bets v ON v.strategy_id = ns.strategy_id AND v.settled_at IS NULL
                 AND COALESCE(v.still_matches, 1) = 1 AND v.first_seen_at >= pr.all_since
            LEFT JOIN upcoming_games u ON u.id = v.game_id
            LEFT JOIN swisslos_odds s ON s.game_id = v.game_id
            WHERE (s.game_id IS NULL OR (CASE v.market {cases} END) IS NULL)
              AND NOT EXISTS (SELECT 1 FROM notify_sent_hits x WHERE x.user_id = ns.user_id
                    AND x.strategy_id = v.strategy_id AND x.game_id = v.game_id AND x.market = v.market)
              AND NOT EXISTS (SELECT 1 FROM notify_sent x WHERE x.user_id = ns.user_id
                    AND x.strategy_id = v.strategy_id AND x.game_id = v.game_id AND x.market = v.market)
            ORDER BY v.date
            """
        )]
    finally:
        conn.row_factory = None
    now = datetime.now(timezone.utc)
    allowed = None if active_users is None else {int(u) for u in active_users}
    out = []
    for r in rows:
        if allowed is not None and int(r["user_id"]) not in allowed:
            continue
        try:
            ko = datetime.fromisoformat(str(r["date"]).replace("Z", "+00:00"))
            ko = ko if ko.tzinfo else ko.astimezone()
        except (TypeError, ValueError):
            continue
        if ko > now:
            r["in_swisslos"] = bool(r.get("league_id") is not None and swisslos_service.is_swisslos(r["league_id"]))
            out.append(r)
    return _with_weather(conn, out)


def sl_odds_url(page: str) -> str:
    from services.verification_service import SPORTTIP_URL

    return f"{SPORTTIP_URL}/{page}"


def due(conn: sqlite3.Connection, active_users: Optional[Iterable[int]] = None) -> List[Dict[str, Any]]:
    """Offene, noch nicht angepfiffene Treffer abonnierter Strategien mit Swisslos-Quote, noch nicht gemeldet."""
    ensure_schema(conn)
    sl_odds.ensure_schema(conn)
    cases = " ".join(f"WHEN '{m}' THEN s.{col}" for m, col in sl_odds.MARKET_COL.items())
    conn.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in conn.execute(
            f"""
            SELECT ns.user_id, t.chat_id, v.strategy_id, v.strategy_name, v.game_id, v.market, v.date,
                   v.country, v.league, v.home, v.away, v.odds_type, v.odds_first, v.odds_opening,
                   v.odds_closing, s.sporttip_page, CASE v.market {cases} END AS sl_odds
            FROM notify_subscriptions ns
            JOIN notify_telegram t ON t.user_id = ns.user_id
            JOIN verification_bets v ON v.strategy_id = ns.strategy_id AND v.settled_at IS NULL
            JOIN swisslos_odds s ON s.game_id = v.game_id
            WHERE NOT EXISTS (
                SELECT 1 FROM notify_sent x
                WHERE x.user_id = ns.user_id AND x.strategy_id = v.strategy_id
                  AND x.game_id = v.game_id AND x.market = v.market
            )
            ORDER BY v.date
            """
        )]
    finally:
        conn.row_factory = None
    now = datetime.now(timezone.utc)
    allowed = None if active_users is None else {int(u) for u in active_users}
    out = []
    for r in rows:
        if r["sl_odds"] is None or (allowed is not None and int(r["user_id"]) not in allowed):
            continue
        try:
            ko = datetime.fromisoformat(str(r["date"]).replace("Z", "+00:00"))
            ko = ko if ko.tzinfo else ko.astimezone()
        except (TypeError, ValueError):
            continue
        if ko > now:
            out.append(r)
    return _with_weather(conn, out)


def waiting_pages(conn: sqlite3.Connection, horizon_hours: int = 30) -> List[str]:
    """Sporttip-Seiten der 🔔-Treffer, die noch auf eine Swisslos-Quote warten (Anstoß in den nächsten Stunden)."""
    if not tg.configured():
        return []
    from services import swisslos_service

    ensure_schema(conn)
    sl_odds.ensure_schema(conn)
    cases = " ".join(f"WHEN '{m}' THEN s.{col}" for m, col in sl_odds.MARKET_COL.items())
    rows = conn.execute(
        f"""
        SELECT DISTINCT v.date, u.country_name, u.league_id
        FROM notify_subscriptions ns
        JOIN notify_telegram t ON t.user_id = ns.user_id
        JOIN verification_bets v ON v.strategy_id = ns.strategy_id AND v.settled_at IS NULL
        JOIN upcoming_games u ON u.id = v.game_id
        LEFT JOIN swisslos_odds s ON s.game_id = v.game_id
        WHERE s.game_id IS NULL OR (CASE v.market {cases} END) IS NULL
        """
    ).fetchall()
    now = datetime.now(timezone.utc)
    pages = set()
    for date, country, league_id in rows:
        if not swisslos_service.is_swisslos(league_id):
            continue
        try:
            ko = datetime.fromisoformat(str(date).replace("Z", "+00:00"))
            ko = ko if ko.tzinfo else ko.astimezone()
        except (TypeError, ValueError):
            continue
        if not (now < ko <= now + timedelta(hours=horizon_hours)):
            continue
        page = sl_odds.page_for(country, league_id)
        if page:
            pages.add(page)
    return sorted(pages)


def run(conn: sqlite3.Connection, log: Callable[[str], None] = print) -> Dict[str, int]:
    """Fällige Meldungen verschicken (nach Swisslos-Lauf und Verifikations-Scan)."""
    stats = {"due": 0, "sent": 0, "errors": 0}
    if not tg.configured():
        return stats
    from services import accounts_service as acc

    active = [u["id"] for u in acc.list_users() if not u["disabled"]]
    # Swisslos zuerst: ein Spiel mit Swisslos-Quote braucht keine zusätzliche „Neuer Treffer“-Meldung
    jobs = [(r, message(r), "notify_sent") for r in due(conn, active)]
    jobs += [(r, hit_message(r), "notify_sent_hits") for r in due_hits(conn, active)]
    stats["due"] = len(jobs)
    for r, text, table in jobs[:MAX_PER_RUN]:
        try:
            mid = tg.send(r["chat_id"], text)
        except tg.TelegramError as e:
            stats["errors"] += 1
            if stats["errors"] <= 3:
                log(f"telegram: Senden fehlgeschlagen: {e}")
            continue
        conn.execute(
            f"""INSERT OR IGNORE INTO {table} (user_id, strategy_id, game_id, market, sent_at, chat_id, message_id, text)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (r["user_id"], r["strategy_id"], r["game_id"], r["market"], _now(), r["chat_id"], mid, text),
        )
        conn.commit()
        stats["sent"] += 1
        time.sleep(0.1)
    try:
        c = cleanup(conn, log)
        stats.update({k: v for k, v in c.items() if v})
    except Exception as e:  # Aufräumen darf das Senden nie stören
        log(f"telegram: Aufräumen fehlgeschlagen: {e}")
    try:
        u = refresh_open(conn, log)
        stats.update({k: v for k, v in u.items() if v})
    except Exception as e:
        log(f"telegram: Nachführen fehlgeschlagen: {e}")
    return stats


_STATUS_RE = re.compile(r"Status <b>([^<]*)</b>")
REFRESH_MAX = 100  # Telegram: ~1 Nachricht/s pro Chat — höchstens so viele Änderungen je Lauf


def _status_of(text: Optional[str]) -> Optional[str]:
    m = _STATUS_RE.search(text or "")
    return m.group(1) if m else None


def open_rows(conn: sqlite3.Connection, table: str) -> List[Dict[str, Any]]:
    """Gesendete, noch offene Meldungen (Spiel nicht abgerechnet, noch nicht angepfiffen) mit allen Daten
    für den Meldungs-Text — Form/Status und Wetter wie beim ersten Senden frisch berechnet."""
    from services import swisslos_service

    sl_odds.ensure_schema(conn)
    cases = " ".join(f"WHEN '{m}' THEN s.{col}" for m, col in sl_odds.MARKET_COL.items())
    conn.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in conn.execute(
            f"""SELECT x.rowid AS rid, x.chat_id, x.message_id, x.text AS old_text, x.user_id,
                       v.strategy_id, v.strategy_name, v.game_id, v.market, v.date, v.country, v.league,
                       v.home, v.away, v.odds_type, v.odds_first, v.odds_opening, v.odds_closing,
                       s.sporttip_page, CASE v.market {cases} END AS sl_odds, u.league_id
                FROM {table} x
                JOIN verification_bets v ON v.strategy_id = x.strategy_id AND v.game_id = x.game_id
                     AND v.market = x.market AND v.settled_at IS NULL
                LEFT JOIN swisslos_odds s ON s.game_id = v.game_id
                LEFT JOIN upcoming_games u ON u.id = v.game_id
                WHERE x.message_id IS NOT NULL AND x.chat_id IS NOT NULL AND x.cleaned_at IS NULL
                  AND x.text IS NOT NULL
                ORDER BY v.date"""
        )]
    finally:
        conn.row_factory = None
    now = datetime.now(timezone.utc)
    out = []
    for r in rows:
        try:
            ko = datetime.fromisoformat(str(r["date"]).replace("Z", "+00:00"))
            ko = ko if ko.tzinfo else ko.astimezone()
        except (TypeError, ValueError):
            continue
        if ko > now:
            r["in_swisslos"] = bool(r.get("league_id") is not None and swisslos_service.is_swisslos(r["league_id"]))
            out.append(r)
    return _with_weather(conn, out)


def refresh_open(conn: sqlite3.Connection, log: Callable[[str], None] = print) -> Dict[str, int]:
    """Offene Meldungen nachführen, wenn sich ihr Inhalt geändert hat (z.B. weil ein anderes Spiel derselben
    Strategie fertig ist): Serien-Status anders → alte Meldung löschen und neu senden (erscheint unten im Chat);
    sonst (Profit, letzte 5, Quote, Wetter …) still an Ort und Stelle ändern."""
    ensure_schema(conn)
    stats = {"resent": 0, "edited": 0, "refresh_errors": 0}
    budget = REFRESH_MAX
    for table, build in (("notify_sent", message), ("notify_sent_hits", hit_message)):
        for r in open_rows(conn, table):
            if budget <= 0:
                return stats
            text = build(r)
            if text == r["old_text"]:
                continue
            budget -= 1
            try:
                if _status_of(text) != _status_of(r["old_text"]):
                    mid = tg.send(r["chat_id"], text, silent=True)
                    try:
                        tg.delete(r["chat_id"], r["message_id"])
                    except tg.TelegramError:
                        pass  # schon weg — die neue Meldung gilt
                    conn.execute(
                        f"UPDATE {table} SET message_id = ?, text = ?, sent_at = ? WHERE rowid = ?",
                        (mid, text, _now(), r["rid"]),
                    )
                    stats["resent"] += 1
                else:
                    try:
                        tg.edit(r["chat_id"], r["message_id"], text)
                    except tg.TelegramError as e:
                        if "not modified" not in str(e).lower():
                            raise
                    conn.execute(f"UPDATE {table} SET text = ? WHERE rowid = ?", (text, r["rid"]))
                    stats["edited"] += 1
                conn.commit()
            except tg.TelegramError as e:
                stats["refresh_errors"] += 1
                if stats["refresh_errors"] <= 3:
                    log(f"telegram: Nachführen fehlgeschlagen: {e}")
                if "retry after" in str(e).lower():
                    return stats
            time.sleep(1.0)
    return stats


DELETE_WITHIN_H = 47  # Telegram: Bots dürfen eigene Nachrichten nur bis 48 h nach dem Senden löschen
REFRESH_AFTER_H = 44  # offene Meldungen vorher still neu senden, damit sie nach dem Spiel löschbar bleiben


def result_line(row: Dict[str, Any]) -> str:
    """Kurzfassung nach dem Spiel (Ersatz, wenn Löschen nicht mehr erlaubt ist)."""
    e = html.escape
    teams = f"{e(row.get('home') or '')} – {e(row.get('away') or '')}"
    if row.get("void_reason"):
        return f"⚪ <s>Storniert · {teams} · {e(row['market'])}</s>"
    score = f"{row.get('home_score')}:{row.get('away_score')}" if row.get("home_score") is not None else ""
    p = float(row.get("profit") or 0)
    head = "✅ Gewonnen" if (row.get("won") == 1) else "❌ Verloren"
    return f"{head} {score} · {teams} · {e(row['market'])} · {f'{p:+.2f}'.replace('.', ',')} E"


def cleanup(conn: sqlite3.Connection, log: Callable[[str], None] = print) -> Dict[str, int]:
    """Meldungen zu abgerechneten Spielen löschen; zu alt zum Löschen → auf eine Ergebniszeile kürzen."""
    ensure_schema(conn)
    stats = {"deleted": 0, "shortened": 0, "refreshed": 0, "clean_errors": 0}
    limit = datetime.now() - timedelta(hours=DELETE_WITHIN_H)
    refresh_before = (datetime.now() - timedelta(hours=REFRESH_AFTER_H)).isoformat(timespec="seconds")
    for table in ("notify_sent", "notify_sent_hits"):
        # Spiel noch nicht abgerechnet, Meldung bald zu alt zum Löschen → still neu senden, alte löschen
        conn.row_factory = sqlite3.Row
        try:
            stale = [dict(r) for r in conn.execute(
                f"""SELECT n.rowid AS rid, n.chat_id, n.message_id, n.text
                    FROM {table} n
                    LEFT JOIN verification_bets v ON v.strategy_id = n.strategy_id AND v.game_id = n.game_id
                         AND v.market = n.market
                    WHERE n.message_id IS NOT NULL AND n.chat_id IS NOT NULL AND n.cleaned_at IS NULL
                      AND n.text IS NOT NULL AND n.sent_at < ? AND v.settled_at IS NULL
                    LIMIT 50""",
                (refresh_before,),
            )]
        finally:
            conn.row_factory = None
        for r in stale:
            try:
                mid = tg.send(r["chat_id"], r["text"], silent=True)
            except tg.TelegramError as e:
                stats["clean_errors"] += 1
                if stats["clean_errors"] <= 3:
                    log(f"telegram: Neu-Senden fehlgeschlagen: {e}")
                continue
            try:
                tg.delete(r["chat_id"], r["message_id"])
            except tg.TelegramError:
                pass  # schon weg oder nicht mehr löschbar — die neue Meldung gilt
            conn.execute(
                f"UPDATE {table} SET message_id = ?, sent_at = ? WHERE rowid = ?", (mid, _now(), r["rid"])
            )
            conn.commit()
            stats["refreshed"] += 1
            time.sleep(0.05)
        conn.row_factory = sqlite3.Row
        try:
            rows = [dict(r) for r in conn.execute(
                f"""SELECT n.rowid AS rid, n.chat_id, n.message_id, n.sent_at, v.home, v.away, v.market,
                           v.home_score, v.away_score, v.won, v.profit, v.void_reason
                    FROM {table} n
                    JOIN verification_bets v ON v.strategy_id = n.strategy_id AND v.game_id = n.game_id
                         AND v.market = n.market AND v.settled_at IS NOT NULL
                    WHERE n.message_id IS NOT NULL AND n.chat_id IS NOT NULL AND n.cleaned_at IS NULL
                    LIMIT 100"""
            )]
        finally:
            conn.row_factory = None
        for r in rows:
            try:
                sent = datetime.fromisoformat(str(r["sent_at"]))
            except (TypeError, ValueError):
                sent = limit - timedelta(hours=1)
            try:
                done = False
                if sent > limit:
                    try:
                        tg.delete(r["chat_id"], r["message_id"])
                        stats["deleted"] += 1
                        done = True
                    except tg.TelegramError as e:
                        if "can't be deleted" not in str(e).lower():
                            raise
                if not done:  # zu alt zum Löschen → kurze Ergebniszeile
                    tg.edit(r["chat_id"], r["message_id"], result_line(r))
                    stats["shortened"] += 1
            except tg.TelegramError as e:
                msg = str(e).lower()
                # Schon weg (selbst gelöscht) oder unverändert → als erledigt markieren; sonst später nochmals
                if not any(x in msg for x in ("not found", "can't be deleted", "can't be edited", "not modified")):
                    stats["clean_errors"] += 1
                    if stats["clean_errors"] <= 3:
                        log(f"telegram: Aufräumen fehlgeschlagen: {e}")
                    continue
            conn.execute(f"UPDATE {table} SET cleaned_at = ? WHERE rowid = ?", (_now(), r["rid"]))
            conn.commit()
            time.sleep(0.05)
    return stats
