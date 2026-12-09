"""
Application Celery de Digidoc PME.

Démarrage du worker (depuis /backend) :

    # Worker haute priorité : uploads mobile PWA uniquement
    celery -A config worker -Q HIGH_PRIORITY -n high@%h -c 4 --loglevel=INFO

    # Worker priorité normale : File Watcher / lots
    celery -A config worker -Q NORMAL_PRIORITY -n normal@%h -c 2 --loglevel=INFO

La séparation PHYSIQUE des workers est ce qui donne une réelle priorité avec
Redis : un backlog de 10 000 fichiers "watcher" ne peut jamais retarder un
upload mobile, puisqu'il est consommé par un autre processus.
"""

import os

from celery import Celery
from celery.signals import setup_logging
from kombu import Queue

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("digidoc_pme")

# Toute clé de settings.py préfixée CELERY_ devient un réglage Celery.
# ex: CELERY_BROKER_URL -> app.conf.broker_url
app.config_from_object("django.conf:settings", namespace="CELERY")

# Déclaration explicite des deux files : c'est ce qui rend `queue="HIGH_PRIORITY"`
# utilisable dans `apply_async()` (sinon Celery refuse les files inconnues) et
# ce qui garantit que les workers, même démarrés en premier, trouvent leur file.
#
# `max_priority` active la priorité native côté broker quand il la gère
# (RabbitMQ). Avec Redis « classique », la priorité réelle vient de la
# séparation des workers.
app.conf.task_queues = [
    Queue("HIGH_PRIORITY", routing_key="HIGH_PRIORITY", durable=True),
    Queue("NORMAL_PRIORITY", routing_key="NORMAL_PRIORITY", durable=True),
]
app.conf.task_default_queue = "NORMAL_PRIORITY"
app.conf.task_default_routing_key = "NORMAL_PRIORITY"
app.conf.task_create_missing_queues = False
# Exchange par défaut (type "direct" : routing_key == nom de file).
app.conf.task_default_exchange = "documents"
app.conf.task_default_exchange_type = "direct"

# Nécessaire pour que Flower affiche la durée des tâches TERMINÉES (sinon
# seules les tâches en cours apparaissent dans l'onglet "Tasks").
app.conf.worker_send_task_events = True
app.conf.task_send_sent_event = True

# Reconnaît automatiquement les tâches définies dans <app>/tasks.py
app.autodiscover_tasks()


# Les workers Celery tournent hors `manage.py` : on laisse Django configurer
# le logging pour avoir exactement les mêmes logs que le backend.
@setup_logging.connect
def config_loggers(*args, **kwargs):  # pragma: no cover - hook de démarrage
    from logging.config import dictConfig

    from django.conf import settings

    dictConfig(settings.LOGGING)


@app.task(bind=True, ignore_result=True)
def debug_task(self):  # pragma: no cover - tâche utilitaire
    """Permet de vérifier qu'un worker est bien connecté : `debug_task.delay()`."""
    print(f"Request: {self.request!r}")
