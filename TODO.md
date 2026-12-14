# TODO — Digidoc PME (MVP livré, reste à faire)

> État au 2026-12-14. Le MVP est **fonctionnel et vérifié** (106 tests pytest,
> stack Docker `healthy`, parcours PWA → Celery → HITL testé). P0 et P1 livrés
> (P1 : 8 services avec `celery-beat`).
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

- [x] **HITL complet** : `PATCH /api/documents/<uuid>/` (statut SUBMITTED uniquement,
  champs limités à `EDITABLE_FIELDS`, lignes remplaçables) + formulaire « Corriger »
  dans `DocumentDetail.vue`. Audit `edit` ; la sortie brute de l'IA reste intacte,
  les corrections sont tracées dans `raw_json_data._corrections` (base de calibration).
- [x] **UUID global** sur `Document` (migrations 0007–0009, vérifiées sur une copie
  PostgreSQL) : routes API et PWA `/documents/<uuid>`. Les routes `(type, id)` restent
  acceptées (anciens liens réécrits vers l'uuid). Reste interne : la tâche Celery
  `process_document(doc_id, document_type)` garde le couple (type, id).
- [x] **Reprise d'un document `REJECTED`** : transition FSM `reprocess`
  (REJECTED -> PENDING, auditée) + action API `{"action": "reprocess"}` + bouton
  « Relancer l'analyse ». La tâche `reprocess_document` passe par la même transition.
- [~] **Notification réelle** : `submit` / `reject` -> e-mail (Django `MAILERS`) +
  Web Push (pywebpush, VAPID : `manage.py vapid_keys`), via la tâche
  `send_document_notification` enfilée après commit. Destinataires : auteur de
  l'upload, sinon membres de l'organisation ; l'auteur de l'action n'est pas notifié.
  Activation dans le menu utilisateur de la PWA. Reste :
  - [ ] configurer SMTP + clés VAPID sur l'environnement cible ;
  - [ ] tester le push sur un vrai navigateur en HTTPS (non testé ici : seul l'envoi
    est couvert par des tests, avec pywebpush simulé) ;
  - [ ] webhook ERP sur `verify` (Pennylane, Sage…).
- [x] **Upload PWA hors-ligne** : Background Sync (`public/sw-extras.js`, tag
  `digidoc-upload`) rejoue la file onglet fermé (Chromium) ; repli page (« online » +
  30 s) partout ailleurs ; verrou Web Locks partagé page/SW. Chaque fichier en file est
  rattaché à son **propriétaire** : plus d'envoi sous le compte d'un autre utilisateur
  du même appareil. Non testé dans un vrai navigateur (pas de tests frontend, cf. P2).
- [x] **Progression temps réel** : SSE `GET /api/events/` (Redis pub/sub, publication
  après commit), client `fetch` + flux (JWT en en-tête). Dashboard et détail se
  mettent à jour sur événement ; polling conservé en secours si le flux est coupé.
  Gunicorn : `gunicorn.conf.py` (16 threads/worker, connexions SSE de 25 s).
- [x] **Corbeille & rétention RGPD** : `DELETE` -> corbeille (restaurable),
  `POST …/restore/`, vue « Corbeille » ; purge définitive (fichier, lignes, audit) après
  `TRASH_RETENTION_DAYS` (30 j) et, si `DOCUMENT_RETENTION_DAYS` > 0, des documents
  terminés plus anciens. Tâche nocturne via le nouveau service `celery-beat`, ou
  `manage.py purge_documents [--dry-run]`.
- [ ] **Médias non protégés** (découvert en P1) : Nginx sert `/media/` sans
  authentification. Les noms de fichiers contiennent un UUID aléatoire (non devinables),
  mais un lien copié reste lisible par n'importe qui, y compris pour un document à la
  corbeille. À traiter : `X-Accel-Redirect` après contrôle d'accès Django, ou URLs signées.

## 🟡 P2 — Qualité, sécurité, exploitation

- [ ] Revalider un `docker compose down` / `up` complet avec la config actuelle
  (les tests ont été faits `up -d` service par service : `up -d` global).
  Voir procédure dans NOTE.md § « Arrêt / redémarrage de la stack ».
- [ ] **Durcissement compose** : `read_only: true`, `tmpfs: /tmp`, limites
  `cpus`/`mem_limit`, `security_opt: no-new-privileges`.
- [ ] **Observabilité** : Flower (déjà présent, profil `monitoring`), Prometheus +
  Grafana sur `celery_queue_length` et `documents_service.latency`, Sentry DSN.
- [ ] **Tests frontend** : Vitest + Playwright (upload, offline, transitions).
  Aujourd'hui seul le backend a des tests (106 : API, auth/tenancy, FSM, tâches, IA réelle simulée, démo, P1).
  Priorité : Background Sync, Web Push et flux SSE côté navigateur ne sont pas testés.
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
