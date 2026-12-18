"""Telegram-Bot: Nachrichten senden und Chats verknüpfen.

Token kommt aus der .env (TELEGRAM_BOT_TOKEN) — nie ins Git, nie ins Log.
Der Server ruft Telegram nur ausgehend auf (kein Webhook, kein offener Port).
"""
from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Optional

import requests

from config import config as _cfg  # noqa: F401  (lädt die .env)

API = "https://api.telegram.org"
_bot_cache: Dict[str, Any] = {}


class TelegramError(Exception):
    pass


def token() -> Optional[str]:
    return (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip() or None


def configured() -> bool:
    return token() is not None


def _call(method: str, **params: Any) -> Any:
    tok = token()
    if not tok:
        raise TelegramError("Kein Telegram-Bot eingerichtet (TELEGRAM_BOT_TOKEN fehlt).")
    try:
        r = requests.post(f"{API}/bot{tok}/{method}", json=params, timeout=15)
        data = r.json()
    except (requests.RequestException, ValueError) as e:
        # Fehlertext ohne URL (enthält den Token)
        raise TelegramError(f"Telegram nicht erreichbar ({type(e).__name__}).") from None
    if not data.get("ok"):
        raise TelegramError(str(data.get("description") or "Telegram-Fehler"))
    return data.get("result")


def bot_username() -> Optional[str]:
    """@-Name des Bots (für den Verknüpfungs-Link), 1 h gecacht."""
    tok = token()
    if not tok:
        return None
    hit = _bot_cache.get(tok)
    if hit and time.time() - hit[1] < 3600:
        return hit[0]
    name = (_call("getMe") or {}).get("username")
    _bot_cache[tok] = (name, time.time())
    return name


def send(chat_id: Any, text: str, silent: bool = False) -> Optional[int]:
    """Nachricht senden; gibt die message_id zurück (zum späteren Löschen/Bearbeiten)."""
    res = _call(
        "sendMessage",
        chat_id=chat_id,
        text=text,
        parse_mode="HTML",
        disable_web_page_preview=True,
        disable_notification=silent,
    )
    return (res or {}).get("message_id") if isinstance(res, dict) else None


def delete(chat_id: Any, message_id: int) -> None:
    """Eigene Nachricht löschen — Telegram erlaubt das nur bis 48 h nach dem Senden."""
    _call("deleteMessage", chat_id=chat_id, message_id=int(message_id))


def edit(chat_id: Any, message_id: int, text: str) -> None:
    """Eigene Nachricht ersetzen (ohne Zeitlimit)."""
    _call(
        "editMessageText",
        chat_id=chat_id,
        message_id=int(message_id),
        text=text,
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


def read_private_messages() -> List[tuple]:
    """Neue Textnachrichten aus Privat-Chats an den Bot: [(chat_id, text)]. Bestätigt die gelesenen Updates."""
    updates: List[Dict[str, Any]] = _call("getUpdates", timeout=0, allowed_updates=["message"]) or []
    out: List[tuple] = []
    last = None
    for u in updates:
        last = u.get("update_id")
        msg = u.get("message") or {}
        chat = msg.get("chat") or {}
        if chat.get("type") == "private" and chat.get("id") is not None:
            out.append((chat["id"], str(msg.get("text") or "").strip()))
    if last is not None:
        _call("getUpdates", offset=int(last) + 1, timeout=0)
    return out


def code_from_text(text: str) -> str:
    """„/start ABCD1234“, „/start@Bot ABCD1234“ oder nur „ABCD1234“ → „ABCD1234“ (sonst "")."""
    parts = str(text or "").strip().split()
    if parts and parts[0].lower().startswith("/start"):
        parts = parts[1:]
    return parts[0].upper() if len(parts) == 1 else ""
