### 

# CAHIER DES CHARGES - PROJET "DIGIDOC PME

> created le 8 dec 2026

**Digidoc PME** est une plateforme dédiée au traitement documentaire automatisé, conçue pour aider les petites et moyennes entreprises à gagner du temps et à réduire leurs coûts opérationnels. Elle centralise la capture, l'extraction et la gestion des documents (comme les factures et contrats) grâce à l'automatisation et à l'IA, tout en s'adaptant aux besoins des clients via des offres évolutives, la maintenance et des développements spécifiques sur devis.

- **Objectif :** automatiser le traitement documentaire des PME pour fluidifier les processus et améliorer la productivité.
- **Description :** solution centralisée côté serveur avec interface légère, accessible depuis le web et le mobile, accompagnée d'options de maintenance et de prestations sur mesure.
- **Fonctionnalités clés :** capture et analyse de documents, reconnaissance OCR, extraction automatique de données, traitement par lots, automatisation des workflows, recherche et exportation vers les outils métiers.



![(/home/django/Depots/www/deepseek-harness-debian13/digiDocPME/docs/Gemini_Generated_Image_8rijjw8rijjw8rij.jpeg)

![Gemini_Generated_Image_74m6q674m6q674m6](/home/django/Depots/www/deepseek-harness-debian13/digiDocPME/docs/Gemini_Generated_Image_74m6q674m6q674m6.jpeg)

![Gemini_Generated_Image_m4o7b5m4o7b5m4o7](/home/django/Depots/www/deepseek-harness-debian13/digiDocPME/docs/Gemini_Generated_Image_m4o7b5m4o7b5m4o7.jpeg)



- 

### Architecture Générale et Ingestion

![](/home/django/Depots/www/deepseek-harness-debian13/digiDocPME/docs/Gemini_Generated_Image_s3gq4os3gq4os3gq.jpeg)

- **Entrées :** PWA mobile et répertoire surveillé.
- **Traitement :** Conversion préalable des PDF et images en images.
- **Files d'attente :** Files Celery distinctes avec priorité haute pour le mobile et priorité basse pour les lots.

Traitement et Extraction

- **OCR :** Moteur léger type PaddleOCR ou DocTR pour la détection de texte.
- **Extraction :** Modèle Qwen 2.5-VL pour l'analyse visuelle, le typage documentaire et la génération du JSON structuré.

Machine à États et Orchestration

- **Contrôle :** Intégration de django-fsm dans le modèle Document pour régir strictement les transitions.
- **Workflows :** Tâches Celery orchestrées par la machine à états pour garantir la cohérence du cycle de vie.

Reporting et Dashboard

- **Agrégation :** Export asynchrone vers Pandas pour le calcul d'indicateurs clés.
- **Dashboard :** Interface Django avec filtres dynamiques par période, statut et fournisseur.



Voici une proposition complète structurée en trois parties : le **Cahier des Charges**, les **Prompts de développement** (DeepSeek et Claude Code), et le **Rapport d'étude de solution** avec corrections et améliorations.

---

# PARTIE 1 : CAHIER DES CHARGES MIS À JOUR - PROJET "DIGIDOC PME"

## 1. Contexte et Objectifs

**Digidoc PME** est une plateforme SaaS de traitement documentaire automatisé (Factures, Devis, Bons de livraison). L'objectif est de réduire la saisie manuelle pour les PME en France et au Maroc via une architecture hybride (OCR + Vision Language Model).

## 2. Spécifications Fonctionnelles

- **Ingestion Multi-canal :**
  - **Application Web Mobile (PWA) :** Permet aux utilisateurs de prendre une photo directement depuis leur smartphone ou de sélectionner un fichier. Fonctionne avec une file d'attente hors-ligne (offline-first) si le réseau est instable.
  - **Surveillance de répertoires (File Watcher) :** Pour les scanners et les emails.
- **Traitement IA :**
  - OCR (PaddleOCR/DocTR) pour l'extraction textuelle et les bounding boxes.
  - VLM (Qwen 2.5-VL) pour la compréhension sémantique, le typage et l'extraction de données structurées (JSON).
- **Gestion du Cycle de Vie (FSM) :**
  - Statuts : `PENDING` -> `PROCESSING` -> `SUBMITTED` -> `VERIFIED` / `REJECTED`.
- **Dashboard & Reporting :**
  - Interface réactive avec filtres dynamiques.
  - Export asynchrone (Pandas) pour les indicateurs clés.

## 3. Spécifications Techniques (Mises à jour)

### A. Backend & Intelligence Artificielle

- **Framework :** Python, Django, Django REST Framework (DRF).
- **Orchestration d'états :** `django-fsm`.
- **Tâches Asynchrones :** Celery + RabbitMQ/Redis (Gestion des priorités : `HIGH_PRIORITY` pour PWA, `NORMAL_PRIORITY` pour le File Watcher).
- **Base de données :** PostgreSQL (avec champs `JSONB` pour stocker les données brutes extraites par l'IA).
- **Moteurs IA :** PaddleOCR (CPU/GPU) et Qwen 2.5-VL (GPU).

### B. Frontend & PWA

- **Framework UI :** **Vue.js 3** (Composition API).
- **Design & Responsive :** **Bootstrap 5** pour garantir une interface adaptée aux mobiles, tablettes et ordinateurs de bureau.
- **Requêtes API :** **Axios** pour la communication avec le backend (gestion des intercepteurs pour les tokens JWT).
- **PWA (Progressive Web App) :**
  - Fichier `manifest.json` pour l'installation sur l'écran d'accueil.
  - Service Worker pour le cache des assets statiques et la gestion de l'upload en arrière-plan.
  - Intégration de l'API `MediaDevices` pour l'accès direct à l'appareil photo du smartphone.

### C. Déploiement & Infrastructure (Docker)

- **Conteneurisation :** L'intégralité de l'application doit être dockerisée.
- **Services Docker Compose :**
  - `django-backend` (API REST)
  - `celery-worker-high` & `celery-worker-normal`
  - `redis` (Broker de messages)
  - `postgres` (Base de données)
  - `vue-frontend` (Servi par Nginx en production)
  - `vlm-inference` (Microservice ou conteneur dédié pour Qwen 2.5-VL)

Gemini_Generated_Image_xnpoacxnpoacxnpo](/home/django/Depots/www/deepseek-harness-debian13/digiDocPME/docs/Gemini_Generated_Image_xnpoacxnpoacxnpo.jpeg)

![Gemini_Generated_Image_z2bytnz2bytnz2by](/home/django/Depots/www/deepseek-harness-debian13/digiDocPME/docs/Gemini_Generated_Image_z2bytnz2bytnz2by.jpeg)

---

![](/home/django/Depots/www/deepseek-harness-debian13/digiDocPME/docs/Gemini_Generated_Image_z2bytnz2bytnz2by.jpeg)

# PARTIE 2 : PROMPTS DE DÉVELOPPEMENT MIS À JOUR

### Prompt 1 : Pour DeepSeek Harness (Focus : Backend, FSM, Celery & Docker Backend)

> **Rôle :** Tu es un architecte logiciel senior expert en Python, Django et DevOps.
> **Tâche :** Génère le code backend et l'infrastructure Docker pour le module central de traitement documentaire de la plateforme "Digidoc PME".
>
> **Contraintes techniques :**
>
> 1. **Modèles & FSM :** Utilise Django et `django-fsm` pour créer le modèle abstrait `Document` avec les états : `PENDING`, `PROCESSING`, `SUBMITTED`, `VERIFIED`, `REJECTED`. Implémente les transitions avec des `side-effects` (ex: notifications). Crée les sous-classes `Invoice`, `Quote`, et `DeliveryNote`.
> 2. **Celery & Queues :** Configure Celery avec deux files d'attente : `HIGH_PRIORITY` (PWA) et `NORMAL_PRIORITY` (File Watcher). Écris la tâche `process_document(doc_id)` qui simule l'appel OCR et VLM (Qwen 2.5-VL) et met à jour le JSONB en base.
> 3. **API :** Crée un endpoint `POST /api/documents/upload/` avec Django REST Framework gérant l'upload de fichiers et déclenchant la tâche Celery correspondante.
> 4. **Docker :** Rédige le `Dockerfile` optimisé (multi-stage) pour le backend Django et les workers Celery. Fournis également un fichier `docker-compose.yml` (partiel) incluant les services backend, `postgres` et `redis`.
>
> **Attendu :** Fournis les fichiers `models.py`, `tasks.py`, `views.py`, `Dockerfile`, et `docker-compose.yml` avec des commentaires clairs.

### Prompt 2 : Pour Claude Code (Focus : Frontend Vue.js, PWA & Déploiement Full-Stack)

> **Rôle :** Tu es un développeur Full-Stack expert en Vue.js, PWA et DevOps.
> **Tâche :** Crée l'interface utilisateur complète "Digidoc PME" (Dashboard et Upload) et finalise l'infrastructure Docker pour le déploiement.
>
> **Contraintes techniques :**
>
> 1. **Frontend (Vue 3 + Axios + Bootstrap 5) :**
>    - Initialise une application Vue 3.
>    - Utilise **Axios** pour créer un service API (avec intercepteurs pour injecter le token JWT).
>    - Utilise **Bootstrap 5** pour créer un design *responsive* (mobile-first).
>    - Crée un composant `Dashboard.vue` affichant un tableau des documents (filtres par date/statut) et un composant `Upload.vue`.
> 2. **Configuration PWA :**
>    - Ajoute le fichier `manifest.json` (icônes, nom de l'app).
>    - Implémente un Service Worker (via `vite-plugin-pwa` ou Workbox) pour permettre le cache de l'application et le fonctionnement de base hors-ligne.
>    - Intègre un bouton dans `Upload.vue` pour capturer une photo via l'API `navigator.mediaDevices` du smartphone.
> 3. **Dockerisation Frontend & Full-Stack :**
>    - Rédige un `Dockerfile` multi-stage pour Vue.js (build de l'app, puis service via **Nginx**).
>    - Complète le `docker-compose.yml` global pour inclure le service `vue-frontend` (exposé sur le port 80/443).
>
> **Attendu :** Fournis l'arborescence des fichiers, le code des composants Vue (`.vue`), la configuration Axios, le fichier `manifest.json`, le `Dockerfile` du frontend, et le `docker-compose.yml` complet unifiant le backend et le frontend.

# PARTIE 3 : RAPPORT D'ÉTUDE DE SOLUTION, CORRECTIONS ET AMÉLIORATIONS

## 1. Analyse de l'Architecture Proposée (Basée sur vos schémas)
L'architecture actuelle est **très solide et moderne** (approche hybride OCR + VLM). 
*   **Points forts :** Séparation des responsabilités (Django pour l'API/FSM, Celery pour l'asynchrone), utilisation de PostgreSQL avec un schéma polymorphique (Document -> Invoice/Quote), et intégration pertinente du VLM pour les cas complexes.
*   **Points d'attention :** La gestion de la charge GPU pour Qwen 2.5-VL et la gestion des erreurs au sein de la FSM.

## 2. Corrections Nécessaires (Aspects à ajuster)
*   **Conversion PDF vers Image :** Les schémas mentionnent le traitement de PDF, mais les moteurs OCR/VLM traitent généralement des images. **Correction :** Ajouter un pré-traitement via `pdf2image` (Poppler) ou `PyMuPDF` avant l'étape OCR.
*   **Schéma de Base de Données :** Le schéma montre `raw_json_data` dans la table `Document`. C'est bien, mais il faut s'assurer que PostgreSQL utilise le type `JSONB` (et non `JSON`) pour permettre des indexations et des requêtes performantes sur les données extraites.
*   **Gestion des Échecs dans la FSM :** Le schéma montre un état `REJECTED` via `fail()`. **Correction :** Il manque un mécanisme de "Retry" (réessai) au niveau de Celery. Si l'OCR échoue (timeout, fichier corrompu), le document ne doit pas passer directement en `REJECTED` (qui implique une décision métier), mais dans un état `ERROR` ou retourner en `PENDING` avec un compteur de tentatives (`retry_count`).
*   **Sécurité des PWA :** L'image 2 montre "User -> PWA -> Django". Il faut spécifier l'utilisation de **JWT (JSON Web Tokens)** pour sécuriser les endpoints de l'API Django, surtout pour la gestion multi-tenant (SME 1 vs SME 2).

## 3. Propositions d'Améliorations (Évolutions futures)
*   **Human-in-the-Loop (HITL) :** Ajouter une étape de validation humaine pour les documents dont le score de confiance de l'OCR/VLM est inférieur à 80%. L'interface Vue.js devrait avoir un onglet "À vérifier" pour que l'utilisateur puisse corriger le JSON extrait avant de le valider.
*   **Fusion des Données (Data Fusion) :** Au lieu d'envoyer l'image entière au VLM, le pipeline pourrait utiliser les *bounding boxes* de l'OCR pour découper les zones d'intérêt (ex: le bloc "Adresse Client") et envoyer uniquement ces sous-images au VLM. Cela réduirait considérablement les coûts de calcul GPU.
*   **Monitoring & Observabilité :** Intégrer **Prometheus et Grafana** pour surveiller la longueur des files d'attente Celery (si la file `HIGH_PRIORITY` dépasse 50 documents, une alerte doit être levée).
*   **Base de données analytique :** L'image 7 mentionne "Analytics/Reporting Database" isolée. C'est excellent. L'extraction des données de la base principale vers une base de reporting (ex: via `pg_dump` ou des vues matérialisées) doit être automatisée via Apache Airflow ou dbt.
*   **Gestion des coûts IA :** Qwen 2.5-VL peut être coûteux en GPU. Pour les documents très simples (ex: factures standardisées), le système pourrait *court-circuiter* le VLM et utiliser uniquement des règles de parsing sur l'OCR classique (Regex sur les mots-clés "Total TTC", "Date", etc.).

## 4. Stratégie d'Offre Commerciale (Basée sur les schémas)
Vos prix (T1: 299€/499€, T2: 899€, T3: Sur devis) sont bien pensés pour le marché français. 
*   **Conseil :** Pour justifier le passage au Tier 2 (899€), l'ajout de **l'intégration API** (vers Pennylane, Sage, ou SAP) est l'argument de vente principal. 
*   Pour le Tier 1 (299€), limitez le nombre de documents par mois (ex: 500 docs/mois) pour éviter que les petits utilisateurs ne saturent les serveurs GPU du VLM.



# PARTIE 4 : Proposition commerciale



![](/home/django/Depots/www/deepseek-harness-debian13/digiDocPME/docs/Gemini_Generated_Image_vfzypnvfzypnvfzy.jpeg)

![Gemini_Generated_Image_vfzypnvfzypnvfzy (1)](/home/django/Depots/www/deepseek-harness-debian13/digiDocPME/docs/Gemini_Generated_Image_vfzypnvfzypnvfzy (1).jpeg)