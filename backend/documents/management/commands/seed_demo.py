"""
Données de démonstration pour le dashboard (à lancer une fois).

    python manage.py seed_demo --count 12

Génère des documents dans tous les états en passant PAR la machine à états
(process -> submit -> verify/reject), de sorte que l'historique et les logs
soient cohérents. Aucun document n'est mis en file Celery : le pipeline IA
est appelé en direct (mode mock) pour un remplissage immédiat.
"""

import io
import random

from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction

from documents.ai_pipeline import extract_document
from documents.models import DeliveryNote, Invoice, Quote
from documents.services import create_document_from_upload
from documents.tasks import _apply_payload_to_instance, _replace_line_items


# PNG 1x1 transparent : suffisant comme "photo" pour le mock (le pipeline
# lit le hash du fichier, pas les pixels).
_TINY_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
    "890000000d49444154789c6360000002000100ffff03000006000557bfabd400"
    "00000049454e44ae426082"
)

_STATUSES = ["PENDING", "PROCESSING", "SUBMITTED", "SUBMITTED", "SUBMITTED", "VERIFIED", "REJECTED"]


class Command(BaseCommand):
    help = "Crée des documents de démonstration dans tous les statuts."

    def add_arguments(self, parser):
        parser.add_argument("--count", type=int, default=12)

    def handle(self, *args, **options):
        count = options["count"]
        models = [Invoice, Quote, DeliveryNote]
        created = []

        for i in range(count):
            target_status = random.choice(_STATUSES)
            with transaction.atomic():
                doc = create_document_from_upload(
                    uploaded_file=ContentFile(_TINY_PNG, name=f"demo_{i:03d}.png"),
                    source=random.choice(["PWA", "PWA", "WATCHER"]),
                    document_type=random.choice(["invoice", "invoice", "quote", "delivery_note"]),
                )
                result = extract_document(
                    doc.original_file.path, filename=doc.original_file.name
                )
                doc.raw_json_data = result.payload
                doc.confidence_score = result.confidence
                doc.extraction_status = result.status
                _apply_payload_to_instance(doc, result.payload)

                if target_status == "PENDING":
                    doc.save()
                else:
                    doc._fsm_actor = "celery:seed"
                    doc.process()
                    if target_status == "PROCESSING":
                        doc.save()
                    else:
                        doc.submit()
                        if target_status == "VERIFIED":
                            doc.verify()
                        elif target_status == "REJECTED":
                            doc.reject()
                        doc.save()
                        _replace_line_items(doc, result.payload)
                created.append((doc.document_type, doc.pk, doc.status))

        self.stdout.write(self.style.SUCCESS(f"{len(created)} documents créés :"))
        for doc_type, pk, status in created:
            self.stdout.write(f"  - {doc_type}#{pk} [{status}]")
