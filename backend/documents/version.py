"""
Version applicative — SOURCE UNIQUE DE VÉRITÉ (« À propos »).

Le tag Git (v1.0.2), ce module et `frontend/package.json` doivent rester
alignés : c'est ce que l'API expose (`GET /api/version/`) et ce que l'on
affiche dans les menus (navbar, barre mobile, pied de page, admin Django).

Bumper les deux fichiers d'un coup :

    ./scripts/bump-version.sh 1.1.0      # + git commit + git tag -a v1.1.0

ou à la main : APP_VERSION / RELEASE_DATE ici + "version" du package.json.
"""

from __future__ import annotations

from pathlib import Path

import django
from django.conf import settings

# --- À synchroniser avec `git describe --tags` -------------------------------
APP_VERSION = "1.0.2"
RELEASE_DATE = "2026-12-09"          # date de SORTIE de la version (ISO)

PRODUCT_NAME = "Digidoc PME"


def read_git_commit() -> str:
    """Empreinte courte du commit courant (débogage / traçabilité)."""
    for base in (Path(settings.BASE_DIR).parent, Path(settings.BASE_DIR)):
        git_dir = base / ".git"
        try:
            head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
        except OSError:
            continue
        if head.startswith("ref: "):
            try:
                return (git_dir / head[5:].strip()).read_text(encoding="utf-8").strip()[:12]
            except OSError:
                continue
        return head[:12]
    return ""


def version_info() -> dict:
    """
    Charge utile de `GET /api/version/` (menu « À propos »).

    Contenu STRICTEMENT public : noms de produits et versions techniques.
    Aucun secret, aucun chemin, aucune donnée client.
    """
    import celery
    import rest_framework
    import sys

    return {
        "product": PRODUCT_NAME,
        "version": APP_VERSION,
        "label": f"v{APP_VERSION}",
        "release_date": RELEASE_DATE,
        "commit": read_git_commit(),
        "backend": {
            "framework": f"Django {django.get_version()}",
            "api": f"Django REST Framework {rest_framework.VERSION}",
            "async": f"Celery {celery.__version__}",
            "database": "PostgreSQL (développement : SQLite)",
            "python": ".".join(map(str, sys.version_info[:3])),
        },
        "frontend": {
            "vue": "Vue 3 (Composition API)",
            "http_client": "Axios",
            "ui": "Bootstrap 5",
            "pwa": "PWA — vite-plugin-pwa (Workbox)",
        },
        "pipeline": {
            "mode": settings.PROCESSING_MODE,
            "ocr": "PaddleOCR PP-OCRv4",
            "vlm": "Qwen2.5-VL-7B-Instruct",
        },
        "demo": bool(getattr(settings, "DEMO_AI_ENABLED", False)),
    }
