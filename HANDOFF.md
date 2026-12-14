# HANDOFF — Digidoc PME

> Reprise de projet : ce qu'il faut savoir en 5 minutes pour reprendre le code,
> le relancer et continuer sans re-deboguer ce qui a déjà été résolu.
> Date : 2026-12-09 · Auteur : agent IA (session DeepSeek Harness).

---

## 1. Où on en est

| Élément | État |
|---|---|
| Backend Django 6.1 + DRF + `django-fsm` 5.0.2 | ✅ complet, migré, testé |
| Celery 5.7 + Redis, 2 files + 2 workers | ✅ fonctionnel (routage vérifié) |
| PostgreSQL 17 (JSONB + GIN) | ✅ migré, données de démo présentes |
| Frontend Vue 3 + Bootstrap 5 + `vite-plugin-pwa` 2.0 | ✅ build, SW actif hors ligne |
| Docker (backend non-root, frontend nginx non-root) | ✅ 8 services (dont `celery-beat`, P1) |
| Tests backend | ✅ **106 passed** (`pytest`) |
| Authentification | ✅ JWT SimpleJWT (`/api/token/`), écran `/login` |
| Multi-tenant | ✅ `Organization` / `Membership`, API filtrée par organisation |
| Pipeline IA | ✅ `real` câblé (`ai_real.py`, testé avec VLM simulé) ; ⚠️ jamais exécuté sur GPU |
| HITL / reprise / corbeille | ✅ corrections `PATCH`, `reprocess`, corbeille + purge RGPD (celery-beat) |
| Identifiant document | ✅ `uuid` global (API + PWA `/documents/<uuid>`) |
| Temps réel | ✅ SSE `/api/events/` (Redis pub/sub) ; polling de secours |
| Notifications | ✅ e-mail + Web Push codés ; ⚠️ SMTP / VAPID à configurer, push non testé en navigateur |
| Upload hors ligne | ✅ Background Sync + file par utilisateur ; ⚠️ non testé en navigateur |
| Stack laissée démarrée | oui (voir §2) |

Détail des restes : `TODO.md`. Procédures & pièges : `NOTE.md` (à lire avant de toucher au code).
Doc produit : `README.md`.

## 2. Environnement de cette machine (spécifique !)

- Ports **80** et **5432** déjà occupés par d'autres projets → le `.env` local utilise :
  - `FRONTEND_PORT=18080` (PWA : http://127.0.0.1:18080)
  - `POSTGRES_PORT=15432` (accès psql de débogage uniquement)
  - `BACKEND_PORT=8000` (API directe), Flower non démarré (profil `monitoring`).
- `.env` local (non versionné) a des secrets de dev : `DJANGO_SECRET_KEY=dev-secret…`,
  `POSTGRES_PASSWORD=devpassword123`, superuser `admin` / `admin12345`, `DJANGO_DEBUG=True`.
- Docker : BuildKit inutilisable ici (cache `~/.docker` en lecture seule) →
  **toujours `DOCKER_BUILDKIT=0 docker compose build`** sur cette machine.
  Sur une machine normale, `docker compose build` (BuildKit) est préférable.
- npm : cache `~/.npm` en lecture seule → `npm install --cache "$PWD/.npm-cache"`
  (déjà fait : `frontend/node_modules` présent).
- venv local backend : `.venv-dev/` (Python 3.13 système ; l'image Docker est en 3.12).

## 2 bis. Version « À propos »

- Source unique : `backend/documents/version.py` (`APP_VERSION`, `RELEASE_DATE`) +
  `frontend/package.json` ; API `GET /api/version/` (publique).
- UI : navbar (bouton + badge), barre mobile (onglet), pied de page, modale
  `frontend/src/components/AboutModal.vue` ; admin Django (template
  `backend/config/templates/admin/base_site.html` + tags `docs_version`).
- Bump : `scripts/bump-version.sh X.Y.Z [date]` → fichiers + commit + tag annoté.
- Rappel build : `frontend/package.json` porte la version du bundle (Vite `define`).

## 2 ter. Ménage disque / Docker

- `./scripts/docker-cleanup.sh` (ou `make disk`) : audit + **simulation** ;
  `--apply` = projet seul, `--global --apply --images` = conteneurs arrêtés +
  images `<none>` de tous les projets (volumes conservés), `--volumes` = destructif.
- Le script ne lance pas `docker system df -v` (lent) sauf `--detail`.
- Diagnostic complet, chiffres avant/après : [`docs/DISK-CLEANUP.md`](docs/DISK-CLEANUP.md).
- ⚠️ Ce poste : nginx système sur :80, PostgreSQL système sur :5432 → `.env` avec
  `FRONTEND_PORT=18080` / `POSTGRES_PORT=15432`. Et le mot de passe PostgreSQL est
  figé dans le volume : si `.env` change, réaligner (ou `down -v`).

## 2 bis. Démo « PME fictive » (jeu de données prêt à montrer)

- Génération : `docker compose exec backend python manage.py demo_company --reset`
  (ou `make demo`) → **184 documents** fictifs (Atelier Levasseur SARL, 6 mois),
  10 fichiers déposés dans le File Watcher, manifeste de vérité terrain dans le
  volume `digidoc-demo-data` (`/data/demo/manifest.json`), audit : `--audit-only`.
- Fichiers clés : `documents/demo_dataset.py` (générateur déterministe),
  `documents/png.py` (justificatifs PNG sans dépendance),
  `documents/demo_ai.py` (simulateur IA : renvoie la vérité terrain au pipeline),
  `documents/management/commands/demo_company.py`, `docs/DEMO.md`.
- Isolation : les documents de démo portent `raw_json_data.demo_seed` ; `--reset`
  purge uniquement ceux-là (les documents issus de vrais uploads sont conservés).
- Le File Watcher dédoublonne par SHA-256 : `demo_company` alimente donc
  `WatcherRecord` avec les hash déposés (même comportement qu'en production),
  sinon chaque redémarrage du watcher créerait des copies.

## 2 quater. Administration Django

- URL locale : **http://localhost:8000/admin/** (API directe) ou
  **http://localhost:18080/admin/** (via Nginx, bloc `location /admin/` à décommenter
  dans `frontend/nginx/default.conf` si besoin).
- Identifiants du `.env` local : `admin` / `admin12345` (dev uniquement).
- Les CSS/JS de l'admin sont servis par Django en DEBUG depuis `STATIC_ROOT`
  (collecté par l'entrypoint) et par Nginx en production (`/static/`).
  Voir NOTE.md § 5.8 si la page s'affiche sans style.

## 2 quinquies. Git

- Dépôt local initialisé (branche `main`), commit `feat: MVP Digidoc PME…`, tag **`v1.0.0`**.
- Identité Git du poste : `Siabdel <siabdel58@gmail.com>` (configurée localement au dépôt).
- `.gitignore` couvre secrets (`.env*` sauf exemples), caches, `node_modules`, médias.
- Pour publier : `git remote add origin <url> && git push -u origin main --tags`.

## 3. Scénario de reprise (5 commandes)

```bash
cd digiDocPME
docker compose ps                          # doivent être "healthy"
curl -s http://127.0.0.1:18080/api/version/           # public (le reste exige un JWT)
cd backend && ../.venv-dev/bin/python -m pytest -q    # 106 passed
cd ../frontend && npm run build                        # OK (~2 s)
```

Reconstruire après un changement backend :

```bash
DOCKER_BUILDKIT=0 docker build -q -t digidoc-pme/backend:latest ./backend
docker compose up -d --no-build backend celery-worker-high celery-worker-normal watcher
```

> ⚠️ Le builder legacy (DOCKER_BUILDKIT=0) réutilise parfois la couche `COPY`
> d'une image précédente : vérifier que le code est bien à jour dans le conteneur
> (`docker compose exec backend grep -c <symbole> /app/documents/...`) et, en cas
> de doute, `docker compose up -d --force-recreate <service>`.

Après un changement frontend : idem avec `./frontend` → `digidoc-pme/frontend:latest` → `docker compose up -d --no-build frontend`.

> ⚠️ `docker compose up --build` sur cette machine **échoue** (BuildKit + tag
> écrasé en concurrence). Construire les images séparément puis `--no-build`.

## 4. Carte du code (points d'entrée)

| Je veux… | Fichier |
|---|---|
| Ajouter un état / une transition | `backend/documents/models.py` (`Document`, `TRANSITIONS`), puis `makemigrations` |
| Comprendre les side-effects | `backend/documents/signals.py` (signal `post_transition`) |
| Toucher au traitement IA | `backend/documents/tasks.py::process_document` → `ai_pipeline.py` |
| Modifier le routage des files | `backend/documents/services.py::queue_for` (seul endroit) |
| Endpoints API | `backend/documents/views.py` + `urls.py` |
| File Watcher | `backend/documents/management/commands/watch_inbox.py` |
| Dashboard / Upload / Détail | `frontend/src/views/*.vue` |
| Axios + JWT | `frontend/src/services/api.js` (`auth.js` pour le token) |
| Hors ligne | `frontend/src/services/uploadQueue.js` (IndexedDB) + `vite.config.js` (Workbox) |
| Icônes PWA | `frontend/scripts/generate-icons.mjs` (régénère les PNG sans dépendance) |
| Déploiement | `docker-compose.yml`, `backend/Dockerfile`, `frontend/Dockerfile`, `frontend/nginx/default.conf` |

## 5. Contrats à ne pas casser

1. **`process_document(doc_id, document_type)`** : garder les deux args positionnels.
   `test_api` et `services.enqueue_document` en dépendent.
2. **`document_type` API** = `invoice` | `quote` | `delivery_note` (snake_case côté
   API) ; **slug d'URL** = `invoice` | `quote` | `delivery-note` (voir `typeSlug()`).
3. **Réponse de liste** : `{count, next, previous, page, page_size, num_pages, results}`.
4. **Réponse d'upload** : `201 {document, task_id, queue}`.
5. **Sémantique de `POST /transition/`** : `409` si transition interdite (le frontend l'affiche).

## 6. Base de données de démonstration

11 documents dans tous les états (6 `SUBMITTED`, 3 `VERIFIED`, 2 `REJECTED`),
issus des tests de bout en bout. Pour repartir de zéro :

```bash
docker compose down -v            # ⚠️ supprime base + médias + inbox
docker compose up -d --no-build
docker compose exec backend python manage.py seed_demo --count 20
```

Pour créer un admin supplémentaire :

```bash
docker compose exec backend python manage.py createsuperuser
```

## 7. Historique des corrections notables (pour ne pas les défaire)

1. **django-fsm 5** : `FSMField(protected=True)` ⇒ `refresh_from_db()` lève
   AttributeError après transition → on utilise `Document.reload()`
   (`models.py`), et une instance qui a déjà transitionné ne peut plus en
   transitionner une seconde sans être rechargée (d'où les `realize()` dans les tests).
2. **Signaux** : receiver connecté dans `AppConfig.ready()` ⇒ garder une
   référence forte (`log_transition_handler`), sinon GC ⇒ plus d'audit.
3. **Retry Celery fiable** : `self.retry()` est perdu pour les exceptions
   picklables sous prefork ⇒ re-enfilage + `RequeuedSentinel` (`tasks.py`).
4. **`vite-plugin-pwa` v2** : le module virtuel est `virtual:pwa-register`
   (pas `/vue`), sinon build cassé.
5. **Nginx** : un `location` après le `server {}` n'est pas valide → `@backend_down`
   placé *dans* le bloc `server` ; `alias` + `^~` pour `/media/` et `/static/`.
6. **`python:3.12-slim`** : pas de `ps` ni `pgrep` ⇒ healthcheck du watcher via `/proc/1/cmdline`.
7. **Migration GIN** : `RunSQL` placé APRÈS les `CreateModel` et no-op hors PostgreSQL.

## 8. Personnes / décisions

- Le cahier des charges est dans `docs/cahier de charge plateforme dimaDocPME.md`
  (PDF + maquettes Gemini dans `docs/`).
- Décision : **service `vlm-inference`** volontairement absent du compose du MVP
  (pas de GPU) ; prévu en profil séparé à l'étape « pipeline réel ».
- Décision : pas de `django-filter` (filtrage écrit à la main dans `views.py`)
  pour garder les dépendances minimales.
