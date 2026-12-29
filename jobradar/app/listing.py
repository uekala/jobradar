"""Was in der Stellenliste steht: Neubewertung, Lernanpassung, Mindestpunkte, Dubletten und Abgelaufenes.

Ausgeblendete Stellen bleiben gespeichert (Spalte ``hidden``). Alles hier wird aus den
gespeicherten Daten abgeleitet und bei jedem Suchlauf neu bestimmt, es geht also nichts verloren.
"""
from __future__ import annotations

import json
import re
from typing import Any

from .scoring import evaluate_vacancy

MIN_SCORE = "punkte"
DUPLICATE = "dublette"
OFFLINE = "offline"
# Nur neue Stellen werden ausgeblendet; was gemerkt, beworben oder entschieden ist, bleibt sichtbar.
OPEN_STATUS = "neu"

# ---------- Dubletten ----------
_GENDER = re.compile(r"\((?:[mwdfxgn]|div|all genders?)(?:\s*[/|,*-]\s*(?:[mwdfxgn]|div))*\)", re.IGNORECASE)
_LEGAL_FORM = re.compile(r"\b(?:gmbh|mbh|ag|se|kg|kgaa|ohg|ug|e\.?\s?v|co|und|haftungsbeschränkt)\b\.?", re.IGNORECASE)
# Unter diesen Sammelnamen erscheinen Stellen einzelner Behörden ein zweites Mal.
_UMBRELLA_EMPLOYERS = {"land nordrhein westfalen", "land nrw"}
# Ab dieser Länge ist ein Titel eindeutig genug, um ihn auch bei anderem Arbeitgebernamen zu vergleichen.
_DISTINCT_TITLE = 30


def _words(text: Any) -> str:
    return " ".join(re.sub(r"[^\w]+", " ", str(text or "").casefold()).split())


def posting_key(title: Any, company: Any) -> tuple[str, str] | None:
    """Titel und Arbeitgeber ohne Geschlechtsangabe, Rechtsform und Satzzeichen."""
    key = _words(_GENDER.sub(" ", str(title or ""))), _words(_LEGAL_FORM.sub(" ", str(company or "")))
    return key if all(key) else None


def _city(text: Any) -> str:
    return re.split(r"[,(/]", str(text or "").casefold())[0].strip()


def same_place(first: Any, second: Any) -> bool:
    """„Krefeld“ und „Krefeld, Nordrhein-Westfalen“ gelten als gleich; fehlt ein Ort, auch."""
    return not _city(first) or not _city(second) or _city(first) == _city(second)


def _comparable(job: dict[str, Any]) -> tuple[str, str, str] | None:
    key = posting_key(job["title"], job["company"])
    if key is None:
        return None
    title, company = key
    city = _words(_city(job["location"]))
    # „IT-Administrator – Bochum“ in Bochum ist dieselbe Stelle wie „IT-Administrator“.
    if city and title.endswith(f" {city}"):
        title = title.removesuffix(f" {city}").removesuffix(" in")
    return title, company, city


def _same_posting(first: tuple[str, str, str], second: tuple[str, str, str]) -> bool:
    (title, company, city), (other_title, other_company, other_city) = first, second
    if company == other_company:
        return title == other_title and (not city or not other_city or city == other_city)
    if not {company, other_company} & _UMBRELLA_EMPLOYERS or not city or city != other_city:
        return False
    # Sammelanzeigen kürzen lange Titel, daher genügt ein gemeinsamer Anfang.
    short, long = sorted((title, other_title), key=len)
    return len(short) >= _DISTINCT_TITLE and long.startswith(short)


class _Leaders:
    """Die sichtbaren Vertreter, nach Firma und Ort sortiert, damit nicht jede Stelle mit jeder verglichen wird."""

    def __init__(self) -> None:
        self._by_company: dict[str, list[tuple[tuple[str, str, str], str]]] = {}
        self._by_city: dict[str, list[tuple[tuple[str, str, str], str]]] = {}

    def add(self, key: tuple[str, str, str], job_id: str) -> None:
        self._by_company.setdefault(key[1], []).append((key, job_id))
        self._by_city.setdefault(key[2], []).append((key, job_id))

    def find(self, key: tuple[str, str, str]) -> str | None:
        candidates = [*self._by_company.get(key[1], []), *self._by_city.get(key[2], [])]
        return next((job_id for other, job_id in candidates if _same_posting(key, other)), None)


# ---------- Lernanpassung ----------
LEARNING_POINTS, LEARNING_MAX = 3, 15
_COMMON_WORDS = {
    "und", "oder", "der", "die", "das", "mit", "für", "von", "auf", "the", "and", "with", "senior", "junior",
    "als", "bei", "gesucht", "all", "gender", "genders", "vollzeit", "teilzeit", "hybrid", "remote", "bereich",
}


def _title_words(title: Any) -> set[str]:
    words = re.findall(r"[a-zäöüß0-9+#.]{3,}", _GENDER.sub(" ", str(title or "")).casefold())
    return {word for word in words if word not in _COMMON_WORDS}


def _apply_learning(db: Any, profile: dict[str, Any]) -> None:
    """Passt Punkte an die Titel gemerkter und verworfener Stellen an.

    Beschreibungen zählen nicht: Sie teilen fast alle Wörter, eine einzige verworfene Stelle
    würde sonst die ganze Liste abwerten. Gegen eine Stelle spricht ein Wort erst, wenn es in
    zwei verworfenen Titeln steht und nicht zu den Zielpositionen oder Kenntnissen gehört.
    """
    wanted: set[str] = set()
    for key in ("roles", "skills"):
        value = profile.get(key)
        wanted |= _title_words(" ".join(map(str, value)) if isinstance(value, list) else value)
    positive: set[str] = set()
    rejected: dict[str, int] = {}
    for row in db.execute("SELECT title, status FROM jobs WHERE status IN ('gemerkt','verworfen')"):
        for word in _title_words(row["title"]):
            if row["status"] == "gemerkt":
                positive.add(word)
            else:
                rejected[word] = rejected.get(word, 0) + 1
    negative = {word for word, count in rejected.items() if count >= 2} - wanted - positive

    rows = db.execute(
        "SELECT id, title, score, base_score FROM jobs WHERE status NOT IN ('gemerkt','verworfen')"
    ).fetchall()
    for row in rows:
        base = row["base_score"] if row["base_score"] is not None else row["score"]
        if base is None:
            continue
        words = _title_words(row["title"])
        points = (len(words & positive) - len(words & negative)) * LEARNING_POINTS
        score = max(0, min(100, base + max(-LEARNING_MAX, min(LEARNING_MAX, points))))
        if score != row["score"]:
            db.execute("UPDATE jobs SET score = ? WHERE id = ?", (score, row["id"]))


# ---------- Sichtbarkeit ----------
def _minimum_scores(db: Any) -> dict[str, int]:
    minimum = {}
    for row in db.execute("SELECT id, config_json FROM job_sources WHERE source_type = 'api'"):
        try:
            minimum[row["id"]] = int(json.loads(row["config_json"]).get("min_score") or 0)
        except (TypeError, ValueError):
            continue
    return minimum


def _profile(db: Any) -> dict[str, Any]:
    row = db.execute("SELECT data_json FROM profile WHERE id = 1").fetchone()
    return json.loads(row["data_json"]) if row else {}


def update_visibility(db: Any) -> dict[str, int]:
    """Wendet Lernanpassung und Mindestpunkte an, fasst Dubletten zusammen und blendet Abgelaufenes aus."""
    _apply_learning(db, _profile(db))
    minimum = _minimum_scores(db)
    jobs = [dict(row) for row in db.execute(
        "SELECT id, title, company, location, score, status, last_seen_at, imported_score, hidden, duplicate_of, offline_at FROM jobs"
    )]

    def reachable(job: dict[str, Any]) -> bool:
        if job["status"] != OPEN_STATUS or job["imported_score"] is not None or job["score"] is None:
            return True
        source, separator, _ = job["id"].partition(":")
        return not separator or job["score"] >= minimum.get(source, 0)

    # Wer zuerst kommt, vertritt die Gruppe: Entschiedenes vor Neuem, dann was noch online
    # ist, dann was die Mindestpunkte erreicht, dann die zuletzt gesehene Anzeige, weil deren Adresse am ehesten noch gilt.
    jobs.sort(key=lambda job: job["id"])
    jobs.sort(
        key=lambda job: (
            job["status"] != OPEN_STATUS, job["offline_at"] is None, reachable(job),
            job["last_seen_at"] or "", job["score"] or 0,
        ),
        reverse=True,
    )
    leaders = _Leaders()
    counts = {MIN_SCORE: 0, DUPLICATE: 0, OFFLINE: 0}
    for job in jobs:
        key = _comparable(job)
        leader = leaders.find(key) if key else None
        hidden = duplicate_of = None
        if leader is not None and job["status"] == OPEN_STATUS:
            hidden, duplicate_of = DUPLICATE, leader
        else:
            if not reachable(job):
                hidden = MIN_SCORE
            if key and leader is None:
                leaders.add(key, job["id"])
        if job["offline_at"] is not None and job["status"] == OPEN_STATUS:
            hidden = OFFLINE
        if hidden:
            counts[hidden] += 1
        if (hidden, duplicate_of) != (job["hidden"], job["duplicate_of"]):
            db.execute("UPDATE jobs SET hidden = ?, duplicate_of = ? WHERE id = ?", (hidden, duplicate_of, job["id"]))
    return counts


def refresh_jobs(db: Any) -> dict[str, int]:
    """Bewertet Stellen aus Suchquellen mit Profil und Regeln von heute neu und bestimmt, was sichtbar ist.

    Übernommene und von Hand oder über die Schnittstelle angelegte Stellen behalten ihre Punkte.
    """
    profile = _profile(db)
    if profile:
        rules = [
            {"id": row["id"], "data": json.loads(row["data_json"])}
            for row in db.execute("SELECT id, data_json FROM search_rules ORDER BY id")
        ]
        rows = db.execute(
            """SELECT id, title, company, location, description, salary_min, salary_max, score, base_score, status
            FROM jobs WHERE imported_score IS NULL AND instr(id, ':') > 0"""
        ).fetchall()
        for row in rows:
            base, _ = evaluate_vacancy(dict(row), profile, rules)
            if base != row["base_score"]:
                # Auch gemerkte und verworfene Stellen: ihre Punkte sollen zur neuen Skala passen.
                db.execute("UPDATE jobs SET base_score = ?, score = ? WHERE id = ?", (base, base, row["id"]))
    return update_visibility(db)
