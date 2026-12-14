# NOTE — Pièges, décisions & procédures

> Notes techniques à conserver : chaque point ci-dessous a coûté du temps pendant
> la construction du MVP. Lire avant de modifier la FSM, Celery, la PWA ou Docker.

---

## 1. django-fsm 5.0.2 (différences avec les tutos publics)

### 1.1 Champ protégé ↔ `refresh_from_db()` cassé

`status = FSMField(protected=True, …)` interdit toute affectation directe. Après
un `save()`, Django **laisse** la valeur dans `__dict__` ; `refresh_from_db()`
fait ensuite `setattr(self, "status", …)` → **`AttributeError`**.

➡️ Utiliser **`Document.reload()`** (`backend/documents/models.py`), qui vide
le champ FSM avant de recopier les autres champs puis réinjecte le statut.

### 1.2 Une instance ne peut transitionner qu'UNE fois sans rechargement

`doc.process(); doc.save(); doc.submit()` sur la **même** instance lève
`AttributeError` (le descripteur `set_state` détecte que `status` est déjà dans
`__dict__`). Dans `tasks.process_document`, on recharge l'instance avant
`submit()` ; dans les tests, on utilise `realize(doc)` (`tests/factories.py`).

### 1.3 Méthodes de transition sans arguments

`@transition` exige des méthodes sans paramètre métier. Pour passer le motif de
rejet, on pose un **attribut sur l'instance** (`doc.last_transition_reason`) que
`signals.py` lit pour l'audit — même principe pour l'acteur (`_fsm_request_user`).

### 1.4 Nommage des transitions

`Meta` ne peut pas contenir d'attribut arbitraire (`TRANSITIONS` → TypeError).
La table des noms publics est donc un attribut de **classe** `Document.TRANSITIONS`,
lu via `Document.transition_name(action)`.

### 1.5 Signaux `post_transition` et garbage collector

Receiver décoré `@post_transition.connect` **mais défini dans un module importé
dynamiquement** (`ready()`) : Django ne garde qu'une *weakref*, le handler est
ramassé et le journal reste vide. ➡️ Connecter explicitement
`post_transition.connect(log_transition, dispatch_uid=…)` et conserver une
**référence forte** (`log_transition_handler`).

> Si un test « ne voit aucune ligne dans `DocumentStatusLog` », c'est 99 % ce piège.

---

## 2. Celery 5.7 + Redis

### 2.1 Priorité réelle = workers séparés

Redis n'ordonne pas les files. On route par **processus** :
`celery-worker-high -Q HIGH_PRIORITY`, `celery-worker-normal -Q NORMAL_PRIORITY`.
Règle unique dans `services.queue_for()` ; ne jamais dupliquer ailleurs.

### 2.2 Déclaration des files obligatoire

Sans `app.conf.task_queues` (objets `kombu.Queue`), `apply_async(queue=…)` échoue
et les workers ne déclarent rien. Déclarées dans `config/celery.py`, avec
`task_default_exchange = "documents"` / type `direct`.

### 2.3 `self.retry()` peut être silencieusement perdu (pool prefork)

Pour une exception **picklable** (`TimeoutError`, `OSError`), le worker renvoie
simplement le résultat d'erreur au Master : le retry ne part pas. Technologie
documentée par Celery : re-enfiler soi-même puis lever une **sentinelle
picklable** → `RequeuedSentinel` (`tasks.py::_handle_retryable_error`).
Le test `test_transient_error_requeues_then_rejects` verrouille ce comportement.

### 2.4 Le type « Bon de livraison » n'est pas toujours détecté

`_extract_mock()` choisit le type par pondération (70/20/10) : un fichier uploadé
en `delivery_note` peut être typé « facture ». C'est voulu (l'IA peut se tromper)
mais étonnant en démo → utiliser `seed_demo` ou forcer les données.

### 2.5 Test synchrone

`CELERY_TASK_ALWAYS_EAGER` est activé automatiquement sous `pytest` ou
`manage.py test` (`config/settings.py`). Pour un test manuel sans Redis :
`CELERY_TASK_ALWAYS_EAGER=true make dev-backend`.

---

## 3. PWA / Vue / Vite

### 3.1 Caméra : contexte sécurisé obligatoire

`navigator.mediaDevices.getUserMedia()` fonctionne uniquement sur **HTTPS** ou
`http://localhost`. Depuis un téléphone en LAN (`http://192.168.x.x:5173`), l'API
est `undefined`. Solutions :
- tunnel : `cloudflared tunnel --url http://localhost:5173` ou `ngrok http 5173` ;
- certificat local `mkcert` + `vite --https` ;
- en production : `docker compose` derrière Caddy/Traefik avec TLS.

`facingMode: { ideal: 'environment' }` (et non `exact`) : sinon échec sur un PC
sans caméra arrière. Le repli `input type=file capture="environment"` est toujours proposé.

### 3.2 `vite-plugin-pwa` v2 : module virtuel

Importer `virtual:pwa-register` (version Vanilla). `virtual:pwa-register/vue`
n'existe pas en v2 → build cassé. Le manifest est dans `public/` et référencé
à la main (`manifest: false` dans la config du plugin).

### 3.3 Vérifier le Service Worker hors ligne

```bash
npx vite preview --port 4173          # ou la stack Docker
# DevTools → Application → Service Workers ; ou en headless :
chromium --headless=new --no-sandbox --remote-debugging-port=9333 \
  --user-data-dir=/tmp/cdp about:blank
# puis CDP : Network.emulateNetworkConditions {offline:true} + Page.navigate
```
Résultat attendu : `/upload` se charge encore (précache 24 entrées).

### 3.4 Piège : `deliverynote` vs `delivery_note`

- l'**API** utilise `document_type = "delivery_note"` (cf. `DOCUMENT_TYPE_MODELS`) ;
- l'**URL** utilise le slug `delivery-note` ;
- `doc.document_type` (propriété) renvoie **`self._meta.model_name`** = `deliverynote`
  (nom du modèle Django).
Il ne faut donc **pas** utiliser `doc.document_type` comme clé de dictionnaire
frontend ou d'icône : toujours mapper via `typeSlug()` / `document_type` API.
(Un bug de ce type a été introduit puis corrigé sur `TypeIcon.vue`.)

### 3.5 Uploads hors ligne

`uploadQueue.js` stocke les `Blob` dans **IndexedDB** (localStorage ne les gère
pas), revoie sur `online` et toutes les 30 s ; les 4xx sont abandonnés, les
erreurs réseau conservés. Alternative : Background Sync Workbox (Chromium).

---

## 4. Docker / Nginx / Postgres

### 4.1 Build

- **BuildKit indisponible** sur cette machine (cache `~/.docker` RO) →
  `DOCKER_BUILDKIT=0 docker build -t digidoc-pme/backend:latest ./backend`.
- `docker compose up --build` enchaîne un build par service : les images se
  marquent en concurrence (`AlreadyExists`). Plus fiable : construire chaque
  image puis `docker compose up -d --no-build`.
- `RUN --mount=type=cache` et `# syntax=` supprimés : non supportés par le builder legacy.

### 4.2 Nginx

- `location` **après** le bloc `server {}` → `"location" directive is not allowed
  here`. La page 502 est un `location @backend_down` **dans** le server.
- Nginx exécuté en user `nginx` dans l'image → pas de port privilégié depuis
  le conteneur (on écoute sur 80, publié par compose).
- Servir les médias : `location ^~ /media/ { alias /var/www/media/; }` ; d'où le
  volume `media_data` monté **en lecture seule** sur le conteneur frontend.
- `client_max_body_size 25m` doit rester > la limite Django (20 Mo).

### 4.3 Healthchecks

- `python:3.12-slim` n'a **ni `ps` ni `pgrep`** → healthcheck du watcher :
  `kill -0 1 && grep -q watch_inbox /proc/1/cmdline`.
- Workers : `celery -A config inspect ping -d high@$HOSTNAME` (le `$$` dans compose
  échappe le `$` pour le shell du conteneur).

### 4.4 PostgreSQL : le type JSONB et l'index GIN

- `models.JSONField` → **`jsonb`** sur PostgreSQL (jamais `json`).
- L'index GIN est créé par `RunSQL` dans `documents/migrations/0001_initial.py`,
  **après** les `CreateModel` (sinon `relation does not exist`), et **no-op hors
  PostgreSQL** (SQLite en test). `CREATE INDEX … USING gin` n'accepte pas
  `IF NOT EXISTS` sous forme de contrainte : la classe `GINIndexIfPostgres`
  vérifie `schema_editor.connection.vendor`.
- Vérifier :

```bash
docker compose exec db psql -U digidoc -d digidoc -c "\d documents_invoice" | grep gin
docker compose exec db psql -U digidoc -d digidoc -c "EXPLAIN SELECT * FROM documents_invoice WHERE raw_json_data @> '{\"document_type\":\"invoice\"}';"
```

---

## 5. Procédures

### 5.1 Relancer / mettre à jour la stack

```bash
cd digiDocPME
docker compose ps                                  # tout doit être "healthy"
docker compose logs -f --tail=100 backend          # diagnostic en cas d'unhealthy
docker compose up -d --no-build                    # redémarrer sans rebuild
```

### 5.2 Rebuild après modification

| Modification | Commandes |
|---|---|
| Backend (`backend/**`) | `DOCKER_BUILDKIT=0 docker build -q -t digidoc-pme/backend:latest ./backend` puis `docker compose up -d --no-build backend celery-worker-high celery-worker-normal watcher` |
| Frontend (`frontend/src|public|vite.config.js`) | `DOCKER_BUILDKIT=0 docker build -q -t digidoc-pme/frontend:latest ./frontend` puis `docker compose up -d --no-build frontend` |
| `docker-compose.yml` / `.env` | `docker compose up -d --no-build` (pas de rebuild nécessaire) |
| Migration Django | rebuild backend → il est appliqué par `entrypoint.sh` au démarrage |

Forcer le navigateur à voir la nouvelle version : recharger (le SW est en
`autoUpdate`) ou DevTools → Application → « Update » / Unregister.

### 5.3 Arrêt / redémarrage de la stack

```bash
docker compose stop            # arrêt sans suppression des conteneurs
docker compose down            # suppression des conteneurs — VOLUMES conservés
docker compose down -v         # ⚠️ DESTRUIT base, médias, inbox, redis
```

Redémarrer l'ensemble :

```bash
docker compose down --remove-orphans && docker compose up -d --no-build
```

### 5.4 Corrections si un service ne démarre pas

| Symptôme | Cause fréquente | Correctif |
|---|---|---|
| `backend` unhealthy au démarrage | DB pas encore prête / migration en échec | `docker compose logs backend` ; l'`entrypoint.sh` attend `db:5432` ; vérifier `DATABASE_URL` |
| `frontend` redémarre en boucle | `nginx: [emerg] …` (syntaxe conf) | `docker compose logs frontend` ; tester la conf avec `nginx -t` |
| worker ne consomme rien | file jamais déclarée / mauvais nom | logs `celery-worker-*` ; `celery -A config inspect active_queues` |
| document bloqué en `PENDING` | worker arrêté ou erreur de routage | `docker compose logs celery-worker-high` ; vérifier `services.queue_for()` |
| panne de port | port hôte occupé | changer `FRONTEND_PORT` / `POSTGRES_PORT` / `BACKEND_PORT` dans `.env` |

### 5.5 Philosophie des données

`docker compose down` **conserve** les données : les volumes sont nommés
(`digidoc-postgres-data`, `digidoc-media`, `digidoc-inbox`…) et recréés à
l'identique au `up` suivant. Seul `down -v` les supprime.

### 5.6 Vérifications rapides

```bash
# JWT (l'API exige une authentification depuis la mise en place du P0)
TOKEN=$(curl -s -X POST http://127.0.0.1:18080/api/token/ -H "Content-Type: application/json" \
  -d '{"username":"admin","password":"<mot de passe>"}' | python3 -c "import sys,json; print(json.load(sys.stdin)['access'])")
# santé
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:18080/api/documents/stats/
# upload puis suivre l'état
curl -s -X POST http://127.0.0.1:18080/api/documents/upload/ \
  -H "Authorization: Bearer $TOKEN" \
  -F "file=@photo.jpg" -F "source=PWA" -F "document_type=invoice"
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:18080/api/documents/invoice/1/ | python3 -m json.tool
# tests
cd backend && ../.venv-dev/bin/python -m pytest -q
# build frontend à sec
cd frontend && npm run build
```

### 5.7 Démo « PME fictive »

```bash
docker compose exec backend python manage.py demo_company --reset   # ou make demo
docker compose exec backend python manage.py demo_company --audit-only
docker compose exec backend python manage.py demo_company --clean
```

Détails dans [`docs/DEMO.md`](docs/DEMO.md). Points à connaître :

- le volume `digidoc-demo-data` contient le manifeste de vérité terrain ;
- `DEMO_AI_ENABLED=true` : `documents/demo_ai.py` renvoie le JSON attendu au pipeline
  (identification par SHA-256, puis par le **titre interne PNG** si le fichier est
  renommé). Mettre `false` en production ;
- le rendu PNG est **déterministe** (`documents/png.py`) : mêmes entrées = mêmes octets,
  ce qui permet de rejouer un fichier à l'identique (doublon détecté) ;
- la génération est **idempotente** (purge du jeu précédent via `DemoDataset`) et
  transactionnelle : si elle échoue, l'ancien jeu reste intact ;
- le File Watcher dédoublonne par SHA-256 **en mémoire de base** (`WatcherRecord`) :
  `demo_company` enregistre les hash déposés, sinon ils seraient ré-ingérés en
  copie au redémarrage du watcher ;
- `documents/png.py` doit rester **déterministe** : ne jamais y mettre d'horodatage,
  sinon le même document rejoué n'est plus reconnu comme doublon ;
- builder legacy : une couche `COPY` peut être réutilisée d'une image précédente ;
  contrôler le code dans le conteneur (`grep` sur un symbole récent) après un build.

### 5.8 Admin « cassé » (CSS/JS 404 sur :8000/admin/)

Symptôme : la page `/admin/` s'affiche sans style. Cause : **les fichiers
statiques ne sont pas servis par Django en mode DEBUG** (404 sur
`/static/admin/css/base.css`). Par défaut, `runserver` les sert tout seul à
partir des `static/` des apps ; **sous Gunicorn, cette magie n'existe pas** :
il faut soit `collectstatic` + une route `/static/`, soit un reverse proxy.

Correctifs appliqués :

- `STATIC_URL = "/static/"` (URL absolue — sans la barre initiale, l'admin
  génère des liens relatifs qui cassent hors de `/admin/`) ;
- `config/urls.py` : en `DEBUG`, route `/static/` vers `STATIC_ROOT`
  (sauf si Whitenoise est ajouté) ;
- `entrypoint.sh` exécute déjà `collectstatic` au démarrage du service backend.

Vérification :

```bash
curl -o /dev/null -s -w "%{http_code}\n" http://localhost:8000/static/admin/css/base.css   # 200
# via Nginx (prod, volumes static_data) :
curl -o /dev/null -s -w "%{http_code}\n" http://localhost:18080/static/admin/css/base.css    # 200
```

Alternative production recommandée : ajouter `whitenoise` (middleware +
`CompressedManifestStaticFilesStorage`) pour que Gunicorn serve lui-même les
statiques, sans dépendre de Nginx ni de DEBUG.

### 5.9 Ménage Docker (poste partagé)

```bash
make disk                    # audit + simulation (rien n'est supprimé)
make clean-docker            # projet uniquement : images <none> du projet, digidoc-test-*
make clean-docker-global     # ⚠️ tous projets : conteneurs arrêtés + <none> (volumes conservés)
```

Détails et chiffres : [`docs/DISK-CLEANUP.md`](docs/DISK-CLEANUP.md).
Règles : ne jamais lancer `docker system prune -a --volumes` (données des autres
projets) ; `docker system df -v` est lent (> 1 min) — le script le met en cache
une fois par exécution.

### 5.10 Réinitialiser les données de démo

```bash
docker compose down -v && docker compose up -d --no-build
docker compose exec backend python manage.py demo_company --reset   # PME fictive complète
# ou, jeu minimaliste :
docker compose exec backend python manage.py seed_demo --count 20
```

---

## 6. Décisions d'architecture à retenir

- **`document_type` dans la tâche** : les séquences d'`id` sont indépendantes
  par table ; `process_document(doc_id, document_type)` est la garde contre
  l'ambiguïté (cf. `test_document_type_disambiguates_ids`).
- **Upload en deux temps** : création transactionnelle puis
  `transaction.on_commit(enqueue)` pour qu'un worker ne lise jamais un document
  invisible. Sous pytest, écrire les tests avec la fixture
  `django_capture_on_commit_callbacks(execute=True)`.
- **Erreurs IA** : `ExtractionError` (non récupérable) ⇒ `REJECTED` immédiat ;
  toute autre exception ⇒ retour `PENDING` + re-enfilage + `retry_count`.
  Pas d'état `ERROR` dans le MVP (décision du cahier des charges).
- **Le compteur `retry_count`** est incrémenté à chaque échec **et** conservé au rejet final
  (test : `== MAX_RETRIES + 1`).

---

## 7. Commandes de dépannage utiles

```bash
docker compose exec backend python manage.py check --deploy
docker compose exec backend python manage.py showmigrations documents
docker compose exec redis redis-cli -n 0 keys '*'            # messages en file
docker compose exec redis redis-cli -n 0 llen HIGH_PRIORITY   # backlog haute priorité
docker compose exec celery-worker-high celery -A config inspect registered
docker compose exec backend python manage.py shell -c "
from documents.models import Invoice; print(Invoice.objects.filter(status='PENDING').count())"
```
