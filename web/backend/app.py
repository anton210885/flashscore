"""Flashscore Web API – FastAPI Backend."""
from __future__ import annotations

import json
import mimetypes
import os
import subprocess
import sys
import threading
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, Dict, Optional

# Projektroot auf sys.path, damit services/database importierbar sind
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
os.chdir(ROOT)

from fastapi import FastAPI, HTTPException, Query, Body, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response

from database import connect as db_connect, ensure_schema
from services import web_league_service as svc
from services import sstats_catalog_service as catalog_svc
from services import web_games_service as games_svc
from services import web_stats_service as stats_svc
from services import web_strategy_service as strategy_svc
from services import strategy_presets_service as presets_svc
from services import verification_service as verification_svc
from services import ai_settings_service as ai_settings_svc
from web.backend import auth
from services.pipeline_autostart import (
    pipeline_status_brief,
    start_background_pipeline,
    stop_background_pipeline,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # DB-Schema einmal beim Start einrichten — Requests öffnen danach nur noch Verbindungen
    ensure_schema(os.path.join(ROOT, "data", "flashscore.db"))
    # Meisterschaften/Upcoming/Odds/Form2 automatisch laden, solange API läuft
    info = start_background_pipeline()
    print(f"[api] live-pipeline: {info}", flush=True)
    try:
        yield
    finally:
        stop_background_pipeline()


app = FastAPI(
    title="Flashscore Analytics API",
    version="1.0.0",
    description="Backend für das React-Frontend. Tkinter-GUI bleibt parallel nutzbar.",
    lifespan=lifespan,
    # Keine öffentliche API-Doku: sie würde alle Endpunkte auflisten
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
# Login-Pflicht + Admin-Rechte für alle /api/-Pfade
app.middleware("http")(auth.auth_middleware)
app.include_router(auth.router)


# Windows-Registry liefert für .js oft text/plain — Browser führen das Modul dann nicht aus
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("application/manifest+json", ".webmanifest")

FRONTEND_DIST = os.path.join(ROOT, "web", "frontend", "dist")
FRONTEND_INDEX = os.path.join(FRONTEND_DIST, "index.html")


@app.get("/", include_in_schema=False)
def root():
    """Gebaute UI ausliefern; ohne Build Hinweis auf Vite (:5173)."""
    if os.path.isfile(FRONTEND_INDEX):
        return FileResponse(FRONTEND_INDEX, headers=NO_CACHE)
    return {
        "message": "Flashscore API läuft. UI fehlt: build_ui.bat ausführen oder Vite unter http://127.0.0.1:5173 nutzen.",
        "docs": "http://127.0.0.1:8000/docs",
        "health": "/api/health",
    }


def _git(*args: str) -> str:
    try:
        out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=5)
        return out.stdout.strip() if out.returncode == 0 else ""
    except Exception:
        return ""


def _version_file() -> dict:
    """Server ohne .git (deploy/deploy.ps1): Version steht in VERSION.json."""
    try:
        with open(os.path.join(ROOT, "VERSION.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


# Version beim API-Start aus Git: letzter Tag + Commits danach + Commit-ID, z. B. v1.0.0-17-g28d20ca
APP_VERSION = {
    "version": _git("describe", "--tags", "--always") or _version_file().get("version") or "unbekannt",
    "commit_date": _git("log", "-1", "--format=%cd", "--date=format:%Y-%m-%d %H:%M") or _version_file().get("commit_date", ""),
}


@app.get("/api/health")
def health(request: Request):
    db_path = os.path.join(ROOT, "data", "flashscore.db")
    if not getattr(request.state, "user", None):
        return {"ok": True}  # ohne Anmeldung nichts über Server und Daten verraten
    return {
        "ok": True,
        "db": "data/flashscore.db",
        "db_exists": os.path.exists(db_path),
        "db_size_mb": round(os.path.getsize(db_path) / (1024 * 1024), 1) if os.path.exists(db_path) else 0,
        "pipeline": pipeline_status_brief(),
        **APP_VERSION,
    }


@app.get("/api/leagues")
def leagues(
    limit: Optional[int] = Query(None, ge=1, le=500),
    years: Optional[str] = Query(None, description="Komma-getrennte Jahre, z.B. 2022,2023,2024,2025,2026"),
    group: str = Query(
        "meisterschaften",
        description="meisterschaften | liga128 | european",
    ),
):
    year_list = [y.strip() for y in years.split(",") if y.strip()] if years else None
    try:
        g = (group or "meisterschaften").strip().lower()
        if g in ("liga128", "liga_128", "calendar", "kalender"):
            return svc.liga128_overview(years=year_list, limit=limit)
        if g in ("european", "euro", "uefa"):
            return svc.european_overview()
        return svc.overview(years=year_list, limit=limit)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.get("/api/leagues/liga128")
def leagues_liga128(
    limit: Optional[int] = Query(None, ge=1, le=500),
    years: Optional[str] = Query(None),
):
    year_list = [y.strip() for y in years.split(",") if y.strip()] if years else None
    try:
        return svc.liga128_overview(years=year_list, limit=limit)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.get("/api/european")
def european():
    try:
        return svc.european_overview()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.get("/api/leagues/{league_id}")
def league_detail(
    league_id: int,
    phase: str = Query("all"),
    year: Optional[int] = Query(None, description="Saisonjahr für Spieleliste (beendet)"),
):
    try:
        return svc.league_detail(league_id, phase=phase, year=year)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.get("/api/leagues/{league_id}/progress")
def league_progress(league_id: int, phase: str = Query("all")):
    """Beendete Spiele je Saison (ältestes zuerst) für den Verlauf Over 2.5/3.5/4.5."""
    try:
        return svc.league_progress(league_id, phase=phase)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.get("/api/leagues/{league_id}/xg")
def league_xg(
    league_id: int,
    phase: str = Query("all"),
    year: Optional[int] = Query(None),
    source: str = Query("real", pattern="^(real|alt)$"),
):
    """xG/xGA beider Teams vor jedem Spiel (Durchschnitt und Median); alt = calculatedXg des Anbieters."""
    try:
        return svc.league_xg(league_id, phase=phase, year=year, source=source)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.post("/api/leagues/{league_id}/sync")
def league_sync(
    league_id: int,
    year: Optional[int] = Query(None, description="Saisonjahr (default aktuelle Saison)"),
):
    """Fehlende beendete Spiele dieser Liga von der API nachladen."""
    try:
        return svc.sync_league_season(league_id, year=year)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.get("/api/today")
def today_counts():
    try:
        counts = svc.today_pending_counts()
        return {"counts": {str(k): v for k, v in counts.items()}}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.get("/api/stats")
def db_stats(top: int = Query(12, ge=1, le=50)):
    try:
        return stats_svc.get_stats(top_n=top)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.get("/api/data-quality")
def data_quality():
    """Letztes Ergebnis der Datenqualitäts-Prüfung; älter als 24 h → neue Prüfung im Hintergrund."""
    from services import data_quality_service as dq_svc

    data = dq_svc.latest()
    checked = data.get("checked_at")
    if not data.get("running") and (not checked or (datetime.now() - datetime.fromisoformat(checked)).total_seconds() > 86400):
        dq_svc.start()
        data["running"] = True
    return data


@app.post("/api/data-quality/run")
def data_quality_run():
    from services import data_quality_service as dq_svc

    return {"started": dq_svc.start()}


@app.get("/api/builder/catalog")
def builder_catalog():
    from services import strategy_builder_service as sb

    return sb.catalog()


@app.get("/api/builder/runs")
def builder_runs():
    from services import strategy_builder_service as sb

    return sb.runs()


@app.post("/api/builder/run")
def builder_run(cfg: Dict[str, Any] = Body(...)):
    from services import strategy_builder_service as sb

    try:
        return sb.start(cfg or {})
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/builder/runs/{run_id}")
def builder_run_detail(run_id: str):
    from services import strategy_builder_service as sb

    run = sb.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Suche nicht gefunden")
    return run


@app.delete("/api/builder/runs/{run_id}")
def builder_run_delete(run_id: str):
    from services import strategy_builder_service as sb

    return {"deleted": sb.delete_run(run_id)}


@app.post("/api/builder/runs/{run_id}/save")
def builder_save_preset(run_id: str, body: Dict[str, Any] = Body(...)):
    from services import strategy_builder_service as sb

    try:
        return sb.save_as_preset(run_id, int(body.get("index", -1)), str(body.get("name") or ""))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/ml/catalog")
def ml_catalog(request: Request):
    from services import ml_service

    cat = ml_service.catalog()
    mine = {p.get("id") for p in presets_svc.visible_presets(auth.current_user(request))}
    cat["presets"] = [p for p in cat["presets"] if p.get("id") in mine]
    return cat


@app.get("/api/ml/runs")
def ml_runs(request: Request):
    from services import ml_service

    out = ml_service.runs()
    if not auth.is_admin(auth.current_user(request)):
        # Strategie-Filter-Läufe betreffen die Strategien des Admins
        out["runs"] = [r for r in out["runs"] if (r.get("config") or {}).get("mode") != "strategy"]
    return out


@app.post("/api/ml/run")
def ml_run(cfg: Dict[str, Any] = Body(...)):
    from services import ml_service

    try:
        return ml_service.start(cfg or {})
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/ml/runs/{run_id}")
def ml_run_detail(run_id: str, request: Request):
    from services import ml_service

    run = ml_service.get_run(run_id)
    if run and not auth.is_admin(auth.current_user(request)) and (run.get("config") or {}).get("mode") == "strategy":
        run = None
    if not run:
        raise HTTPException(status_code=404, detail="Lauf nicht gefunden")
    return run


@app.delete("/api/ml/runs/{run_id}")
def ml_run_delete(run_id: str):
    from services import ml_service

    return {"deleted": ml_service.delete_run(run_id)}


@app.post("/api/strategy/analyze")
def strategy_analyze(
    filters: Dict[str, Any] = Body(...),
    limit: int = Query(200, ge=1, le=1000),
):
    """Strategie-Backtest (Glicko xG, Saison-Spielnr., Opening/Closing, …)."""
    try:
        return strategy_svc.analyze(filters or {}, limit_results=limit)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.post("/api/strategy/auto-grid")
def strategy_auto_grid(request: Request, body: Dict[str, Any] = Body(...)):
    """Auto-Strategie: {filters, markets, dims:[{odds, bands:[[lo,hi],…]}]} → alle Band-Kombinationen."""
    from services import auto_strategy_service as auto

    user = auth.current_user(request)
    try:
        return auto.run(body.get("filters") or {}, body.get("markets") or [], body.get("dims") or [], user["id"])
    except auto.AutoError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.post("/api/strategy/auto-grid/group")
def strategy_auto_group(request: Request, body: Dict[str, Any] = Body(...)):
    """Kennzahlen für eine Gruppe von Zellen eines Auto-Strategie-Ergebnisses."""
    from services import auto_strategy_service as auto

    user = auth.current_user(request)
    try:
        return auto.group(body.get("token") or "", body.get("cells") or [], user["id"])
    except auto.AutoError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.post("/api/strategy/upcoming")
def strategy_upcoming(
    filters: Dict[str, Any] = Body(...),
    limit: int = Query(200, ge=1, le=1000),
):
    """Bevorstehende Spiele zu aktuellen Strategie-Filtern (+ Open/Close/xROI)."""
    try:
        return strategy_svc.find_upcoming(filters or {}, limit=limit)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.post("/api/strategy/metric-rank")
def strategy_metric_rank(
    filters: Dict[str, Any] = Body(...),
    min_n: int = Query(40, ge=10, le=500),
    sort_by: str = Query("roi", description="roi | profit"),
):
    """Metric-Korrelation: Ranking nach Δ ROI oder Δ Profit vs. Baseline."""
    try:
        return strategy_svc.metric_rank(filters or {}, min_n=min_n, sort_by=sort_by)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.post("/api/strategy/metric-buckets")
def strategy_metric_buckets(
    filters: Dict[str, Any] = Body(...),
    metric: str = Query("rating_diff"),
    vmin: Optional[float] = Query(None),
    vmax: Optional[float] = Query(None),
    step: Optional[float] = Query(None, gt=0),
    bins: int = Query(16, ge=4, le=40),
):
    """Parameter-Grafik: Profit/ROI je Metrik-Bin (Auto-Range oder Min/Max/Step)."""
    try:
        return strategy_svc.metric_buckets(
            filters or {},
            metric=metric,
            vmin=vmin,
            vmax=vmax,
            step=step,
            target_bins=bins,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.post("/api/strategy/optimize-params")
def strategy_optimize_params(
    filters: Dict[str, Any] = Body(...),
    min_n: int = Query(25, ge=5, le=200),
    max_params: int = Query(2, ge=1, le=2),
    top_k: int = Query(15, ge=1, le=40),
):
    """Sucht max. 2 vordefinierte Parameter (inkl. Quote) mit höchstem Profit."""
    try:
        return strategy_svc.optimize_params(
            filters or {},
            min_n=min_n,
            max_params=max_params,
            top_k=top_k,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.get("/api/strategy/presets")
def strategy_presets(request: Request):
    """Gespeicherte Strategie-Filter des angemeldeten Kontos."""
    return {"presets": presets_svc.visible_presets(auth.current_user(request))}


@app.get("/api/verification")
def verification(request: Request, strategy_id: Optional[str] = Query(None)):
    """Verifikation: festgehaltene Strategie-Treffer + Zusammenfassung pro Strategie (nur eigene)."""
    user = auth.current_user(request)
    conn = db_connect(os.path.join(ROOT, "data", "flashscore.db"))
    try:
        rep = verification_svc.report(conn, strategy_id=strategy_id, presets=presets_svc.load_presets())
    finally:
        conn.close()
    mine = {p.get("id") for p in presets_svc.visible_presets(user)}
    if not auth.is_admin(user):
        # fremde Strategien und die echten Swisslos-Einsätze des Admins nicht zeigen
        rep["bets"] = [dict(b, placed=None, profit_real=None) for b in rep["bets"] if b.get("strategy_id") in mine]
    else:
        # Admin: eigene + Strategien gelöschter/alter Einträge (wie bisher), aber nicht die der Bekannten
        others = {p.get("id") for p in presets_svc.load_presets()} - mine
        rep["bets"] = [b for b in rep["bets"] if b.get("strategy_id") not in others]
    keep = {b.get("strategy_id") for b in rep["bets"]} | mine
    rep["summary"] = [s for s in rep["summary"] if s.get("strategy_id") in keep]
    from services import notify_service

    for b in rep["bets"]:  # Link auf Bahigos Suche (der Server ruft Bahigo dabei nicht auf)
        if b.get("settled_at") is None:
            b["bahigo_url"] = notify_service.bahigo_url(b.get("home"), b.get("away"))
    return rep


@app.get("/api/series-status")
def series_status(
    request: Request,
    basis: str = Query("backtest", pattern="^(backtest|verification)$"),
    strategy_id: Optional[str] = Query(None),
):
    """Profit der nächsten Wette nach n Niederlagen/Gewinnen in Folge: je eigene Strategie,
    mit strategy_id je Liga dieser Strategie."""
    from services import series_status_service

    mine = presets_svc.visible_presets(auth.current_user(request))
    preset = next((p for p in mine if p.get("id") == strategy_id), None) if strategy_id else None
    if strategy_id and not preset:
        raise HTTPException(status_code=404, detail="Strategie nicht gefunden.")
    conn = db_connect(os.path.join(ROOT, "data", "flashscore.db"))
    try:
        if preset:
            return series_status_service.league_report(conn, preset, basis)
        return series_status_service.report(conn, mine, basis)
    finally:
        conn.close()


def _notify_call(fn):
    """notify_service-Aufruf mit eigener DB-Verbindung; Telegram-Fehler → 400 mit Text."""
    from services import telegram_service as tg

    conn = db_connect(os.path.join(ROOT, "data", "flashscore.db"))
    try:
        return fn(conn)
    except tg.TelegramError as e:
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        conn.close()


@app.get("/api/notify")
def notify_status(request: Request):
    """Telegram-Status des Kontos und abonnierte Strategien."""
    from services import notify_service, telegram_service as tg

    user = auth.current_user(request)
    mine = {p.get("id") for p in presets_svc.visible_presets(user)}

    def run(conn):
        return {
            "configured": tg.configured(),
            "linked": notify_service.chat_of(conn, user["id"]) is not None,
            "strategies": [s for s in notify_service.subscriptions(conn, user["id"]) if s in mine],
            "own": sorted(s for s in mine if s),  # nur diese können eine Glocke haben
            "all_hits": notify_service.prefs(conn, user["id"])["all_hits"],
        }

    return _notify_call(run)


@app.post("/api/notify/prefs")
def notify_prefs(request: Request, body: Dict[str, Any] = Body(...)):
    """{all_hits: bool} — auch Strategie-Treffer ohne Swisslos-Quote melden."""
    from services import notify_service

    user = auth.current_user(request)
    _notify_call(lambda conn: notify_service.set_all_hits(conn, user["id"], bool(body.get("all_hits"))))
    return {"ok": True}


@app.post("/api/notify/strategies/{strategy_id}")
def notify_subscribe(strategy_id: str, request: Request, body: Dict[str, Any] = Body(...)):
    """Glocke einer eigenen Strategie an/aus: {on: bool}."""
    from services import notify_service

    user = auth.current_user(request)
    if strategy_id not in {p.get("id") for p in presets_svc.visible_presets(user)}:
        raise HTTPException(status_code=404, detail="Strategie nicht gefunden.")
    _notify_call(lambda conn: notify_service.set_subscription(conn, user["id"], strategy_id, bool(body.get("on"))))
    return {"ok": True}


@app.post("/api/notify/link")
def notify_link(request: Request):
    """Verknüpfungs-Link für den Telegram-Bot (15 Min gültig)."""
    from services import notify_service

    user = auth.current_user(request)
    return _notify_call(lambda conn: notify_service.start_link(conn, user["id"]))


@app.post("/api/notify/link/check")
def notify_link_check(request: Request):
    from services import notify_service

    user = auth.current_user(request)
    return {"linked": _notify_call(lambda conn: notify_service.check_link(conn, user["id"]))}


@app.delete("/api/notify/link")
def notify_unlink(request: Request):
    from services import notify_service

    user = auth.current_user(request)
    _notify_call(lambda conn: notify_service.unlink(conn, user["id"]))
    return {"ok": True}


@app.post("/api/notify/test")
def notify_test(request: Request):
    from services import notify_service

    user = auth.current_user(request)
    _notify_call(lambda conn: notify_service.send_test(conn, user["id"]))
    return {"ok": True}


@app.post("/api/verification/placed")
def verification_placed(body: Dict[str, Any] = Body(...)):
    """Wette als bei Swisslos gesetzt markieren: {bet_id, odds, stake, note?}."""
    conn = db_connect(os.path.join(ROOT, "data", "flashscore.db"))
    try:
        verification_svc.set_placed(conn, body.get("bet_id"), body.get("odds"), body.get("stake"), body.get("note"))
        return {"ok": True}
    except (TypeError, ValueError) as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    finally:
        conn.close()


@app.delete("/api/verification/placed/{bet_id}")
def verification_unplaced(bet_id: int):
    conn = db_connect(os.path.join(ROOT, "data", "flashscore.db"))
    try:
        verification_svc.unset_placed(conn, bet_id)
        return {"ok": True}
    finally:
        conn.close()


@app.post("/api/verification/scan")
def verification_scan():
    """Jetzt prüfen: bevorstehende Treffer aller Strategien eintragen + Ergebnisse abrechnen."""
    conn = db_connect(os.path.join(ROOT, "data", "flashscore.db"))
    try:
        stats = verification_svc.record_upcoming(conn, presets_svc.load_presets())
        stats["settled"] = verification_svc.settle(conn)["settled"]
        return {"ok": True, **stats}
    finally:
        conn.close()


@app.post("/api/strategy/presets/upcoming")
def strategy_presets_upcoming(body: Dict[str, Any] = Body(...)):
    """Bevorstehende Spiele aller übergebenen Strategien + aktuelle Siegen-/Niederlagen-Serie."""
    try:
        return strategy_svc.presets_upcoming(body.get("presets") or [])
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.post("/api/strategy/presets")
def strategy_presets_save(request: Request, body: Dict[str, Any] = Body(...)):
    """Komplette Preset-Liste speichern (ersetzt den bisherigen Stand).

    Neue oder geänderte Strategien werden sofort im Hintergrund für die Verifikation
    geprüft — sonst erst beim nächsten stündlichen Lauf der Pipeline.
    """
    old = presets_svc.load_presets()
    before = {p.get("id"): p.get("filters") for p in old}
    # Noch nicht zugeordnete Wetten gegen die bisherigen Filter prüfen, bevor die Version steigt
    conn = db_connect(os.path.join(ROOT, "data", "flashscore.db"))
    try:
        verification_svc.ensure_schema(conn)
        verification_svc.assign_versions(conn, old)
    finally:
        conn.close()
    user = auth.current_user(request)
    try:
        saved = presets_svc.save_user_presets(
            user, body.get("presets"), None if auth.is_admin(user) else auth.acc.MAX_STRATEGIES_USER
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    changed = [p for p in saved if p.get("id") not in before or before[p["id"]] != p.get("filters")]
    if changed:
        threading.Thread(target=_verification_scan_presets, args=(changed,), daemon=True).start()
    return {"presets": saved}


def _verification_scan_presets(presets: Any) -> None:
    conn = db_connect(os.path.join(ROOT, "data", "flashscore.db"))
    try:
        verification_svc.record_upcoming(conn, presets)
    except Exception as e:
        print(f"[verification] Scan neuer Strategien fehlgeschlagen: {e}", flush=True)
    finally:
        conn.close()


@app.get("/api/games")
def games_list(
    status: str = Query("all", description="all | live | finished | not_started"),
    date_from: Optional[str] = Query(None, description="YYYY-MM-DD"),
    date_to: Optional[str] = Query(None, description="YYYY-MM-DD"),
    q: Optional[str] = Query(None, description="Suche Team/Liga"),
    limit: int = Query(100, ge=1, le=300),
    offset: int = Query(0, ge=0),
    pinnacle: bool = Query(False, description="Pinnacle-Quoten live nachladen"),
):
    try:
        return games_svc.list_games(
            status=status,
            date_from=date_from,
            date_to=date_to,
            q=q,
            limit=limit,
            offset=offset,
            pinnacle=pinnacle,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.get("/api/games/{game_id}/odds/pinnacle")
def game_pinnacle_odds(game_id: int):
    try:
        return {"game_id": game_id, **games_svc.fetch_pinnacle_odds(game_id)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.get("/api/sstats/catalog")
def sstats_catalog(
    live: bool = Query(True, description="Live-Stichprobe von der API laden"),
    game_id: Optional[int] = Query(None, description="Optionale Game-ID für Sample"),
    save: bool = Query(False, description="Zusätzlich JSON/CSV nach data/ schreiben"),
):
    try:
        catalog = catalog_svc.build_catalog(live=live, game_id=game_id)
        if save:
            catalog["saved"] = catalog_svc.save_catalog_files(catalog)
        return catalog
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.get("/api/sstats/catalog.csv")
def sstats_catalog_csv(
    live: bool = Query(True),
    game_id: Optional[int] = Query(None),
):
    try:
        catalog = catalog_svc.build_catalog(live=live, game_id=game_id)
        csv_text = catalog_svc.catalog_to_csv(catalog)
        return Response(
            content=csv_text,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=sstats_parameters.csv"},
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.get("/api/sstats/catalog.json")
def sstats_catalog_json_download(
    live: bool = Query(True),
    game_id: Optional[int] = Query(None),
):
    try:
        import json

        catalog = catalog_svc.build_catalog(live=live, game_id=game_id)
        body = json.dumps(catalog, ensure_ascii=False, indent=2, default=str)
        return Response(
            content=body,
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=sstats_parameters.json"},
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.get("/api/settings/ai")
def settings_ai_get():
    """Status OpenAI-Key (nur maskiert) + Modell."""
    try:
        return ai_settings_svc.settings_status()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.post("/api/settings/ai")
def settings_ai_save(body: Dict[str, Any] = Body(default_factory=dict)):
    """OPENAI_API_KEY / OPENAI_MODEL in .env speichern."""
    try:
        api_key = body.get("api_key")
        model = body.get("model")
        if api_key is None and model is None:
            raise HTTPException(status_code=400, detail="api_key oder model erforderlich.")
        return ai_settings_svc.save_openai_settings(
            api_key=api_key if api_key is not None else None,
            model=model if model is not None else None,
        )
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.delete("/api/settings/ai/key")
def settings_ai_clear_key():
    try:
        return ai_settings_svc.clear_openai_api_key()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.get("/api/settings/ai/env-export")
def settings_ai_env_export():
    """Lädt eine .env-Vorlage herunter — nur den Key einfügen."""
    try:
        body = ai_settings_svc.env_export_template(include_placeholder_key=True)
        return Response(
            content=body,
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=.env"},
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@app.get("/api/settings/telegram")
def settings_telegram_get():
    """Status Telegram-Bot (Token nur maskiert)."""
    return ai_settings_svc.telegram_status()


@app.post("/api/settings/telegram")
def settings_telegram_save(body: Dict[str, Any] = Body(default_factory=dict)):
    """TELEGRAM_BOT_TOKEN prüfen und in .env speichern — wirkt sofort, ohne Neustart."""
    try:
        return ai_settings_svc.save_telegram_token(body.get("token") or "")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@app.delete("/api/settings/telegram")
def settings_telegram_clear():
    return ai_settings_svc.clear_telegram_token()


# ── Gebaute UI (muss nach allen API-Routen stehen) ────────────────────────


@app.get("/{full_path:path}", include_in_schema=False)
def frontend(full_path: str):
    """Dateien aus dist/ ausliefern, sonst index.html (React-Router-Unterseiten wie /stats)."""
    if full_path.startswith("api/") or not os.path.isfile(FRONTEND_INDEX):
        raise HTTPException(status_code=404, detail="Not Found")
    candidate = os.path.normpath(os.path.join(FRONTEND_DIST, full_path))
    if candidate.startswith(FRONTEND_DIST + os.sep) and os.path.isfile(candidate):
        return FileResponse(candidate)
    if full_path == "sl" or full_path.startswith("sl/"):
        return _swisslos_app_index()
    if full_path == "bh" or full_path.startswith("bh/"):
        return _named_index("Bahigo Tipps", "bh")
    return FileResponse(FRONTEND_INDEX, headers=NO_CACHE)


# index.html nie zwischenspeichern: sonst zeigen Safari/Home-Bildschirm-Apps nach einem Deploy noch die alte
# Version. Die JS/CSS-Dateien haben einen Hash im Namen und dürfen weiter gecacht werden.
NO_CACHE = {"Cache-Control": "no-cache, no-store, must-revalidate"}


def _named_index(name: str, prefix: str) -> HTMLResponse:
    """Eigene Handy-App: eigener Name, Symbol und Manifest (Start-Adresse), damit „Zum Home-Bildschirm“
    diese Seite öffnet und nicht die ganze Flashscore-Oberfläche."""
    with open(FRONTEND_INDEX, "r", encoding="utf-8") as f:
        html = f.read()
    for old, new in (
        ('href="/manifest.webmanifest"', f'href="/{prefix}-manifest.webmanifest"'),
        ('href="/apple-touch-icon.png"', f'href="/{prefix}-apple-touch-icon.png"'),
        ('content="Flashscore" />', f'content="{name}" />'),
        ("<title>Flashscore Analytics</title>", f"<title>{name}</title>"),
    ):
        html = html.replace(old, new)
    return HTMLResponse(html, headers=NO_CACHE)


def _swisslos_app_index() -> HTMLResponse:
    """Gleiche Oberfläche, aber eigener Name/Symbol/Manifest — iOS legt /sl als eigene App „SL Tipps“ an."""
    with open(FRONTEND_INDEX, "r", encoding="utf-8") as f:
        html = f.read()
    for old, new in (
        ('href="/manifest.webmanifest"', 'href="/sl-manifest.webmanifest"'),
        ('href="/apple-touch-icon.png"', 'href="/sl-apple-touch-icon.png"'),
        ('content="Flashscore" />', 'content="SL Tipps" />'),
        ("<title>Flashscore Analytics</title>", "<title>SL Tipps</title>"),
    ):
        html = html.replace(old, new)
    return HTMLResponse(html, headers=NO_CACHE)
