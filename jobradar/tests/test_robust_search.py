"""Suchläufe mit Teilfehlern, Folgeseiten, nachgeholten Beschreibungen und Neustart."""
import pytest
from app.sources import arbeitsagentur, karriere_nrw
from app.sources.arbeitsagentur import ArbeitsagenturError, HttpStatusError
from test_search_run import add_source, client_for

PROFILE = {"location": "Krefeld", "radius_km": 50, "roles": ["Systemadministrator"], "skills": ["VMware", "Linux"]}


@pytest.fixture(autouse=True)
def no_pause(monkeypatch):
    monkeypatch.setattr(arbeitsagentur.time, "sleep", lambda seconds: None)


@pytest.fixture
def client(tmp_path, monkeypatch):
    client = client_for(tmp_path, monkeypatch)
    client.put("/api/profile", json={"data": PROFILE})
    yield client
    client.__exit__(None, None, None)


class FakeAgentur:
    """Stellenbörse mit ``hits`` Treffern; ``detail`` und ``search`` liefern oder werfen."""

    def __init__(self, monkeypatch, hits=1, detail=None, search=None):
        self.hits, self.detail, self.search = hits, detail or (lambda: {}), search or (lambda params: None)
        self.detail_calls, self.pages = 0, []
        monkeypatch.setattr(arbeitsagentur, "_get_json", self)

    def __call__(self, path, params=None, timeout=30):
        if params is None:
            self.detail_calls += 1
            return self.detail()
        self.pages.append(params["page"])
        answer = self.search(params)
        if answer is not None:
            return answer
        start = (params["page"] - 1) * params["size"]
        numbers = range(start, min(self.hits, start + params["size"]))
        return {
            "stellenangebote": [{"refnr": f"r{n}", "titel": "Systemadministrator"} for n in numbers],
            "maxErgebnisse": self.hits,
        }


def failing(error):
    def fail(*_):
        raise error
    return fail


def test_missing_description_is_fetched_again_in_the_next_run(client, monkeypatch):
    add_source(client)
    agentur = FakeAgentur(monkeypatch, detail=failing(HttpStatusError(429, "/details")))
    first = client.post("/api/search/run").json()
    assert first["run"]["status"] == "partial" and "HTTP 429" in first["run"]["error_summary"]
    score = client.get("/api/jobs/arbeitsagentur:r0").json()["score"]

    agentur.detail = lambda: {
        "stellenangebotsBeschreibung": "Linux und VMware",
        "verguetungsangabe": "JAHRESGEHALT", "festgehalt": 70000,
    }
    second = client.post("/api/search/run").json()
    assert second["run"]["status"] == "success" and second["run"]["jobs_new"] == 0
    job = client.get("/api/jobs/arbeitsagentur:r0").json()
    assert job["description"] == "Linux und VMware" and job["score"] > score
    assert job["salary_min"] == 70000

    client.post("/api/search/run")
    assert agentur.detail_calls == 2


def test_details_without_description_are_not_fetched_every_day(client, monkeypatch):
    add_source(client)
    agentur = FakeAgentur(monkeypatch, detail=failing(HttpStatusError(429, "/details")))
    client.post("/api/search/run")
    agentur.detail = dict
    client.post("/api/search/run")
    client.post("/api/search/run")
    assert agentur.detail_calls == 2


def test_rate_limit_stops_further_detail_requests(monkeypatch):
    agentur = FakeAgentur(monkeypatch, hits=10, detail=failing(HttpStatusError(429, "/details")))
    result = arbeitsagentur.search_vacancies(["Admin"], "Krefeld", 50)
    assert len(result) == 10 and agentur.detail_calls == 1 and len(result.warnings) == 1


def test_failed_term_is_reported_and_the_others_stay(monkeypatch):
    def search(params):
        if params["was"] == "Kaputt":
            raise ArbeitsagenturError("Zeitüberschreitung")

    FakeAgentur(monkeypatch, search=search)
    result = arbeitsagentur.search_vacancies(["Admin", "Kaputt"], "Krefeld", 50)
    assert len(result) == 1 and result.warnings == ["Kaputt: Zeitüberschreitung"]


@pytest.mark.parametrize(("hits", "pages", "found"), [(50, [1], 50), (70, [1, 2], 70), (400, [1, 2, 3], 150)])
def test_reads_further_pages_up_to_the_limit(monkeypatch, hits, pages, found):
    agentur = FakeAgentur(monkeypatch, hits=hits)
    result = arbeitsagentur.search_vacancies(["Admin"], "Krefeld", 50, max_details=0)
    assert agentur.pages == pages and len(result) == found and result.warnings == []


def test_empty_second_page_is_a_warning_and_keeps_the_first(monkeypatch):
    agentur = FakeAgentur(
        monkeypatch, hits=70, search=lambda params: {"maxErgebnisse": 70} if params["page"] == 2 else None
    )
    result = arbeitsagentur.search_vacancies(["Admin"], "Krefeld", 50, max_details=0)
    assert agentur.pages == [1, 2] and len(result) == 50
    assert result.warnings[0].startswith("Admin (Seite 2)")


def fake_nrw(monkeypatch, broken):
    def get_json(url, timeout=20):
        if any(part in url for part in broken):
            raise RuntimeError("HTTP 404")
        if "/suche" in url:
            return {"count": 2, "pages": 1, "items": [{"uuid": "eins"}, {"uuid": "zwei"}]}
        return {"titel_der_stelle": "Administrator"}

    monkeypatch.setattr(karriere_nrw, "_get_json", get_json)


def test_karriere_nrw_survives_single_failures(monkeypatch):
    fake_nrw(monkeypatch, ["/eins", "text=Kaputt"])
    result = karriere_nrw.search_vacancies(["Admin", "Kaputt"])
    assert [job["id"] for job in result] == ["karriere-nrw:zwei"] and len(result.warnings) == 2


@pytest.mark.parametrize("broken", [["/suche"], ["/stellenausschreibungen"]])
def test_karriere_nrw_fails_when_nothing_works(monkeypatch, broken):
    fake_nrw(monkeypatch, broken)
    with pytest.raises(RuntimeError):
        karriere_nrw.search_vacancies(["Admin"])


def test_interrupted_run_is_closed_at_start(tmp_path, monkeypatch):
    client = client_for(tmp_path, monkeypatch)
    client.post("/api/runs", json={})
    client.__exit__(None, None, None)
    client = client_for(tmp_path, monkeypatch)
    try:
        run = client.get("/api/overview").json()["latest_run"]
        assert run["status"] == "failed" and run["finished_at"] and "Neustart" in run["error_summary"]
    finally:
        client.__exit__(None, None, None)


def test_null_fields_are_left_unchanged(client):
    job = client.post("/api/jobs", json={"title": "Stelle", "score": 60}).json()
    changed = client.patch(f"/api/jobs/{job['id']}", json={"status": None, "score": None, "notes": "Notiz"})
    assert changed.status_code == 200
    assert (changed.json()["status"], changed.json()["score"], changed.json()["notes"]) == ("neu", 60, "Notiz")
    assert client.patch(f"/api/jobs/{job['id']}", json={"status": None}).status_code == 400
