"""
Configuration Gunicorn (lue automatiquement : `gunicorn` cherche ./gunicorn.conf.py).

Workers `gthread` : chaque flux temps réel (`GET /api/events/`, SSE) occupe un
THREAD pendant au plus EVENTS_STREAM_SECONDS. D'où un nombre de threads plus
élevé que pour une API purement requête/réponse :
    capacité ≈ GUNICORN_WORKERS × GUNICORN_THREADS connexions simultanées.
"""

import os

bind = "0.0.0.0:8000"
worker_class = "gthread"
workers = int(os.environ.get("GUNICORN_WORKERS", "3"))
threads = int(os.environ.get("GUNICORN_THREADS", "16"))
timeout = int(os.environ.get("GUNICORN_TIMEOUT", "90"))
accesslog = "-"
errorlog = "-"
