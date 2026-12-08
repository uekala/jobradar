"""Kopplung der Handy-App: einmaliger Code, Token je Gerät, Entzug."""
from __future__ import annotations

import base64

import pytest
from app import main, pairing
from app.main import app
from fastapi.testclient import TestClient

PASSWORD = "geheim-und-lang"
LOGIN = {"Authorization": "Basic " + base64.b64encode(f"jobradar:{PASSWORD}".encode()).decode()}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBRADAR_DB_PATH", str(tmp_path / "jobradar.sqlite3"))
    for name in ("SUPERVISOR_TOKEN", "JOBRADAR_WEB_USER", "HA_URL", "HA_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("JOBRADAR_WEB_PASSWORD", PASSWORD)
    main._LOGIN_FAILURES.clear()
    pairing.reset()
    with TestClient(app) as test_client:
        yield test_client
    main._LOGIN_FAILURES.clear()
    pairing.reset()


def new_code(client, url="http://tower.example.ts.net:8096/") -> dict:
    response = client.post("/api/pairing", json={"server_url": url}, headers=LOGIN)
    assert response.status_code == 201, response.text
    return response.json()


def pair(client, secret: str, name: str = "Testhandy"):
    return client.post("/api/pair", json={"pairing_secret": secret, "device_name": name})


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_code_needs_the_web_login(client):
    assert client.post("/api/pairing", json={"server_url": "http://tower:8096"}).status_code == 401


def test_code_carries_the_normalized_address(client):
    code = new_code(client)
    assert code["type"] == "jobradar-pairing"
    assert code["version"] == 1
    assert code["server_url"] == "http://tower.example.ts.net:8096"
    assert len(code["pairing_secret"]) >= 43


@pytest.mark.parametrize("url", ["tower:8096", "ftp://tower", "http://tower/pfad", "http://a:b@tower", "http://tower?x=1"])
def test_code_rejects_other_addresses(client, url):
    response = client.post("/api/pairing", json={"server_url": url}, headers=LOGIN)
    assert response.status_code == 422


def test_pairing_gives_a_token_that_replaces_the_password(client):
    paired = pair(client, new_code(client)["pairing_secret"])
    assert paired.status_code == 201
    token = paired.json()["token"]
    assert client.get("/api/jobs", headers=bearer(token)).status_code == 200
    created = client.post("/api/jobs", json={"title": "Systemadministrator"}, headers=bearer(token))
    assert created.status_code == 201
    patched = client.patch(
        f"/api/jobs/{created.json()['id']}", json={"status": "gemerkt"}, headers=bearer(token)
    )
    assert patched.json()["status"] == "gemerkt"


def test_token_is_stored_as_hash_only(client):
    token = pair(client, new_code(client)["pairing_secret"]).json()["token"]
    with main.connect() as db:
        row = db.execute("SELECT * FROM devices").fetchone()
    assert token not in dict(row).values()
    assert row["token_hash"] == pairing.token_hash(token)


def test_code_works_once(client):
    secret = new_code(client)["pairing_secret"]
    assert pair(client, secret).status_code == 201
    assert pair(client, secret).status_code == 403


def test_new_code_replaces_the_old_one(client):
    old = new_code(client)["pairing_secret"]
    new = new_code(client)["pairing_secret"]
    assert pair(client, old).status_code == 403
    assert pair(client, new).status_code == 201


def test_code_expires(client, monkeypatch):
    secret = new_code(client)["pairing_secret"]
    start = pairing.time.monotonic()
    monkeypatch.setattr(pairing.time, "monotonic", lambda: start + pairing.PAIRING_TTL + 1)
    assert pair(client, secret).status_code == 403


def test_wrong_codes_are_rate_limited(client):
    new_code(client)
    for _ in range(main.LOGIN_LIMIT):
        assert pair(client, "falsch").status_code == 403
    assert pair(client, "falsch").status_code == 429


def test_unknown_token_is_refused(client):
    response = client.get("/api/jobs", headers=bearer("unbekannt"))
    assert response.status_code == 401
    assert "www-authenticate" not in response.headers


def test_devices_are_listed_and_can_be_removed(client):
    token = pair(client, new_code(client)["pairing_secret"], "Pixel").json()["token"]
    devices = client.get("/api/devices", headers=LOGIN).json()["items"]
    assert [device["name"] for device in devices] == ["Pixel"]
    assert "token_hash" not in devices[0]
    assert client.delete(f"/api/devices/{devices[0]['id']}", headers=LOGIN).status_code == 204
    assert client.get("/api/jobs", headers=bearer(token)).status_code == 401
    assert client.delete("/api/devices/fehlt", headers=LOGIN).status_code == 404


def test_a_phone_cannot_manage_devices(client):
    token = pair(client, new_code(client)["pairing_secret"]).json()["token"]
    assert client.get("/api/devices", headers=bearer(token)).status_code == 403
    assert client.post(
        "/api/pairing", json={"server_url": "http://tower:8096"}, headers=bearer(token)
    ).status_code == 403


def test_phone_signs_out(client):
    token = pair(client, new_code(client)["pairing_secret"]).json()["token"]
    assert client.delete("/api/session", headers=bearer(token)).status_code == 204
    assert client.get("/api/jobs", headers=bearer(token)).status_code == 401
    assert client.delete("/api/session", headers=LOGIN).status_code == 400


def test_home_assistant_app_offers_no_pairing(client, monkeypatch):
    monkeypatch.setenv("SUPERVISOR_TOKEN", "x")
    assert client.get("/api/meta").json()["pairing"] is False
    assert client.post("/api/pairing", json={"server_url": "http://tower:8096"}).status_code == 409


def test_page_offers_pairing_and_serves_the_qr_script(client):
    page = client.get("/", headers=LOGIN).text
    assert 'id="pair-open"' in page
    assert 'src="qrcode.js"' in page
    script = client.get("/qrcode.js", headers=LOGIN)
    assert script.status_code == 200
    assert "qrcode" in script.text
