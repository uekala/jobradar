"""Neue Quellen im Dienst: Zugangsdaten, Prüfung der Eingaben, doppelte Stellen, Warnungen."""
from __future__ import annotations

import json

import pytest
from app import main
from app.database import connect
from app.sources import Vacancies
from fastapi.testclient import TestClient

ADZUNA = {"name": "Adzuna", "source_type": "api", "enabled": True, "queries": ["Admin"],
          "config": {"app_id": "meine-id", "app_key": "geheim-123", "days": 7}}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBRADAR_DB_PATH", str(tmp_path / "jobradar.db"))
    monkeypatch.setenv("JOBRADAR_OPTIONS_PATH", str(tmp_path / "options.json"))
    with TestClient(main.app) as test_client:
        yield test_client


def _stored(source_id="adzuna"):
    with connect() as db:
        return json.loads(db.execute("SELECT config_json FROM job_sources WHERE id=?", (source_id,)).fetchone()[0])


def _vacancy(vacancy_id, title="IT-Administrator (m/w/d)", company="Muster GmbH", location="Krefeld"):
    return {"id": vacancy_id, "title": title, "company": company, "location": location,
            "url": f"https://example.org/{vacancy_id}", "source": "Test", "description": "VMware"}


def test_key_never_leaves_the_service(client):
    saved = client.put("/api/sources/adzuna", json=ADZUNA)
    assert saved.status_code == 200 and saved.json()["config"]["app_key"] == "***"
    listed = client.get("/api/sources")
    assert "geheim-123" not in listed.text and "meine-id" in listed.text
    assert _stored()["app_key"] == "geheim-123"


def test_masked_key_keeps_the_stored_one(client):
    client.put("/api/sources/adzuna", json=ADZUNA)
    (item,) = client.get("/api/sources").json()["items"]
    client.put("/api/sources/adzuna", json={**ADZUNA, "config": {**item["config"], "days": 3}})
    assert (_stored()["app_key"], _stored()["days"]) == ("geheim-123", 3)
    client.put("/api/sources/adzuna", json={**ADZUNA, "config": {**item["config"], "app_key": "neu"}})
    assert _stored()["app_key"] == "neu"


def test_masked_key_without_a_stored_one_is_missing(client):
    masked = {**ADZUNA, "config": {"app_id": "x", "app_key": "***"}}
    assert client.put("/api/sources/adzuna", json=masked).status_code == 400
    assert client.put("/api/sources/adzuna", json={**masked, "enabled": False}).status_code == 200
    assert "app_key" not in _stored()


@pytest.mark.parametrize(("config", "enabled", "status"), [
    ({}, True, 400), ({}, False, 200), ({"companies": ["evil.com/x"]}, True, 400),
    ({"companies": [f"f{n}" for n in range(51)]}, True, 400), ({"companies": "muster"}, True, 400),
    ({"companies": ["https://muster.jobs.personio.de"]}, True, 200),
])
def test_personio_companies_are_checked(client, config, enabled, status):
    payload = {"name": "Personio", "source_type": "api", "enabled": enabled, "config": config}
    assert client.put("/api/sources/personio", json=payload).status_code == status


def _run(client, monkeypatch, **adapters):
    order = []

    def adapter(source_id, vacancies):
        def search(*_):
            order.append(source_id)
            return vacancies
        return search

    ids = {"adzuna": "adzuna", "ba": "arbeitsagentur", "personio": "personio"}
    monkeypatch.setattr(main, "SOURCE_ADAPTERS", {ids[k]: adapter(ids[k], v) for k, v in adapters.items()})
    client.put("/api/sources/adzuna", json=ADZUNA)
    client.put("/api/sources/arbeitsagentur", json={"name": "Arbeitsagentur", "source_type": "api"})
    client.put("/api/sources/personio", json={"name": "Personio", "source_type": "api", "config": {"companies": ["x"]}})
    result = client.post("/api/search/run").json()
    with connect() as db:
        return order, result, {row[0] for row in db.execute("SELECT id FROM jobs")}


def test_same_posting_from_adzuna_is_not_added_twice(client, monkeypatch):
    order, _, jobs = _run(
        client, monkeypatch,
        adzuna=[_vacancy("adzuna:1", "IT Administrator (w/m/d)", "Muster", "Krefeld, Nordrhein-Westfalen"),
                _vacancy("adzuna:2", location="Essen"), _vacancy("adzuna:3", company="Andere AG"),
                _vacancy("adzuna:4", company=None)],
        ba=[_vacancy("arbeitsagentur:1")],
    )
    assert order[-1] == "adzuna"
    assert jobs == {"arbeitsagentur:1", "adzuna:2", "adzuna:3", "adzuna:4"}


def test_other_sources_keep_their_own_duplicates(client, monkeypatch):
    _, _, jobs = _run(client, monkeypatch, ba=[_vacancy("arbeitsagentur:1"), _vacancy("arbeitsagentur:2")], adzuna=[])
    assert jobs == {"arbeitsagentur:1", "arbeitsagentur:2"}


def test_warnings_make_the_run_partial_but_keep_the_hits(client, monkeypatch):
    _, result, jobs = _run(client, monkeypatch, adzuna=[], ba=[],
                           personio=Vacancies([_vacancy("personio:x:1")], ["weg: kein Feed unter diesem Namen"]))
    assert jobs == {"personio:x:1"}
    assert result["run"]["status"] == "partial"
    assert result["errors"] == ["Personio: weg: kein Feed unter diesem Namen"]
