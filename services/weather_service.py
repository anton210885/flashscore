"""Wetter beim Anpfiff (Temperatur, Wind, Böen, Regen) für Spiele der xG-Ligen.

Ablauf
- Stadion je Heimteam: Wikidata (Verein → Heimstadion → Koordinaten), Abgleich über Name + Land.
  → Tabelle team_venues (einmal + wöchentlich für neue Teams).
- Vergangene Spiele: gemessene Werte der nächsten Wetterstation (Meteostat, ≤ 60 km), stündlich, UTC.
- Bevorstehende Spiele: Vorhersage von Open-Meteo (gratis, ohne Schlüssel, bis 16 Tage).
  Beendete Spiele behalten die Vorhersage, bis Messwerte da sind (source 'fc' → 'obs').
→ Tabelle game_weather (game_id → Werte). Test 2024–25: Wind ≥ 30 km/h → Over −3 pp gegenüber Closing-Quote.

CLI:  python -m services.weather_service venues|history [JAHR_VON]|forecast|all
"""
from __future__ import annotations

import csv
import datetime as dt
import gzip
import json
import math
import os
import re
import sqlite3
import tempfile
import time
import unicodedata
import urllib.parse
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

FEATURE_KEYS = ("wx_temp", "wx_wind", "wx_gust", "wx_rain", "wx_rain24", "wx_rhum")

UA = {"User-Agent": "football-stats-research/1.0"}
CACHE_DIR = os.path.join(tempfile.gettempdir(), "flashscore_weather")
MAX_STATION_KM = 60
MATCH_MIN = 0.85
FORECAST_DAYS = 16
VENUE_REFRESH_SEC = 7 * 86400
FORECAST_REFRESH_SEC = 3 * 3600
OBS_REFRESH_SEC = 24 * 3600

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS team_venues (
        team_id INTEGER PRIMARY KEY, team_name TEXT, country TEXT, wd_label TEXT,
        lat REAL, lon REAL, match_score REAL, station_id TEXT, station_km REAL, updated_at REAL)""",
    """CREATE TABLE IF NOT EXISTS game_weather (
        game_id INTEGER PRIMARY KEY, wx_temp REAL, wx_wind REAL, wx_gust REAL, wx_rain REAL,
        wx_rain24 REAL, wx_rhum REAL, source TEXT, updated_at REAL)""",
    "CREATE TABLE IF NOT EXISTS game_weather_meta (k TEXT PRIMARY KEY, v TEXT)",
)

_COUNTRY = {
    "Great Britain": ["United Kingdom"], "England": ["United Kingdom"], "Scotland": ["United Kingdom"],
    "Wales": ["United Kingdom"], "Czech-Republic": ["Czech Republic"], "South-Africa": ["South Africa"],
    "Saudi-Arabia": ["Saudi Arabia"], "United-Arab-Emirates": ["United Arab Emirates"],
    "USA": ["United States", "United States of America", "Canada"],
    "Netherlands": ["Netherlands", "Kingdom of the Netherlands"], "China": ["People's Republic of China", "China"],
    "Turkey": ["Turkey", "Türkiye"], "South-Korea": ["South Korea"], "Costa-Rica": ["Costa Rica"],
    "Bosnia": ["Bosnia and Herzegovina"], "Northern-Ireland": ["United Kingdom"],
}
_STOP = set(
    "fc cf sc ac afc club de cd sd ud fk sk if bk ff sv vfl vfb tsg as ss us rc cs sporting the of ca rcd ik aik "
    "nk hnk gnk kv krc kaa calcio 1 football soccer sport sports cp clube esporte futebol atletico deportivo".split()
)


def _now() -> float:
    return time.time()


def ensure_schema(conn: sqlite3.Connection) -> None:
    for s in SCHEMA:
        conn.execute(s)


def _meta_get(conn, k: str) -> float:
    r = conn.execute("SELECT v FROM game_weather_meta WHERE k = ?", (k,)).fetchone()
    try:
        return float(r[0]) if r else 0.0
    except (TypeError, ValueError):
        return 0.0


def _meta_set(conn, k: str, v: float) -> None:
    conn.execute("INSERT OR REPLACE INTO game_weather_meta (k, v) VALUES (?, ?)", (k, str(v)))


def _get(url: str, timeout: int = 120, tries: int = 3) -> bytes:
    for i in range(tries):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read()
        except urllib.error.HTTPError as e:
            if e.code == 404 or i == tries - 1:
                raise
        except Exception:
            if i == tries - 1:
                raise
        time.sleep(5 * (i + 1))
    return b""


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    return " ".join(t for t in s.split() if t not in _STOP and not re.fullmatch(r"(18|19|20)\d\d", t))


def _dist(a: float, b: float, c: float, d: float) -> float:
    p = math.pi / 180
    x = 0.5 - math.cos((c - a) * p) / 2 + math.cos(a * p) * math.cos(c * p) * (1 - math.cos((d - b) * p)) / 2
    return 12742 * math.asin(math.sqrt(max(0.0, x)))


def _utc_hour(date_str: Any) -> Optional[dt.datetime]:
    if not date_str:
        return None
    try:
        d = dt.datetime.fromisoformat(str(date_str).replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is not None:
        d = d.astimezone(dt.timezone.utc).replace(tzinfo=None)
    return d.replace(minute=0, second=0, microsecond=0)


# ── Stadien ────────────────────────────────────────────────────────────────

def xg_league_ids(conn: sqlite3.Connection) -> List[int]:
    """Ligen, in denen fast immer xG vorhanden ist (letzte 3 Jahre)."""
    y = dt.date.today().year
    return [
        r[0]
        for r in conn.execute(
            """SELECT league_id FROM games WHERE season_year >= ? AND home_ft_result IS NOT NULL
               GROUP BY league_id HAVING COUNT(*) >= 100 AND AVG(calculated_xg_home IS NOT NULL) >= 0.9""",
            (y - 2,),
        )
    ]


def _sparql(q: str) -> List[Dict[str, str]]:
    """SPARQL als gzip-CSV (klein; grosse JSON-Antworten brechen oft mitten im Download ab)."""
    url = "https://query.wikidata.org/sparql?" + urllib.parse.urlencode({"query": q})
    hdr = {**UA, "Accept": "text/csv", "Accept-Encoding": "gzip"}
    last: Optional[Exception] = None
    for i in range(4):
        try:
            resp = urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=300)
            raw = resp.read()
            if resp.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            text = raw.decode("utf-8")
            if not text.endswith("\n"):
                raise ValueError("abgeschnitten")
            return list(csv.DictReader(text.splitlines()))
        except Exception as e:
            last = e
            time.sleep(10 * (i + 1))
    raise RuntimeError(f"Wikidata-Abfrage fehlgeschlagen: {last}")


def _wikidata_clubs() -> Dict[str, List[Tuple[str, str, float, float]]]:
    base = """?club wdt:P31 wd:Q476028 ; wdt:P115 ?venue ; wdt:P17 ?country .
      ?venue wdt:P625 ?coord ."""
    main = _sparql(f"""SELECT ?club ?name ?cname ?coord WHERE {{ {base}
      ?club rdfs:label ?name FILTER(lang(?name)="en")
      ?country rdfs:label ?cname FILTER(lang(?cname)="en") }}""")
    alts = _sparql(f"""SELECT ?club ?alt WHERE {{ {base}
      ?club skos:altLabel ?alt FILTER(lang(?alt)="en") }}""")
    alt_by: Dict[str, set] = {}
    for r in alts:
        alt_by.setdefault(r["club"], set()).add(r["alt"])
    by_country: Dict[str, List[Tuple[str, str, float, float]]] = {}
    seen = set()
    for r in main:
        nums = re.findall(r"-?\d+\.?\d*", r.get("coord", ""))
        if len(nums) < 2 or (r["club"], r["cname"]) in seen:
            continue
        seen.add((r["club"], r["cname"]))
        lon, lat = float(nums[0]), float(nums[1])
        for name in {r.get("name", ""), *alt_by.get(r["club"], ())}:
            n = _norm(name)
            if n:
                by_country.setdefault(r["cname"], []).append((n, r.get("name", ""), lat, lon))
    return by_country


def _stations() -> List[Dict[str, Any]]:
    os.makedirs(CACHE_DIR, exist_ok=True)
    fn = os.path.join(CACHE_DIR, "stations.json")
    if not os.path.exists(fn) or _now() - os.path.getmtime(fn) > 30 * 86400:
        raw = gzip.decompress(_get("https://bulk.meteostat.net/v2/stations/lite.json.gz"))
        with open(fn, "wb") as f:
            f.write(raw)
    with open(fn, encoding="utf-8") as f:
        st = json.load(f)
    cut = (dt.date.today() - dt.timedelta(days=450)).isoformat()  # Stationsliste wird selten aktualisiert
    out = []
    for s in st:
        h = (s.get("inventory") or {}).get("hourly") or {}
        loc = s.get("location") or {}
        if h.get("start") and (h.get("end") or "") >= cut and loc.get("latitude") is not None:
            out.append({"id": s["id"], "lat": loc["latitude"], "lon": loc["longitude"], "start": h["start"]})
    return out


def build_venues(conn: sqlite3.Connection, only_new: bool = True, log: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    """Heimteams der xG-Ligen ihrem Stadion (Wikidata) und der nächsten Wetterstation zuordnen."""
    ensure_schema(conn)
    lg = xg_league_ids(conn)
    if not lg:
        return {"teams": 0}
    ph = ",".join("?" * len(lg))
    y = dt.date.today().year
    teams: Dict[int, Tuple[str, str]] = {}
    for tab in ("games", "upcoming_games"):
        for tid, name, country in conn.execute(
            f"""SELECT home_team_id, MAX(home_team_name), MAX(country_name) FROM {tab}
                WHERE league_id IN ({ph}) AND season_year >= ? AND home_team_id IS NOT NULL GROUP BY home_team_id""",
            (*lg, y - 3),
        ):
            teams.setdefault(tid, (name, country))
    have = {r[0] for r in conn.execute("SELECT team_id FROM team_venues")}
    todo = {k: v for k, v in teams.items() if not (only_new and k in have)}
    if not todo:
        return {"teams": len(teams), "new": 0}
    clubs = _wikidata_clubs()
    stations = _stations()
    now = _now()
    n_ok = 0
    for tid, (name, country) in todo.items():
        nn = _norm(name)
        best = None
        for key in _COUNTRY.get(country, [country]):
            for cn, label, lat, lon in clubs.get(key, []):
                sc = 1.0 if cn == nn else SequenceMatcher(None, cn, nn).ratio()
                if sc < 1.0 and nn and (f" {nn} " in f" {cn} " or f" {cn} " in f" {nn} "):
                    sc = max(sc, 0.9)
                if best is None or sc > best[0]:
                    best = (sc, label, lat, lon)
        if not best or best[0] < MATCH_MIN:
            conn.execute(
                "INSERT OR REPLACE INTO team_venues (team_id, team_name, country, match_score, updated_at) VALUES (?,?,?,?,?)",
                (tid, name, country, round(best[0], 2) if best else None, now),
            )
            continue
        _, label, lat, lon = best
        st = min(stations, key=lambda s: _dist(lat, lon, s["lat"], s["lon"]))
        km = _dist(lat, lon, st["lat"], st["lon"])
        conn.execute(
            """INSERT OR REPLACE INTO team_venues
               (team_id, team_name, country, wd_label, lat, lon, match_score, station_id, station_km, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (tid, name, country, label, lat, lon, round(best[0], 2),
             st["id"] if km <= MAX_STATION_KM else None, round(km, 1), now),
        )
        n_ok += 1
    conn.commit()
    res = {"teams": len(teams), "new": len(todo), "matched": n_ok}
    if log:
        log(f"wetter: Stadien {res}")
    return res


# ── Messwerte (Meteostat) ──────────────────────────────────────────────────

def _f(v: Any) -> Optional[float]:
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _station_year(sid: str, year: int, hours: set, force: bool = False) -> Dict[Tuple[int, int, int], Tuple]:
    """Nur die benötigten Stunden (month, day, hour) einer Station/Jahr laden."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    fn = os.path.join(CACHE_DIR, f"{sid}_{year}.csv.gz")
    if force or not os.path.exists(fn):
        try:
            data = _get(f"https://data.meteostat.net/hourly/{year}/{sid}.csv.gz", timeout=90)
        except Exception:
            data = b""
        with open(fn, "wb") as f:
            f.write(data)
    out: Dict[Tuple[int, int, int], Tuple] = {}
    if not os.path.getsize(fn):
        return out
    try:
        with gzip.open(fn, "rt") as fh:
            for r in csv.DictReader(fh):
                k = (int(r["month"]), int(r["day"]), int(r["hour"]))
                if k in hours:
                    out[k] = (_f(r.get("temp")), _f(r.get("wspd")), _f(r.get("wpgt")), _f(r.get("prcp")), _f(r.get("rhum")))
    except (OSError, EOFError, ValueError):
        return {}
    return out


def _obs_values(get: Callable[[dt.datetime], Optional[Tuple]], t0: dt.datetime) -> Optional[Tuple]:
    h0, h1 = get(t0), get(t0 + dt.timedelta(hours=1))
    if not h0 or h0[0] is None:
        return None
    temp, wind, gust, prcp, rhum = h0
    rain = None if prcp is None else prcp + ((h1 or (None,) * 5)[3] or 0.0)
    pre = [x[3] for x in (get(t0 - dt.timedelta(hours=i)) for i in range(1, 25)) if x and x[3] is not None]
    rain24 = sum(pre) if len(pre) >= 18 else None
    return temp, wind, gust, rain, rain24, rhum


def _write(conn: sqlite3.Connection, batch: List[Tuple], source: str) -> int:
    """In Blöcken schreiben und sofort committen — die Pipeline soll nie lange warten."""
    sql = f"""INSERT OR REPLACE INTO game_weather (game_id, {', '.join(FEATURE_KEYS)}, source, updated_at)
              VALUES (?,?,?,?,?,?,?, '{source}', ?)"""
    if conn.in_transaction:
        conn.commit()
    for i in range(0, len(batch), 2000):
        conn.executemany(sql, batch[i:i + 2000])
        conn.commit()
    return len(batch)


def update_observed(
    conn: sqlite3.Connection,
    since: Optional[str] = None,
    force_download: bool = False,
    log: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Messwerte für beendete Spiele mit Stadion (ab Datum `since`), ohne bereits gemessene."""
    ensure_schema(conn)
    since = since or (dt.date.today() - dt.timedelta(days=14)).isoformat()
    rows = conn.execute(
        """SELECT g.id, g.date, v.station_id FROM games g
           JOIN team_venues v ON v.team_id = g.home_team_id AND v.station_id IS NOT NULL
           LEFT JOIN game_weather w ON w.game_id = g.id
           WHERE g.home_ft_result IS NOT NULL AND g.date >= ? AND COALESCE(w.source, '') != 'obs'""",
        (since,),
    ).fetchall()
    if conn.in_transaction:
        conn.commit()
    need: Dict[Tuple[str, int], List[Tuple[int, dt.datetime]]] = {}
    for gid, date, sid in rows:
        t0 = _utc_hour(date)
        if t0 is None:
            continue
        need.setdefault((sid, t0.year), []).append((gid, t0))
    this_year = dt.date.today().year

    def job(key: Tuple[str, int]) -> List[Tuple]:
        sid, year = key
        games = need[key]
        hours = set()
        for _, t0 in games:
            for i in range(-24, 2):
                t = t0 + dt.timedelta(hours=i)
                if t.year == year:
                    hours.add((t.month, t.day, t.hour))
        data = _station_year(sid, year, hours, force=force_download or year >= this_year)

        def get(t: dt.datetime) -> Optional[Tuple]:
            return data.get((t.month, t.day, t.hour)) if t.year == year else None

        res = []
        for gid, t0 in games:
            v = _obs_values(get, t0)
            if v:
                res.append((gid, *v))
        return res

    now = _now()
    batch: List[Tuple] = []
    with ThreadPoolExecutor(6) as ex:  # erst alles laden (ohne DB-Sperre), dann kurz schreiben
        for res in ex.map(job, list(need)):
            for gid, *v in res:
                batch.append((gid, *[None if x is None else round(x, 1) for x in v], now))
    n = _write(conn, batch, "obs")
    out = {"games": len(rows), "files": len(need), "saved": n}
    if log:
        log(f"wetter: Messwerte {out}")
    return out


# ── Vorhersage (Open-Meteo) ────────────────────────────────────────────────

def update_forecast(conn: sqlite3.Connection, log: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    """Vorhersage für bevorstehende Spiele (≤ 16 Tage) mit bekanntem Stadion."""
    ensure_schema(conn)
    if conn.in_transaction:
        conn.commit()
    today = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    rows = conn.execute(
        """SELECT u.id, COALESCE(u.date, u.date_utc), v.lat, v.lon FROM upcoming_games u
           JOIN team_venues v ON v.team_id = u.home_team_id AND v.lat IS NOT NULL
           LEFT JOIN game_weather w ON w.game_id = u.id
           WHERE (u.home_ft_result IS NULL OR u.away_ft_result IS NULL) AND COALESCE(w.source, '') != 'obs'"""
    ).fetchall()
    locs: Dict[Tuple[float, float], List[Tuple[int, dt.datetime]]] = {}
    for gid, date, lat, lon in rows:
        t0 = _utc_hour(date)
        if t0 is None or t0 < today - dt.timedelta(hours=3) or t0 > today + dt.timedelta(days=FORECAST_DAYS - 1):
            continue
        locs.setdefault((round(lat, 2), round(lon, 2)), []).append((gid, t0))
    keys = list(locs)
    now = _now()
    batch: List[Tuple] = []
    hourly = "temperature_2m,wind_speed_10m,wind_gusts_10m,precipitation,relative_humidity_2m"
    for i in range(0, len(keys), 50):
        part = keys[i:i + 50]
        url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({
            "latitude": ",".join(str(k[0]) for k in part), "longitude": ",".join(str(k[1]) for k in part),
            "hourly": hourly, "timezone": "GMT", "past_days": 1, "forecast_days": FORECAST_DAYS,
        })
        try:
            data = json.loads(_get(url, timeout=120))
        except Exception as e:
            if log:
                log(f"wetter: Vorhersage-Fehler {e}")
            continue
        if isinstance(data, dict):
            data = [data]
        for key, d in zip(part, data):
            h = d.get("hourly") or {}
            idx = {t: j for j, t in enumerate(h.get("time") or [])}
            col = {k: h.get(k) or [] for k in hourly.split(",")}

            def get(t: dt.datetime) -> Optional[Tuple]:
                j = idx.get(t.strftime("%Y-%m-%dT%H:00"))
                if j is None:
                    return None
                return tuple(
                    (col[k][j] if j < len(col[k]) else None)
                    for k in ("temperature_2m", "wind_speed_10m", "wind_gusts_10m", "precipitation", "relative_humidity_2m")
                )

            for gid, t0 in locs[key]:
                v = _obs_values(get, t0)
                if v:
                    batch.append((gid, *[None if x is None else round(float(x), 1) for x in v], now))
        time.sleep(1.0)
    n = _write(conn, batch, "fc")
    out = {"locations": len(keys), "saved": n}
    if log:
        log(f"wetter: Vorhersage {out}")
    return out


def refresh_if_due(conn: sqlite3.Connection, log: Optional[Callable[[str], None]] = None) -> None:
    """Für die Pipeline: Stadien wöchentlich, Vorhersage alle 3 h, Messwerte täglich."""
    ensure_schema(conn)
    now = _now()
    steps = (
        ("venues", VENUE_REFRESH_SEC, lambda: build_venues(conn, only_new=True, log=log)),
        ("forecast", FORECAST_REFRESH_SEC, lambda: update_forecast(conn, log=log)),
        ("observed", OBS_REFRESH_SEC, lambda: update_observed(conn, log=log)),
    )
    for k, every, fn in steps:
        if now - _meta_get(conn, k) < every:
            continue
        try:
            fn()
        except Exception as e:
            if log:
                log(f"wetter: {k} Fehler: {e}")
        _meta_set(conn, k, now)
        conn.commit()


def attach(conn: sqlite3.Connection, rows: List[Dict[str, Any]]) -> None:
    """Wetter-Werte an Zeilen mit game_id hängen."""
    ids = [r.get("game_id") for r in rows if r.get("game_id") is not None]
    if not ids:
        return
    try:
        ensure_schema(conn)
    except Exception:
        return
    cols = ", ".join(FEATURE_KEYS)
    found: Dict[Any, Tuple] = {}
    if len(ids) > 20000:
        for r in conn.execute(f"SELECT game_id, {cols}, source FROM game_weather"):
            found[r[0]] = tuple(r[1:])
        ids = []
    for i in range(0, len(ids), 800):
        chunk = ids[i:i + 800]
        ph = ",".join("?" * len(chunk))
        for r in conn.execute(f"SELECT game_id, {cols}, source FROM game_weather WHERE game_id IN ({ph})", chunk):
            found[r[0]] = tuple(r[1:])
    for r in rows:
        v = found.get(r.get("game_id"))
        for i, k in enumerate(FEATURE_KEYS):
            r[k] = v[i] if v else None
        r["wx_source"] = v[len(FEATURE_KEYS)] if v else None


if __name__ == "__main__":
    import sys

    c = sqlite3.connect("data/flashscore.db")
    what = sys.argv[1] if len(sys.argv) > 1 else "all"
    t = time.time()
    if what in ("venues", "all"):
        print(build_venues(c, only_new=False, log=print))
    if what in ("history", "all"):
        y = sys.argv[2] if len(sys.argv) > 2 else str(dt.date.today().year - 3)
        print(update_observed(c, since=f"{y}-01-01", log=print))
    if what in ("forecast", "all"):
        print(update_forecast(c, log=print))
    for k in ("venues", "observed", "forecast"):
        if what in (k, "all") or (k == "observed" and what == "history"):
            _meta_set(c, k, time.time())
    c.commit()
    print("Sekunden:", round(time.time() - t, 1))
