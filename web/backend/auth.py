"""Login-Pflicht, Admin-Rechte und Konto-Endpunkte für die Web-App.

Ohne gültige Sitzung ist nur /api/auth/* (und eine knappe /api/health) erreichbar.
Was Geld, API-Kontingent, Server-Last oder Einstellungen betrifft, darf nur der Admin.
"""
from __future__ import annotations

import re
import threading
from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from services import accounts_service as acc

COOKIE = "fs_session"

# Ohne Anmeldung erreichbar
PUBLIC = {("POST", "/api/auth/login"), ("POST", "/api/auth/register"), ("GET", "/api/auth/me"),
          ("POST", "/api/auth/logout"), ("GET", "/api/health")}

# (Methode, Pfad-Muster) — nur für den Admin
ADMIN_ONLY = [
    ("POST", r"/api/leagues/[^/]+/sync"),
    ("POST", r"/api/data-quality/run"),
    ("POST", r"/api/builder/run"),
    ("DELETE", r"/api/builder/runs/.+"),
    ("POST", r"/api/builder/runs/.+/save"),
    ("POST", r"/api/ml/run"),
    ("DELETE", r"/api/ml/runs/.+"),
    ("POST", r"/api/verification/placed"),
    ("DELETE", r"/api/verification/placed/.+"),
    ("POST", r"/api/verification/scan"),
    ("*", r"/api/settings/.*"),
    ("*", r"/api/sstats/.*"),
    ("GET", r"/api/games/[^/]+/odds/pinnacle"),
    ("*", r"/api/admin/.*"),
]
_ADMIN_RE = [(m, re.compile(f"^{p}$")) for m, p in ADMIN_ONLY]

# Rechenintensiv: Nicht-Admins teilen sich einen Platz, damit die Pipeline nicht ausgebremst wird
HEAVY = re.compile(r"^/api/strategy/(analyze|upcoming|metric-rank|metric-buckets|optimize-params|presets/upcoming)$")
_heavy = threading.Semaphore(1)


def is_admin_only(method: str, path: str, query: str = "") -> bool:
    if path == "/api/games" and "pinnacle=true" in query.lower():
        return True
    return any((m == "*" or m == method) and rx.match(path) for m, rx in _ADMIN_RE)


def client_ip(request: Request) -> str:
    ip = request.client.host if request.client else ""
    # Hinter Tailscale Funnel/Serve kommt alles von 127.0.0.1 — dann zählt der weitergereichte Absender
    if ip in ("127.0.0.1", "::1"):
        fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        if fwd:
            return fwd
    return ip


def _https(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"


def _same_origin(request: Request) -> bool:
    """Schutz gegen fremde Seiten, die im Namen des Nutzers Anfragen auslösen (CSRF)."""
    origin = request.headers.get("origin")
    if not origin:
        return True  # gleiche Seite ohne Origin (ältere Browser) — Cookie ist zusätzlich SameSite
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    return origin.split("://", 1)[-1].rstrip("/") == host or origin.startswith(("http://localhost:5173",
                                                                                   "http://127.0.0.1:5173"))


def _deny(status: int, msg: str) -> JSONResponse:
    return JSONResponse({"detail": msg}, status_code=status)


async def auth_middleware(request: Request, call_next):
    path, method = request.url.path, request.method
    if not path.startswith("/api/"):
        return await call_next(request)
    if method not in ("GET", "HEAD", "OPTIONS") and not _same_origin(request):
        return _deny(403, "Anfrage von fremder Seite abgelehnt.")
    user = acc.session_user(request.cookies.get(COOKIE))
    request.state.user = user
    if (method, path) not in PUBLIC and method != "OPTIONS":
        if not user:
            return _deny(401, "Bitte anmelden.")
        if user["role"] != "admin" and is_admin_only(method, path, request.url.query):
            return _deny(403, "Nur für den Admin.")
    if user and user["role"] != "admin" and HEAVY.match(path):
        if not _heavy.acquire(blocking=False):
            return _deny(429, "Der Server rechnet gerade für jemand anderen — bitte gleich nochmals versuchen.")
        try:
            return await call_next(request)
        finally:
            _heavy.release()
    return await call_next(request)


def current_user(request: Request) -> Dict[str, Any]:
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Bitte anmelden.")
    return user


def is_admin(user: Optional[Dict[str, Any]]) -> bool:
    return bool(user and user.get("role") == "admin")


# ── Endpunkte ─────────────────────────────────────────────────────────────

router = APIRouter()


def _set_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(COOKIE, token, max_age=acc.SESSION_DAYS * 86400, httponly=True, samesite="lax",
                        secure=_https(request), path="/")


def _err(e: acc.AuthError) -> HTTPException:
    return HTTPException(status_code=400, detail=str(e))


@router.get("/api/auth/me")
def me(request: Request):
    return {"user": getattr(request.state, "user", None), "needs_admin": not acc.has_admin()}


@router.post("/api/auth/login")
def login(request: Request, response: Response, body: Dict[str, Any] = Body(...)):
    try:
        user = acc.authenticate(str(body.get("username") or ""), str(body.get("password") or ""), client_ip(request))
    except acc.AuthError as e:
        raise _err(e) from e
    _set_cookie(response, request, acc.create_session(user["id"], request.headers.get("user-agent", "")))
    return {"user": user}


@router.post("/api/auth/register")
def register(request: Request, response: Response, body: Dict[str, Any] = Body(...)):
    try:
        user = acc.register(str(body.get("invite") or ""), str(body.get("username") or ""),
                            str(body.get("password") or ""), client_ip(request))
    except acc.AuthError as e:
        raise _err(e) from e
    _set_cookie(response, request, acc.create_session(user["id"], request.headers.get("user-agent", "")))
    return {"user": user}


@router.post("/api/auth/logout")
def logout(request: Request, response: Response):
    acc.delete_session(request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.post("/api/auth/password")
def change_password(request: Request, body: Dict[str, Any] = Body(...)):
    user = current_user(request)
    try:
        acc.change_password(user["id"], str(body.get("old") or ""), str(body.get("new") or ""))
    except acc.AuthError as e:
        raise _err(e) from e
    return {"ok": True}


@router.get("/api/admin/users")
def admin_users():
    from services import strategy_presets_service as presets_svc

    counts: Dict[Any, int] = {}
    for p in presets_svc.load_presets():
        counts[p.get("owner")] = counts.get(p.get("owner"), 0) + 1
    users = acc.list_users()
    for u in users:
        u["strategies"] = counts.get(u["id"], 0) + (counts.get(None, 0) if u["role"] == "admin" else 0)
    return {"users": users}


@router.post("/api/admin/users/{user_id}/disabled")
def admin_set_disabled(user_id: int, request: Request, body: Dict[str, Any] = Body(...)):
    try:
        acc.set_disabled(user_id, bool(body.get("disabled")), current_user(request)["id"])
    except acc.AuthError as e:
        raise _err(e) from e
    return {"ok": True}


@router.get("/api/admin/invites")
def admin_invites():
    return {"invites": acc.list_invites()}


@router.post("/api/admin/invites")
def admin_invite_create(request: Request, body: Dict[str, Any] = Body(default_factory=dict)):
    return acc.create_invite(current_user(request)["id"], str(body.get("note") or ""), int(body.get("days") or 7))


@router.delete("/api/admin/invites/{invite_id}")
def admin_invite_revoke(invite_id: int):
    acc.revoke_invite(invite_id)
    return {"ok": True}
