"""Adapter für die Such-API von Adzuna (Stellen aus vielen Börsen).

Nötig sind eine App-ID und ein App-Key von developer.adzuna.com; die persönliche Jobsuche ist dort
ausdrücklich erlaubt. Je Suchbegriff geht eine Anfrage hinaus, mit Pause dazwischen (Grenze der
API: 25 in der Minute). Adzuna liefert nur einen Ausschnitt der Beschreibung.

Die Zugangsdaten stehen in der Adresse der Anfrage. Deshalb nennt keine Fehlermeldung die Adresse.
"""
from __future__ import annotations

import html
import json
import re
import time
from collections.abc import Callable
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from . import Vacancies

API_URL = "https://api.adzuna.com/v1/api/jobs/de/search/1"
SOURCE = "Adzuna"
ID_PREFIX = "adzuna:"
HEADERS = {"Accept": "application/json", "User-Agent": "Jobradar (+https://github.com/uekala/jobradar)"}
PAUSE_SECONDS = 2.5
PAGE_SIZE = 50
MAX_BYTES = 5_000_000

_TAG = re.compile(r"<[^>]+>")


class AdzunaError(RuntimeError):
    """Adzuna war nicht erreichbar oder antwortete unerwartet."""


class AdzunaAccessError(AdzunaError):
    """Zugangsdaten abgelehnt oder Kontingent aufgebraucht: Weitere Anfragen helfen nicht."""


def search_params(term: str, location: str | None, radius_km: int | None, days: int) -> dict[str, str]:
    params = {
        "what": term,
        "results_per_page": str(PAGE_SIZE),
        "max_days_old": str(days),
        "sort_by": "date",
        "content-type": "application/json",
    }
    if location:
        params["where"] = location
        if radius_km:
            params["distance"] = str(radius_km)
    return params


def _text(value: Any) -> str:
    return " ".join(html.unescape(_TAG.sub("", str(value or ""))).split())


def _salary(row: dict[str, Any], key: str) -> float | None:
    """Nur Angaben aus der Anzeige; von Adzuna geschätzte Gehälter zählen nicht."""
    if str(row.get("salary_is_predicted", "0")) == "1":
        return None
    value = row.get(key)
    return float(value) if isinstance(value, (int, float)) and value > 0 else None


def parse_results(payload: Any) -> list[dict[str, Any]]:
    rows = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise AdzunaError("unerwartete Antwort")
    vacancies: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        title, url = _text(row.get("title")), str(row.get("redirect_url") or "")
        if not row.get("id") or not title or not url.startswith("https://"):
            continue
        company = row.get("company") if isinstance(row.get("company"), dict) else {}
        place = row.get("location") if isinstance(row.get("location"), dict) else {}
        vacancies.append({
            "id": f"{ID_PREFIX}{row['id']}",
            "title": title,
            "company": _text(company.get("display_name")) or None,
            "location": _text(place.get("display_name")) or None,
            "url": url,
            "source": SOURCE,
            "description": _text(row.get("description")),
            "salary_min": _salary(row, "salary_min"),
            "salary_max": _salary(row, "salary_max"),
            "published_at": str(row.get("created") or "")[:10] or None,
            "raw": {key: row[key] for key in ("contract_type", "contract_time", "salary_is_predicted") if key in row},
        })
    return vacancies


def _fetch(params: dict[str, str], app_id: str, app_key: str, timeout: int = 30) -> Any:
    url = f"{API_URL}?{urlencode({'app_id': app_id, 'app_key': app_key, **params})}"
    try:
        with urlopen(Request(url, headers=HEADERS), timeout=timeout) as response:
            return json.loads(response.read(MAX_BYTES).decode("utf-8", errors="replace"))
    except HTTPError as exc:
        if exc.code in (401, 403):
            raise AdzunaAccessError("App-ID oder App-Key abgelehnt") from None
        if exc.code == 429:
            raise AdzunaAccessError("Kontingent von Adzuna aufgebraucht") from None
        raise AdzunaError(f"HTTP {exc.code}") from None
    except ValueError:
        raise AdzunaError("unerwartete Antwort") from None
    except (URLError, OSError) as exc:
        raise AdzunaError(f"nicht erreichbar ({type(exc).__name__})") from None


def search_vacancies(
    terms: list[str],
    app_id: str,
    app_key: str,
    location: str | None = None,
    radius_km: int | None = None,
    days: int = 7,
    limit: int = 150,
    fetch: Callable[[dict[str, str], str, str], Any] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> Vacancies:
    """Sucht je Begriff im Umkreis des Wohnorts und führt die Treffer zusammen."""
    normalized = [term.strip() for term in terms if term and term.strip()]
    if not normalized:
        raise ValueError("Mindestens ein Suchbegriff ist nötig")
    if not app_id or not app_key:
        raise AdzunaAccessError("App-ID und App-Key fehlen")
    fetch = fetch or _fetch
    found: dict[str, dict[str, Any]] = {}
    errors: list[str] = []
    for index, term in enumerate(normalized):
        if index:
            sleep(PAUSE_SECONDS)
        try:
            vacancies = parse_results(fetch(search_params(term, location, radius_km, days), app_id, app_key))
        except AdzunaAccessError as exc:
            if not found:
                raise
            errors.append(f"ab „{term}“: {exc}")
            break
        except AdzunaError as exc:
            errors.append(f"{term}: {exc}")
            continue
        for vacancy in vacancies:
            found.setdefault(vacancy["id"], vacancy)
        if len(found) >= limit:
            break
    if errors and not found:
        raise AdzunaError("; ".join(errors)[:500])
    return Vacancies(list(found.values())[:limit], errors)
