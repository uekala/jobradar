import pytest
from app.sources.karriere_nrw import _plain_text, search_vacancies


def test_plain_text_removes_html_markup():
    assert _plain_text("<p>Linux <strong>Administrator</strong></p><p>NRW</p>") == "Linux Administrator NRW"


def test_search_fetches_details_and_normalizes_vacancy(monkeypatch):
    responses = iter([
        {"count": 1, "pages": 1, "items": [{
            "uuid": "vacancy-123",
            "title": "IT-Administrator",
            "authority": "Land NRW",
            "location": "Düsseldorf",
        }]},
        {
            "uuid": "vacancy-123",
            "titel_der_stelle": "IT-Administrator",
            "ausschreibende_behoerde": "Land NRW",
            "ort": "Düsseldorf",
            "stellenbeschreibung": "<p>Linux und VMware</p>",
            "ergaenzende_inhalte": "<p>TV-L</p>",
            "erscheinungsdatum": "2026-11-01",
            "bewerbungsfrist": "2026-12-01",
            "url": "https://www.karriere.nrw/stellenangebot",
        },
    ])
    requested = []

    def fake_get_json(url, timeout=20):
        requested.append(url)
        return next(responses)

    monkeypatch.setattr("app.sources.karriere_nrw._get_json", fake_get_json)
    vacancies = search_vacancies(["IT-Administrator"], location="Krefeld", radius_km=50)

    assert len(vacancies) == 1
    vacancy = vacancies[0]
    assert vacancy["id"] == "karriere-nrw:vacancy-123"
    assert vacancy["title"] == "IT-Administrator"
    assert vacancy["company"] == "Land NRW"
    assert vacancy["description"] == "Linux und VMware\n\nTV-L"
    assert vacancy["published_at"] == "2026-11-01"
    assert vacancy["application_deadline"] == "2026-12-01"
    assert len(requested) == 2
    assert "location=Krefeld" in requested[0]
    assert "distance=50" in requested[0]
    assert "careerfield=3" in requested[0]


def hit(number):
    return {"uuid": f"v{number}", "title": f"Titel {number}", "authority": "Amt", "location": "Essen",
            "published": "2026-12-01", "deadline": "2027-01-12"}


def fake_api(monkeypatch, pages):
    """Liefert die Suchseiten der Reihe nach; Einzelabrufe antworten ohne Angaben."""
    searches, details = [], []

    def get_json(url, timeout=20):
        if "/suche?" not in url:
            details.append(url)
            return {}
        searches.append(url)
        answer = pages[len(searches) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr("app.sources.karriere_nrw._get_json", get_json)
    return searches, details


def test_search_reads_all_pages_and_falls_back_to_the_hit(monkeypatch):
    searches, _ = fake_api(monkeypatch, [
        {"count": 3, "pages": 2, "items": [hit(1), hit(2)]},
        {"count": 3, "pages": 2, "items": [hit(3)]},
    ])
    vacancies = search_vacancies(["Linux"])
    assert [v["title"] for v in vacancies] == ["Titel 1", "Titel 2", "Titel 3"]
    assert (vacancies[0]["company"], vacancies[0]["location"]) == ("Amt", "Essen")
    assert (vacancies[0]["published_at"], vacancies[0]["application_deadline"]) == ("2026-12-01", "2027-01-12")
    assert ["page=1" in searches[0], "page=2" in searches[1], len(searches)] == [True, True, 2]


def test_search_stops_at_the_limit(monkeypatch):
    searches, details = fake_api(monkeypatch, [{"count": 90, "pages": 9, "items": [hit(n) for n in range(10)]}])
    assert len(search_vacancies(["Linux", "Windows"], limit=3)) == 3
    assert (len(searches), len(details)) == (1, 3)


def test_no_hits_are_no_error(monkeypatch):
    fake_api(monkeypatch, [{"count": 0, "pages": 1, "items": []}])
    vacancies = search_vacancies(["Linux"])
    assert vacancies == [] and vacancies.warnings == []


@pytest.mark.parametrize("answer", [
    {"results_count": 1, "results": [hit(1)]},
    {"count": 5, "pages": 1, "items": []},
    {"count": 1, "pages": 1, "items": [{"id": "ohne uuid"}]},
])
def test_changed_answers_are_errors(monkeypatch, answer):
    fake_api(monkeypatch, [answer])
    with pytest.raises(RuntimeError):
        search_vacancies(["Linux"])


def test_a_failing_page_keeps_the_hits_before_it(monkeypatch):
    fake_api(monkeypatch, [{"count": 20, "pages": 2, "items": [hit(1)]}, RuntimeError("HTTP 500")])
    vacancies = search_vacancies(["Linux"])
    assert [v["id"] for v in vacancies] == ["karriere-nrw:v1"]
    assert vacancies.warnings == ["Linux: HTTP 500"]


def test_search_run_persists_vacancies_and_updates_existing_without_resetting_status(tmp_path, monkeypatch):
    from app.main import app
    from fastapi.testclient import TestClient

    db_file = tmp_path / "search.sqlite3"
    monkeypatch.setenv("JOBRADAR_DB_PATH", str(db_file))
    client = TestClient(app)
    vacancy = {
        "id": "karriere-nrw:abc-123",
        "title": "Linux Systemadministrator",
        "company": "Land NRW",
        "location": "Düsseldorf",
        "url": "https://example.org/job",
        "source": "Karriere.NRW",
        "description": "Linux VMware",
        "published_at": "2026-11-01",
        "raw": {"uuid": "abc-123"},
    }
    monkeypatch.setattr("app.main.search_vacancies", lambda **kwargs: [vacancy])
    with client:
        client.put("/api/profile", json={"data": {"location": "Krefeld", "radius_km": 50, "roles": ["Linux Admin"]}})
        client.put("/api/sources/karriere-nrw", json={
            "name": "Karriere.NRW",
            "source_type": "api",
            "enabled": True,
            "queries": ["Linux Admin"],
            "config": {},
        })

        first = client.post("/api/search/run")
        assert first.status_code == 200
        assert first.json()["run"]["status"] == "success"
        assert first.json()["run"]["jobs_found"] == 1
        assert first.json()["run"]["jobs_new"] == 1
        job = client.get("/api/jobs/karriere-nrw:abc-123").json()
        assert job["title"] == "Linux Systemadministrator"
        assert job["score"] == 40
        assert job["base_score"] == 40

        client.patch("/api/jobs/karriere-nrw:abc-123", json={"status": "gemerkt", "notes": "Interessant"})
        second = client.post("/api/search/run")
        assert second.status_code == 200
        assert second.json()["run"]["jobs_new"] == 0
        updated = client.get("/api/jobs/karriere-nrw:abc-123").json()
        assert updated["status"] == "gemerkt"
        assert updated["notes"] == "Interessant"
