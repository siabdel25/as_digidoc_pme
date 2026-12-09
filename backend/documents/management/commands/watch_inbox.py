"""
File Watcher — ingestion automatique d'un répertoire surveillé.

Cas d'usage : un scanner réseau (ou une boîte e-mail → dossier) dépose les
documents dans /data/inbox. Cette commande les détecte, les enregistre dans la
base et les enfile dans NORMAL_PRIORITY. Le service `celery-worker-normal`
les traitera après les uploads PWA.

Usage :
    python manage.py watch_inbox                 # boucle infinie (défaut docker)
    python manage.py watch_inbox --once          # un seul balayage (cron / tests)
    python manage.py watch_inbox --dir /data/inbox --interval 5

Robustesse :
  * fichier ignoré tant que sa modification date de moins de MIN_AGE (le scanner
    est peut-être en train d'écrire) ;
  * dédoublonnage par hash SHA-256 mémorisé en base (table `WatcherRecord`) :
    un redémarrage ne réimporte pas tout ;
  * les fichiers sont déplacés vers `inbox/processed/` (ou `inbox-failed/`)
    une fois pris en charge, comme dans un dossier de travail classique.
"""

from __future__ import annotations

import hashlib
import logging
import shutil
import time
from pathlib import Path

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from documents.models import WatcherRecord
from documents.services import create_document_from_upload, enqueue_document

logger = logging.getLogger("documents.watcher")

SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".pdf"}


class Command(BaseCommand):
    help = "Surveille un répertoire et ingère les nouveaux documents (queue NORMAL_PRIORITY)."

    def add_arguments(self, parser):
        parser.add_argument("--dir", default=None, help="Répertoire à surveiller.")
        parser.add_argument("--once", action="store_true", help="Un seul balayage puis sortie.")
        parser.add_argument("--interval", type=int, default=None,
                            help="Secondes entre deux balayages (défaut WATCH_POLL_INTERVAL).")
        parser.add_argument("--min-age", type=float, default=None,
                            help="Âge minimal (s) avant qu'un fichier soit considéré stable.")
        parser.add_argument("--document-type", default="invoice",
                            choices=["invoice", "quote", "delivery_note"],
                            help="Type forcé à l'ingestion (le VLM peut le reclasser).")

    # ------------------------------------------------------------------
    def handle(self, *args, **options):
        inbox = Path(options["dir"] or settings.WATCH_INBOX_DIR)
        interval = options["interval"] or settings.WATCH_POLL_INTERVAL
        min_age = options["min_age"] if options["min_age"] is not None else settings.WATCH_MIN_AGE_SECONDS
        forced_type = options["document_type"]

        inbox.mkdir(parents=True, exist_ok=True)

        self.stdout.write(self.style.NOTICE(f"[watcher] surveillance de {inbox}"))
        while True:
            processed = self.scan_once(inbox, min_age, forced_type)
            if options["once"]:
                self.stdout.write(self.style.SUCCESS(f"[watcher] {processed} fichier(s) importé(s)."))
                return
            time.sleep(interval)

    # ------------------------------------------------------------------
    def scan_once(self, inbox: Path, min_age: float, forced_type: str) -> int:
        now = time.time()
        imported = 0
        for path in sorted(inbox.iterdir()):
            if not path.is_file() or path.suffix.lower() not in SUPPORTED_EXTENSIONS:
                continue
            if now - path.stat().st_mtime < min_age:
                continue  # peut-être encore en cours d'écriture
            try:
                if self._ingest(path, forced_type):
                    imported += 1
                    self.stdout.write(f"+ {path.name}")
                self._move(path, inbox / "processed")
            except Exception:  # noqa: BLE001 - un fichier corrompu ne doit pas tuer la boucle
                logger.exception("[watcher] échec d'ingestion de %s", path)
                # Le dossier `failed/` est HORS de `inbox/` pour ne pas être
                # re-scanné (et re-poussé) au tour suivant.
                self._move(path, inbox.parent / "inbox-failed")
        return imported

    @staticmethod
    def _ingest(path: Path, forced_type: str) -> bool:
        """
        Enregistre le fichier et l'enfile dans NORMAL_PRIORITY.

        Retourne True si le fichier a été importé, False s'il était déjà connu
        (hash identique), et lève une exception s'il est illisible.
        """
        content = path.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        if WatcherRecord.objects.filter(sha256=digest).exists():
            logger.info("[watcher] doublon ignoré : %s", path.name)
            return False

        upload = SimpleUploadedFile(path.name, content, content_type=None)

        # 1) Création atomique du document + mémoire du watcher.
        with transaction.atomic():
            doc = create_document_from_upload(
                uploaded_file=upload,
                source="WATCHER",
                document_type=forced_type,
            )
            WatcherRecord.objects.create(
                sha256=digest, filename=path.name,
                document_type=doc.document_type, document_pk=doc.pk,
            )
        # Envoi APRÈS le commit : le worker ne peut pas lire un document pas
        # encore visible (cf. views.DocumentUploadView, même logique).
        doc_pk, doc_type = doc.pk, doc.document_type
        enqueue_document(doc_pk, source="WATCHER", document_type=doc_type)
        logger.info("[watcher] %s importé -> %s#%s", path.name, doc_type, doc_pk)
        return True

    @staticmethod
    def _move(path: Path, dest_dir: Path):
        dest_dir.mkdir(parents=True, exist_ok=True)
        target = dest_dir / path.name
        if target.exists():  # évite l'écrasement
            target = dest_dir / f"{timezone.now():%Y%m%d%H%M%S}_{path.name}"
        shutil.move(str(path), str(target))
