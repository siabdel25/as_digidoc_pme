"""
Isolation multi-tenant de l'API.

Règle unique : un utilisateur ne voit, ne crée et ne fait transiter QUE les
documents de son organisation (`Membership`). Les vues passent toutes par
`organization_for(request)` puis filtrent leurs querysets sur `organization`.

Un utilisateur authentifié SANS organisation reçoit un 403 explicite : mieux
vaut un refus clair qu'une liste vide trompeuse (ou, pire, tous les documents).
"""

from __future__ import annotations

from rest_framework.exceptions import PermissionDenied

from .models import Membership, Organization


def organization_for(request) -> Organization:
    """Organisation de l'utilisateur courant, ou 403 s'il n'en a pas."""
    cached = getattr(request, "_digidoc_organization", None)
    if cached is not None:
        return cached
    try:
        organization = Membership.objects.select_related("organization").get(
            user=request.user
        ).organization
    except Membership.DoesNotExist as exc:
        raise PermissionDenied(
            "Votre compte n'est rattaché à aucune organisation. "
            "Contactez l'administrateur."
        ) from exc
    request._digidoc_organization = organization
    return organization
