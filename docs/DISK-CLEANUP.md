# Disque & ménage Docker (poste de développement)

> Relevé du **2026-12-09 11:55** (machine de dev, Debian 13, Docker 29.10.1).
> Objectif : savoir quoi nettoyer, et **ne rien casser** en le faisant.

## 1. Diagnostic

### Systèmes de fichiers (l'état de base)
| Montage | Utilisé | Total | Libre | État |
|---|---:|---:|---:|---|
| `/` (nvme0n1p5) | 98 G | 147 G | **41 G** | 🟢 71 % |
| `/home` (nvme0n1p6) | 174 G | 196 G | **12 G** | 🔴 **94 %** |

`/var/lib/docker` (images, volumes, conteneurs) est sur `/` : le ménage Docker
libère la place sur `/`, **pas** sur `/home`.

### Docker
| Type | Total | Actifs | Taille | Récupérable |
|---|---:|---:|---:|---:|
| Images | 95 | 70 | 41,2 G | 4,3 G (tag `none`) |
| Conteneurs | 99 | 56 | 331 M | 12 M (arrêtés) |
| Volumes locaux | 163 | 62 | 9,0 G | **6,0 G (66 %)** |
| Cache de build | 235 | 0 | 7,4 G | 7,4 G |

- **Couches `<none>` créées par les rebuilds de ce projet : 17, ≈ 5,3 G**
  (≈ 300 M par rebuild backend, ≈ 100 M par rebuild frontend).
- **101 volumes orphelins** (`LINKS=0`) : `as_*` (≈ 980 Mo dont ~12 × 112 Mo),
  `odoo-flux-logistique_odoo_db_data` (552 Mo), `infra_postgres_data` (50 Mo)…
  Ce sont des données de projets **non démarrés** : elles ne sont supprimées
  qu'avec `--volumes` (destructif).
- **37 conteneurs arrêtés** issus d'autres projets (fatoura, mba-demo,
  as_dimatlas_rdv, marketplace-platform…). Les supprimer ne perd rien (les
  volumes de données restent), mais `docker compose up` de ces projets les recrée.
- **37 images restent dans la liste `docker images`** après une purge des
  `<none>` : 17 taguées (`postgres:16`, `redis:7`, `odoo:19`, images locales…)
  + 20 gardées par les conteneurs arrêtés. Pour les libérer : supprimer les
  conteneurs arrêtés (`--images`).

### `/home` (hors Docker)
| Poste | Taille |
|---|---:|
| `~/ComfyUI` | **46 G** |
| `~/Depots/www` | 41 G (dont `IA` 8,6 G, `audio` 7,9 G, `APPS25` 7,6 G, `deepseek-harness-debian13` 4,9 G) |
| `~/.cache` | **25 G** (huggingface 6,2 G, pip 6,6 G, uv 5,1 G, musicgen 2,1 G, chrome 1,2 G, brave 1,1 G) |
| `~/.npm` | 4,9 G (`_cacache` 4,4 G) |
| `~/.models` | 8,4 G |
| `~/mimo` | 5,5 G |

Le projet `digiDocPME` ne pèse que **297 Mo** (dont `node_modules` 155 Mo et
`.venv-dev` 127 Mo). Le problème n'est pas le projet.

### 2 bis. Pourquoi `docker compose up --build` échoue ici

```
Error response from daemon: ... failed to bind host port 127.0.0.1:5432/tcp: address already in use
```

Deux causes distinctes, à traiter séparément :

1. **Ports** : le `.env` demandait `FRONTEND_PORT=80` et `POSTGRES_PORT=5432`,
   or **nginx système écoute sur :80** et **PostgreSQL système sur :5432**.
   → `.env` local : `FRONTEND_PORT=18080`, `POSTGRES_PORT=15432`.
2. **Mot de passe PostgreSQL figé dans le volume** : un volume `digidoc-postgres-data`
   ne réinitialise JAMAIS son mot de passe quand `POSTGRES_PASSWORD` change.
   Un `.env` régénéré avec un autre mot de passe ⇒ backend en boucle :
   `FATAL: password authentication failed for user "digidoc"`.
   → réaligner `.env` sur le mot de passe d'origine, ou détruire le volume
   (`docker compose down -v`) puis `demo_company` pour recréer le jeu.
   Test rapide du bon mot de passe :

   ```bash
   docker run --rm --network digidoc-pme_default -e PGPASSWORD=<pwd> postgres:17-alpine \
     psql -h db -U digidoc -d digidoc -tAc "select count(*) from documents_invoice"
   ```

État final après correction : **7/7 services healthy**, l'API renvoie les
184 documents de la démo, `--audit-only` : 100 % conformes.
`.env.bak.HHMMSS` contient la sauvegarde du `.env` d'avant la correction (local, ignoré par git).

## 2. Ce qui a été fait (sans risque)

```bash
docker compose down --remove-orphans   # 7 conteneurs + réseau retirés, volumes CONSERVÉS
./scripts/docker-cleanup.sh --apply --cache   # nettoie ce qui est étiqueté digidoc-pme
```

Résultat : 0 conteneur du projet, volumes `digidoc-*` conservés (base, médias,
jeu de démo), cache de build des images du projet purgé.

## 3. Le script `scripts/docker-cleanup.sh`

**Simulation par défaut** : rien ne sera supprimé sans `--apply`.

| Commande | Effet |
|---|---|
| `./scripts/docker-cleanup.sh` | Audit + simulation (df, volumes, images, orphelins) — ~3 s |
| `./scripts/docker-cleanup.sh --detail` | + tailles des volumes (lance `docker system df -v`, lent) |
| `./scripts/docker-cleanup.sh --apply` | Ménage **du projet** : `digidoc-test-*`, `<none>` étiquetées projet |
| `./scripts/docker-cleanup.sh --apply --cache` | + cache de build (`reference=digidoc-pme/*`) |
| `./scripts/docker-cleanup.sh --global --apply --images` | **⚠️ Tous projets** : conteneurs arrêtés + images `<none>` (volumes conservés) |
| `./scripts/docker-cleanup.sh --global --apply --volumes` | **⚠️ DESTRUCTIF** : supprime aussi les volumes orphelins |

Raccourcis Makefile : `make disk`, `make clean-docker`, `make clean-docker-global`.

## 3 bis. Ménage effectué (2026-12-09 12:06)

| Commandes | Résultat |
|---|---|
| `docker compose down --remove-orphans` | 7 conteneurs + réseau retirés, **volumes conservés** |
| `./scripts/docker-cleanup.sh --apply --cache` | images `digidoc-test-*` supprimées (≈ 400 Mo) |
| `./scripts/docker-cleanup.sh --global --apply --images` | **17 images `<none>` + 35 conteneurs arrêtés** supprimés |

Avant → après :

| Indicateur | Avant | Après |
|---|---:|---:|
| Images | 95 (41,2 G) | 78 (39,8 G) |
| Conteneurs | 99 (dont 37 arrêtés) | 62 (tous actifs) |
| `/` (nvme0n1p5) libre | 41 G (71 %) | **43 G (70 %)** |
| `/home` libre | 12 G (94 %) | 13 G (94 %) — inchangé par Docker |

La stack a été relancée ensuite : **7/7 `healthy`**, API 200, 184 documents de démo,
audit 100 %.

Ce qui reste récupérable volontairement **non touché** :

- **101 volumes orphelins** (≈ 6 G) : données d'autres projets endormis → `--volumes` uniquement ;
- **cache de build buildx** (15,4 G au total, 7,4 G pour `docker`) : `docker builder prune -a` ;
- **11,9 G d'images non taguées** dans le badge « reclaimable » : ce sont des couches
  **partagées** avec les images actives (le badge les compte quand même) — rien à
  gagner sans supprimer ces images actives ;
- `/home` (12 G libres) : voir §1 (`~/.cache` 25 G, `~/.npm` 4,9 G, `~/ComfyUI` 46 G).

## 4. Gains estimés

| Action | Gain | Risque |
|---|---:|---|
| `--apply` (couches `<none>` du projet + images de test) | ≈ 0,4 G | nul (recréées au prochain build) |
| `--global --apply --images` (conteneurs arrêtés + `<none>`) | ≈ 1,5 G | faible (relance = pull/`up` normal) — *fait* |
| `docker builder prune -a` (cache buildx global) | jusqu'à 15,4 G | builds plus longs |
| `docker volume prune` (101 orphelins) | ≈ 2–6 G | **perte de données** de projets non démarrés |
| Nettoyage `~/.cache/pip`, `~/.cache/uv`, `~/.npm/_cacache` | ≈ 16 G sur `/home` | caches retéléchargeables |

## 5. Procédure recommandée (dans l'ordre)

```bash
# 1. Voir (toujours commencer par là)
make disk

# 2. Projet seul
make clean-docker

# 3. Si / est encore gêné : global SANS volumes
make clean-docker-global

# 4. Caches de build globaux si / toujours plein
docker builder prune -a -f

# 5. /home : caches d'outils uniquement (retéléchargeables)
rm -rf ~/.npm/_cacache
du -sh ~/.cache/{pip,uv,huggingface}       # à trier avant suppression

# 6. Dernier recours (comprendre AVANT)
docker volume ls -qf dangling=true         # lister
docker volume rm <volume>                  # supprimer un par un, après sauvegarde
```

⚠️ Ne **jamais** utiliser `docker system prune -a --volumes` en une fois sur ce
poste : cela supprimerait les données de tous les projets qui ne tournent pas
(Odoo, Dolibarr, PostgreSQL de chaque app…).

## 6. Points d'attention

- La stack du projet utilise `FRONTEND_PORT=80` et `POSTGRES_PORT=5432` dans le
  `.env` ; or **Port 80 est occupé par nginx système** et **5432 par le
  PostgreSQL système** → `docker compose up` échoue. Utiliser
  `FRONTEND_PORT=18080 POSTGRES_PORT=15432` (valeurs de la session précédente).
- L'image `digidoc-pme/backend` fait 299 Mo ; chaque rebuild crée une couche
  `<none>` : faire `make clean-docker` après une série de tests.
