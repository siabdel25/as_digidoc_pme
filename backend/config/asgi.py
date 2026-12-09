"""Point d'entrée ASGI (uvicorn/daphne) — non utilisé par le MVP (Gunicorn WSGI)."""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

application = get_asgi_application()
