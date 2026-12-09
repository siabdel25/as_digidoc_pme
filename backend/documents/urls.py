"""
Routes de l'application `documents` (préfixe /api/ ajouté par config/urls.py).

    GET  /api/version/                           version, date de sortie, composants
    POST /api/documents/upload/
    GET  /api/documents/?status=&type=&date_from=&date_to=&search=&page=
    GET  /api/documents/stats/
    GET  /api/documents/choices/
    GET  /api/documents/<slug>/<pk>/            slug ∈ invoice | quote | delivery-note
    POST /api/documents/<slug>/<pk>/transition/ { "action": "verify" | "reject" }
"""

from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import DocumentDetailView, DocumentUploadView, DocumentViewSet, VersionView

router = DefaultRouter()
router.register(r"documents", DocumentViewSet, basename="document")

urlpatterns = [
    # Version applicative (menu « À propos »), publique
    path("version/", VersionView.as_view(), name="api-version"),
    path("documents/upload/", DocumentUploadView.as_view(), name="document-upload"),
    path("documents/<slug:slug>/<int:pk>/", DocumentDetailView.as_view(),
         name="document-detail"),
    path("documents/<slug:slug>/<int:pk>/transition/", DocumentDetailView.as_view(),
         name="document-transition"),
] + router.urls
