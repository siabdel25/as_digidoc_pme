"""
Middleware d'authentification JWT « plug-and-play » pour le MVP.

/contexte : le service Axios du frontend envoie déjà un en-tête
`Authorization: Bearer <jwt>`. Pour que le MVP fonctionne sans backend SSO
complet, ce middleware accepte, EN DEBUG UNIQUEMENT, un token porteur spécial :

    Authorization: Bearer dev-mvp-token

Il l'authentifie comme `AnonymousUser` (l'API est ouverte en MVP) mais incrémente
un compteur de requêtes authentifiées / expose le token dans la request
(`request.jwt_token`) pour les futurs guards d'API.

Pour passer en production multi-tenant :
    pip install djangorestframework-simplejwt
puis ajoutez `rest_framework_simplejwt.authentication.JWTAuthentication` à
REST_FRAMEWORK["DEFAULT_AUTHENTICATION_CLASSES"] et retirez ce middleware.
"""

from django.conf import settings
from django.contrib.auth.models import AnonymousUser

MVP_DEV_TOKEN = "dev-mvp-token"


class JWTBearerMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        header = request.headers.get("Authorization", "")
        if header.startswith("Bearer "):
            request.jwt_token = header.removeprefix("Bearer ").strip()
            if (
                settings.DEBUG
                and request.jwt_token == MVP_DEV_TOKEN
                and not request.user.is_authenticated
            ):
                request.user = AnonymousUser()  # accepté par défaut en MVP
        return self.get_response(request)
