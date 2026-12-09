"""
Routage racine du projet.

    /admin/        Administration Django, avec un "dashboard" FSM en lecture
    /api/          API REST (documents, upload, transitions, stats)
    /media/...     Accès aux fichiers téléversés (gérés par Nginx en prod,
                   Django ne fait que servir en DEBUG)
"""

import os

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from django.utils.html import format_html

from documents.version import APP_VERSION, RELEASE_DATE

# Identité du back-office, versionnée : www.google-style « v1.0.2 »
admin.site.site_header = f"Digidoc PME — Administration · v{APP_VERSION} ({RELEASE_DATE})"
admin.site.site_title = f"Digidoc PME v{APP_VERSION}"
admin.site.index_title = "Pilotage documentaire"
# Pied de page de TOUTES les pages de l'admin (liste des modèles, fiches, filtre…)
# Lien « À propos » du pied de page admin (template config/templates/admin/base_site.html)
admin.site.extra_context = {}

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("documents.urls")),
]

def _whitenoise_installed() -> bool:
    """Whitenoise (s'il était ajouté à MIDDLEWARE) sert /static/ en WSGI."""
    return any("whitenoise" in middleware.lower() for middleware in settings.MIDDLEWARE)


# En dev, Django sert les médias ; en prod, Nginx (/media) le fait.
# Les STATIQUES (CSS/JS de l'admin) sont collectés par `collectstatic` (fait par
# entrypoint.sh) puis servis par Nginx via /static/ en prod. En dev (runserver
# ou conteneur sans whitenoise), Django les sert lui-même depuis STATIC_ROOT.
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    if not _whitenoise_installed():
        urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
