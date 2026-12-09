"""
Package de configuration du projet Django.

On y importe l'application Celery pour qu'elle soit chargée dès que Django
démarre (conséquence directe : `python manage.py shell` peut envoyer des
tâches, et `celery -A config worker` trouve bien l'app).
"""

from .celery import app as celery_app

__all__ = ("celery_app",)
