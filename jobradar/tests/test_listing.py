"""Was in der Liste steht: Mindestpunkte, Dubletten und Lernanpassung."""
import time

import pytest
from app import main
from app.database import connect
from app.listing import update_visibility
from app.main import app
from app.scoring import evaluate_vacancy
from fastapi.testclient import TestClient

PROFILE = {
    "roles": ["Systemadministrator", "IT-Administrator", "Linux-Administrator", "IT-Infrastruktur"],
    "skills": ["Linux", "OpenShift", "VMware", "Ansible"],
    "public_service_minimum": "EG 11",
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBRADAR_DB_PATH", str(tmp_path / "jobradar.sqlite3"))
    monkeypatch.setenv("JOBRADAR_OPTIONS_PATH", str(tmp_path / "options.json"))
    with TestClient(app) as test_client:
        test_client.put("/api/profile", json={"data": PROFILE})
        test_client.put("/api/sources/arbeitsagentur", json={
            "name": "Arbeitsagentur", "source_type": "api", "enabled": True, "queries": [], "config": {"min_score": 50},
        })
        yield test_client


def vacancy(number, title="Systemadministrator (m/w/d)", company="Beispiel GmbH", location="Musterstadt", description="Linux und VMware"):
    return {
        "id": f"arbeitsagentur:{number}", "title": title, "company": company, "location": location,
        "url": f"https://example.invalid/{number}", "source": "Arbeitsagentur", "description": description, "raw": {},
    }


def search(client, monkeypatch, *vacancies):
    monkeypatch.setattr(main, "search_arbeitsagentur", lambda **kwargs: list(vacancies))
    response = client.post("/api/search/run")
    assert response.status_code == 200
    return response.json()


def visible(client, **params):
    return [job["id"] for job in client.get("/api/jobs", params=params).json()["items"]]


def score(title, description=""):
    return evaluate_vacancy({"title": title, "description": description}, PROFILE, [])[0]


# ---------- Mindestpunkte und Lernanpassung ----------
def test_one_rejected_job_does_not_push_the_others_below_the_minimum(client, monkeypatch):
    text = "Betrieb der Server, Pflege der Dokumentation, Betreuung der Kunden, gutes Team und Urlaub mit Linux"
    search(client, monkeypatch, vacancy(1, description=text), vacancy(2, title="IT-Administrator", description=text))
    before = client.get("/api/jobs/arbeitsagentur:2").json()["score"]

    client.patch("/api/jobs/arbeitsagentur:1", json={"status": "verworfen"})

    assert client.get("/api/jobs/arbeitsagentur:2").json()["score"] == before
    assert "arbeitsagentur:2" in visible(client)


def test_word_from_two_rejected_titles_lowers_similar_jobs(client, monkeypatch):
    search(client, monkeypatch, *(
        vacancy(number, title=f"Systemadministrator Kassensysteme {place}", company=f"Firma {number}")
        for number, place in enumerate(["Nord", "Mitte", "West"])
    ))
    before = client.get("/api/jobs/arbeitsagentur:2").json()["score"]
    client.patch("/api/jobs/arbeitsagentur:0", json={"status": "verworfen"})
    client.patch("/api/jobs/arbeitsagentur:1", json={"status": "verworfen"})
    # „Systemadministrator“ steht auch in beiden Titeln, ist aber eine Zielposition.
    assert client.get("/api/jobs/arbeitsagentur:2").json()["score"] == before - 3


def test_jobs_below_the_minimum_are_hidden_but_kept(client, monkeypatch):
    search(client, monkeypatch, vacancy(1), vacancy(2, title="IT-Administrator", description=""))
    assert len(visible(client)) == 2

    source = client.get("/api/sources").json()["items"][0]
    client.put("/api/sources/arbeitsagentur", json={**source, "config": {"min_score": 55}})

    assert visible(client) == ["arbeitsagentur:1"]
    assert visible(client, hidden=True) == ["arbeitsagentur:2"]
    overview = client.get("/api/overview").json()
    assert (overview["jobs_total"], overview["jobs_hidden"]) == (1, 1)

    client.patch("/api/jobs/arbeitsagentur:2", json={"status": "gemerkt"})
    assert "arbeitsagentur:2" in visible(client)


def test_stored_jobs_are_scored_again_at_startup(client, monkeypatch, tmp_path):
    search(client, monkeypatch, vacancy(1))
    expected = client.get("/api/jobs/arbeitsagentur:1").json()["score"]
    with connect() as db:
        db.execute("UPDATE jobs SET score = 12, base_score = 27")
    main.refresh_stored_jobs()
    job = client.get("/api/jobs/arbeitsagentur:1").json()
    assert (job["score"], job["base_score"]) == (expected, expected)


def test_jobs_added_by_hand_keep_their_score(client):
    created = client.post("/api/jobs", json={"title": "Koch", "company": "Kantine", "score": 44}).json()
    main.refresh_stored_jobs()
    assert client.get(f"/api/jobs/{created['id']}").json()["score"] == 44
    assert visible(client) == [created["id"]]


# ---------- Dubletten ----------
def test_same_posting_with_a_new_reference_number_is_merged(client, monkeypatch):
    first = search(client, monkeypatch, vacancy(1, title="IT-Administrator (m/w/d) - Musterstadt"))
    second = search(client, monkeypatch, vacancy(2, title="IT Administrator (w|m|d)", company="Beispiel GmbH & Co. KG"))

    assert first["run"]["jobs_new"] == 1
    assert second["run"]["jobs_new"] == 0 and second["new_jobs"] == []
    items = client.get("/api/jobs").json()["items"]
    # Sichtbar ist die zuletzt gesehene Anzeige.
    assert [(job["id"], job["duplicate_count"]) for job in items] == [("arbeitsagentur:2", 1)]
    detail = client.get("/api/jobs/arbeitsagentur:2").json()
    assert [job["id"] for job in detail["duplicates"]] == ["arbeitsagentur:1"]


def test_repeated_posting_of_a_rejected_job_stays_away(client, monkeypatch):
    search(client, monkeypatch, vacancy(1))
    client.patch("/api/jobs/arbeitsagentur:1", json={"status": "verworfen"})
    result = search(client, monkeypatch, vacancy(2))
    assert result["new_jobs"] == []
    assert visible(client, status="neu") == []

    client.patch("/api/jobs/arbeitsagentur:1", json={"status": "neu"})
    assert len(visible(client, status="neu")) == 1


def test_other_place_or_other_employer_is_another_job(client, monkeypatch):
    search(
        client, monkeypatch,
        vacancy(1), vacancy(2, location="Beispielhausen"), vacancy(3, company="Andere AG"),
    )
    assert len(visible(client)) == 3


def test_umbrella_employer_with_shortened_title_is_the_same_job(client, monkeypatch):
    title = "Systemadministrator (m/w/d) im Sachgebiet Rechenzentrum bei dem Landesamt"
    search(
        client, monkeypatch,
        vacancy(1, title=title + " für Beispiele", company="Landesamt für Beispiele"),
        vacancy(2, title=title + "..", company="Land Nordrhein-Westfalen"),
        # Kurze Titel sind zu allgemein, um sie über Arbeitgeber hinweg zu vergleichen.
        vacancy(3, company="Landesamt für Beispiele"), vacancy(4, company="Land Nordrhein-Westfalen"),
    )
    assert len(visible(client)) == 3


def test_weak_repeat_does_not_hide_a_good_posting(client, monkeypatch):
    search(client, monkeypatch, vacancy(1))
    with connect() as db:
        db.execute(
            """INSERT INTO jobs (id,title,company,location,score,base_score,first_seen_at,last_seen_at,created_at,updated_at)
            VALUES ('arbeitsagentur:2','Systemadministrator','Beispiel GmbH','Musterstadt',10,10,'2999','2999','2999','2999')"""
        )
        update_visibility(db)
    assert visible(client) == ["arbeitsagentur:1"]


def test_many_jobs_are_sorted_out_quickly(client):
    with connect() as db:
        db.executemany(
            """INSERT INTO jobs (id,title,company,location,score,base_score,first_seen_at,last_seen_at,created_at,updated_at)
            VALUES (?,?,?,'Musterstadt',60,60,'2026','2026','2026','2026')""",
            [(f"arbeitsagentur:{n}", f"Systemadministrator {n}", f"Firma {n}") for n in range(3000)],
        )
        start = time.monotonic()
        counts = update_visibility(db)
    assert counts == {"punkte": 0, "dublette": 0, "offline": 0}
    assert time.monotonic() - start < 5


# ---------- Bewertung ----------
def test_title_counts_more_than_a_mention_in_the_description():
    assert score("Linux Administrator") == score("Linux-Administrator")
    assert score("OpenShift Administrator (m/w/d)") >= 60
    assert score("Kanzleimanager (m/w/d)", "Zusammenarbeit mit unserer IT-Infrastruktur") < 50
    assert score("Systemadministrator") >= 50
    assert score("System Administrator") == score("Systemadministrator")


def test_term_of_several_words_starts_at_a_word():
    # „mit Administrator“ enthält „it administrator“, ist aber keine Zielposition.
    assert score("Assistenz mit Administrator") < score("Assistenz, IT-Administrator")


@pytest.mark.parametrize(("text", "points"), [
    ("EG 9a TV-L", -30), ("EG 10 TVöD", -15), ("E 11 TV-L", 8), ("Entgeltgruppe 12", 8),
    ("EG 9b bis EG 11 TVöD", 8), ("EG 9-11 TVöD", 8), ("Halle E 4, 2. Etage", 0), ("nach Vereinbarung", 0),
])
def test_pay_grade_below_the_target_costs_points(text, points):
    assert score("Systemadministrator", text) - score("Systemadministrator") == points


def test_pay_grade_in_the_title_wins():
    assert score("Systemadministrator, EG 9a", "Leitung in EG 13") < score("Systemadministrator", "Leitung in EG 13")
