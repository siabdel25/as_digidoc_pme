# =============================================================================
# Digidoc PME — image backend Django (API + workers Celery + watcher)
# Build multi-stage :
#   builder : compile les wheels dans un venv isolé (gcc/libpq-dev requis)
#   runtime : copie uniquement le venv + le code, sans chaîne de compilation
# =============================================================================

# ---------------------------------------------------------------------------
# Étape 1 — BUILDER : compilation des roues Python
# ---------------------------------------------------------------------------
FROM python:3.12-slim AS builder

# Pas de .pyc ni de cache pip dans l'image.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Dépendances de compilation (uniquement ici).
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential libpq-dev \
 && rm -rf /var/lib/apt/lists/*

# production (défaut) | development : "development" ajoute pytest & co.
# ai : production + pipeline IA réel (PyMuPDF, Pillow, PaddleOCR).
ARG INSTALL_GROUP=production

WORKDIR /build
COPY requirements.txt requirements-dev.txt requirements-ai.txt ./

# Venv dédié : on le copie tel quel dans l'étape runtime.
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

RUN pip install --upgrade pip wheel

RUN if [ "$INSTALL_GROUP" = "development" ]; then \
        pip install -r requirements-dev.txt; \
    elif [ "$INSTALL_GROUP" = "ai" ]; then \
        pip install -r requirements-ai.txt; \
    else \
        pip install -r requirements.txt; \
    fi \
 && find /opt/venv -name "__pycache__" -type d -prune -exec rm -rf {} + \
 && find /opt/venv -name "*.pyc" -delete

# ---------------------------------------------------------------------------
# Étape 2 — RUNTIME : image légère, utilisateur non-root
# ---------------------------------------------------------------------------
FROM python:3.12-slim AS runtime

ARG INSTALL_GROUP=production

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONFAULTHANDLER=1 \
    PATH="/opt/venv/bin:$PATH" \
    DJANGO_SETTINGS_MODULE=config.settings

# Runtime : libpq (psycopg), curl (healthcheck), tini (gestion des signaux PID 1)
# pour que `docker stop` envoie bien SIGTERM à Gunicorn / Celery.
# Groupe "ai" : bibliothèques système d'OpenCV / Paddle (libGL, glib, OpenMP).
RUN apt-get update \
 && apt-get install -y --no-install-recommends libpq5 curl tini \
 && if [ "$INSTALL_GROUP" = "ai" ]; then \
        apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1; \
    fi \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --system --gid 1000 app \
 && useradd --system --uid 1000 --gid app --create-home --home-dir /home/app --shell /usr/sbin/nologin app

WORKDIR /app

# Dépendances Python compilées à l'étape précédente.
COPY --from=builder --chown=app:app /opt/venv /opt/venv

# Code applicatif.
COPY --chown=app:app manage.py ./
COPY --chown=app:app config ./config
COPY --chown=app:app documents ./documents
COPY --chown=app:app entrypoint.sh ./entrypoint.sh

RUN chmod +x /app/entrypoint.sh \
 && mkdir -p /app/staticfiles /app/media /data/inbox /data/demo \
 && chown -R app:app /app /data

# Utilisateur NON-ROOT : le conteneur ne peut écrire que dans /app/media,
# /app/staticfiles et /data (inbox du watcher + jeu de démo, montés en volumes).
USER app

EXPOSE 8000

# Healthcheck du serveur HTTP. Il n'est exécuté QUE par les conteneurs qui
# servent l'API : les workers Celery écrasent HEALTHCHECK dans compose.
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:8000/api/documents/stats/" > /dev/null || exit 1

ENTRYPOINT ["/usr/bin/tini", "--", "/app/entrypoint.sh"]

# Commande par défaut : API Gunicorn. Les workers Celery et le watcher
# remplacent cette commande dans docker-compose.yml.
CMD ["gunicorn", "config.wsgi:application", \
     "--bind", "0.0.0.0:8000", \
     "--workers", "3", \
     "--threads", "2", \
     "--worker-class", "gthread", \
     "--timeout", "90", \
     "--access-logfile", "-", \
     "--error-logfile", "-"]
