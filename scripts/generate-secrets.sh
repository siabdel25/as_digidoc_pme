#!/usr/bin/env bash
# =============================================================================
# Génère des secrets aléatoires pour Digidoc PME.
#
#   ./scripts/generate-secrets.sh                 # affiche les valeurs (rien n'est modifié)
#   ./scripts/generate-secrets.sh --write         # met à jour .env (sauvegarde .env.bak.<date>)
#   ./scripts/generate-secrets.sh --write --include-db [fichier]
#
# Secrets régénérés : DJANGO_SECRET_KEY, DJANGO_SUPERUSER_PASSWORD, FLOWER_PASSWORD
# (+ POSTGRES_PASSWORD avec --include-db).
#
# ⚠ Effets sur une stack DÉJÀ initialisée :
#   - DJANGO_SECRET_KEY : invalide les sessions admin et TOUS les JWT émis
#     (les utilisateurs devront se reconnecter).
#   - DJANGO_SUPERUSER_PASSWORD : n'est lu qu'à la CRÉATION du compte. Pour un
#     admin existant : docker compose exec backend python manage.py changepassword admin
#   - POSTGRES_PASSWORD : n'est lu qu'à l'initialisation du volume. Il faut donc
#     changer le mot de passe DANS PostgreSQL avant de redémarrer (commande
#     affichée par le script) — d'où l'option explicite --include-db.
# Valeurs URL-safe (A-Z a-z 0-9 - _) : sans danger dans DATABASE_URL et pour
# l'interpolation docker compose (aucun `$`).
# =============================================================================
set -euo pipefail

WRITE=0
INCLUDE_DB=0
ENV_FILE=""
for arg in "$@"; do
  case "$arg" in
    --write) WRITE=1 ;;
    --include-db) INCLUDE_DB=1 ;;
    -h|--help) sed -n '2,22p' "$0"; exit 0 ;;
    -*) echo "Option inconnue : $arg" >&2; exit 2 ;;
    *) ENV_FILE="$arg" ;;
  esac
done
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE="${ENV_FILE:-$ROOT/.env}"

gen() { python3 -c "import secrets, sys; print(secrets.token_urlsafe(int(sys.argv[1])))" "$1"; }

declare -A VALUES=(
  [DJANGO_SECRET_KEY]="$(gen 50)"
  [DJANGO_SUPERUSER_PASSWORD]="$(gen 18)"
  [FLOWER_PASSWORD]="$(gen 18)"
)
if [ "$INCLUDE_DB" -eq 1 ]; then
  VALUES[POSTGRES_PASSWORD]="$(gen 24)"
fi

if [ "$WRITE" -eq 0 ]; then
  echo "# Secrets générés le $(date -u +%Y-%m-%dT%H:%MZ) — à copier dans .env"
  for key in "${!VALUES[@]}"; do printf '%s=%s\n' "$key" "${VALUES[$key]}"; done
  exit 0
fi

if [ ! -f "$ENV_FILE" ]; then
  echo "Fichier introuvable : $ENV_FILE (cp .env.example .env d'abord)" >&2
  exit 1
fi

BACKUP="$ENV_FILE.bak.$(date +%Y%m%d%H%M%S)"
cp -p "$ENV_FILE" "$BACKUP"
chmod 600 "$BACKUP"

# Remplacement ligne à ligne (clé absente -> ajoutée en fin de fichier).
ARGS=()
for key in "${!VALUES[@]}"; do ARGS+=("$key=${VALUES[$key]}"); done
python3 - "$ENV_FILE" "${ARGS[@]}" <<'PY'
import re, sys
from pathlib import Path

path = Path(sys.argv[1])
pairs = dict(arg.split("=", 1) for arg in sys.argv[2:])
lines = path.read_text().splitlines()
seen = set()
for i, line in enumerate(lines):
    match = re.match(r"^\s*([A-Z0-9_]+)\s*=", line)
    if match and match.group(1) in pairs:
        key = match.group(1)
        lines[i] = f"{key}={pairs[key]}"
        seen.add(key)
lines += [f"{key}={value}" for key, value in pairs.items() if key not in seen]
path.write_text("\n".join(lines) + "\n")
PY
chmod 600 "$ENV_FILE"

echo "✔ $ENV_FILE mis à jour (sauvegarde : $BACKUP)"
echo "  Clés régénérées : ${!VALUES[*]}"
echo
echo "Étapes suivantes sur une stack existante :"
if [ "$INCLUDE_DB" -eq 1 ]; then
  echo "  1. AVANT le redémarrage, appliquer le nouveau mot de passe dans PostgreSQL :"
  echo "     docker compose exec db psql -U \"\${POSTGRES_USER:-digidoc}\" -d \"\${POSTGRES_DB:-digidoc}\" \\"
  echo "       -c \"ALTER USER \\\"\${POSTGRES_USER:-digidoc}\\\" PASSWORD '${VALUES[POSTGRES_PASSWORD]}';\""
fi
echo "  - Admin existant : docker compose exec backend python manage.py changepassword \"\${DJANGO_SUPERUSER_USERNAME:-admin}\""
echo "  - Redémarrer : docker compose up -d --force-recreate"
