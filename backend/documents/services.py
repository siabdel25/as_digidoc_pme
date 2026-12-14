"""
Routage des documents vers les files Celery.

Ce module est le SEUL endroit qui décide « quelle file pour quel document ».
L'API (upload PWA), le File Watcher et les commandes de management l'utilisent
tous : la règle de priorité n'est donc jamais dupliquée ni divergente.
"""

from __future__ import annotations

import logging

from django.conf import settings

from .models import Document, DocumentStatus, ExtractionStatus, Source

logger = logging.getLogger("documents.services")

QUEUE_HIGH = "HIGH_PRIORITY"
QUEUE_NORMAL = "NORMAL_PRIORITY"

#: Source -> file Celery.
SOURCE_QUEUES = {
    Source.PWA.value: QUEUE_HIGH,
    Source.WATCHER.value: QUEUE_NORMAL,
}

#: Priorité Redis (0 = plus prioritaire, 9 = moins prioritaire).
SOURCE_PRIORITIES = {
    Source.PWA.value: 0,
    Source.WATCHER.value: 5,
}


def queue_for(source: str) -> str:
    """File Celery associée à un canal d'ingestion."""
    return SOURCE_QUEUES.get(source, QUEUE_NORMAL)


def enqueue_document(doc_id: int, *, source: str, document_type: str) -> str:
    """
    Envoie `process_document` dans la bonne file.

    `delay()` est importé localement pour éviter un import circulaire
    tasks <-> services.
    """
    from .tasks import process_document

    queue = queue_for(source)
    # Args positionnels = signature de `process_document(doc_id, document_type)`.
    task = process_document.apply_async(
        args=(doc_id, document_type),
        queue=queue,
        priority=SOURCE_PRIORITIES.get(source, 5),
    )
    # AsyncResult expose `.id` ; EagerResult (mode eager) expose également
    # `.id` via l'attribut `.task_id` de l'`AsyncResult` éphémère : lire `.id`
    # en priorité reste correct dans les deux cas.
    task_id = getattr(task, "id", None) or getattr(task, "task_id", None)
    logger.info(
        "Document #%s (%s) enfilé dans %s task_id=%s", doc_id, document_type, queue, task_id
    )
    return task_id or ""


def create_document_from_upload(*, uploaded_file, source: str, document_type: str,
                                uploaded_by=None, organization=None) -> Document:
    """
    Crée le document concret (PENDING), sans l'enfiler.

    Séparé de `enqueue_document` pour permettre : la création transactionnelle
    côté API, puis l'envoi APRÈS le commit (`transaction.on_commit`) afin qu'un
    worker ne puisse pas lire un document non encore visible.
    """
    from .serializers import DOCUMENT_TYPE_MODELS

    from .models import Organization

    model = DOCUMENT_TYPE_MODELS[document_type]
    # Canaux sans utilisateur (File Watcher, démo) : organisation par défaut.
    if organization is None:
        organization = Organization.get_default()
    return model.objects.create(
        organization=organization,
        original_file=uploaded_file,
        source=source,
        uploaded_by=uploaded_by,
        # Numéro provisoire jusqu'à l'extraction (voir _apply_payload_to_instance)
        number="EN-ATTENTE",
        extraction_status="",
    )


def build_dashboard_stats(organization) -> dict:
    """Agrégats d'UNE organisation pour les cartes du dashboard (une requête par sous-type)."""
    from django.db.models import Count

    from .models import DeliveryNote, Invoice, Quote

    counters = {status: 0 for status in DocumentStatus.values()}
    by_type = {"invoice": 0, "quote": 0, "deliverynote": 0}

    for model in (Invoice, Quote, DeliveryNote):
        rows = model.objects.filter(organization=organization).values("status").annotate(n=Count("id"))
        for row in rows:
            counters[row["status"]] += row["n"]
            by_type[model._meta.model_name] += row["n"]

    return {
        "total": sum(counters.values()),
        "by_status": counters,
        "by_type": by_type,
        "processing_mode": settings.PROCESSING_MODE,
    }
