"""Bewerbungsfrist: lesen, speichern, nachtragen und ausgeben."""
import json

import pytest
from app import main
from app.database import connect, initialize_database
from app.sources.karriere_nrw import deadline
from test_search_run import add_source, client_for, vacancy


@pytest.fixture
def client(tmp_path, monkeypatch):
    client = client_for(tmp_path, monkeypatch)
    add_source(client)
    yield client
    client.__exit__(None, None, None)


def search(client, monkeypatch, *vacancies):
    monkeypatch.setitem(main.SOURCE_ADAPTERS, "arbeitsagentur", lambda source, profile, known: list(vacancies))
    assert client.post("/api/search/run").json()["run"]["status"] == "success"


@pytest.mark.parametrize(("values", "expected"), [
    (("2027-01-12",), "2027-01-12"),
    (("2027-01-12T23:59:00+01:00",), "2027-01-12"),
    (("2027-01-12 23:59",), "2027-01-12"),
    (("12.01.2027",), "2027-01-12"),
    (("1.2.2027",), "2027-02-01"),
    ((None, "2027-01-12"), "2027-01-12"),
    (("laufend", "2027-01-12"), "2027-01-12"),
    (("2027-02-30",), None),
    (("2027-01-123",), None),
    (("laufend",), None),
    ((20270112,), None),
    (("", None), None),
])
def test_only_real_dates_count(values, expected):
    assert deadline(*values) == expected


def test_search_run_stores_the_deadline(client, monkeypatch):
    search(client, monkeypatch, vacancy(1, application_deadline="2027-01-12"))
    assert client.get("/api/jobs/arbeitsagentur:ref-1").json()["application_deadline"] == "2027-01-12"
    for compact in ("true", "false"):
        items = client.get(f"/api/jobs?compact={compact}").json()["items"]
        assert [job["application_deadline"] for job in items] == ["2027-01-12"]

    # Eine verlängerte Frist ersetzt die alte, eine fehlende löscht sie nicht.
    search(client, monkeypatch, vacancy(1, application_deadline="2027-01-31"))
    assert client.get("/api/jobs/arbeitsagentur:ref-1").json()["application_deadline"] == "2027-01-31"
    search(client, monkeypatch, vacancy(1))
    assert client.get("/api/jobs/arbeitsagentur:ref-1").json()["application_deadline"] == "2027-01-31"


def test_same_advert_under_another_id_receives_the_deadline(client, monkeypatch):
    url = "https://example.invalid/stelle"
    created = client.post("/api/jobs", json={"title": "Admin", "url": url, "score": 60}).json()
    client.patch(f"/api/jobs/{created['id']}", json={"status": "gemerkt", "notes": "Notiz"})
    search(client, monkeypatch, vacancy(1, url=url, application_deadline="2027-01-12"))
    job = client.get(f"/api/jobs/{created['id']}").json()
    assert job["application_deadline"] == "2027-01-12"
    assert (job["status"], job["notes"], job["score"]) == ("gemerkt", "Notiz", 60)


def test_each_duplicate_keeps_its_own_deadline(client, monkeypatch):
    search(client, monkeypatch, vacancy(1, application_deadline="2027-01-12"))
    search(client, monkeypatch, vacancy(2))
    items = client.get("/api/jobs").json()["items"]
    assert [(job["id"], job["application_deadline"]) for job in items] == [("arbeitsagentur:ref-2", None)]
    detail = client.get("/api/jobs/arbeitsagentur:ref-2").json()
    assert [job["application_deadline"] for job in detail["duplicates"]] == ["2027-01-12"]


def test_deadline_can_be_given_by_hand(client):
    created = client.post("/api/jobs", json={"title": "Admin", "application_deadline": "2027-01-12"})
    assert created.status_code == 201 and created.json()["application_deadline"] == "2027-01-12"
    assert client.post("/api/jobs", json={"title": "Admin"}).json()["application_deadline"] is None
    assert client.post("/api/jobs", json={"title": "Admin", "application_deadline": "bald"}).status_code == 422


def test_upgrade_fills_in_deadlines_from_stored_data(tmp_path, monkeypatch):
    path = str(tmp_path / "alt.sqlite3")
    monkeypatch.setenv("JOBRADAR_BACKUP_DIR", str(tmp_path / "backups"))
    initialize_database(path)
    stored = {
        "karriere-nrw:gut": json.dumps({"bewerbungsfrist": "2027-01-12"}),
        "karriere-nrw:ohne": json.dumps({"uuid": "ohne"}),
        "karriere-nrw:unlesbar": json.dumps({"bewerbungsfrist": "laufend"}),
        "karriere-nrw:kaputt": "{",
        "karriere-nrw:liste": "[]",
        "karriere-nrw:leer": None,
        "arbeitsagentur:ref-1": json.dumps({"bewerbungsfrist": "2027-01-12"}),
    }
    with connect(path) as db:
        db.execute("ALTER TABLE jobs DROP COLUMN application_deadline")
        db.execute("UPDATE schema_meta SET value = '8' WHERE key = 'schema_version'")
        for job_id, raw in stored.items():
            db.execute(
                """INSERT INTO jobs (id, title, first_seen_at, last_seen_at, created_at, updated_at, raw_json)
                VALUES (?, 'Admin', '', '', '', '', ?)""",
                (job_id, raw),
            )

    def deadlines():
        with connect(path) as db:
            rows = db.execute("SELECT id, application_deadline FROM jobs WHERE application_deadline IS NOT NULL")
            return {row["id"]: row["application_deadline"] for row in rows}

    initialize_database(path)
    assert deadlines() == {"karriere-nrw:gut": "2027-01-12"}
    # Nur einmal: Ein weiterer Start fasst die Fristen nicht mehr an.
    with connect(path) as db:
        db.execute("UPDATE jobs SET application_deadline = NULL")
    initialize_database(path)
    assert deadlines() == {}
