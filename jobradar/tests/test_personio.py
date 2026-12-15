"""Personio: Stellen-Feeds einzelner Firmen."""
from __future__ import annotations

import pytest
from app.sources.personio import PersonioError, company_host, parse_feed, search_vacancies


def _position(number: int, title: str, office: str = "Krefeld") -> str:
    return (
        f"<position><id>{number}</id><subcompany>Muster &amp; Co. KG</subcompany><office>{office}</office>"
        "<additionalOffices><office>Essen</office></additionalOffices><department>IT</department>"
        f"<name>{title}</name><jobDescriptions><jobDescription><name>Aufgaben</name>"
        "<value><![CDATA[<ul><li>VMware &amp; Linux</li><li>Backup</li></ul>]]></value></jobDescription></jobDescriptions>"
        "<employmentType>permanent</employmentType><schedule>full-time</schedule>"
        "<createdAt>2026-12-01T16:55:38+00:00</createdAt></position>"
    )


def _feed(*positions: str) -> str:
    return f'<?xml version="1.0" encoding="UTF-8"?><workzag-jobs>{"".join(positions)}</workzag-jobs>'


def _search(feeds: dict, terms=("IT-Administrator",)):
    def fetch(host):
        if isinstance(feeds[host], Exception):
            raise feeds[host]
        return feeds[host]

    return search_vacancies(list(terms), [host.split(".")[0] for host in feeds], fetch=fetch, sleep=lambda _: None)


def test_feed_becomes_vacancies():
    (vacancy,) = parse_feed(_feed(_position(12, "IT Administrator (m/w/d)")), "muster", "muster.jobs.personio.de")
    assert vacancy["id"] == "personio:muster:12"
    assert vacancy["company"] == "Muster & Co. KG" and vacancy["location"] == "Krefeld, Essen"
    assert vacancy["url"] == "https://muster.jobs.personio.de/job/12"
    assert vacancy["description"] == "Aufgaben\nVMware & Linux\nBackup"
    assert vacancy["published_at"] == "2026-12-01"


@pytest.mark.parametrize(("value", "host"), [
    ("Muster", "muster.jobs.personio.de"),
    (" https://muster.jobs.personio.de/job/12?_pc=1 ", "muster.jobs.personio.de"),
    ("muster-it.jobs.personio.com", "muster-it.jobs.personio.com"),
])
def test_company_names(value, host):
    assert company_host(value)[1] == host


@pytest.mark.parametrize("value", [
    "", "evil.com/x", "evil.com#", "a@b", "http://192.168.50.10/", "x.y", "-a", "a b", "https://evil.com/?.jobs.personio.de",
    "http://evil.com/a.jobs.personio.de", "muster.jobs.personio.de.evil.com",
])
def test_names_cannot_leave_personio(value):
    with pytest.raises(ValueError):
        company_host(value)


def test_only_titles_with_a_search_term_count():
    feed = _feed(_position(1, "IT Administrator*in"), _position(2, "Vertrieb VMware"), _position(3, "Senior IT-Administrator"))
    found = _search({"muster.jobs.personio.de": feed})
    assert [v["id"] for v in found] == ["personio:muster:1", "personio:muster:3"]


def test_one_failing_company_is_a_warning():
    found = _search({"weg.jobs.personio.de": PersonioError("kein Feed unter diesem Namen"),
                     "muster.jobs.personio.de": _feed(_position(1, "IT-Administrator"))})
    assert len(found) == 1 and found.warnings == ["weg: kein Feed unter diesem Namen"]


def test_empty_feed_is_fine_but_no_reachable_company_is_an_error():
    assert list(_search({"muster.jobs.personio.de": _feed()})) == []
    with pytest.raises(PersonioError, match="weg"):
        _search({"weg.jobs.personio.de": PersonioError("HTTP 500")})
    with pytest.raises(PersonioError, match="Keine Firmen"):
        search_vacancies(["a"], [])


@pytest.mark.parametrize("text", ["kein xml", "<html/>", '<!DOCTYPE x [<!ENTITY a "b">]><workzag-jobs/>'])
def test_other_answers_are_errors(text):
    with pytest.raises(PersonioError):
        parse_feed(text, "muster", "muster.jobs.personio.de")
