"""Öffentlicher Open-Data-Adapter für Karriere.NRW.

Die API ist für die Einbindung durch Dritte gedacht. Ihre Dokumentation (PDF) beschreibt die Suche
nicht mehr richtig: ``ort``, ``umkreis`` und ``taetigkeitsfeld`` ergeben seit einem Umbau immer null
Treffer. Es gelten ``location``, ``distance`` (km), ``careerfield`` und ``page`` (geprüft am 29.12.2026).
Anfragen zurückhaltend halten: je Suchbegriff nur die nötigen Seiten, dazu eine Detailanfrage je Stelle.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import date
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from . import Vacancies

BASE_URL = "https://api.karriere.nrw/v1.0/opennrw"
IT_FIELD = "3"  # Tätigkeitsfeld „IT und Telekommunikation“


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        value = data.strip()
        if value:
            self.parts.append(value)


def _plain_text(markup: str | None) -> str:
    if not markup:
        return ""
    parser = _TextExtractor()
    parser.feed(markup)
    return " ".join(parser.parts)


def deadline(*candidates: object) -> str | None:
    """Das erste lesbare Datum als JJJJ-MM-TT; was kein Datum ist, zählt als nicht angegeben."""
    for value in candidates:
        text = str(value or "").strip()
        if match := re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", text):
            text = f"{match[3]}-{match[2]:0>2}-{match[1]:0>2}"
        # Eine Uhrzeit dahinter spielt keine Rolle.
        match = re.match(r"\d{4}-\d{2}-\d{2}(?=$|[T ])", text)
        try:
            if match:
                return date.fromisoformat(match[0]).isoformat()
        except ValueError:
            continue
    return None


def _get_json(url: str, timeout: int = 20) -> dict:
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "Jobradar/0.1"})
    try:
        with urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Karriere.NRW API request failed: {exc}") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("Karriere.NRW API returned an unexpected response")
    return payload


def _hits(params: dict[str, str]) -> Iterator[dict]:
    """Alle Treffer einer Suche, Seite für Seite.

    Hat sich die Antwort geändert, ist das ein Fehler und nicht „nichts gefunden“.
    """
    page, pages = 1, 1
    while page <= pages:
        result = _get_json(f"{BASE_URL}/suche?{urlencode({**params, 'page': str(page)})}")
        rows, count, pages = result.get("items"), result.get("count"), result.get("pages")
        if not isinstance(rows, list) or not isinstance(count, int) or not isinstance(pages, int):
            raise RuntimeError("Karriere.NRW API returned an unexpected search result")
        usable = [row for row in rows if isinstance(row, dict) and row.get("uuid")]
        if count > 0 and not usable:
            raise RuntimeError(f"Karriere.NRW API reported {count} hits but page {page} is empty")
        yield from usable
        page += 1


def search_vacancies(
    terms: list[str],
    location: str | None = None,
    radius_km: int | None = None,
    limit: int = 50,
) -> Vacancies:
    """Sucht öffentliche NRW-Stellen und lädt ihre Detaildatensätze.

    Ein einzelner Fehler hält den Rest nicht auf und steht in ``warnings``; scheitert alles, wird er geworfen.
    """
    normalized_terms = [term.strip() for term in terms if term and term.strip()]
    if not normalized_terms:
        raise ValueError("At least one search term is required")

    # Die öffentliche API nimmt einen Freitext-Wert an. Die Suchbegriffe werden
    # einzeln abgefragt, damit keine Profil-Stichwörter unbemerkt verloren gehen.
    found: dict[str, dict] = {}
    errors: list[str] = []
    for term in normalized_terms:
        params = {"text": term, "careerfield": IT_FIELD}
        if location:
            params["location"] = location
            if radius_km is not None:
                params["distance"] = str(radius_km)
        try:
            for row in _hits(params):
                found.setdefault(str(row["uuid"]), row)
                if len(found) >= limit:
                    break
        except RuntimeError as exc:
            errors.append(f"{term}: {exc}")
        if len(found) >= limit:
            break

    if not found and len(errors) == len(normalized_terms):
        raise RuntimeError("; ".join(errors)[:500])

    vacancies: list[dict] = []
    failed: list[RuntimeError] = []
    for vacancy_id, metadata in list(found.items())[:limit]:
        try:
            detail = _get_json(f"{BASE_URL}/stellenausschreibungen/{vacancy_id}")
        except RuntimeError as exc:
            failed.append(exc)
            continue
        description = "\n\n".join(
            part for part in (
                _plain_text(detail.get("stellenbeschreibung")),
                _plain_text(detail.get("ergaenzende_inhalte")),
            ) if part
        )
        vacancies.append({
            "id": f"karriere-nrw:{vacancy_id}",
            "title": detail.get("titel_der_stelle") or metadata.get("title") or "Ohne Titel",
            "company": detail.get("ausschreibende_behoerde") or metadata.get("authority"),
            "location": detail.get("ort") or metadata.get("location"),
            "url": detail.get("url"),
            "source": "Karriere.NRW",
            "description": description,
            "published_at": detail.get("erscheinungsdatum") or metadata.get("published"),
            "application_deadline": deadline(detail.get("bewerbungsfrist"), metadata.get("deadline")),
            "raw": detail,
        })
    if failed:
        if not vacancies:
            raise failed[-1]
        errors.append(f"{len(failed)} Stelle(n) nicht abrufbar: {failed[-1]}")
    return Vacancies(vacancies, errors)

