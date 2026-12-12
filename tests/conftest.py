"""Gemeinsame Test-Fixtures: eine nachgebaute Jobbörse."""

from __future__ import annotations

import base64
import re
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from email.utils import format_datetime
from http import HTTPStatus
from typing import Any

import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMockResponse

from custom_components.jobradar.api import BASE_URL
from custom_components.jobradar.bund import FEED_URL

pytest_plugins = ["pytest_homeassistant_custom_component"]

KREFELD = (51.3388, 6.5853)
# Postleitzahl → Koordinaten, wie die Jobbörse sie in woOutput zurückgibt
GEO = {
    "47798": (51.33, 6.56),
    "40210": (51.22, 6.78),
    "41460": (51.20, 6.69),
    "10115": (52.53, 13.38),
}


def days_ago(days: int) -> str:
    return (date.today() - timedelta(days=days)).isoformat()


# Bewerbungsfrist der Test-Anzeigen von bund.de: immer in der Zukunft, sonst
# fallen die Anzeigen als abgelaufen aus der Liste, sobald das Datum vorbei ist.
BUND_DEADLINE = date.today() + timedelta(days=30)


def job(
    refnr: str, title: str, employer: str, place: str, lat: float, lon: float, **extra: Any
) -> dict:
    """Ein Treffer, wie ihn /pc/v6/jobs liefert (Feldnamen aus einer echten Antwort)."""
    return {
        "referenznummer": refnr,
        "stellenangebotsTitel": title,
        "hauptberuf": extra.pop("beruf", "Systemadministrator/in"),
        "firma": employer,
        "datumErsteVeroeffentlichung": extra.pop("published", days_ago(1)),
        "veroeffentlichungszeitraum": {"von": days_ago(1)},
        "eintrittszeitraum": {"von": "2027-01-01"},
        "stellenlokationen": [
            {
                "adresse": {"ort": place, "plz": "40210", "region": "Nordrhein-Westfalen"},
                "breite": lat,
                "laenge": lon,
            }
        ],
        "entfernung": "25",
        "arbeitszeitVollzeit": True,
        **extra,
    }


LOCAL_JOBS = [
    job(
        "10000-0000000001-S",
        "Systemadministrator (m/w/d) Linux und VMware",
        "Muster IT GmbH",
        "Düsseldorf",
        51.2277,
        6.7735,
    ),
    job("10000-0000000002-S", "IT-Administrator (m/w/d)", "Stadt Krefeld", "Krefeld", 51.33, 6.56),
    job(
        "10000-0000000003-S",
        "Ausbildung Fachinformatiker Systemintegration (m/w/d)",
        "Lehrbetrieb AG",
        "Neuss",
        51.2,
        6.69,
    ),
    job(
        "10000-0000000005-S",
        "Vertriebsmitarbeiter Innendienst (m/w/d)",
        "Handel GmbH",
        "Duisburg",
        51.43,
        6.76,
        beruf="Kaufmann/-frau",
    ),
    job(
        "10000-0000000006-S",
        "Junior Helpdesk Administrator (m/w/d)",
        "Support KG",
        "Moers",
        51.45,
        6.62,
    ),
]
REMOTE_JOBS = [
    job(
        "10000-0000000004-S",
        "Cloud Engineer (m/w/d) Kubernetes",
        "Remote AG",
        "Berlin",
        52.52,
        13.40,
        beruf="Cloud-Engineer",
        homeofficemoeglich=True,
    ),
]
DETAILS = {
    "10000-0000000001-S": {
        "stellenangebotsTitel": "Systemadministrator (m/w/d) Linux und VMware",
        "stellenangebotsBeschreibung": (
            "Sie betreuen unsere Windows Server und automatisieren mit Ansible."
        ),
        "verguetung": "nach Vereinbarung",
        "arbeitszeitmodelle": ["VOLLZEIT", "HEIM_TELEARBEIT"],
        "befristung": "UNBEFRISTET",
    },
}


def bund_item(nr: int, title: str, employer: str, place: str, **extra: Any) -> dict:
    """Ein Eintrag im RSS-Feed von service.bund.de."""
    return {
        "nr": nr,
        "title": title,
        "employer": employer,
        "place": place,
        "published": extra.get("published", days_ago(1)),
        "deadline": extra.get("deadline", BUND_DEADLINE.strftime("%d.%m.%Y 23:59")),
    }


def bund_feed(items: list[dict]) -> str:
    entries = []
    for item in items:
        when = datetime.fromisoformat(item["published"]).replace(hour=14, tzinfo=UTC)
        link = (
            "https://www.service.bund.de/IMPORTE/Stellenangebote/editor/Muster/2026/11/"
            f"{item['nr']}.html"
        )
        entries.append(
            f"""<item><title>{item["title"]}</title><link>{link}#track=feed-jobs</link>
<description><![CDATA[<strong>Arbeitgeber:</strong> {item["employer"]}<br /><strong>Ort:</strong>
 {item["place"]}<br /><strong>Bewerbungsfrist:</strong> {item["deadline"]}<br />
<strong>Veröffentlichungsende:</strong> {item["deadline"]}]]></description>
<pubDate>{format_datetime(when)}</pubDate><guid>{link}</guid></item>"""
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
        "<title>Stellenangebote</title><link>https://www.service.bund.de</link>"
        + "".join(entries)
        + "</channel></rss>"
    )


class FakeJobboerse:
    """Liefert Suchtreffer je nach Parametern und zählt Anfragen."""

    def __init__(self) -> None:
        self.local = list(LOCAL_JOBS)
        self.remote = list(REMOTE_JOBS)
        self.details = dict(DETAILS)
        self.fail = False
        self.search_calls: list[dict[str, str]] = []
        self.bund: list[dict] = []
        self.bund_location_works = False
        self.bund_calls: list[dict[str, str]] = []

    def register(self, aioclient_mock) -> None:
        aioclient_mock.get(f"{BASE_URL}/pc/v6/jobs", side_effect=self._search)
        aioclient_mock.get(re.compile(r"/pc/v4/jobdetails/"), side_effect=self._details)
        aioclient_mock.get(re.compile(r"/pc/v3/jobdetails/"), status=HTTPStatus.NOT_FOUND)
        aioclient_mock.get(re.compile(re.escape(FEED_URL)), side_effect=self._bund_feed)

    async def _bund_feed(self, method, url, data) -> AiohttpClientMockResponse:
        query = dict(url.query)
        self.bund_calls.append(query)
        term = query.get("templateQueryString", "").lower().replace("-", "")
        hits = [i for i in self.bund if term in i["title"].lower().replace("-", "")]
        # Wie der echte Feed: mit Ortsfilter kommt nichts zurück
        if query.get("city_zipcode") and not self.bund_location_works:
            hits = []
        return AiohttpClientMockResponse(method, url, text=bund_feed(hits))

    async def _search(self, method, url, data) -> AiohttpClientMockResponse:
        query = dict(url.query)
        self.search_calls.append(query)
        if self.fail:
            return AiohttpClientMockResponse(method, url, status=HTTPStatus.SERVICE_UNAVAILABLE)
        pool = self.remote if query.get("arbeitszeit") == "ho" else self.local
        term = query.get("was", "").lower().replace("-", "")
        hits = [j for j in pool if _hit(term, j)]
        # So antwortet /pc/v6/jobs: Liste unter ergebnisliste, Ortsangabe in woOutput
        body: dict = {"maxErgebnisse": len(hits), "page": 1, "size": 50, "facetten": {}}
        if hits:
            body["ergebnisliste"] = hits
        if query.get("wo"):
            body["woOutput"] = {"ort": query["wo"]}
            postcode = query["wo"].split()[0]
            if postcode in GEO:
                lat, lon = GEO[postcode]
                body["woOutput"]["koordinaten"] = {"lat": lat, "lon": lon}
        return AiohttpClientMockResponse(method, url, json=body)

    async def _details(self, method, url, data) -> AiohttpClientMockResponse:
        code = url.path.rsplit("/", 1)[-1]
        refnr = base64.b64decode(code).decode()
        if refnr in self.details:
            return AiohttpClientMockResponse(method, url, json=self.details[refnr])
        return AiohttpClientMockResponse(method, url, status=HTTPStatus.NOT_FOUND)


def _hit(term: str, item: dict) -> bool:
    text = f"{item['stellenangebotsTitel']} {item['hauptberuf']}".lower().replace("-", "")
    return any(part in text for part in term.split())


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    return


@pytest.fixture
def jobboerse(aioclient_mock) -> FakeJobboerse:
    fake = FakeJobboerse()
    fake.register(aioclient_mock)
    return fake


@pytest.fixture
def no_pause(monkeypatch) -> None:
    monkeypatch.setattr("custom_components.jobradar.api.PAUSE", 0)


@pytest.fixture
def at_home(hass) -> Callable[[], None]:
    hass.config.latitude, hass.config.longitude = KREFELD
    return lambda: None
