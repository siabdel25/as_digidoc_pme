"""
Purge RGPD : corbeille expirée + politique de rétention.

    python manage.py purge_documents            # purge effective
    python manage.py purge_documents --dry-run  # simple décompte

Même logique que la tâche nocturne `documents.purge_documents` (celery-beat) ;
voir TRASH_RETENTION_DAYS et DOCUMENT_RETENTION_DAYS dans les settings.
"""

from django.conf import settings
from django.core.management.base import BaseCommand

from documents.services import purge_expired_documents


class Command(BaseCommand):
    help = "Purge définitivement la corbeille expirée et les documents hors rétention."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true",
                            help="Compte les documents concernés sans rien supprimer.")

    def handle(self, *args, dry_run=False, **options):
        counts = purge_expired_documents(dry_run=dry_run)
        retention = settings.DOCUMENT_RETENTION_DAYS or "illimitée"
        verb = "à purger" if dry_run else "purgés"
        self.stdout.write(self.style.SUCCESS(
            f"Corbeille (> {settings.TRASH_RETENTION_DAYS} j) : {counts['trash']} {verb} · "
            f"rétention ({retention} j) : {counts['retention']} {verb}."
        ))
