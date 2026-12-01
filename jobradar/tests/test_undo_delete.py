"""Löschen mit „Rückgängig“: Die Oberfläche legt den gelöschten Eintrag wieder an."""

import pytest
from app.main import app
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBRADAR_DB_PATH", str(tmp_path / "jobradar.sqlite3"))
    with TestClient(app) as test_client:
        yield test_client


def test_deleted_rule_comes_back_unchanged(client):
    data = {"name": "Linux", "category": "positive", "terms": ["linux", "rhel"], "weight": 25}
    client.put("/api/rules/linux", json={"data": data})
    before = next(r for r in client.get("/api/rules").json()["items"] if r["id"] == "linux")

    assert client.delete("/api/rules/linux").status_code == 204
    assert all(r["id"] != "linux" for r in client.get("/api/rules").json()["items"])

    client.put("/api/rules/linux", json={"data": before["data"]})
    after = next(r for r in client.get("/api/rules").json()["items"] if r["id"] == "linux")
    assert after["data"] == before["data"]


def test_deleted_source_comes_back_with_queries_and_config(client):
    payload = {
        "name": "Stadt Krefeld",
        "source_type": "web",
        "base_url": "https://example.org/jobs",
        "enabled": False,
        "queries": ["admin"],
        "config": {"limit": 20},
    }
    client.put("/api/sources/stadt-krefeld", json=payload)
    before = next(
        s for s in client.get("/api/sources").json()["items"] if s["id"] == "stadt-krefeld"
    )

    assert client.delete("/api/sources/stadt-krefeld").status_code == 204

    # Genau die Felder, die die Oberfläche bei „Rückgängig“ zurückschickt.
    fields = ("name", "source_type", "base_url", "enabled", "queries", "config")
    client.put("/api/sources/stadt-krefeld", json={key: before[key] for key in fields})
    after = next(
        s for s in client.get("/api/sources").json()["items"] if s["id"] == "stadt-krefeld"
    )
    assert {key: after[key] for key in fields} == payload


def test_page_deletes_without_a_browser_question(client):
    page = client.get("/").text
    assert "wirklich löschen" not in page
    assert "Regel wiederhergestellt" in page
    assert "Quelle wiederhergestellt" in page
