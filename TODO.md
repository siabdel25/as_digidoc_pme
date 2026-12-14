# TODO — Digidoc PME (MVP livré, reste à faire)

> État au 2026-12-14. Le MVP est **fonctionnel et vérifié** (86 tests pytest,
> stack Docker 7 services `healthy`, parcours PWA → Celery → HITL testé).
> Ce fichier liste ce qui a été **volontairement laissé hors périmètre** ou
> simule, par ordre de priorité.

Légende : `[ ]` à faire · `[x]` fait · `[~]` partiel / squelette en place.

---

## 🔴 P0 — Bloquant avant toute mise en production

- [x] **Authentification réelle (JWT)** — SimpleJWT : `POST /api/token/`,
  `POST /api/token/refresh/`, `GET /api/me/` ; `IsAuthenticated` par défaut
  (seul `/api/version/` reste public). Middleware `dev-mvp-token` supprimé.
  Frontend : écran `/login`, garde du routeur, menu utilisateur + déconnexion
  (vide aussi les caches API/médias du Service Worker).
- [x] **Multi-tenant** — modèles `Organization` / `Membership` (un utilisateur =
  une organisation), FK `organization` sur les 3 documents, filtrage de la liste,
  du détail, des stats, des transitions et de l'upload (`documents/tenancy.py`).
  Document d'une autre organisation -> 404 ; compte sans organisation -> 403.
  Migrations 0004–0006 : documents et utilisateurs existants rattachés à
  l'organisation par défaut (vérifié sur une copie de la base PostgreSQL).
  Watcher / démo -> organisation `DEFAULT_ORGANIZATION_SLUG`.
- [~] **Pipeline IA réel (`PROCESSING_MODE=real`)** — `documents/ai_real.py` :
  PyMuPDF / Pillow -> PaddleOCR (optionnel) -> Qwen 2.5-VL (vLLM, JSON contraint
  par schéma) -> normalisation, contrôles de cohérence, score de confiance.
  VLM injoignable = retry, réponse inexploitable = REJECTED. Service compose
  `vlm-inference` (profil `gpu`), image backend `BACKEND_INSTALL_GROUP=ai`.
  Testé avec un VLM **simulé** (23 tests). Reste :
  - [ ] installer `nvidia-container-toolkit` sur l'hôte (Docker n'a pas de runtime NVIDIA) ;
  - [ ] premier run réel : `docker compose --profile gpu up -d` (≈ 7 Go de modèle
    + image vLLM : prévoir l'espace disque) puis calibrer le seuil de confiance
    sur de vrais scans ;
  - [ ] valider le build `INSTALL_GROUP=ai` (paddlepaddle, non construit ici).
- [~] **Secrets** — `scripts/generate-secrets.sh [--write] [--include-db]` ;
  Django refuse de démarrer en `DEBUG=False` avec une clé de démonstration ;
  plus de mot de passe `admin` par défaut dans le compose (superuser, Flower).
  - [ ] lancer le script sur l'environnement cible (le `.env` local n'a pas été modifié).

## 🟠 P1 — Robustesse produit

- [ ] **HITL complet** : édition des champs extraits avant `verify`
  (`PATCH /api/documents/<slug>/<id>/` + formulaire éditable dans `DocumentDetail.vue`).
  Aujourd'hui on peut seulement valider ou rejeter.
- [ ] **UUID global** sur `Document` : supprime l'ambiguïté d'`id` entre les trois
  tables (d'où le couple `(type, id)` dans l'API et l'argument `document_type` de la tâche).
- [ ] **Reprise d'un document `REJECTED`** : la tâche `reprocess_document` existe
  mais n'est branchée ni à l'API ni à l'UI (rôle `Meta.TRANSITIONS` déjà en place,
  voir `Document.transition_name()`).
- [ ] **Notification réelle** : `signals.notify_transition()` ne fait qu'un log.
  Brancher e-mail (submit/reject) et push PWA (Web Push) sur `POST_TRANSITION`.
- [ ] **Upload PWA hors-ligne** : `IndexedDB` (`uploadQueue.js`) fonctionne, mais
  la reprise dépend d'un onglet ouvert. Passer à **Background Sync** Workbox
  (Chromium) ou file Flutter/Service Worker en production.
- [ ] **Progression temps réel** : remplacer le polling 5 s (dashboard) / 3 s
  (détail) par du SSE ou WebSocket.
- [ ] **Suppression / corbeille** de documents et rétention RGPD (durée de
  conservation, purge des médias).

## 🟡 P2 — Qualité, sécurité, exploitation

- [ ] Revalider un `docker compose down` / `up` complet avec la config actuelle
  (les tests ont été faits `up -d` service par service : `up -d` global).
  Voir procédure dans NOTE.md § « Arrêt / redémarrage de la stack ».
- [ ] **Durcissement compose** : `read_only: true`, `tmpfs: /tmp`, limites
  `cpus`/`mem_limit`, `security_opt: no-new-privileges`.
- [ ] **Observabilité** : Flower (déjà présent, profil `monitoring`), Prometheus +
  Grafana sur `celery_queue_length` et `documents_service.latency`, Sentry DSN.
- [ ] **Tests frontend** : Vitest + Playwright (upload, offline, transitions).
  Aujourd'hui seul le backend a des tests (86 : API, auth/tenancy, FSM, tâches, IA réelle simulée, démo).
- [ ] **Tests d'intégration Celery réels** : une CI `docker compose up` +
  upload + attente `SUBMITTED`.
- [ ] **PostgreSQL** : index GIN déjà en place (`raw_json_data`, migration 0001).
  Ajouter des **vues matérialisées** de reporting (cahier des charges « Analytics DB »).
- [ ] **Export reporting (Pandas)** asynchrone mentionné dans le cahier des charges : non implémenté.
- [ ] **Accessibilité** : labels explicites des champs `type="date"`, contraste,
  navigation clavier (le tableau mobile devient des cartes).
- [ ] **i18n** : libellés FR codés en dur ; prévoir `django-modeltranslation` /
  `vue-i18n` pour un marché FR/MA bilingue.

## 🟢 P3 — Confort & évolutions

- [ ] Séparer les `document_type` : aujourd'hui le label « Bon de livraison » est
  exposé sous `delivery_note` côté API, mais la clé interne du modèle est
  `deliverynote` (voir NOTE.md § « Piège : clé `deliverynote` »). Unifier si on
  renomme la table.
- [ ] `graph_transitions` nécessite `pip install graphviz` (non présent en prod) :
  ajouter un extra `dev` ou documenter.
- [ ] Déploiement HTTPS automatique (Caddy/Traefik) — indispensable pour
  `getUserMedia` sur téléphone (voir NOTE.md § « Caméra »).
- [ ] CI/CD GitLab/GitHub : lint (`ruff`, `eslint`), build images, push registry,
  déploiement compose.

---

## 🟢 Environnement de dev

- [ ] Basculer le `.env.example` sur `FRONTEND_PORT=18080` / `POSTGRES_PORT=15432`
  si l'on veut un démarrage sans conflit sur un poste qui a déjà nginx + PostgreSQL.
- [ ] Purger le cache buildx global (`docker builder prune -a`, jusqu'à 15 G) au
  prochain gros rebuild — non fait pour garder des builds rapides.
- [ ] Côté `/home` (94 %) : `~/.cache` (25 G) et `~/.npm` (4,9 G) — à trier manuellement.

## 🟢 Démo (suite possible)

- [ ] Scans réels anonymisés dans `demo-data/documents` pour exercer l'OCR réel
  (le mode mock ne teste pas PaddleOCR/Qwen).
- [ ] Écran « À propos de la démo » dans l'UI (bouton « charger le jeu fictif »
  réservé aux superusers, via un endpoint admin `POST /api/demo/reset/`).
- [ ] Export CSV/Excel du manifeste de vérité terrain depuis l'interface.

## ✅ Fait (pour mémoire)

- [x] Modèle abstrait `Document` FSM (`django-fsm` 5), `Invoice`/`Quote`/`DeliveryNote`,
  `DocumentLineItem` (FK générique), `DocumentStatusLog` (audit).
- [x] `raw_json_data` JSONB + index GIN (PostgreSQL) ; migration compatible SQLite.
- [x] Celery 2 files (`HIGH_PRIORITY` / `NORMAL_PRIORITY`), 2 workers dédiés,
  `process_document` idempotente, retries bornés avec re-enfilage fiable.
- [x] API upload / liste paginée filtrée / stats / détail / transitions (409 si illégale).
- [x] File Watcher (`manage.py watch_inbox`, dédoublonné SHA-256).
- [x] PWA Vue 3 : Dashboard, Upload (caméra `getUserMedia`), Détail HITL ; manifest + SW
  (vérifié hors ligne dans Chromium) ; file IndexedDB.
- [x] Dockerfile multi-stage (backend non-root, frontend nginx non-root), compose complet,
  `entrypoint.sh`, `Makefile`, README, 50 tests.
- [x] Démo « PME fictive » : `manage.py demo_company` (184 documents, images PNG,
  File Watcher, manifeste de vérité terrain, simulateur IA, audit, idempotence).
