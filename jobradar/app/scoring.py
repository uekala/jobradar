"""Deterministic profile and rule based vacancy scoring."""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

BASE_POINTS = 30
# Der Titel sagt am zuverlässigsten, worum es in einer Stelle geht; Beschreibungen nennen
# Zielpositionen und Kenntnisse oft nur nebenbei.
TITLE_ROLE_POINTS, TITLE_ROLE_EXTRA, TITLE_ROLE_MAX = 20, 4, 28
TEXT_ROLE_POINTS, TEXT_ROLE_MAX = 4, 8
TITLE_SKILL_POINTS, TITLE_SKILL_MAX = 10, 20
TEXT_SKILL_POINTS, TEXT_SKILL_MAX = 4, 28
RELATED_TITLE_POINTS = 10
GRADE_REACHED, GRADE_ONE_BELOW, GRADE_FAR_BELOW = 8, -15, -30

# Andere Schreibweisen derselben Tätigkeit, angewendet auf den schon vereinheitlichten Text.
_ALIASES = (
    (re.compile(r"\bsystems? administrator"), "systemadministrator"),
    (re.compile(r"\bsystems? engineer"), "systemingenieur"),
    (re.compile(r"\b(?:it )?infrastru(?:cture|ktur) engineer"), "it infrastruktur engineer"),
)
# „OpenShift Administrator“: eine Kenntnis im Titel zusammen mit einem dieser Wörter ist eine Zielposition.
_JOB_WORD = re.compile(r"administrator|\badmin\b|engineer|ingenieur|architekt|\barchitect|spezialist|specialist")
# Verwandte Tätigkeiten, die das Profil nicht wörtlich nennt, z. B. „Netzwerkadministrator“.
_RELATED = re.compile(r"administrat|\badmin\b|\bengineer|devops|infrastruktur|infrastructure")

_EG = re.compile(r"\b(?:eg|entgeltgruppe)\s*(\d{1,2})\s*[a-c]?\b(?:\s*(?:-|–|/|bis)\s*(?:eg|e)?\s*(\d{1,2})\s*[a-c]?\b)?")
_E = re.compile(r"\be\s?(\d{1,2})\s?[a-c]?\b(?:\s*(?:-|–|/|bis)\s*(?:eg|e)?\s*(\d{1,2})\s*[a-c]?\b)?")
_TARIFF = re.compile(r"\btv[\s-]?(?:öd|l|h|v)\b|tarifvertrag|entgelt")


def _text(value: Any) -> str:
    return str(value or "").casefold()


def _normalized(value: Any) -> str:
    """Vereinheitlicht Bindestriche, Schrägstriche und Leerzeichen, damit „IT-Administrator“ = „IT Administrator“."""
    text = " ".join(re.sub(r"[-‐‑–—/_:*|]+", " ", _text(value)).split())
    for pattern, replacement in _ALIASES:
        text = pattern.sub(replacement, text)
    return text


@lru_cache(maxsize=1024)
def _pattern(term: str) -> re.Pattern[str]:
    words = _normalized(term).split()
    # Mehrteilige Begriffe beginnen an einer Wortgrenze, sonst fände „IT-Administrator“ auch „mit Administrator“.
    return re.compile((r"(?<!\w)" if len(words) > 1 else "") + " ?".join(re.escape(word) for word in words))


def _matches(terms: list[str], text: str) -> list[str]:
    return [term for term in terms if _pattern(term).search(text)]


def _terms(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value.strip() for value in value.splitlines() if value.strip()]
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def _eg_level(value: Any) -> int | None:
    """Höchste genannte Entgeltgruppe; bei „EG 9b bis EG 11“ zählt, was erreichbar ist."""
    text = _text(value)
    found = _EG.findall(text)
    if _TARIFF.search(text):
        found += _E.findall(text)
    levels = [int(number) for pair in found for number in pair if number and 1 <= int(number) <= 15]
    return max(levels) if levels else None


def _listed(matches: list[str]) -> str:
    return f"{len(matches)} Treffer: {', '.join(matches) if matches else 'keine'}"


def evaluate_vacancy_detailed(
    vacancy: dict[str, Any], profile: dict[str, Any], rules: list[dict[str, Any]]
) -> dict[str, Any]:
    """Return the score, exclusion flag and an auditable list of score contributions."""
    haystack = " ".join(_text(vacancy.get(key)) for key in ("title", "company", "location", "description"))
    company = _text(vacancy.get("company"))
    excluded_by = next((term for term in _terms(profile.get("exclusions")) if term.casefold() in company), None)
    if excluded_by:
        return {"score": 0, "excluded": True, "base_score": 0, "breakdown": [{"label": "Unternehmens-Ausschluss", "points": 0, "detail": excluded_by}]}

    title = _normalized(vacancy.get("title"))
    body = " ".join(_normalized(vacancy.get(key)) for key in ("company", "location", "description"))
    roles, skills = _terms(profile.get("roles")), _terms(profile.get("skills"))
    title_skills = _matches(skills, title)
    title_roles = _matches(roles, title)
    if not title_roles and title_skills and _JOB_WORD.search(title):
        title_roles = [f"Kernthema {title_skills[0]}"]
    text_roles = [term for term in _matches(roles, body) if term not in title_roles]
    text_skills = _matches(skills, f"{title} {body}")

    title_role_points = min(TITLE_ROLE_MAX, TITLE_ROLE_POINTS + (len(title_roles) - 1) * TITLE_ROLE_EXTRA) if title_roles else 0
    title_detail = _listed(title_roles)
    if not title_roles and (related := _RELATED.search(title)):
        title_role_points, title_detail = RELATED_TITLE_POINTS, f"Verwandte Tätigkeit: {related.group()}"
    title_skill_points = min(TITLE_SKILL_MAX, len(title_skills) * TITLE_SKILL_POINTS)
    text_role_points = min(TEXT_ROLE_MAX, len(text_roles) * TEXT_ROLE_POINTS)
    text_skill_points = min(TEXT_SKILL_MAX, len(text_skills) * TEXT_SKILL_POINTS)
    score = BASE_POINTS + title_role_points + title_skill_points + text_role_points + text_skill_points
    breakdown = [
        {"label": "Grundwert", "points": BASE_POINTS, "detail": "Startwert jeder nicht ausgeschlossenen Anzeige"},
        {"label": "Zielposition im Titel", "points": title_role_points, "detail": title_detail},
        {"label": "Kernthemen im Titel", "points": title_skill_points, "detail": _listed(title_skills)},
        {"label": "Zielpositionen im Text", "points": text_role_points, "detail": _listed(text_roles)},
        {"label": "Kenntnisse", "points": text_skill_points, "detail": _listed(text_skills)},
    ]

    target_salary = profile.get("salary_min")
    actual_min, actual_max = vacancy.get("salary_min"), vacancy.get("salary_max")
    salary_points = 0
    salary_detail = "Keine ausreichenden Gehaltsangaben – neutral"
    if isinstance(target_salary, (int, float)) and target_salary > 0:
        if isinstance(actual_min, (int, float)) and actual_min >= target_salary:
            salary_points, salary_detail = 8, f"Mindestgehalt {actual_min:,.0f} € erreicht das Ziel {target_salary:,.0f} €"
        elif isinstance(actual_max, (int, float)) and actual_max < target_salary:
            salary_points, salary_detail = -8, f"Höchstgehalt {actual_max:,.0f} € liegt unter dem Ziel {target_salary:,.0f} €"
    score += salary_points
    breakdown.append({"label": "Gehaltsziel", "points": salary_points, "detail": salary_detail})

    # Das Ziel steht oft ohne Tarif im Profil („E 11“), daher wird er hier ergänzt.
    target = profile.get("public_service_minimum")
    target_grade = _eg_level(f"entgelt {target}") if target else None
    # Nennt schon der Titel eine Entgeltgruppe, gilt sie; im Text können auch andere Stellen gemeint sein.
    vacancy_grade = _eg_level(f"entgelt {_text(vacancy.get('title'))}") or _eg_level(haystack)
    grade_points = 0
    grade_detail = "Keine vergleichbare Entgeltgruppe erkannt – neutral"
    if target_grade is not None and vacancy_grade is not None:
        missing = target_grade - vacancy_grade
        grade_points = GRADE_REACHED if missing <= 0 else GRADE_ONE_BELOW if missing == 1 else GRADE_FAR_BELOW
        grade_detail = f"Erkannte EG {vacancy_grade}, Ziel EG {target_grade}"
    score += grade_points
    breakdown.append({"label": "Öffentlicher Dienst", "points": grade_points, "detail": grade_detail})

    for rule in rules:
        data = rule.get("data", rule)
        if rule.get("enabled") is False or data.get("enabled") is False:
            continue
        # scope "title": nur im Titel suchen, z. B. für „Junior“ oder „Praktikum“, die in
        # Beschreibungen guter Stellen oft nebenbei vorkommen.
        text = _text(vacancy.get("title")) if data.get("scope") == "title" else haystack
        matches = [term for term in _terms(data.get("terms")) if term.casefold() in text]
        if not matches:
            continue
        category = data.get("category", "positive")
        if category == "exclude":
            return {"score": 0, "excluded": True, "base_score": 0, "breakdown": [*breakdown, {"label": "Ausschlussregel", "points": 0, "detail": ", ".join(matches)}]}
        weight = max(-100, min(100, int(data.get("weight", 0) or 0)))
        points = abs(weight) if category == "positive" else -abs(weight)
        score += points
        breakdown.append({"label": str(data.get("name") or rule.get("id") or "Bewertungsregel"), "points": points, "detail": f"{category}: {', '.join(matches)}"})

    base_score = max(0, min(100, round(score)))
    if base_score != score:
        breakdown.append({"label": "Begrenzung", "points": base_score - score, "detail": "Punkte liegen immer zwischen 0 und 100"})
    return {"score": base_score, "base_score": base_score, "excluded": False, "breakdown": breakdown}


def evaluate_vacancy(vacancy: dict[str, Any], profile: dict[str, Any], rules: list[dict[str, Any]]) -> tuple[int, bool]:
    """Backward-compatible score API."""
    result = evaluate_vacancy_detailed(vacancy, profile, rules)
    return result["score"], result["excluded"]
