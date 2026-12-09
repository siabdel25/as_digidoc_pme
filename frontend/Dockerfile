# =============================================================================
# Digidoc PME — image frontend Vue 3 / PWA
# Build multi-stage :
#   1. deps    : installation des dépendances npm (cache BuildKit)
#   2. builder : `vite build` -> /app/dist (HTML, JS, CSS, SW, manifest)
#   3. runtime : nginx:alpine, fichiers statiques uniquement (pas de Node)
# =============================================================================

# ---------------------------------------------------------------------------
# Étape 1 — DEPS : node_modules
# ---------------------------------------------------------------------------
FROM node:24-alpine AS deps

WORKDIR /app
COPY package.json package-lock.json* ./
RUN if [ -f package-lock.json ]; then \
        npm ci --no-audit --no-fund; \
    else \
        npm install --no-audit --no-fund; \
    fi

# ---------------------------------------------------------------------------
# Étape 2 — BUILDER : compilation Vite + génération du Service Worker
# ---------------------------------------------------------------------------
FROM node:24-alpine AS builder

WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .

# Variables de BUILD (injectées par Vite au moment de la compilation) :
#   VITE_BASE_PATH : chemin de déploiement (ex. /app/)
#   VITE_API_BASE_URL : laisser vide pour des chemins relatifs (/api/...)
ARG VITE_BASE_PATH=/
ARG VITE_API_BASE_URL=
ENV VITE_BASE_PATH=$VITE_BASE_PATH \
    VITE_API_BASE_URL=$VITE_API_BASE_URL \
    NODE_ENV=production

RUN npm run build

# ---------------------------------------------------------------------------
# Étape 3 — RUNTIME : Nginx (non-root, port 80)
# ---------------------------------------------------------------------------
FROM nginx:1.29-alpine AS runtime

# Configuration Nginx : écoute sur 80 (à l'intérieur du conteneur), SPA +
# reverse proxy /api et /media vers Django. Le port est publié par compose
# (${FRONTEND_PORT:-80}:80).
RUN rm -rf /usr/share/nginx/html/* /etc/nginx/conf.d/default.conf
COPY nginx/default.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /app/dist /usr/share/nginx/html

# Chemins d'écriture pour l'utilisateur non-root fourni par l'image nginx
# (uid 101) : pid, caches de proxy.
RUN mkdir -p /var/cache/nginx/client_temp /var/cache/nginx/proxy_temp \
 && chown -R nginx:nginx /usr/share/nginx/html /var/cache/nginx /etc/nginx/conf.d \
 && touch /var/run/nginx.pid \
 && chown nginx:nginx /var/run/nginx.pid

USER nginx
EXPOSE 80

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD wget -q --spider http://127.0.0.1/manifest.webmanifest || exit 1

# SIGQUIT : arrêt "gracieux" de Nginx (finit les requêtes en cours).
STOPSIGNAL SIGQUIT
CMD ["nginx", "-g", "daemon off;"]
