"""
Routes de l'application `documents` (préfixe /api/ ajouté par config/urls.py).

    GET  /api/version/                           version, date de sortie, composants
    POST /api/token/                             { username, password } -> { access, refresh }
    POST /api/token/refresh/                     { refresh } -> { access }
    GET  /api/me/                                utilisateur connecté + organisation
    POST /api/documents/upload/
    GET  /api/documents/?status=&type=&date_from=&date_to=&search=&page=
    GET  /api/documents/stats/
    GET  /api/documents/choices/
    GET|PATCH|DELETE /api/documents/<uuid>/     détail · corrections HITL · corbeille
    POST /api/documents/<uuid>/transition/      { "action": "verify" | "reject" | "reprocess" }
    POST /api/documents/<uuid>/restore/         sortie de corbeille
         (mêmes routes sous /api/documents/<slug>/<pk>/, slug ∈ invoice | quote | delivery-note)
    GET  /api/events/                           Server-Sent Events (temps réel)
    GET  /api/push/config/                      clé VAPID publique
    POST|DELETE /api/push/subscriptions/        abonnement Web Push du navigateur
"""

from django.urls import path
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from .views import (
    DocumentDetailView,
    DocumentRestoreView,
    DocumentUploadView,
    DocumentViewSet,
    EventStreamView,
    MeView,
    PushConfigView,
    PushSubscriptionView,
    VersionView,
)

router = DefaultRouter()
router.register(r"documents", DocumentViewSet, basename="document")

urlpatterns = [
    # Version applicative (menu « À propos »), publique
    path("version/", VersionView.as_view(), name="api-version"),
    # Authentification JWT (publique par construction : vues simplejwt)
    path("token/", TokenObtainPairView.as_view(), name="token-obtain"),
    path("token/refresh/", TokenRefreshView.as_view(), name="token-refresh"),
    path("me/", MeView.as_view(), name="api-me"),
    path("documents/upload/", DocumentUploadView.as_view(), name="document-upload"),
    path("events/", EventStreamView.as_view(), name="api-events"),
    path("push/config/", PushConfigView.as_view(), name="push-config"),
    path("push/subscriptions/", PushSubscriptionView.as_view(), name="push-subscriptions"),
    # Identifiant global (préféré)
    path("documents/<uuid:uuid>/", DocumentDetailView.as_view(), name="document-detail-uuid"),
    path("documents/<uuid:uuid>/transition/", DocumentDetailView.as_view(),
         name="document-transition-uuid"),
    path("documents/<uuid:uuid>/restore/", DocumentRestoreView.as_view(),
         name="document-restore-uuid"),
    # Couple (type, id) historique
    path("documents/<slug:slug>/<int:pk>/", DocumentDetailView.as_view(),
         name="document-detail"),
    path("documents/<slug:slug>/<int:pk>/transition/", DocumentDetailView.as_view(),
         name="document-transition"),
    path("documents/<slug:slug>/<int:pk>/restore/", DocumentRestoreView.as_view(),
         name="document-restore"),
] + router.urls
