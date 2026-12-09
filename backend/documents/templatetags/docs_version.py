"""
Balises de template minimalistes exposant la version applicative.

Utilisées par `config/templates/admin/base_site.html` (pied de page « À propos »)
de TOUTES les pages d'administration — y compris celles qui n'ont pas accès au
contexte du site admin (login, mot de passe oublié…).
"""

from django import template

from documents.version import APP_VERSION, RELEASE_DATE

register = template.Library()


@register.simple_tag
def app_version() -> str:
    """« v1.0.2 » """
    return f"v{APP_VERSION}"


@register.simple_tag
def release_date() -> str:
    """Date de sortie ISO (2026-12-09)."""
    return RELEASE_DATE


@register.simple_tag
def release_date_short() -> str:
    """Date de sortie au format FR (« 09/12/2026 ») : plus compacte en pied de page."""
    from datetime import date

    try:
        return date.fromisoformat(RELEASE_DATE).strftime("%d/%m/%Y")
    except ValueError:
        return RELEASE_DATE


@register.simple_tag
def version_info() -> dict:
    """Payload complet (comme /api/version/) pour un « À propos » détaillé."""
    from documents.version import version_info as _info

    return _info()
