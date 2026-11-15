"""Konten auf dem Server verwalten (Passwort wird verdeckt abgefragt, nie als Argument).

  python -m services.accounts_cli create-admin <name>
  python -m services.accounts_cli reset-password <name>
  python -m services.accounts_cli list
  python -m services.accounts_cli admin-invite   (Link für ein Admin-Konto, Passwort wählt man im Browser)
"""
from __future__ import annotations

import getpass
import sys

from services import accounts_service as acc


def _ask_password() -> str:
    while True:
        a = getpass.getpass("Neues Passwort (mind. %d Zeichen): " % acc.MIN_PASSWORD)
        b = getpass.getpass("Nochmals: ")
        if a != b:
            print("Stimmt nicht überein — nochmals.")
            continue
        return a


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("create-admin", "reset-password", "list", "admin-invite"):
        print(__doc__)
        return 1
    cmd = argv[0]
    try:
        if cmd == "list":
            for u in acc.list_users():
                print(f"{u['id']:>3}  {u['username']:<20} {u['role']:<6} {'gesperrt' if u['disabled'] else 'aktiv':<9}"
                      f" erstellt {u['created_at']}  zuletzt {u['last_login'] or '—'}")
            return 0
        if cmd == "admin-invite":
            inv = acc.create_invite(None, "Admin (Kommandozeile)", days=1, role="admin")
            print(f"Admin-Einladung, 24 h gültig, einmalig: {inv['code']}")
            print(f"Im Browser öffnen: http://flashscore:8000/?invite={inv['code']}")
            return 0
        if len(argv) < 2:
            print("Name fehlt.")
            return 1
        name = argv[1]
        if cmd == "create-admin":
            u = acc.create_user(name, _ask_password(), role="admin")
            print(f"Admin „{u['username']}“ angelegt.")
        else:
            acc.set_password(name, _ask_password())
            print(f"Passwort für „{name}“ geändert, alle Sitzungen abgemeldet.")
        return 0
    except acc.AuthError as e:
        print(f"Fehler: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
