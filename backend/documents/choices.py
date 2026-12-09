"""
Utilitaire pour générer les `choices` Django d'un enum python.

Moisi : on garde un enum Python pur (utilisable partout, y compris dans le
worker Celery, sans charger les modèles) et on dérive les choices du modèle.
"""

from enum import Enum


def choices_for(enum_cls: type[Enum]) -> list[tuple[str, str]]:
    return [(member.value, member.label) for member in enum_cls]  # type: ignore[attr-defined]
