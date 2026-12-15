"""Weggefallene Quellen: beim Start ausschalten, danach nicht mehr anfassen."""
from __future__ import annotations

import json

from app.main import app
from fastapi.testclient import TestClient

BUND = {"name": "service.bund.de", "source_type": "api", "base_url": "https://www.service.bund.de",
        "enabled": True, "queries": ["Systemadministrator"], "config": {"limit": 150}}


def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBRADAR_DB_PATH", str(tmp_path / "jobradar.db"))
    monkeypatch.setenv("JOBRADAR_OPTIONS_PATH", str(tmp_path / "options.json"))
    return TestClient(app)


def _sources(client):
    return {item["id"]: item for item in client.get("/api/sources").json()["items"]}


def test_stored_source_is_switched_off_once(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as client:
        assert client.put("/api/sources/bund", json=BUND).status_code == 200
        client.put("/api/sources/eigene", json={"name": "Eigene", "source_type": "web", "enabled": True})
    with _client(tmp_path, monkeypatch) as client:
        sources = _sources(client)
        assert sources["bund"]["enabled"] is False
        assert (sources["bund"]["source_type"], sources["bund"]["searchable"]) == ("web", False)
        assert sources["bund"]["queries"] == ["Systemadministrator"]
        assert sources["eigene"]["enabled"] is True
        assert "bund" not in client.get("/api/sources").json()["supported"]
        # Als Merkliste wieder eingeschaltet: Das bleibt beim nächsten Start so.
        client.put("/api/sources/bund", json={**BUND, "source_type": "web"})
    with _client(tmp_path, monkeypatch) as client:
        assert _sources(client)["bund"]["enabled"] is True


def test_source_from_an_old_setup_file_is_switched_off(tmp_path, monkeypatch):
    (tmp_path / "einrichtung.json").write_text(json.dumps({"quellen": [{"id": "bund", **BUND}]}), encoding="utf-8")
    with _client(tmp_path, monkeypatch) as client:
        assert _sources(client)["bund"]["enabled"] is False


def test_run_is_complete_after_the_switch(tmp_path, monkeypatch):
    with _client(tmp_path, monkeypatch) as client:
        client.put("/api/sources/bund", json=BUND)
    with _client(tmp_path, monkeypatch) as client:
        result = client.post("/api/search/run").json()
        assert result["run"]["status"] == "success" and result["sources_skipped"] == []
