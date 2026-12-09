# Démo « PME fictive » — jeu de données + parcours de démonstration

![Aperçu de la démo](screenshots/demo-overview.png)

> ⚠️ **Données fictives.** Société, fournisseurs, clients, siret et IBAN sont
> inventés. Aucune donnée réelle de client ou de fournisseur.

> **Version affichée** : `v1.0.2` (sortie le 09/12/2026) — visible dans la navbar,
> le pied de page, la modale « À propos » des trois menus et l'admin Django.
> Source : `backend/documents/version.py` via `GET /api/version/`.

## 1. Lancement en 3 commandes

```bash
cp .env.example .env                     # secrets (simples pour une démo locale)
docker compose up -d --build             # ou : make up
docker compose exec backend python manage.py demo_company --reset
# -> http://localhost  (Frontend, FRONTEND_PORT du .env)
```

En cas d'échec du `--build` (BuildKit), construire chaque image avant
(`DOCKER_BUILDKIT=0 docker build -t digidoc-pme/backend:latest ./backend`, idem
`frontend`), puis `docker compose up -d --no-build` — voir `NOTE.md` §4.1.

Equivalent Makefile :

```bash
make demo          # docker compose up -d --build + demo_company --reset
make demo-audit    # compare la base à la vérité terrain
```

## 2. Ce que la commande installe

`manage.py demo_company` génère **184 documents** (6 mois civils complets) pour
la société fictive **Atelier Levasseur SARL** (menuiserie & agencement, 12 salariés) :

| Type | Quantité | Détail |
|---|---:|---|
| Factures fournisseurs | ~117 | 9 fournisseurs (bois, quincaillerie, peinture, transport, sous-traitance, énergie, services, loyer, déchets) |
| Factures clients | ~24 | ventes issues d'une gamme d'agencement ; 2 issues de devis « acceptés » |
| Devis clients | 19 | dont 1 en MAD (marché marocain), validité 60 jours |
| Bons de livraison | 24 | livraisons de bois, transporteurs et numéros de suivi |

**Cas limites volontairement inclus** (13 étiquettes dans le manifeste) :
`multi_tva` (électricité 20 % / 5,5 %), `acompte` + `solde_du_chantier`,
`avoir` (montants négatifs), `devise_mad`, `date_ambigu`, `scan_degrade`
(confiance 54 %), `remise_ligne` (10 %), `doublon` (même facture reçue 2 fois,
numéro différent → rejetée), `sans_tva` (art. 293 B), `paiement_comptant`,
`urgent` (échéance 7 jours), `devis_accepte`.

Chaque document possède :

* un **justificatif PNG** crédible (en-tête, tableau de lignes, totaux, QR-like,
  tampon selon l'état, filigrane « FICTIF ») — `png.py`, sans dépendance ;
* une **vérité terrain** complète (JSON + montants + ligne de détail) ;
* un **statut cohérent avec la chronologie** : les 4 premiers mois sont
  traités (validés / rejetés), les 2 derniers sont en cours de traitement ;
* un **historique FSM** réel : les transitions `process → submit → verify/reject`
  sont rejouées en production, donc `DocumentStatusLog` et les notifications
  sont authentiques.

> Le dépôt dans le File Watcher (`/data/inbox`) n'est **pas** un simulacre :
> le worker `celery-worker-normal` consomme réellement les fichiers. Le simulateur
> `documents/demo_ai.py` retrouve le document dans le manifeste (SHA-256, puis
> titre interne du PNG si le fichier est renommé) et renvoie sa vérité terrain,
> comme un VLM qui aurait parfaitement lu. Les hash déposés sont mémorisés dans
> `WatcherRecord` : c'est le comportement fidèle du watcher (doublon acquitté),
> sans créer de fichiers en double.

## 3. Fichiers générés (volume `digidoc-demo-data`)

```
/data/demo/manifest.json     vérité terrain (1 objet par document + historique)
/data/demo/checksum.txt      empreintes SHA-256 de tous les fichiers
/data/demo/README.md         résumé du jeu
/data/demo/documents/AAAA-MM/*.png    justificatifs (180 fichiers)
```

Consultation depuis l'hôte :

```bash
docker compose exec backend python -c \
  "import json;m=json.load(open('/data/demo/manifest.json'));print(m['summary']['by_status'])"

# copie du jeu sur l'hôte
docker run --rm -v digidoc-demo-data:/demo -v "$PWD/demo-data:/out" alpine cp -r /demo/. /out
```

## 4. Scénarios de démonstration

### A — Le dashboard (30 s)
1. Ouvrir `http://localhost` (desktop) puis en mobile (fenêtre étroite) :
   cartes d'agrégats, filtres statut/type/dates, recherche « Boiserie ».
2. Filtrer `Statut = En cours` : quelques documents restent en traitement.
3. Filtrer `Statut = Rejeté` : ouvrir la facture `QV-…-D01F` → motif « Doublon détecté ».

### B — Capture mobile + validation (1 min)
1. Onglet **Scanner** → « Choisir un fichier » → photo (n'importe quelle image
   PNG/JPEG) → type « Facture » → **Envoyer**.
2. Le document apparaît `En attente` puis `À vérifier` en quelques secondes
   (file `HIGH_PRIORITY`).
3. Ouvrir le document → **Valider** : passage à `Validé`, historique mis à jour.
   « Valider » une seconde fois → erreur 409 (la FSM protège l'état).
4. Hors ligne : couper le réseau (DevTools → Offline), scanner un autre fichier :
   il est mis en file `IndexedDB` et part au retour du réseau.

### C — File Watcher (30 s)
1. Déposer une photo dans le dossier surveillé :
   `docker compose cp ma-facture.jpg watcher:/data/inbox/`
2. `docker compose logs -f celery-worker-normal` : import → `PENDING → PROCESSING → SUBMITTED`
   (file `NORMAL_PRIORITY`, jamais la même queue que les uploads mobiles).

### D — Audit de la démo
```bash
docker compose exec backend python manage.py demo_company --audit-only
#  Audit du jeu de démonstration
#    Documents dans le manifeste : 180
#    present   : 180
#    ✅ 100 % des documents conformes à la vérité terrain.
```
L'audit compare **statut, type, numéro et montant TTC** réels à la vérité
terrain ; il est aussi joué par les tests (`documents/tests/test_demo_dataset.py`).

## 5. Options de la commande

```bash
python manage.py demo_company                 # jeu complet + 12 fichiers dans le watcher
python manage.py demo_company --scenario dataset   # sans File Watcher
python manage.py demo_company --scenario watcher   # uniquement des fichiers dans /data/inbox
python manage.py demo_company --scenario pending   # échantillon : tous les états couverts
python manage.py demo_company --seed client-b      # un autre jeu (déterministe)
python manage.py demo_company --months 12          # 12 mois d'activité
python manage.py demo_company --reset              # remplace TOUT jeu précédent
python manage.py demo_company --clean              # supprime le jeu (documents + médias)
python manage.py demo_company --audit-only         # vérifie sans régénérer
```

## 6. Variables d'environnement liées

| Variable | Défaut | Rôle |
|---|---|---|
| `DEMO_AI_ENABLED` | `true` (compose) / `DEBUG` | Le pipeline renvoie la vérité terrain du manifeste (simulateur). Mettre `false` en production. |
| `DEMO_AI_PROCESSING_DELAY` | `45` | Secondes de « traitement » simulé pour les documents étiquetés en cours. |
| `DEMO_DATASET_DIR` | `/data/demo` (compose) | Dossier du manifeste (volume `digidoc-demo-data`). |

## 7. Limites connues de la démo

* Le **pipeline IA est simulé** (`PROCESSING_MODE=mock`) : pas de PaddleOCR ni de
  Qwen réels ; la vérité terrain sert de sortie « VLM parfait ».
* Mode `--scenario watcher` seul (sans `--scenario dataset`) : aucun document
  n'existe encore en base, le worker crée donc de **vrais documents** à
  partir des fichiers (comportement normal du File Watcher) ; c'est un
  complément au scénario principal, lancé ensuite avec `--scenario full`.
* Les icônes « document » sont des images stylisées, pas des scans réels : elles
  ne testeront pas la qualité de l'OCR en mode `real`.
