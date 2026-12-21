"""Adzuna: Anfrage, Umwandlung der Treffer und Umgang mit Fehlern."""
from __future__ import annotations

import io
import json
from urllib.error import HTTPError, URLError

import pytest
from app.sources import adzuna
from app.sources.adzuna import (
    AdzunaAccessError,
    AdzunaError,
    parse_results,
    search_params,
    search_vacancies,
)


def _row(number: int, title: str = "IT-Administrator (m/w/d)", **extra) -> dict:
    return {
        "id": str(number), "title": title, "description": "Betrieb von <strong>VMware</strong> &amp; Linux …",
        "redirect_url": f"https://www.adzuna.de/land/ad/{number}", "created": "2026-12-14T08:00:00Z",
        "company": {"display_name": "Muster GmbH"}, "location": {"display_name": "Krefeld, Nordrhein-Westfalen"},
        "salary_min": 70000, "salary_max": 80000, "salary_is_predicted": "0", "contract_time": "full_time", **extra,
    }


def _search(fetch, terms=("a", "b"), **extra):
    return search_vacancies(list(terms), "id", "geheim", fetch=fetch, sleep=lambda _: None, **extra)


def test_results_become_vacancies():
    (vacancy,) = parse_results({"results": [_row(1)]})
    assert vacancy["id"] == "adzuna:1" and vacancy["source"] == "Adzuna"
    assert vacancy["description"] == "Betrieb von VMware & Linux …"
    assert (vacancy["company"], vacancy["location"]) == ("Muster GmbH", "Krefeld, Nordrhein-Westfalen")
    assert (vacancy["salary_min"], vacancy["salary_max"]) == (70000, 80000)
    assert vacancy["published_at"] == "2026-12-14"


def test_estimated_salary_and_broken_rows_are_ignored():
    rows = [_row(1, salary_is_predicted="1"), _row(2, redirect_url="javascript:alert(1)"), _row(3, title=""), "x",
            _row(4, company=None, location=None, salary_min=None, salary_max="viel")]
    first, last = parse_results({"results": rows})
    assert (first["salary_min"], first["salary_max"]) == (None, None)
    assert (last["id"], last["company"], last["location"], last["salary_max"]) == ("adzuna:4", None, None, None)


def test_search_params():
    params = search_params("VMware", "Krefeld", 50, 7)
    assert (params["what"], params["where"], params["distance"], params["max_days_old"]) == ("VMware", "Krefeld", "50", "7")
    assert "distance" not in search_params("VMware", None, 50, 7)


def test_search_merges_terms_and_pauses():
    pauses, terms = [], []

    def fetch(params, app_id, app_key):
        terms.append(params["what"])
        return {"results": [_row(1), _row(2 if params["what"] == "a" else 3)]}

    found = search_vacancies(["a", " ", "b"], "id", "geheim", fetch=fetch, sleep=pauses.append)
    assert [v["id"] for v in found] == ["adzuna:1", "adzuna:2", "adzuna:3"]
    assert terms == ["a", "b"] and pauses == [2.5] and found.warnings == []


def test_one_failing_term_is_a_warning():
    def fetch(params, *_):
        if params["what"] == "a":
            raise AdzunaError("HTTP 500")
        return {"results": [_row(1)]}

    found = _search(fetch)
    assert len(found) == 1 and found.warnings == ["a: HTTP 500"]


def test_rejected_access_stops_at_once():
    calls = []

    def fetch(params, *_):
        calls.append(params)
        raise AdzunaAccessError("App-ID oder App-Key abgelehnt")

    with pytest.raises(AdzunaAccessError):
        _search(fetch)
    assert len(calls) == 1


def test_used_up_quota_keeps_what_was_found():
    def fetch(params, *_):
        if params["what"] == "b":
            raise AdzunaAccessError("Kontingent von Adzuna aufgebraucht")
        return {"results": [_row(1)]}

    found = _search(fetch, ("a", "b", "c"))
    assert len(found) == 1 and len(found.warnings) == 1 and "Kontingent" in found.warnings[0]


def test_missing_access_or_terms():
    with pytest.raises(AdzunaAccessError, match="fehlen"):
        search_vacancies(["a"], "", "")
    with pytest.raises(ValueError):
        _search(None, (" ",))


@pytest.mark.parametrize("error", [
    HTTPError("https://api.adzuna.com/?app_key=geheim", 401, "geheim", {}, io.BytesIO()),
    HTTPError("https://api.adzuna.com/?app_key=geheim", 429, "geheim", {}, io.BytesIO()),
    HTTPError("https://api.adzuna.com/?app_key=geheim", 500, "geheim", {}, io.BytesIO()),
    URLError("geheim"), TimeoutError("geheim"), ValueError("geheim"),
])
def test_errors_never_name_the_key(monkeypatch, error):
    def urlopen(request, timeout):
        assert "app_key=geheim" in request.full_url and request.full_url.startswith("https://api.adzuna.com/")
        raise error

    monkeypatch.setattr(adzuna, "urlopen", urlopen)
    with pytest.raises(AdzunaError) as caught:
        search_vacancies(["a"], "id", "geheim")
    assert "geheim" not in str(caught.value)


def test_unexpected_answers():
    for payload in ([], {"results": None}, json.loads('{"exception": "x"}')):
        with pytest.raises(AdzunaError):
            parse_results(payload)
