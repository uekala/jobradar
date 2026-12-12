"""Kopplung der Handy-App: einmaliger Code, danach ein eigenes Token je Gerät.

Die Weboberfläche erzeugt einen Kopplungscode (zehn Minuten gültig, einmal
einlösbar) und zeigt ihn als QR-Code. Die App tauscht ihn gegen ein Token, das
nur als SHA-256-Hash in der Datenbank steht. Das Passwort der Oberfläche
verlässt den Server dabei nie.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

PAIRING_TTL = 600.0
# Die letzte Anmeldung wird höchstens so oft fortgeschrieben, damit nicht jede Anfrage schreibt.
SEEN_INTERVAL = 600.0

PAYLOAD_TYPE = "jobradar-pairing"
PAYLOAD_VERSION = 1

_lock = threading.Lock()
# Es gilt immer nur der zuletzt erzeugte Code: (Hash, Ablauf nach time.monotonic()).
_pending: tuple[str, float] | None = None
_seen: dict[str, float] = {}


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def normalize_server_url(value: str) -> str:
    """Adresse, unter der das Handy den Dienst erreicht: http(s), ohne Pfad und Zugangsdaten."""
    parts = urlsplit((value or "").strip())
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
        or parts.path not in ("", "/")
    ):
        raise ValueError("Die Adresse muss mit http:// oder https:// beginnen und darf keinen Pfad haben.")
    return f"{parts.scheme}://{parts.netloc}"


def new_pairing_secret() -> str:
    """Erzeugt einen neuen Kopplungscode; ein früherer wird damit ungültig."""
    global _pending
    secret = secrets.token_urlsafe(32)
    with _lock:
        _pending = (token_hash(secret), time.monotonic() + PAIRING_TTL)
    return secret


def redeem_pairing_secret(secret: str) -> bool:
    """Löst den Kopplungscode ein. Er gilt genau einmal."""
    global _pending
    given = token_hash(secret or "")
    with _lock:
        if _pending is None:
            return False
        expected, expires = _pending
        if time.monotonic() >= expires:
            _pending = None
            return False
        if not hmac.compare_digest(given, expected):
            return False
        _pending = None
        return True


def reset() -> None:
    """Für Tests: offenen Code und Merkliste der letzten Anmeldungen verwerfen."""
    global _pending
    with _lock:
        _pending = None
        _seen.clear()


def create_device(db: Any, name: str, now: str) -> dict[str, str]:
    """Legt ein Gerät an und gibt sein Token zurück; gespeichert wird nur der Hash."""
    device_id = uuid4().hex
    token = secrets.token_urlsafe(32)
    db.execute(
        "INSERT INTO devices (id, name, token_hash, created_at, last_seen_at) VALUES (?, ?, ?, ?, ?)",
        (device_id, name, token_hash(token), now, now),
    )
    return {"device_id": device_id, "token": token}


def device_for_token(db: Any, token: str, now: str) -> str | None:
    """ID des Geräts zu einem Token, sonst None."""
    if not token:
        return None
    row = db.execute("SELECT id FROM devices WHERE token_hash = ?", (token_hash(token),)).fetchone()
    if row is None:
        return None
    device_id = row["id"]
    stamp = time.monotonic()
    with _lock:
        due = stamp - _seen.get(device_id, -SEEN_INTERVAL) >= SEEN_INTERVAL
        if due:
            _seen[device_id] = stamp
    if due:
        db.execute("UPDATE devices SET last_seen_at = ? WHERE id = ?", (now, device_id))
    return device_id
