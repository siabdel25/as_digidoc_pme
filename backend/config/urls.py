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

admin.site.site_header = "Digidoc PME — Administration"
admin.site.site_title = "Digidoc PME"
admin.site.index_title = "Pilotage documentaire"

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
