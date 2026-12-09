#!/usr/bin/env bash
# =============================================================================
# Digidoc PME — ménage Docker & disque
#
# Principe : SIMULATION par défaut. Rien n'est supprimé sans `--apply`.
# Le périmètre est CELUI DU PROJET (images taguées `digidoc-pme/*`, couches
# <none> issues de ses rebuilds, conteneurs arrêtés du projet) sauf si l'on
# demande explicitement une action globale.
#
#   ./scripts/docker-cleanup.sh                  # audit + simulation (rien n'est touché)
#   ./scripts/docker-cleanup.sh --detail         # + tailles des volumes du projet (lent)
#   ./scripts/docker-cleanup.sh --apply          # ménage du PROJET uniquement
#   ./scripts/docker-cleanup.sh --apply --cache  # + cache de build des images
#   ./scripts/docker-cleanup.sh --global         # simulation du ménage global
#   ./scripts/docker-cleanup.sh --global --apply --images     # ⚠️ TOUS PROJETS : conteneurs
#                                                            # arrêtés + images <none>
#                                                            # (volumes CONSERVÉS)
#   ./scripts/docker-cleanup.sh --global --apply --volumes   # ⚠️ DESTRUCTIF : volumes aussi
#
# Codes couleur : vert = à jour, jaune = à surveiller, rouge = critique.
# Compatible bash 3+ (macOS), aucune dépendance hors Docker.
# =============================================================================
set -euo pipefail

PROJECT="${COMPOSE_PROJECT_NAME:-digidoc-pme}"
IMAGE_PREFIX="digidoc-pme/"
APPLY=0
CACHE=0
GLOBAL=0
VOLUMES=0
IMAGES=0
DETAIL=0

for arg in "$@"; do
  case "$arg" in
    --apply)   APPLY=1 ;;
    --cache)   CACHE=1 ;;
    --global)  GLOBAL=1 ;;
    --volumes) VOLUMES=1 ;;
    --detail)  DETAIL=1 ;;
    --images|--dangling) IMAGES=1 ;;
    -h|--help) sed -n '3,18p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Option inconnue : $arg (voir --help)" >&2; exit 2 ;;
  esac
done

# --- Couleurs (désactivées si pas de terminal) ------------------------------
if [ -t 1 ]; then
  B=$'\033[1m'; R=$'\033[31m'; G=$'\033[32m'; Y=$'\033[33m'; C=$'\033[36m'; N=$'\033[0m'
else
  B=''; R=''; G=''; Y=''; C=''; N=''
fi
say()  { printf '%s\n' "$*"; }
head1() { printf '\n%s== %s ==%s\n' "$B$C" "$*" "$N"; }
ok()   { printf '  %s✔%s %s\n' "$G" "$N" "$*"; }
warn() { printf '  %s!%s %s\n' "$Y" "$N" "$*"; }
bad()  { printf '  %s✘%s %s\n' "$R" "$N" "$*"; }
run()  {
  # Exécute une commande de suppression uniquement en mode --apply.
  if [ "$APPLY" -eq 1 ]; then
    say "    ${B}$ $*${N}"
    "$@"
  else
    say "    ${Y}[simulation]${N} $*"
  fi
}

MB() { awk -v s="$1" 'BEGIN{printf "%.0f", s}'; }

# =============================================================================
# En-tête (après la validation des options : pas d'action avant un --help)
# =============================================================================
head1 "Ménage Docker — $( [ "$APPLY" -eq 1 ] && echo APPLIQUÉ || echo SIMULATION )$( [ "$GLOBAL" -eq 1 ] && echo ' · périmètre GLOBAL' || echo " · périmètre projet $PROJECT" )"
# =============================================================================
# 1. Espace disque
# =============================================================================
head1 "Espace disque"
DF="$(df -Pk / /home 2>/dev/null | awk 'NR>1 {print $6"|"$2"|"$3"|"$4"|"$5}' | sort -u)"
while IFS='|' read -r mount total used avail pct; do
  [ -z "$mount" ] && continue
  pctn="${pct%\%}"
  line="$(MB $((used/1024))) Mo utilisés / $(MB $((total/1024))) Mo ($pct) — $(MB $((avail/1024))) Mo libres : $mount"
  if [ "$pctn" -ge 95 ]; then bad "$line"
  elif [ "$pctn" -ge 85 ]; then warn "$line"
  else ok "$line"; fi
done <<< "$DF"

# =============================================================================
# 2. Volumes Docker : où ils vivent physiquement
# =============================================================================
head1 "Volumes Docker (localisation)"
SYS_DF="$(docker system df 2>/dev/null)"
VOL_ROOT="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || echo /var/lib/docker)/volumes"
say "  Docker Root Dir : $(dirname "$VOL_ROOT")"
say "  Contient : images, volumes, conteneurs (non visibles par df de /home)."
printf '%s\n' "$SYS_DF" | sed 's/^/    /'
if [ -n "$(docker buildx du 2>/dev/null | grep Reclaimable || true)" ]; then
  BC="$(docker buildx du 2>/dev/null | awk '/Reclaimable|Total/{print}' | tr '\n' ' ')"
  say "  Build cache (buildx) : $BC"
fi

# =============================================================================
# 3. Stockage du projet (volumes nommés + fichiers locaux)
# =============================================================================
head1 "Stockage du projet « $PROJECT »"
PROJ_BYTES=0
# NB : `docker system df -v` est lent (2-5 min sur ce poste) ; il n'est appelé
# que sous l'option DETAIL=1 pour les tailles exactes des volumes.
# Volumes nommés du projet (labels compose : pas d'ambiguïté).
# Tailles : directes si le Docker Root est lisible (`du` dans le workspace ? non :
# /var/lib/docker n'est pas accessible ici). Sinon on interroge `docker system df -v`
# UNE SEULE FOIS (2-5 min sur ce poste) et uniquement avec --detail ; le reste du
# temps les tailles sont masquées pour garder le script instantané.
VOL_SIZES=""
if [ "$DETAIL" -eq 1 ]; then
  say "  (lecture des tailles : docker system df -v, peut prendre plusieurs minutes…)"
  VOL_SIZES="$(docker system df -v 2>/dev/null || true)"
fi
for v in $(docker volume ls -q --filter "label=com.docker.compose.project=$PROJECT" 2>/dev/null || true); do
  mp="$(docker volume inspect "$v" --format '{{.Mountpoint}}' 2>/dev/null || true)"
  if [ -n "$mp" ] && [ -r "$mp" ]; then
    size="$(du -sh "$mp" 2>/dev/null | cut -f1 || true)"
    [ -z "$size" ] && size="?"
  elif [ "$DETAIL" -eq 1 ]; then
    size="$(printf '%s\n' "$VOL_SIZES" | awk -v n="$v" 'index($1, n) == 1 {print $3; exit}' || true)"
    [ -z "$size" ] && size="?"
  else
    size="(—, voir --detail)"
  fi
  say "  volume $v : $size"
done
for dir in .venv-dev frontend/node_modules frontend/dist backend/media; do
  if [ -e "$dir" ]; then
    s="$(du -sh "$dir" 2>/dev/null | cut -f1)"
    say "  $dir : $s"
  fi
done

# =============================================================================
# 4. Objets Docker récupérables
# =============================================================================
head1 "Objets Docker récupérables"

# 4a. Couches <none> (images remplacées par des rebuilds)
DANGLING_COUNT=$(docker images -f dangling=true -q | wc -l | tr -d ' ')
DANGLING_SIZE=$(docker images -f dangling=true --format '{{.Size}}' \
  | awk '{u=$1; v=u; gsub(/[A-Za-z]+/,"",v); if (u ~ /GB/) s+=v*1024; else if (u ~ /kB/) s+=v/1024; else s+=v} END {printf "%.0f", s}')
if [ "$DANGLING_COUNT" -gt 0 ]; then
  warn "images <none> (dangling) : $DANGLING_COUNT — environ ${DANGLING_SIZE} Mo"
  if [ "$APPLY" -eq 1 ]; then
    if [ "$IMAGES" -eq 1 ] || [ "$GLOBAL" -eq 1 ]; then
      run docker image prune -f
    else
      # Ciblage projet : les couches <none> héritent du label compose au moment du build.
      IDS=$(docker images -f dangling=true -q | xargs -r docker image inspect \
            --format '{{if eq (index .Config.Labels "com.docker.compose.project") "'"$PROJECT"'"}}{{.Id}}{{end}}' 2>/dev/null || true)
      if [ -n "$IDS" ]; then
        run docker image rm $IDS
      else
        say "    ${Y}aucune couche étiquetée « $PROJECT » : passer en --global pour les purger${N}"
      fi
    fi
  fi
else
  ok "aucune image <none>"
fi

# 4a-bis. Images de TEST du projet (digidoc-test-*) : créées à la main, jamais taguées en prod
TEST_IMAGES=$(docker image ls --format '{{.Repository}}:{{.Tag}}' 2>/dev/null | grep -E '^digidoc-(test|dev)-' || true)
if [ -n "$TEST_IMAGES" ]; then
  warn "images de test locales :"
  printf '%s\n' "$TEST_IMAGES" | sed 's/^/      /'
  if [ "$APPLY" -eq 1 ]; then
    for img in $TEST_IMAGES; do run docker image rm "$img"; done
  fi
fi

# 4b. Conteneurs arrêtés
STOPPED=$(docker ps -a --filter status=exited --filter status=created -q | wc -l | tr -d ' ')
if [ "$STOPPED" -gt 0 ]; then
  warn "conteneurs arrêtés : $STOPPED (tous projets)"
  if [ "$GLOBAL" -eq 1 ] && { [ "$IMAGES" -eq 1 ] || [ "$VOLUMES" -eq 1 ] || [ "$APPLY" -eq 1 ]; }; then
    run docker container prune -f
  else
    PROJ_STOPPED=$(docker ps -a --filter status=exited --filter status=created --filter "label=com.docker.compose.project=$PROJECT" -q | wc -l | tr -d ' ')
    say "    dont projet « $PROJECT » : $PROJ_STOPPED (supprimés par docker compose down)"
  fi
else
  ok "aucun conteneur arrêté"
fi

# 4c. Volumes orphelins (LINKS=0)
ORPHANS=$(docker volume ls -f dangling=true -q 2>/dev/null | wc -l | tr -d ' ')
if [ "$ORPHANS" -gt 0 ]; then
  warn "volumes orphelins (non montés par aucun conteneur) : $ORPHANS"
  if [ "$GLOBAL" -eq 1 ] && [ "$VOLUMES" -eq 1 ]; then
    bad "suppression des VOLUMES demandée : données de projets non démarrés inclues !"
    run docker volume prune -f
  else
    say "    ${Y}laissés intacts${N} (données de vos autres projets) — '--global --volumes' pour supprimer"
  fi
else
  ok "aucun volume orphelin"
fi

# 4d. Cache de build
if [ "$CACHE" -eq 1 ]; then
  if [ "$GLOBAL" -eq 1 ]; then
    run docker builder prune -f
  else
    # Purge ciblée : ne retire que les caches des images du projet.
    run docker builder prune -f --filter "reference=$IMAGE_PREFIX*" || true
  fi
else
  say "  cache de build : conservé (utiliser --cache)"
fi

# =============================================================================
# 5. Synthèse
# =============================================================================
head1 "Synthèse"
if [ "$APPLY" -eq 0 ]; then
  printf '  %sAucune modification effectuée.%s Relancer avec %s--apply%s (projet) ou %s--global --apply%s.\n' \
    "$Y" "$N" "$B" "$N" "$B" "$N"
else
  printf '  %sMénage appliqué.%s Vérifier avec : docker system df\n' "$G" "$N"
fi
printf '  Rappel : la stack du projet se relance avec %sdocker compose up -d --no-build%s\n' "$B" "$N"
