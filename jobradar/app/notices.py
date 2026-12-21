"""Mitteilungen, die die Handy-App selbst abholt und anzeigt, ohne Home Assistant und ohne fremden Dienst.

Jedes Handy mit eingeschaltetem Schalter hat dafür einen eigenen Schlüssel, der nur Mitteilungen lesen darf. Er
liegt auf dem Handy außerhalb des Schlüsselspeichers, weil der Abruf im Hintergrund ihn ohne die App braucht;
das Gerätetoken bleibt davon getrennt. Mit dem Gerät verschwindet auch sein Schlüssel.
"""
from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from .pairing import token_hash

# Ältere Mitteilungen zeigt ein Handy nicht mehr, das lange aus war.
SHOW_DAYS = 3
# Hat sich so lange kein Handy gemeldet, übernimmt wieder Home Assistant, falls eingerichtet.
SILENT_DAYS = 3
KEEP_DAYS = 30
BATCH = 20


def _stamp(now: datetime | None = None, days_ago: int = 0) -> str:
    return ((now or datetime.now(UTC)) - timedelta(days=days_ago)).astimezone(UTC).isoformat(timespec="seconds")


def turn_on(db: Any, device_id: str, now: datetime | None = None) -> dict[str, Any]:
    """Einschalten: ein neuer Schlüssel; ein früherer dieses Handys gilt nicht mehr."""
    token = secrets.token_urlsafe(32)
    db.execute(
        "INSERT INTO notice_phones (device_id, token_hash, last_seen_at) VALUES (?, ?, ?) "
        "ON CONFLICT(device_id) DO UPDATE SET token_hash = excluded.token_hash, last_seen_at = excluded.last_seen_at",
        (device_id, token_hash(token), _stamp(now)),
    )
    # Gemeldet wird erst, was danach dazukommt.
    last = db.execute("SELECT COALESCE(MAX(id), 0) AS last FROM notices").fetchone()["last"]
    return {"token": token, "after": last}


def turn_off(db: Any, device_id: str) -> None:
    db.execute("DELETE FROM notice_phones WHERE device_id = ?", (device_id,))


def phone_for(db: Any, token: str, now: datetime | None = None) -> str | None:
    """Das Handy zu einem Schlüssel; sein Besuch wird vermerkt."""
    if not token:
        return None
    row = db.execute("SELECT device_id FROM notice_phones WHERE token_hash = ?", (token_hash(token),)).fetchone()
    if row is None:
        return None
    db.execute("UPDATE notice_phones SET last_seen_at = ? WHERE device_id = ?", (_stamp(now), row["device_id"]))
    return row["device_id"]


def phones_listen(db: Any, now: datetime | None = None) -> bool:
    """Ob ein Handy selbst meldet, sodass Home Assistant dasselbe nicht auch noch schickt."""
    return db.execute(
        "SELECT 1 FROM notice_phones WHERE last_seen_at >= ? LIMIT 1", (_stamp(now, SILENT_DAYS),)
    ).fetchone() is not None


def add(db: Any, kind: str, title: str, message: str, target: str, now: datetime | None = None) -> None:
    """Legt eine Mitteilung bereit. ``target`` sagt der App, welche Seite ein Tipp öffnet."""
    db.execute("DELETE FROM notices WHERE created_at < ?", (_stamp(now, KEEP_DAYS),))
    db.execute(
        "INSERT INTO notices (kind, title, message, target, created_at) VALUES (?, ?, ?, ?, ?)",
        (kind, title, message, target, _stamp(now)),
    )


def pull(db: Any, after: int, now: datetime | None = None) -> dict[str, Any]:
    """Neues seit ``after``, ältestes zuerst; ``after`` in der Antwort ist der nächste Stand."""
    rows = db.execute(
        "SELECT id, kind, title, message, target FROM notices WHERE id > ? AND created_at >= ? ORDER BY id LIMIT ?",
        (after, _stamp(now, SHOW_DAYS), BATCH),
    ).fetchall()
    return {"items": [dict(row) for row in rows], "after": rows[-1]["id"] if rows else after}
