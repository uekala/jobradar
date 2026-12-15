"""Adapter für die Karriereseiten einzelner Firmen bei Personio.

Personio stellt die offenen Stellen einer Karriereseite als öffentlichen XML-Feed bereit
(https://FIRMA.jobs.personio.de/xml), sofern die Firma ihn eingeschaltet hat. Je Firma geht eine
Anfrage hinaus. Übernommen werden Stellen, deren Titel einen Suchbegriff enthält; der Ort ist
freier Text der Firma, deshalb gilt der Umkreis aus dem Suchprofil hier nicht.
"""
from __future__ import annotations

import html
import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import Vacancies

SOURCE = "Personio"
ID_PREFIX = "personio:"
HEADERS = {"Accept": "application/xml, text/xml", "User-Agent": "Jobradar (+https://github.com/uekala/jobradar)"}
PAUSE_SECONDS = 2
MAX_BYTES = 10_000_000
MAX_COMPANIES = 50

# Nur ein einzelner Namensteil: Aus der Eingabe wird ein Hostname, der immer bei Personio liegen muss.
_COMPANY = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_HOST = re.compile(r"(?:https?://)?([^/?#\s]+?)\.jobs\.personio\.(de|com)(?:[/?#].*)?", re.IGNORECASE)
_BREAK = re.compile(r"<\s*(?:br|/p|/div|/li|/h\d)\s*/?\s*>", re.IGNORECASE)
_TAG = re.compile(r"<[^>]+>")


class PersonioError(RuntimeError):
    """Der Feed einer Firma war nicht erreichbar oder unbrauchbar."""


def company_host(value: str) -> tuple[str, str]:
    """'Firma' oder 'https://firma.jobs.personio.de/job/1' → ('firma', 'firma.jobs.personio.de')"""
    value = value.strip()
    match = _HOST.fullmatch(value)
    name, domain = (match.group(1), match.group(2).lower()) if match else (value, "de")
    name = name.lower()
    if not _COMPANY.fullmatch(name):
        raise ValueError(f"„{value[:80]}“ ist kein Personio-Name (Beispiel: firma aus firma.jobs.personio.de)")
    return name, f"{name}.jobs.personio.{domain}"


def _normalize(text: str) -> str:
    return " ".join(re.sub(r"[^\w]+", " ", text.casefold()).split())


def _plain(markup: str) -> str:
    text = html.unescape(_TAG.sub(" ", _BREAK.sub("\n", markup or "")))
    return "\n".join(line for line in (" ".join(part.split()) for part in text.splitlines()) if line)


def parse_feed(text: str, name: str, host: str) -> list[dict[str, Any]]:
    lowered = text.lower()
    # Der Feed braucht keine DTD; ohne sie gibt es keine Entity-Tricks.
    if "<!doctype" in lowered or "<!entity" in lowered:
        raise PersonioError("Antwort ist kein Stellen-Feed")
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        raise PersonioError("Antwort ist kein Stellen-Feed") from None
    if root.tag != "workzag-jobs":
        raise PersonioError("Antwort ist kein Stellen-Feed")
    vacancies: list[dict[str, Any]] = []
    for position in root.iter("position"):
        number, title = (position.findtext("id") or "").strip(), (position.findtext("name") or "").strip()
        if not number.isdigit() or not title:
            continue
        offices = [position.findtext("office") or "", *(o.text or "" for o in position.findall("additionalOffices/office"))]
        parts = []
        for block in position.findall("jobDescriptions/jobDescription"):
            heading, body = _plain(block.findtext("name") or ""), _plain(block.findtext("value") or "")
            parts.append("\n".join(part for part in (heading, body) if part))
        vacancies.append({
            "id": f"{ID_PREFIX}{name}:{number}",
            "title": title,
            "company": (position.findtext("subcompany") or "").strip() or name,
            "location": ", ".join(dict.fromkeys(o.strip() for o in offices if o.strip())) or None,
            "url": f"https://{host}/job/{number}",
            "source": SOURCE,
            "description": "\n\n".join(part for part in parts if part),
            "published_at": (position.findtext("createdAt") or "")[:10] or None,
            "raw": {key: value for key in ("department", "employmentType", "schedule", "seniority")
                    if (value := (position.findtext(key) or "").strip())},
        })
    return vacancies


class _SameHost(HTTPRedirectHandler):
    """Folgt keinen Weiterleitungen: Den Feed gibt es unter der Adresse oder gar nicht."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _fetch(host: str, timeout: int = 30) -> str:
    try:
        with build_opener(_SameHost).open(Request(f"https://{host}/xml", headers=HEADERS), timeout=timeout) as response:
            return response.read(MAX_BYTES).decode("utf-8", errors="replace")
    except HTTPError as exc:
        if exc.code in (301, 302, 303, 307, 308, 404):
            raise PersonioError("kein Feed unter diesem Namen") from None
        raise PersonioError(f"HTTP {exc.code}") from None
    except (URLError, OSError) as exc:
        raise PersonioError(f"nicht erreichbar ({type(exc).__name__})") from None


def search_vacancies(
    terms: list[str],
    companies: list[str],
    limit: int = 150,
    fetch: Callable[[str], str] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> Vacancies:
    """Liest die Feeds der Firmen und behält Stellen, deren Titel einen Suchbegriff enthält."""
    wanted = [normalized for term in terms if (normalized := _normalize(term or ""))]
    if not wanted:
        raise ValueError("Mindestens ein Suchbegriff ist nötig")
    hosts: dict[str, str] = {}
    errors: list[str] = []
    for company in companies[:MAX_COMPANIES]:
        try:
            name, host = company_host(company)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        hosts.setdefault(name, host)
    if not hosts and not errors:
        raise PersonioError("Keine Firmen eingetragen")
    fetch = fetch or _fetch
    found: list[dict[str, Any]] = []
    reached = 0
    for index, (name, host) in enumerate(hosts.items()):
        if index:
            sleep(PAUSE_SECONDS)
        try:
            vacancies = parse_feed(fetch(host), name, host)
        except PersonioError as exc:
            errors.append(f"{name}: {exc}")
            continue
        reached += 1
        found.extend(v for v in vacancies if any(term in _normalize(v["title"]) for term in wanted))
    if not reached:
        raise PersonioError("; ".join(errors)[:500])
    return Vacancies(found[:limit], errors)
