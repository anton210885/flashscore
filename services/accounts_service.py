"""Konten, Anmeldung und Einladungen — eigene Datei data/accounts.db (nicht flashscore.db).

  • Passwörter nur als scrypt-Hash (Standardbibliothek, kein Zusatzpaket).
  • Sitzungen: zufälliges Token im Cookie, in der DB nur dessen SHA-256 — ein DB-Leck verrät keine Sitzung.
  • Registrieren nur mit Einladungscode; Codes ebenfalls nur als Hash gespeichert.
  • Nach 5 Fehlversuchen ist ein Name (bzw. eine Adresse) 15 Minuten gesperrt.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DB_PATH = os.environ.get("FLASHSCORE_ACCOUNTS_DB") or os.path.join(ROOT, "data", "accounts.db")

SESSION_DAYS = 30
INVITE_DAYS = 7
MIN_PASSWORD = 10
MAX_STRATEGIES_USER = 20
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")

_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}
_lock = threading.Lock()
_fails: Dict[str, List[float]] = {}
FAIL_LIMIT, FAIL_WINDOW = 5, 15 * 60


class AuthError(ValueError):
    """Fehler, der so dem Benutzer gezeigt werden darf."""


# ── Hilfen ────────────────────────────────────────────────────────────────

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(password.encode("utf-8"), salt=salt, dklen=32, **_SCRYPT)
    return f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}${salt.hex()}${h.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _algo, n, r, p, salt, h = stored.split("$")
        got = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt), dklen=len(h) // 2,
                             n=int(n), r=int(r), p=int(p))
        return hmac.compare_digest(got.hex(), h)
    except (ValueError, TypeError):
        return False


# Für unbekannte Namen trotzdem rechnen — sonst verrät die Antwortzeit, welche Namen es gibt
_DUMMY_HASH = hash_password(secrets.token_hex(16))


def check_password_rules(password: str, username: str = "") -> None:
    if len(password or "") < MIN_PASSWORD:
        raise AuthError(f"Passwort zu kurz — mindestens {MIN_PASSWORD} Zeichen.")
    if len(password) > 200:
        raise AuthError("Passwort zu lang.")
    if username and password.lower() == username.lower():
        raise AuthError("Passwort darf nicht gleich dem Namen sein.")


def _check_username(username: str) -> str:
    username = (username or "").strip()
    if not USERNAME_RE.match(username):
        raise AuthError("Name: 3–32 Zeichen, nur Buchstaben, Ziffern, Punkt, Strich, Unterstrich.")
    return username


_schema_ready: set = set()


def connect() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if DB_PATH in _schema_ready:  # Tabellen nur einmal pro Prozess anlegen (jede Anfrage prüft die Sitzung)
        return conn
    _schema_ready.add(DB_PATH)
    if os.name == "posix":
        try:
            os.chmod(DB_PATH, 0o600)  # nur der App-Benutzer darf die Konten lesen
        except OSError:
            pass
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            pw_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
            disabled INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            last_login TEXT,
            invited_by INTEGER
        );
        CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            user_agent TEXT
        );
        CREATE TABLE IF NOT EXISTS invites (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code_hash TEXT NOT NULL UNIQUE,
            hint TEXT NOT NULL,
            note TEXT,
            created_by INTEGER REFERENCES users(id),
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            used_by INTEGER REFERENCES users(id),
            used_at TEXT,
            revoked INTEGER NOT NULL DEFAULT 0
        );
        """
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(invites)")}
    if "role" not in cols:  # ältere accounts.db: Einladungen konnten nur normale Konten anlegen
        conn.execute("ALTER TABLE invites ADD COLUMN role TEXT NOT NULL DEFAULT 'user'")
        conn.commit()
    return conn


def _public(row: sqlite3.Row) -> Dict[str, Any]:
    return {"id": row["id"], "username": row["username"], "role": row["role"],
            "disabled": bool(row["disabled"]), "created_at": row["created_at"], "last_login": row["last_login"]}


# ── Sperre nach Fehlversuchen ─────────────────────────────────────────────

def _locked(keys: List[str]) -> bool:
    cutoff = time.time() - FAIL_WINDOW
    with _lock:
        for k in keys:
            _fails[k] = [t for t in _fails.get(k, []) if t > cutoff]
            if len(_fails[k]) >= FAIL_LIMIT:
                return True
    return False


def _fail(keys: List[str]) -> None:
    with _lock:
        for k in keys:
            _fails.setdefault(k, []).append(time.time())


def _clear(keys: List[str]) -> None:
    with _lock:
        for k in keys:
            _fails.pop(k, None)


# ── Benutzer ──────────────────────────────────────────────────────────────

def create_user(username: str, password: str, role: str = "user", invited_by: Optional[int] = None,
                conn: Optional[sqlite3.Connection] = None) -> Dict[str, Any]:
    username = _check_username(username)
    check_password_rules(password, username)
    own = conn is None
    conn = conn or connect()
    try:
        try:
            cur = conn.execute(
                "INSERT INTO users (username, pw_hash, role, created_at, invited_by) VALUES (?, ?, ?, ?, ?)",
                (username, hash_password(password), role, _iso(_now()), invited_by),
            )
        except sqlite3.IntegrityError:
            raise AuthError("Diesen Namen gibt es schon.")
        if own:
            conn.commit()
        return _public(conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone())
    finally:
        if own:
            conn.close()


def authenticate(username: str, password: str, ip: str = "") -> Dict[str, Any]:
    keys = [f"u:{(username or '').strip().lower()}"] + ([f"ip:{ip}"] if ip else [])
    if _locked(keys):
        raise AuthError("Zu viele Fehlversuche — bitte 15 Minuten warten.")
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM users WHERE username = ?", ((username or "").strip(),)).fetchone()
        ok = verify_password(password or "", row["pw_hash"] if row else _DUMMY_HASH)
        if not row or not ok:
            _fail(keys)
            raise AuthError("Name oder Passwort falsch.")
        if row["disabled"]:
            raise AuthError("Dieses Konto ist gesperrt.")
        _clear(keys)
        conn.execute("UPDATE users SET last_login = ? WHERE id = ?", (_iso(_now()), row["id"]))
        conn.commit()
        return _public(row)
    finally:
        conn.close()


def change_password(user_id: int, old: str, new: str) -> None:
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row or not verify_password(old or "", row["pw_hash"]):
            raise AuthError("Bisheriges Passwort stimmt nicht.")
        check_password_rules(new, row["username"])
        conn.execute("UPDATE users SET pw_hash = ? WHERE id = ?", (hash_password(new), user_id))
        conn.commit()
    finally:
        conn.close()


def set_password(username: str, new: str) -> None:
    """Nur für die Kommandozeile auf dem Server (Passwort vergessen)."""
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        if not row:
            raise AuthError("Benutzer nicht gefunden.")
        check_password_rules(new, row["username"])
        conn.execute("UPDATE users SET pw_hash = ? WHERE id = ?", (hash_password(new), row["id"]))
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (row["id"],))
        conn.commit()
    finally:
        conn.close()


def list_users() -> List[Dict[str, Any]]:
    conn = connect()
    try:
        return [_public(r) for r in conn.execute("SELECT * FROM users ORDER BY created_at")]
    finally:
        conn.close()


def set_disabled(user_id: int, disabled: bool, by_user_id: int) -> None:
    if user_id == by_user_id:
        raise AuthError("Das eigene Konto kann man nicht sperren.")
    conn = connect()
    try:
        row = conn.execute("SELECT role FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            raise AuthError("Benutzer nicht gefunden.")
        if row["role"] == "admin":
            raise AuthError("Admin-Konten lassen sich hier nicht sperren.")
        conn.execute("UPDATE users SET disabled = ? WHERE id = ?", (1 if disabled else 0, user_id))
        if disabled:
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        conn.commit()
    finally:
        conn.close()


def has_admin() -> bool:
    conn = connect()
    try:
        return conn.execute("SELECT 1 FROM users WHERE role = 'admin' LIMIT 1").fetchone() is not None
    finally:
        conn.close()


# ── Sitzungen ─────────────────────────────────────────────────────────────

def create_session(user_id: int, user_agent: str = "") -> str:
    token = secrets.token_urlsafe(32)
    now = _now()
    conn = connect()
    try:
        conn.execute("DELETE FROM sessions WHERE expires_at < ?", (_iso(now),))
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, created_at, expires_at, user_agent) VALUES (?, ?, ?, ?, ?)",
            (_sha(token), user_id, _iso(now), _iso(now + timedelta(days=SESSION_DAYS)), (user_agent or "")[:200]),
        )
        conn.commit()
    finally:
        conn.close()
    return token


def session_user(token: Optional[str]) -> Optional[Dict[str, Any]]:
    if not token or len(token) > 200:
        return None
    conn = connect()
    try:
        row = conn.execute(
            "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.token_hash = ? AND s.expires_at > ? AND u.disabled = 0",
            (_sha(token), _iso(_now())),
        ).fetchone()
        return _public(row) if row else None
    finally:
        conn.close()


def delete_session(token: Optional[str]) -> None:
    if not token:
        return
    conn = connect()
    try:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_sha(token),))
        conn.commit()
    finally:
        conn.close()


# ── Einladungen ───────────────────────────────────────────────────────────

def create_invite(created_by: Optional[int], note: str = "", days: int = INVITE_DAYS,
                  role: str = "user") -> Dict[str, Any]:
    """Neuer Code — wird nur jetzt im Klartext gezeigt."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # ohne 0/O/1/I
    raw = "".join(secrets.choice(alphabet) for _ in range(12))
    code = f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"
    now = _now()
    conn = connect()
    try:
        cur = conn.execute(
            "INSERT INTO invites (code_hash, hint, note, created_by, created_at, expires_at, role) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (_sha(code), code[-4:], (note or "").strip()[:80], created_by, _iso(now),
             _iso(now + timedelta(days=max(1, min(30, int(days))))), "admin" if role == "admin" else "user"),
        )
        conn.commit()
        return {"id": cur.lastrowid, "code": code, "expires_at": _iso(now + timedelta(days=days))}
    finally:
        conn.close()


def list_invites() -> List[Dict[str, Any]]:
    conn = connect()
    try:
        rows = conn.execute(
            "SELECT i.*, u.username AS used_by_name FROM invites i LEFT JOIN users u ON u.id = i.used_by "
            "ORDER BY i.created_at DESC LIMIT 100"
        ).fetchall()
        now = _iso(_now())
        out = []
        for r in rows:
            status = ("benutzt" if r["used_by"] else "zurückgezogen" if r["revoked"]
                      else "abgelaufen" if r["expires_at"] < now else "offen")
            out.append({"id": r["id"], "hint": r["hint"], "note": r["note"], "created_at": r["created_at"],
                        "expires_at": r["expires_at"], "used_by": r["used_by_name"], "used_at": r["used_at"],
                        "status": status})
        return out
    finally:
        conn.close()


def revoke_invite(invite_id: int) -> None:
    conn = connect()
    try:
        conn.execute("UPDATE invites SET revoked = 1 WHERE id = ? AND used_by IS NULL", (invite_id,))
        conn.commit()
    finally:
        conn.close()


def register(code: str, username: str, password: str, ip: str = "") -> Dict[str, Any]:
    keys = [f"reg:{ip}"] if ip else []
    if keys and _locked(keys):
        raise AuthError("Zu viele Versuche — bitte 15 Minuten warten.")
    code = (code or "").strip().upper()
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        inv = conn.execute(
            "SELECT * FROM invites WHERE code_hash = ? AND used_by IS NULL AND revoked = 0 AND expires_at > ?",
            (_sha(code), _iso(_now())),
        ).fetchone()
        if not inv:
            conn.rollback()
            _fail(keys)
            raise AuthError("Einladungscode ungültig oder abgelaufen.")
        try:
            user = create_user(username, password, inv["role"] or "user", invited_by=inv["created_by"], conn=conn)
        except AuthError:
            conn.rollback()
            raise
        conn.execute("UPDATE invites SET used_by = ?, used_at = ? WHERE id = ?", (user["id"], _iso(_now()), inv["id"]))
        conn.commit()
        return user
    finally:
        conn.close()
