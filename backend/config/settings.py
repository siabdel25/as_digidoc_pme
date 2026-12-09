"""
Configuration Django du projet Digidoc PME.

Toutes les valeurs sensibles ou dépendantes de l'environnement sont lues via
django-environ : le même code tourne en local (SQLite) et en Docker
(PostgreSQL + Redis) sans modification.
"""

from pathlib import Path

import sys

import environ

# ---------------------------------------------------------------------------
# Chemins & variables d'environnement
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env(
    DJANGO_DEBUG=(bool, False),
    DJANGO_ALLOWED_HOSTS=(list, ["localhost", "127.0.0.1"]),
    DJANGO_CORS_ALLOWED_ORIGINS=(list, []),
    CELERY_TASK_ALWAYS_EAGER=(bool, False),
    PROCESSING_MODE=(str, "mock"),  # mock | real (PaddleOCR + Qwen2.5-VL)
    OCR_DEVICE=(str, "cpu"),        # cpu | cuda
    VLM_PROMPT=(str, ""),
)

# Charge le fichier .env s'il existe (dev local) ; en Docker, les variables
# arrivent directement par l'environnement du conteneur.
environ.Env.read_env(BASE_DIR / ".env", overwrite=False)

SECRET_KEY = env("DJANGO_SECRET_KEY", default="dev-insecure-change-me")
DEBUG = env("DJANGO_DEBUG")
ALLOWED_HOSTS = env("DJANGO_ALLOWED_HOSTS")
# `testserver` est l'hôte utilisé par le client de test Django/DRF (APIRequestFactory
# + `manage.py shell` de debug) : sans lui, tout appel en shell échoue en 400.
if DEBUG:
    ALLOWED_HOSTS = [*ALLOWED_HOSTS, "testserver"]

# ---------------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------------
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_fsm",               # commande `graph_transitions` (debug FSM)
    "rest_framework",
    "corsheaders",
    "documents",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",  # doit précéder CommonMiddleware
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Version « À propos » dans toutes les pages d'administration.
    "config.middleware.AdminVersionMiddleware",
    # Migration vers SimpleJWT (cf. documents/middleware.py) : accepte en DEBUG
    # l'en-tête `Authorization: Bearer dev-mvp-token` envoyé par le frontend.
    "documents.middleware.JWTBearerMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        # Templates d'override de l'admin (pied de page « À propos », version)
        "DIRS": [BASE_DIR / "config" / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# ---------------------------------------------------------------------------
# Base de données : PostgreSQL par défaut (JSONB), SQLite en secours/tests
# ---------------------------------------------------------------------------
DATABASES = {
    "default": env.db(
        "DATABASE_URL",
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
    )
}
# Sur PostgreSQL, Django crée bien le champ JSONField en colonne `jsonb`
# (requêtable/indexable), pas en `json`. SQLite ne sert qu'aux tests & au dev
# sans Docker.
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------
# Internationalisation (marché FR / MA)
# ---------------------------------------------------------------------------
LANGUAGE_CODE = "fr-fr"
TIME_ZONE = env("DJANGO_TIME_ZONE", default="Europe/Paris")
USE_I18N = True
USE_TZ = True

# ---------------------------------------------------------------------------
# Fichiers statiques & médias (documents uploadés)
# ---------------------------------------------------------------------------
# URL ABSOLUE (avec la barre initiale) : sans elle, l'admin construit des liens
# relatifs (« admin/css/base.css ») qui cassent dès qu'on quitte /admin/.
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "media/"
MEDIA_ROOT = Path(env("DJANGO_MEDIA_ROOT", default=str(BASE_DIR / "media")))

# Taille maximale d'un fichier téléversé (20 Mo) — importé par les serializers.
DATA_UPLOAD_MAX_MEMORY_SIZE = 20 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 20 * 1024 * 1024

# ---------------------------------------------------------------------------
# Django REST Framework
# ---------------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_PAGINATION_CLASS": "documents.pagination.StandardPagination",
    "PAGE_SIZE": 20,
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
    ],
    "DATETIME_FORMAT": "%Y-%m-%dT%H:%M:%S%z",
}

# En développement, on garde le Browsable API pour explorer l'API à la main.
if DEBUG:
    REST_FRAMEWORK["DEFAULT_RENDERER_CLASSES"].append(
        "rest_framework.renderers.BrowsableAPIRenderer"
    )

# ---------------------------------------------------------------------------
# CORS : le frontend Vue (dev sur :5173, prod servi par Nginx) appelle l'API
# ---------------------------------------------------------------------------
CORS_ALLOWED_ORIGINS = env("DJANGO_CORS_ALLOWED_ORIGINS")
# En DEBUG, Vite peut être lancé sur n'importe quel port/hôte local :
if DEBUG:
    CORS_ALLOWED_ORIGIN_REGEXES = [r"^http://(localhost|127\.0\.0\.1)(:\d+)?$"]

# ---------------------------------------------------------------------------
# Celery / Redis
# ---------------------------------------------------------------------------
CELERY_BROKER_URL = env("CELERY_BROKER_URL", default="redis://localhost:6379/0")
CELERY_RESULT_BACKEND = env("CELERY_RESULT_BACKEND", default="redis://localhost:6379/1")
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_ACKS_LATE = True            # un worker tué remet le message en file
CELERY_WORKER_PREFETCH_MULTIPLIER = 1   # évite qu'un worker "monopolise" des docs
CELERY_TASK_TIME_LIMIT = 10 * 60        # hard limit (s)
CELERY_TASK_SOFT_TIME_LIMIT = 8 * 60    # soft limit -> SoftTimeLimitExceeded
CELERY_TASK_DEFAULT_QUEUE = "NORMAL_PRIORITY"

# En test (pytest / manage.py test) ou si CELERY_TASK_ALWAYS_EAGER=true, les
# tâches s'exécutent DANS le process appelant : pas besoin de Redis ni de
# worker pour la suite de tests.
CELERY_TASK_ALWAYS_EAGER = env("CELERY_TASK_ALWAYS_EAGER") or (
    "pytest" in sys.modules or "test" in sys.argv
)
CELERY_TASK_EAGER_PROPAGATES = False  # les erreurs sont gérées par la tâche elle-même

# Les files (objets Queue de kombu, avec routing_key) sont déclarées dans
# config/celery.py, où elles doivent de toute façon être connues AVANT que
# `apply_async(queue=...)` ne soit appelé.

# ---------------------------------------------------------------------------
# Pipeline IA (OCR + VLM)
# ---------------------------------------------------------------------------
PROCESSING_MODE = env("PROCESSING_MODE")  # "mock" pour le MVP, "real" en prod
OCR_DEVICE = env("OCR_DEVICE")
# Utilisé uniquement en mode "real" ; vide en mode mock.
VLM_PROMPT = env("VLM_PROMPT")

# ---------------------------------------------------------------------------
# File Watcher (commande `watch_inbox`)
# ---------------------------------------------------------------------------
WATCH_INBOX_DIR = Path(env("WATCH_INBOX_DIR", default=str(BASE_DIR / "inbox")))
# Fichiers plus récents que ce seuil (s) : ignorés, le scanner écrit peut-être
# encore dedans. Évite les uploads tronqués.
WATCH_MIN_AGE_SECONDS = env.int("WATCH_MIN_AGE_SECONDS", default=2.0)
WATCH_POLL_INTERVAL = env.int("WATCH_POLL_INTERVAL", default=10)

# ---------------------------------------------------------------------------
# Jeu de démonstration (« PME fictive »)
# ---------------------------------------------------------------------------
# Dossier du jeu de fichiers généré par `manage.py demo_company`
# (manifeste de vérité terrain + justificatifs PNG). Monté depuis un volume
# docker (`demo-data`) pour être consultable depuis l'hôte.
DEMO_DATASET_DIR = Path(env("DEMO_DATASET_DIR", default=str(BASE_DIR / "demo-data")))

# Simulateur IA de la démo : la vérité terrain du manifeste est renvoyée au
# pipeline comme si le VLM avait parfaitement lu le document. Activé par défaut
# en DEBUG (démo locale) ; en production, laisser DEMO_AI_ENABLED=false.
DEMO_AI_ENABLED = env.bool("DEMO_AI_ENABLED", default=DEBUG)
# Latence simulée des documents étiquetés « en cours » (secondes).
DEMO_AI_PROCESSING_DELAY = env.int("DEMO_AI_PROCESSING_DELAY", default=45)

# ---------------------------------------------------------------------------
# Logging : sortie JSON-friendly sur stdout (lecture facile par Docker)
# ---------------------------------------------------------------------------
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "%(asctime)s %(levelname)-8s %(name)s [%(process)d] %(message)s"
        },
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "verbose"},
    },
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {
        "documents": {"level": "INFO", "propagate": True},
        "celery": {"level": "INFO", "propagate": True},
    },
}
