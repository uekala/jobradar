"""Adapter für die Stellenquellen."""
from __future__ import annotations


class Vacancies(list):
    """Gefundene Stellen; ``warnings`` nennt, was beim Abruf nicht geklappt hat.

    So gehen Treffer nicht verloren, wenn nur ein Suchbegriff oder eine Firma scheitert, und der
    Suchlauf zeigt trotzdem, dass etwas fehlt.
    """

    def __init__(self, items: list | None = None, warnings: list[str] | None = None) -> None:
        super().__init__(items or [])
        self.warnings = warnings or []
