# Digidoc PME — MVP de traitement documentaire automatisé

Plateforme SaaS de traitement de documents (factures, devis, bons de livraison)
pour PME : **capture mobile (PWA) → OCR + VLM (Qwen 2.5-VL) → validation humaine
→ suivi** avec machine à états stricte.

| Couche | Technologies |
|---|---|
| API | Python 3.12 · Django 6.1 · Django REST Framework · `django-fsm` |
| Asynchrone | Celery 5.7 · Redis (2 files : `HIGH_PRIORITY` / `NORMAL_PRIORITY`) |
| Données | PostgreSQL 17 (`raw_json_data` en **JSONB** + index GIN) |
| Frontend | Vue 3 (Composition API, `<script setup>`) · Axios · Bootstrap 5 · `vite-plugin-pwa` (Workbox) |
| Déploiement | Docker multi-stage · Nginx · docker-compose |

![Dashboard](docs/screenshots/01-dashboard-desktop.png)

---

> **Démo clé en main** : `make demo` (ou `docker compose exec backend python manage.py demo_company --reset`)
> charge une PME fictive complète (~184 documents, images, File Watcher, vérité terrain) —
> guide détaillé : [`docs/DEMO.md`](docs/DEMO.md).
>
> **Disque & Docker** : `./scripts/docker-cleanup.sh` (simulation par défaut) — voir [`docs/DISK-CLEANUP.md`](docs/DISK-CLEANUP.md).
>
> **Fichiers de suivi** : [`TODO.md`](TODO.md) (reste à faire, priorisé) ·
> [`HANDOFF.md`](HANDOFF.md) (reprise de projet, état actuel) ·
> [`NOTE.md`](NOTE.md) (pièges django-fsm 5 / Celery / PWA / Nginx et procédures).

## 1. Démarrage rapide (Docker)

```bash
cp .env.example .env          # puis changer les mots de passe / la SECRET_KEY
docker compose up -d --build
```

> Sur une machine où BuildKit est indisponible (ou `up --build` échoue à marquer
> les images), construire d'abord :
> `DOCKER_BUILDKIT=0 docker build -q -t digidoc-pme/backend:latest ./backend`
> et `-t digidoc-pme/frontend:latest ./frontend`, puis `docker compose up -d --no-build`.

| URL | Service |
|---|---|
| **http://localhost** | PWA Vue (Nginx) — dashboard, upload, vérification |
| http://localhost:8000/api/documents/ | API REST (accès direct) |
| http://localhost:8000/admin/ | Administration Django (`admin` / mot de passe du `.env`) — fichiers statiques servis par Django en DEBUG, par Nginx en prod |
| http://localhost:5555 | Flower (profil `monitoring`) |

> Si le port 80 est déjà pris : `FRONTEND_PORT=8080 docker compose up -d`.
> Les ports `POSTGRES_PORT`, `BACKEND_PORT`, `FLOWER_PORT` sont réglables de la même façon.

Vérification de l'installation :

```bash
docker compose ps                     # 7 services "healthy"
curl http://localhost/api/version/      # public ; le reste de l'API exige un JWT
```

### Tester le pipeline de bout en bout

```bash
# 0) Obtenir un JWT (compte rattaché à une organisation, cf. admin › Organisations)
TOKEN=$(curl -s -X POST http://localhost/api/token/ -H "Content-Type: application/json" \
  -d '{"username":"admin","password":"<mot de passe>"}' | python3 -c "import sys,json; print(json.load(sys.stdin)['access'])")

# 1) Upload via l'API (file HIGH_PRIORITY)
curl -X POST http://localhost/api/documents/upload/ \
  -H "Authorization: Bearer $TOKEN" \
  -F "file=@/chemin/vers/facture.jpg" -F "source=PWA" -F "document_type=invoice"

# 2) Le worker HIGH traite le document (PENDING -> PROCESSING -> SUBMITTED)
docker compose logs -f celery-worker-high

# 3) File Watcher : déposer un fichier dans le volume surveillé
docker compose cp facture.jpg watcher:/data/inbox/

# 4) Validation humaine (verrouillée par la FSM : 2e appel -> 409)
curl -X POST http://localhost/api/documents/invoice/1/transition/ \
  -H "Content-Type: application/json" -d '{"action":"verify"}'
```

## 2. Développement local (sans Docker)

```bash
make install-backend        # venv .venv-dev + dépendances
make install-frontend       # npm install
# (optionnel : sans backend/.env, SQLite + DEBUG=False sont utilisés)

# Terminal 1 — API
make dev-backend
# Terminal 2 — worker priorité haute
make dev-celery-high
# Terminal 3 — worker priorité normale
make dev-celery-normal
# Terminal 4 — frontend (proxy /api -> :8000)
make dev-frontend           # http://localhost:5173

make seed                   # 20 documents de démonstration dans tous les états
make test                   # 37 tests pytest
```

Sans Redis (démo rapide), forcer l'exécution synchrone : `CELERY_TASK_ALWAYS_EAGER=true make dev-backend`.

### Tests

```bash
cd backend && ../.venv-dev/bin/python -m pytest -q
# 37 passed — FSM, API (upload/routage/liste/filtres/transitions), tâches Celery
```

## 3. Architecture

```
digiDocPME/
├── backend/                    Django + DRF + Celery
│   ├── config/                 settings, urls, celery.py, wsgi/asgi
│   ├── documents/
│   │   ├── models.py           Document (abstrait, FSM) + Invoice/Quote/DeliveryNote
│   │   │                       + DocumentLineItem (FK générique) + DocumentStatusLog
│   │   ├── tasks.py            process_document (OCR/VLM simulé, retries bornés)
│   │   ├── ai_pipeline.py      point d'entrée : modes "mock" (démo) et "real"
│   │   ├── ai_real.py          mode "real" : PyMuPDF -> PaddleOCR -> Qwen2.5-VL (vLLM)
│   │   ├── tenancy.py          isolation multi-tenant (organisation de l'utilisateur)
│   │   ├── services.py         routage source -> file Celery, création de document
│   │   ├── serializers.py      validation d'upload (MIME/magic bytes/taille)
│   │   ├── views.py            upload, liste paginée filtrée, détail, transitions
│   │   ├── signals.py          side-effects FSM : journal d'audit + notification
│   │   ├── admin.py            inspection JSONB, lignes, historique
│   │   ├── management/commands/watch_inbox.py   File Watcher (dédoublonné SHA-256)
│   │   ├── migrations/         0001 (schéma + index GIN JSONB), 0002 (watcher)
│   │   └── tests/              test_fsm.py, test_tasks.py, test_api.py
│   ├── Dockerfile              multi-stage, utilisateur non-root
│   └── entrypoint.sh           attente DB/Redis, migrate, superuser, exec CMD
├── frontend/                   Vue 3 + PWA
│   ├── src/views/              Dashboard.vue, Upload.vue, DocumentDetail.vue
│   ├── src/services/           api.js (Axios + intercepteurs JWT), auth.js, uploadQueue.js
│   ├── src/registerServiceWorker.js
│   ├── public/manifest.webmanifest, public/icons/*
│   ├── vite.config.js          VitePWA / Workbox : précache, NetworkFirst API
│   ├── nginx/default.conf      SPA + proxy /api /media /static
│   └── Dockerfile              node build -> nginx:alpine (non-root)
├── docker/postgres/init.sql    extensions pg_trgm / unaccent, réglages
├── docker-compose.yml          db, redis, backend, 2 workers, watcher, frontend, flower
├── Makefile · .env.example · docs/
```

## 4. Machine à états (`django-fsm`)

```
PENDING ──process()──▶ PROCESSING ──submit()──▶ SUBMITTED ──verify()──▶ VERIFIED
                          └───────────────────────┴──reject()──────────▶ REJECTED
```

* `status` est un `FSMField(protected=True)` : `doc.status = "VERIFIED"` lève
  `AttributeError` ; seule une transition peut faire avancer l'état.
* Chaque transition déclenche le signal `post_transition` → `signals.py` écrit une
  ligne dans **`DocumentStatusLog`** (ancien/nouvel état, acteur, date) et émet
  une notification (log structuré, extensible e-mail/push/webhook).
* Side-effects métier : une facture validée avec date d'émission mais sans
  échéance est complétée à J+30 ; un bon de livraison validé reçoit sa date de
  réception.
* Erreurs d'IA : `extract_document` lève `ExtractionError` (fichier corrompu) →
  `REJECTED` immédiat. Erreur transitoire (GPU timeout, I/O) → retour en
  `PENDING`, `retry_count += 1`, re-enfilage avec backoff (10 s, 20 s, 40 s),
  puis `REJECTED` après 3 tentatives.

## 5. Files Celery : pourquoi deux workers

Redis n'a pas de vraie priorité de file. Le routage est donc **physique** :

| Source | File | Consommé par | Priorité `apply_async` |
|---|---|---|---|
| PWA (photo mobile) | `HIGH_PRIORITY` | `celery-worker-high` (4 process) | 0 |
| Watcher / lots | `NORMAL_PRIORITY` | `celery-worker-normal` (2 process) | 5 |

Un backlog de 10 000 scans ne peut jamais retarder un upload mobile : ils ne
sont pas consommés par le même processus. (`services.queue_for()` est l'unique
endroit qui applique la règle.)

## 6. API REST

| Méthode | Route | Description |
|---|---|---|
| `POST` | `/api/documents/upload/` | `file`, `source` (`PWA`\|`WATCHER`), `document_type` (`invoice`\|`quote`\|`delivery_note`) → `201` `{document, task_id, queue}` |
| `GET` | `/api/documents/` | Liste paginée : `status`(`A,B`), `type`, `source`, `date_from`, `date_to`, `search`, `ordering`, `page`, `page_size` |
| `GET` | `/api/documents/stats/` | Compteurs par statut / type (cartes du dashboard) |
| `GET` | `/api/documents/choices/` | Libellés statuts / types / sources |
| `GET` | `/api/documents/<slug>/<id>/` | Détail : JSONB, lignes, champs métier, historique, transitions disponibles |
| `POST` | `/api/documents/<slug>/<id>/transition/` | `{"action": "verify"\|"reject", "reason": "…"}` — `409` si transition interdite |

`slug` = `invoice` · `quote` · `delivery-note`. Le couple (type, id) est
obligatoire : les séquences d'identifiants sont indépendantes par table.

## 7. Frontend & PWA

* **Axios** (`src/services/api.js`) : intercepteur de requête ajoutant
  `Authorization: Bearer <JWT>` (SimpleJWT, écran `/login`), intercepteur de
  réponse avec **refresh automatique sur 401** (`/api/token/refresh/`), retour à
  l'écran de connexion si la session a expiré, et messages d'erreur DRF lisibles.
* **Dashboard** : cartes d'agrégats, recherche debouncée, filtres statut/type/dates,
  pagination serveur, rafraîchissement automatique pendant le traitement,
  tableau qui devient des cartes sur mobile.
* **Upload** : bouton « Prendre une photo » → `getUserMedia({ video: { facingMode: { ideal: 'environment' } } })`,
  capture dans un `<canvas>` puis `toBlob('image/jpeg')` (redimensionné à 2000 px),
  + choix de fichier (`capture="environment"` pour la caméra native mobile) + glisser-déposer.
* **Hors ligne** : la file d'attente `IndexedDB` (`uploadQueue.js`) conserve les
  photos si le réseau tombe et les renvoie à la reconnexion (`online` + toutes
  les 30 s).
* **Service Worker** (`vite-plugin-pwa`, mode `generateSW`) :
  - précache du shell (24 entrées) → l'application s'ouvre **hors ligne**
    (vérifié dans Chromium : rechargement de `/upload` en mode offline OK) ;
  - `navigateFallback: index.html` (SPA), avec exclusion de `/api/`, `/media/`, `/admin/` ;
  - runtime caching : API `NetworkFirst` (5 s de timeout), médias `CacheFirst` ;
  - `registerType: 'autoUpdate'` + bandeau « nouvelle version disponible ».
* **Manifest** (`public/manifest.webmanifest`) : nom, icônes 192/512 + maskable,
  `display: standalone`, raccourcis « Scanner », thème `#0d6efd`.

### Caméra : rappel important

`navigator.mediaDevices.getUserMedia` **exige un contexte sécurisé** : HTTPS (ou
`http://localhost`). Un phone qui ouvre `http://192.168.x.x:5173` ne pourra pas
accéder à la caméra. Solutions : tunnel (Cloudflare Tunnel, ngrok) ou certificat
local `mkcert`. Les erreurs `NotAllowedError`, `NotFoundError`, `NotReadableError`
sont expliquées à l'utilisateur, avec repli sur l'input fichier.

## 8. Pipeline IA

`ai_pipeline.extract_document()` expose un contrat unique
(`ExtractionResult(document_type, payload, confidence, status)`).

* `PROCESSING_MODE=mock` (défaut) : JSON structuré stable dérivé du SHA-256 du
  fichier. Confiance < 80 % → `PARTIAL` et champ `due_date` volontairement absent
  (l'opérateur le complète : Human-in-the-Loop).
* `PROCESSING_MODE=real` : squelette PDF→images (PyMuPDF) → PaddleOCR → Qwen 2.5-VL
  (serveur compatible OpenAI / vLLM avec JSON guidé). Dépendances non installées
  par défaut (GPU requis).

## 9. Sécurité

* Conteneurs backend et frontend en **utilisateur non-root** ; `tini` comme PID 1 (SIGTERM propre).
* Uploads validés côté serveur : extension, type MIME, **magic bytes**, taille ≤ 20 Mo ;
  fichiers stockés sous un nom UUID et jamais exécutés (`nosniff`, `default_type octet-stream`).
* `DISALLOWED_HOSTS`, CORS restreint, CSRF Django, en-têtes Nginx (`X-Frame-Options`,
  `Referrer-Policy`, `Permissions-Policy: camera=(self)`).
* PostgreSQL/Redis non exposés hors de `127.0.0.1` (Redis n'a pas de port publié).

## 10. Évolutions recommandées (hors MVP)

1. **Rôles** (opérateur / validateur) au sein d'une organisation — le JWT et
   l'isolation multi-tenant sont en place (P0 du TODO).
2. **UUID global** sur Document (supprime l'ambiguïté `id` entre tables et simplifie les tâches).
3. **HITL complet** : édition des champs extraits (`PATCH`) avant `verify`.
4. **WebSocket / SSE** au lieu du polling pour la progression.
5. **Observabilité** : Flower (inclus), Prometheus + Grafana sur `celery_queue_length`,
   log JSON, Sentry.
6. **Sécurité runtime compose** : `read_only: true` + `tmpfs`, limites CPU/mémoire.
7. **Report d'accessibilité** : labels sur tous les champs de date, navigation clavier.

## 11. Versionnement

```bash
git log --oneline -1          # a5a1aa3 feat: MVP Digidoc PME …
git tag -n1                   # v1.0.0
git describe --tags           # v1.0.0
```

- Version courante : **v1.0.2** · date de sortie : **2026-12-09**.
- Branche `main`, tag annoté `v1.0.2` sur la tête de branche.
- **Source unique de version** : `backend/documents/version.py` (alignée sur
  `frontend/package.json`), exposée par `GET /api/version/` et affichée dans :
  - la **navbar** (bouton « À propos » + badge `v1.0.2`),
  - la **barre de navigation mobile** (onglet « À propos »),
  - le **pied de page** (« version v1.0.2 · sortie le 09/12/2026 »),
  - la **modale « À propos »** (composants backend / frontend / pipeline IA),
  - l'**admin Django** (en-tête `v1.0.2` + pied de page « À propos » sur toutes les pages).
- Bump d'une version :
  ```bash
  ./scripts/bump-version.sh 1.1.0            # met à jour les fichiers, commit, crée le tag
  git push origin main --tags
  ```
- Ce qui **n'est pas** versionné (voir `.gitignore`) : `.env` réels, `.env.bak.*`,
  `node_modules/`, `dist/`, `.venv*/`, caches Python/pytest, `backend/media/`,
  `backend/staticfiles/`, `backend/.devdata/`, captures de travail `.local-tmp/`.
- Ce qui **est** versionné volontairement : `.env.example`, `frontend/public/icons`
  (PNG de la PWA), `docs/screenshots/`, `docs/cahier de charge…`, `scripts/`.

Publier sur un dépôt distant :

```bash
git remote add origin <url>
git push -u origin main --tags
```

## 12. Captures

| Mobile | Upload | Vérification |
|---|---|---|
| ![mobile](docs/screenshots/02-dashboard-mobile.png) | ![upload](docs/screenshots/03-upload.png) | ![détail](docs/screenshots/04-document-detail.png) |
# as_digidoc_pme
