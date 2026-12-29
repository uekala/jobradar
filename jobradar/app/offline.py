"""Prüft nach dem Suchlauf, ob gespeicherte Anzeigen der Arbeitsagentur noch online sind.

Gelöscht wird nichts: Die Prüfung setzt nur ``offline_at``, das Ausblenden macht listing.py.
"""
from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import unquote

from .sources import arbeitsagentur
from .sources.arbeitsagentur import ArbeitsagenturError, HttpStatusError

MAX_CHECKS = 40
MAX_ERRORS = 3
# So lange wird eine Offline-Anzeige weiter geprüft, falls sie wieder erscheint.
RECHECK_DAYS = 14
_REFNR = re.compile(r"arbeitsagentur\.de/jobsuche/jobdetail/([^?#]+)", re.IGNORECASE)
_URL_LIKE = "%arbeitsagentur.de/jobsuche/jobdetail/%"


def reference_number(url: Any) -> str | None:
    match = _REFNR.search(str(url or "").strip())
    # Manche Referenznummern enthalten selbst einen Schrägstrich.
    number = unquote(match.group(1)).strip("/") if match else ""
    # Aus einer verstümmelten Adresse würde sonst ein falsches „offline“.
    return number if re.fullmatch(r"[A-Za-z0-9._/-]+", number) else None


def _candidates(db: Any, run_started: str, now: datetime) -> list[tuple[str, str]]:
    """Offene Stellen, die der Lauf nicht gesehen hat; am längsten ungeprüfte zuerst."""
    rows = db.execute(
        """SELECT id, url FROM jobs WHERE url LIKE ? AND status IN ('neu','gemerkt') AND last_seen_at < ?
        AND COALESCE(hidden, '') != 'punkte' AND (offline_at IS NULL OR offline_at > ?)
        ORDER BY checked_at IS NOT NULL, checked_at, last_seen_at, id""",
        (_URL_LIKE, run_started, (now - timedelta(days=RECHECK_DAYS)).isoformat()),
    )
    found = [(row["id"], number) for row in rows if (number := reference_number(row["url"]))]
    return found[:MAX_CHECKS]


def _control(db: Any, run_started: str) -> str | None:
    """Eine Anzeige, die gerade in den Treffern stand und deshalb Daten liefern muss."""
    rows = db.execute(
        "SELECT url FROM jobs WHERE url LIKE ? AND last_seen_at >= ? ORDER BY published_at DESC, id", (_URL_LIKE, run_started)
    )
    return next((number for row in rows if (number := reference_number(row["url"]))), None)


def check_offline(connect: Any, run_started: str) -> dict[str, Any]:
    """Fragt gespeicherte Anzeigen einzeln ab und merkt sich, welche nicht mehr online sind.

    404 zählt nur, wenn im selben Durchgang mindestens eine Anzeige Daten geliefert hat. Sonst
    könnte auch die Schnittstelle umgezogen sein, und es wird nichts geändert.
    """
    now = datetime.now(UTC)
    with connect() as db:
        candidates = _candidates(db, run_started, now)
        control = _control(db, run_started) if candidates else None
    online: list[str] = []
    missing: list[str] = []
    unclear: list[str] = []
    answered = False
    failures, stopped = 0, ""
    queue: list[tuple[str | None, str]] = [(None, control)] if control else []
    for job_id, number in [*queue, *candidates]:
        try:
            available = arbeitsagentur.is_online(number)
        except ArbeitsagenturError as err:
            failures += 1
            limited = isinstance(err, HttpStatusError) and err.status == 429
            if limited or failures >= MAX_ERRORS:
                stopped = str(err)
            if job_id is not None and not limited:
                unclear.append(job_id)
            if stopped:
                break
            continue
        failures = 0
        answered = answered or available
        if job_id is not None:
            (online if available else missing).append(job_id)
    if not answered:
        return {"online": 0, "offline": 0, "unconfirmed": len(missing), "stopped": stopped}
    stamp = now.isoformat()
    with connect() as db:
        db.executemany(
            "UPDATE jobs SET checked_at = ?, offline_at = NULL WHERE id = ?", [(stamp, job_id) for job_id in online]
        )
        # Ohne Ergebnis ans Ende der Reihe, sonst hielten dauerhaft gestörte Anzeigen alle anderen auf.
        db.executemany("UPDATE jobs SET checked_at = ? WHERE id = ?", [(stamp, job_id) for job_id in unclear])
        # Der erste Fund bleibt stehen, sonst liefe die Frist für die Nachprüfung nie ab.
        db.executemany(
            "UPDATE jobs SET checked_at = ?, offline_at = COALESCE(offline_at, ?) WHERE id = ?",
            [(stamp, stamp, job_id) for job_id in missing],
        )
    return {"online": len(online), "offline": len(missing), "unconfirmed": 0, "stopped": stopped}
