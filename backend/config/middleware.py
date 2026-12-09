"""
Middlewares propres au projet.
"""

from __future__ import annotations

from documents.version import APP_VERSION, RELEASE_DATE


class AdminVersionMiddleware:
    """
    Injecte la version applicative dans TOUTES les pages de l'administration.

    Pourquoi un middleware et pas `admin.site.extra_context` ? Django n'ouvre
    pas ce contexte aux pages HORS admin (login, mot de passe oublié, pages
    d'erreur du back-office), alors qu'on veut la mention « À propos » partout.
    Le coût est nul : un test de préfixe d'URL par requête.
    """

    prefixes = ("/admin/",)

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith(self.prefixes):
            request.admin_version = APP_VERSION
            request.admin_release_date = RELEASE_DATE
        return self.get_response(request)
