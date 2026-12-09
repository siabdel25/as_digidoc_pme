# =============================================================================
# Digidoc PME — raccourcis de développement (make <cible>)
# =============================================================================

COMPOSE ?= docker compose
BACKEND_VENV ?= .venv-dev
PY ?= $(BACKEND_VENV)/bin/python

.PHONY: help install-backend install-frontend test test-backend dev-backend dev-celery-high dev-celery-normal dev-frontend up down logs ps migrate seed watch demo demo-audit demo-clean disk clean-docker clean-docker-global clean

help: ## Affiche cette aide
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-20s\033[0m %s\n", $$1, $$2}'

install-backend: ## Crée le venv local et installe les dépendances Python
	python3 -m venv $(BACKEND_VENV)
	$(BACKEND_VENV)/bin/pip install -r backend/requirements-dev.txt

install-frontend: ## Installe les dépendances npm
	cd frontend && npm install

test: test-backend ## Lance la suite de tests backend

test-backend: ## pytest (SQLite en mémoire, Celery en mode eager)
	cd backend && ../$(PY) -m pytest

dev-backend: ## Migre puis lance Django sur :8000
	cd backend && ../$(PY) manage.py migrate && ../$(PY) manage.py runserver 0.0.0.0:8000

dev-celery-high: ## Worker Celery HIGH_PRIORITY (API PWA)
	cd backend && ../$(BACKEND_VENV)/bin/celery -A config worker -Q HIGH_PRIORITY -n high@%h -c 2 --loglevel=INFO

dev-celery-normal: ## Worker Celery NORMAL_PRIORITY (watcher)
	cd backend && ../$(BACKEND_VENV)/bin/celery -A config worker -Q NORMAL_PRIORITY -n normal@%h -c 1 --loglevel=INFO

dev-frontend: ## Vite + PWA sur :5173 (proxy /api -> :8000)
	cd frontend && npm run dev

seed: ## Insère 20 documents de démonstration (variante minimaliste)
	cd backend && ../$(PY) manage.py seed_demo --count 20

demo: ## Démo « PME fictive » : stack Docker + ~180 documents fictifs + File Watcher
	$(COMPOSE) up -d --build
	$(COMPOSE) exec -T backend python manage.py demo_company --reset

demo-audit: ## Compare la base de démonstration à la vérité terrain
	$(COMPOSE) exec -T backend python manage.py demo_company --audit-only

demo-clean: ## Supprime le jeu de démonstration (documents + médias)
	$(COMPOSE) exec -T backend python manage.py demo_company --clean

disk: ## Audit disque + simulation du ménage Docker (ne supprime RIEN)
	./scripts/docker-cleanup.sh

clean-docker: ## Ménage Docker du PROJET (à confirmer sur place)
	./scripts/docker-cleanup.sh --apply --cache

clean-docker-global: ## ⚠️ Ménage GLOBAL : conteneurs arrêtés + images <none> (volumes conservés)
	./scripts/docker-cleanup.sh --global --apply --images

watch: ## Lance le File Watcher (une fois) sur backend/inbox
	cd backend && ../$(PY) manage.py watch_inbox --once

up: ## Démarre la stack Docker complète
	$(COMPOSE) up -d --build

down: ## Arrête la stack (volumes conservés)
	$(COMPOSE) down

logs: ## Suit les logs de tous les services
	$(COMPOSE) logs -f --tail=100

ps: ## État des conteneurs
	$(COMPOSE) ps

migrate: ## Applique les migrations dans le conteneur backend
	$(COMPOSE) exec backend python manage.py migrate

clean: ## Arrête la stack ET supprime les volumes (base de données comprise)
	$(COMPOSE) down -v --remove-orphans
