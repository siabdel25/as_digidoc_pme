#!/usr/bin/env sh
# =============================================================================
# Point d'entrée commun aux conteneurs backend, workers Celery et watcher.
#
#   BACKEND_ROLE=web      -> attend DB + Redis, migre, crée l'admin, lance CMD
#   BACKEND_ROLE=worker   -> attend DB + Redis (pas de migration), lance CMD
#   BACKEND_ROLE=watcher  -> idem worker, lance la commande watch_inbox
#
# La commande passée à docker (`command:`) est exécutée via `exec` : tini peut
# ainsi transmettre SIGTERM au vrai processus (arrêt propre de Gunicorn/Celery).
# =============================================================================
set -eu

ROLE="${BACKEND_ROLE:-web}"
DB_HOST="${DB_HOST:-db}"
DB_PORT="${DB_PORT:-5432}"
REDIS_HOST="${REDIS_HOST:-redis}"
REDIS_PORT="${REDIS_PORT:-6379}"

log() { printf '[entrypoint:%s] %s\n' "$ROLE" "$*"; }

# ---------------------------------------------------------------------------
# Attente des dépendances (sans dépendre de psql/nc, absents de l'image slim)
# ---------------------------------------------------------------------------
wait_for() {
  name="$1"; host="$2"; port="$3"; attempts="${4:-60}"
  i=0
  while [ "$i" -lt "$attempts" ]; do
    if python - <<PY 2>/dev/null
import socket, sys
try:
    with socket.create_connection(("${host}", ${port}), timeout=2):
        sys.exit(0)
except OSError:
    sys.exit(1)
PY
    then
      log "${name} prêt (${host}:${port})"
      return 0
    fi
    i=$((i + 1))
    sleep 1
  done
  log "ERREUR : ${name} injoignable sur ${host}:${port} après ${attempts}s"
  return 1
}

case "$ROLE" in
  web)
    wait_for "PostgreSQL" "$DB_HOST" "$DB_PORT" 60
    wait_for "Redis" "$REDIS_HOST" "$REDIS_PORT" 30

    log "Application des migrations..."
    python manage.py migrate --noinput

    log "Collecte des fichiers statiques (admin)..."
    python manage.py collectstatic --noinput --clear >/dev/null

    # Compte administrateur créé au premier démarrage (idempotent).
    if [ -n "${DJANGO_SUPERUSER_USERNAME:-}" ] && [ -n "${DJANGO_SUPERUSER_PASSWORD:-}" ]; then
      log "Vérification du superutilisateur ${DJANGO_SUPERUSER_USERNAME}..."
      python manage.py shell -c "
import os
from django.contrib.auth import get_user_model
User = get_user_model()
username = os.environ['DJANGO_SUPERUSER_USERNAME']
if not User.objects.filter(username=username).exists():
    User.objects.create_superuser(
        username=username,
        email=os.environ.get('DJANGO_SUPERUSER_EMAIL', ''),
        password=os.environ['DJANGO_SUPERUSER_PASSWORD'],
    )
    print('  -> superutilisateur créé')
else:
    print('  -> déjà existant')
# Multi-tenant : l'admin doit appartenir à une organisation pour utiliser la PWA.
from documents.models import Membership, Organization
user = User.objects.get(username=username)
if not Membership.objects.filter(user=user).exists():
    Membership.objects.create(user=user, organization=Organization.get_default())
    print('  -> rattaché à l\'organisation par défaut')
" || log "AVERTISSEMENT : création du superutilisateur impossible."
    fi
    ;;

  worker)
    wait_for "PostgreSQL" "$DB_HOST" "$DB_PORT" 60
    wait_for "Redis" "$REDIS_HOST" "$REDIS_PORT" 30
    ;;

  watcher)
    wait_for "PostgreSQL" "$DB_HOST" "$DB_PORT" 60
    wait_for "Redis" "$REDIS_HOST" "$REDIS_PORT" 30
    ;;

  *)
    log "Rôle inconnu '${ROLE}' : démarrage direct."
    ;;
esac

log "Démarrage : $*"
exec "$@"
