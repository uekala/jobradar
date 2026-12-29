"""Abgelaufene Anzeigen der Arbeitsagentur erkennen und ausblenden."""
import base64
from datetime import UTC, datetime, timedelta

import pytest
from app import main
from app.database import connect
from app.offline import MAX_CHECKS, reference_number
from app.sources import arbeitsagentur
from app.sources.arbeitsagentur import ArbeitsagenturError, HttpStatusError
from test_search_run import add_source, client_for, vacancy

PAGE = "https://www.arbeitsagentur.de/jobsuche/jobdetail/"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(arbeitsagentur.time, "sleep", lambda seconds: None)
    client = client_for(tmp_path, monkeypatch)
    add_source(client)
    yield client
    client.__exit__(None, None, None)


class Agentur:
    """Treffer des nächsten Laufs und was jede Anzeige einzeln antwortet (sonst Daten)."""

    def __init__(self, monkeypatch):
        self.hits, self.answers, self.asked, self.paths = [], {}, [], []
        monkeypatch.setitem(main.SOURCE_ADAPTERS, "arbeitsagentur", lambda source, profile, known: self.hits)
        monkeypatch.setattr(arbeitsagentur, "_get_json", self)

    def __call__(self, path, params=None, timeout=30):
        self.paths.append(path)
        number = base64.b64decode(path.rsplit("/", 1)[1]).decode()
        self.asked.append(number)
        answer = self.answers.get(number, {"stellenangebotsTitel": "Admin"})
        if isinstance(answer, int):
            raise HttpStatusError(answer, path)
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def agentur(monkeypatch):
    return Agentur(monkeypatch)


def distinct(number):
    return vacancy(number, company=f"Firma {number}")


def run(client):
    result = client.post("/api/search/run").json()["run"]
    assert result["status"] == "success" and result["error_summary"] is None
    return result


def store(client, agentur, *vacancies):
    agentur.hits = list(vacancies)
    run(client)
    agentur.asked.clear()
    agentur.paths.clear()


def job(client, number):
    return client.get(f"/api/jobs/arbeitsagentur:ref-{number}").json()


def test_offline_posting_is_hidden_and_kept(client, agentur):
    store(client, agentur, distinct(1), distinct(2), distinct(3))
    agentur.hits, agentur.answers = [distinct(3)], {"ref-1": 404}
    run(client)
    # Zuerst die Kontrolle aus den Treffern, dann die nicht mehr gesehenen; nur der v4-Pfad.
    assert agentur.asked == ["ref-3", "ref-1", "ref-2"]
    assert all(path.startswith("/pc/v4/jobdetails/") for path in agentur.paths)
    assert job(client, 1)["hidden"] == "offline" and job(client, 1)["offline_at"]
    assert job(client, 2)["hidden"] is None and job(client, 2)["checked_at"]
    listed = client.get("/api/jobs?compact=true").json()["items"]
    assert {item["id"] for item in listed} == {"arbeitsagentur:ref-2", "arbeitsagentur:ref-3"}
    hidden = client.get("/api/jobs?compact=true&hidden=true").json()["items"]
    assert [item["hidden"] for item in hidden] == ["offline"] and hidden[0]["offline_at"]


def test_nothing_changes_when_no_posting_answers_with_data(client, agentur):
    store(client, agentur, distinct(1), distinct(2))
    agentur.hits, agentur.answers = [distinct(2)], {"ref-1": 404, "ref-2": 404}
    run(client)
    assert job(client, 1)["hidden"] is None
    assert job(client, 1)["offline_at"] is None and job(client, 1)["checked_at"] is None


def test_rate_limit_stops_and_keeps_what_is_known(client, agentur):
    store(client, agentur, *map(distinct, range(1, 6)))
    agentur.hits, agentur.answers = [distinct(5)], {"ref-1": 404, "ref-2": 429}
    run(client)
    assert agentur.asked == ["ref-5", "ref-1", "ref-2"]
    assert job(client, 1)["hidden"] == "offline" and job(client, 2)["checked_at"] is None


def test_three_errors_in_a_row_stop_and_do_not_block_the_next_run(client, agentur):
    store(client, agentur, *map(distinct, range(1, 6)))
    agentur.hits = [distinct(5)]
    agentur.answers = {"ref-1": 500, "ref-2": ArbeitsagenturError("Zeit"), "ref-3": {}, "ref-4": 404}
    run(client)
    assert agentur.asked == ["ref-5", "ref-1", "ref-2", "ref-3"]
    assert job(client, 1)["hidden"] is None
    agentur.asked.clear()
    run(client)
    assert agentur.asked[1] == "ref-4" and job(client, 4)["hidden"] == "offline"


def test_crash_in_the_check_does_not_change_the_run(client, agentur, monkeypatch):
    def broken(*_):
        raise RuntimeError("kaputt")

    monkeypatch.setattr(main, "check_offline", broken)
    store(client, agentur, distinct(1))


def test_saved_job_stays_visible_and_decided_ones_are_not_checked(client, agentur):
    store(client, agentur, *map(distinct, range(1, 5)))
    for number, status in ((1, "gemerkt"), (2, "beworben"), (3, "verworfen")):
        client.patch(f"/api/jobs/arbeitsagentur:ref-{number}", json={"status": status, "notes": "Notiz"})
    agentur.hits, agentur.answers = [distinct(4)], {"ref-1": 404}
    run(client)
    assert agentur.asked == ["ref-4", "ref-1"]
    saved = job(client, 1)
    assert saved["hidden"] is None and saved["offline_at"] and saved["notes"] == "Notiz"


@pytest.mark.parametrize("seen_again", [True, False])
def test_posting_returns_when_online_again(client, agentur, seen_again):
    store(client, agentur, distinct(1), distinct(2))
    agentur.hits, agentur.answers = [distinct(2)], {"ref-1": 404}
    run(client)
    if seen_again:
        agentur.hits = [distinct(1), distinct(2)]
    else:
        agentur.answers = {}
    run(client)
    assert job(client, 1)["hidden"] is None and job(client, 1)["offline_at"] is None


def test_seen_again_through_the_address_of_another_entry(client, agentur):
    entry = client.post("/api/jobs", json={"title": "Netzwerkadmin", "company": "Muster", "url": f"{PAGE}ref-1?x=1"}).json()
    store(client, agentur, distinct(2))
    agentur.answers = {"ref-1": 404}
    run(client)
    path = f"/api/jobs/{entry['id']}"
    assert client.get(path).json()["hidden"] == "offline"
    agentur.hits = [vacancy(1, url=f"{PAGE}ref-1?x=1")]
    run(client)
    assert client.get(path).json()["offline_at"] is None


def test_online_posting_represents_the_group(client, agentur):
    store(client, agentur, vacancy(1), distinct(9))
    store(client, agentur, vacancy(2), distinct(9))
    assert job(client, 1)["duplicate_of"] == "arbeitsagentur:ref-2"
    agentur.hits, agentur.answers = [distinct(9)], {"ref-2": 404}
    run(client)
    assert job(client, 1)["hidden"] is None
    assert job(client, 2)["hidden"] == "offline" and job(client, 2)["duplicate_of"] == "arbeitsagentur:ref-1"
    assert job(client, 1)["duplicates"][0]["offline_at"]


def test_first_finding_stays_and_rechecks_end_after_two_weeks(client, agentur):
    store(client, agentur, distinct(1), distinct(2))
    agentur.hits, agentur.answers = [distinct(2)], {"ref-1": 404}
    run(client)
    earlier = (datetime.now(UTC) - timedelta(days=13)).isoformat()
    with connect() as db:
        db.execute("UPDATE jobs SET offline_at = ? WHERE offline_at IS NOT NULL", (earlier,))
    run(client)
    assert job(client, 1)["offline_at"] == earlier
    with connect() as db:
        db.execute("UPDATE jobs SET offline_at = ? WHERE offline_at IS NOT NULL",
                   ((datetime.now(UTC) - timedelta(days=15)).isoformat(),))
    agentur.asked.clear()
    run(client)
    assert agentur.asked == [] and job(client, 1)["hidden"] == "offline"


def test_checks_are_limited_and_rotate(client, agentur):
    store(client, agentur, *map(distinct, range(MAX_CHECKS + 6)))
    agentur.hits = [distinct(0)]
    run(client)
    assert len(agentur.asked) == MAX_CHECKS + 1
    first = set(agentur.asked)
    agentur.asked.clear()
    run(client)
    assert len(first | set(agentur.asked)) == MAX_CHECKS + 6


def test_no_check_without_the_source(client, agentur):
    store(client, agentur, distinct(1))
    client.put("/api/sources/arbeitsagentur", json={
        "name": "Arbeitsagentur", "source_type": "api", "enabled": False, "queries": [], "config": {},
    })
    client.post("/api/search/run")
    assert agentur.asked == []


@pytest.mark.parametrize(("url", "number"), [
    (f"{PAGE}10000-1200000000-S", "10000-1200000000-S"),
    (f"{PAGE}10000-1200000000-S/?utm=1#top", "10000-1200000000-S"),
    (f"{PAGE}12265-a_b%2DS", "12265-a_b-S"),
    (f"{PAGE}12345-123456/7_8901AB-S", "12345-123456/7_8901AB-S"),
    (f"{PAGE}zwei teile", None), (PAGE, None), ("https://example.org/jobdetail/1", None), (None, None),
])
def test_reference_number(url, number):
    assert reference_number(url) == number
