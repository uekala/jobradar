"""Mitteilungen, die die Handy-App selbst abholt."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from app import automation, main, notices
from app.automation import notify_result
from test_pairing import LOGIN, bearer, client, new_code, pair  # noqa: F401

OPTIONS = {"notify_service": "mobile_app_pixel", "notify_min_score": 70}


def found(*scores: int, status: str = "success") -> dict:
    return {"run": {"status": status}, "errors": ["Quelle: HTTP 500"] if status == "failed" else [],
            "new_jobs": [{"id": f"s{n}", "title": f"Stelle {n}", "company": "Firma", "location": "Ort", "score": score}
                         for n, score in enumerate(scores)]}


@pytest.fixture
def sent(monkeypatch):
    out: list[str] = []
    monkeypatch.setattr(automation, "send_notification", lambda service, title, message: out.append(title))
    return out


@pytest.fixture
def device(client):  # noqa: F811
    return bearer(pair(client, new_code(client)["pairing_secret"]).json()["token"])


def switch_on(client, device) -> dict:  # noqa: F811
    response = client.put("/api/notices", json={"enabled": True}, headers=device)
    assert response.status_code == 200, response.text
    return response.json()


def new(client, token: str, after: int = 0):  # noqa: F811
    return client.get("/api/notices/new", params={"after": after}, headers=bearer(token))


def test_phone_takes_over_from_home_assistant_and_hands_back(client, device, sent):  # noqa: F811
    assert notify_result(found(80), OPTIONS) and len(sent) == 1
    on = switch_on(client, device)
    assert notify_result(found(80, 75, 60), OPTIONS) and len(sent) == 1
    answer = new(client, on["token"], on["after"]).json()
    assert [(n["kind"], n["title"], n["target"]) for n in answer["items"]] == [("jobs", "2 neue Stellen", "jobs")]
    assert "Stelle 2" not in answer["items"][0]["message"]
    assert new(client, on["token"], answer["after"]).json()["items"] == []
    client.put("/api/notices", json={"enabled": False}, headers=device)
    assert new(client, on["token"]).status_code == 401
    assert notify_result(found(80), OPTIONS) and len(sent) == 2


def test_works_without_any_home_assistant_service(client, device, sent):  # noqa: F811
    on = switch_on(client, device)
    quiet = {"notify_service": "", "notify_min_score": 70}
    assert not notify_result(found(50), quiet)
    assert notify_result(found(90), quiet) and notify_result(found(status="failed"), quiet)
    items = new(client, on["token"]).json()["items"]
    assert [(n["title"], n["target"]) for n in items] == [
        ("1 neue Stelle", "job:s0"), ("Suchlauf fehlgeschlagen", "search")]
    assert sent == []


def test_key_reads_notices_only_and_ends_with_the_device(client, device):  # noqa: F811
    old, on = switch_on(client, device), switch_on(client, device)
    refused = new(client, old["token"])
    assert refused.status_code == 401 and refused.headers["x-notices"] == "off"
    assert client.get("/api/jobs", headers=bearer(on["token"])).status_code == 401
    assert new(client, on["token"]).status_code == 200
    assert client.put("/api/notices", json={"enabled": True}, headers=LOGIN).status_code == 400
    client.delete("/api/session", headers=device)
    assert new(client, on["token"]).status_code == 401


def test_the_device_token_does_not_open_the_background_way(client, device):  # noqa: F811
    switch_on(client, device)
    assert client.get("/api/notices/new", headers=device).status_code == 401
    assert client.get("/api/notices/new").status_code == 401


def test_without_a_web_password_the_phone_still_needs_its_token(client, device, monkeypatch):  # noqa: F811
    monkeypatch.delenv("JOBRADAR_WEB_PASSWORD")
    assert client.put("/api/notices", json={"enabled": True}).status_code == 400
    assert new(client, switch_on(client, device)["token"]).status_code == 200
    assert client.get("/api/notices/new").status_code == 401


def test_a_silent_phone_gives_way_and_old_notices_are_not_shown(client, device):  # noqa: F811
    switch_on(client, device)
    now = datetime.now(UTC)
    with main.connect() as db:
        assert notices.phones_listen(db, now)
        assert not notices.phones_listen(db, now + timedelta(days=notices.SILENT_DAYS, minutes=1))
        notices.add(db, "jobs", "Titel", "Text", "jobs", now)
        assert notices.pull(db, 0, now)["items"]
        assert not notices.pull(db, 0, now + timedelta(days=notices.SHOW_DAYS, minutes=1))["items"]
        notices.add(db, "jobs", "Neu", "Text", "jobs", now + timedelta(days=notices.KEEP_DAYS + 1))
        assert [r["title"] for r in db.execute("SELECT title FROM notices")] == ["Neu"]
