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
    from .events import publish_document_event

    doc = model.objects.create(
        organization=organization,
        original_file=uploaded_file,
        source=source,
        uploaded_by=uploaded_by,
        # Numéro provisoire jusqu'à l'extraction (voir _apply_payload_to_instance)
        number="EN-ATTENTE",
        extraction_status="",
    )
    publish_document_event(doc, "created")
    return doc


def build_dashboard_stats(organization) -> dict:
    """Agrégats d'UNE organisation pour les cartes du dashboard (une requête par sous-type)."""
    from django.db.models import Count

    from .models import DeliveryNote, Invoice, Quote

    counters = {status: 0 for status in DocumentStatus.values()}
    by_type = {"invoice": 0, "quote": 0, "deliverynote": 0}
    trash = 0

    for model in (Invoice, Quote, DeliveryNote):
        scoped = model.objects.filter(organization=organization)
        rows = scoped.alive().values("status").annotate(n=Count("id"))
        for row in rows:
            counters[row["status"]] += row["n"]
            by_type[model._meta.model_name] += row["n"]
        trash += scoped.trashed().count()

    return {
        "total": sum(counters.values()),
        "by_status": counters,
        "by_type": by_type,
        "trash": trash,
        "processing_mode": settings.PROCESSING_MODE,
    }


# ===========================================================================
# Audit hors FSM (corrections, corbeille)
# ===========================================================================
def log_document_event(doc, *, name: str, actor, message: str = "") -> None:
    """Ligne d'audit pour une action qui ne change PAS l'état FSM."""
    from django.contrib.contenttypes.models import ContentType

    from .models import DocumentStatusLog

    DocumentStatusLog.objects.create(
        content_type=ContentType.objects.get_for_model(type(doc)),
        object_id=doc.pk,
        old_status=doc.status,
        new_status=doc.status,
        transition_name=name,
        actor_label=(f"user:{actor}" if actor is not None else "system")[:120],
        message=message,
    )


# ===========================================================================
# Human-in-the-Loop : correction des champs extraits avant validation
# ===========================================================================
def _jsonable(value):
    from datetime import date, datetime
    from decimal import Decimal

    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def apply_corrections(doc, *, fields: dict, lines: list[dict] | None, user) -> list[str]:
    """
    Applique des champs DÉJÀ validés (serializer) + remplace éventuellement les
    lignes. Écrit l'audit et garde la trace des corrections dans
    `raw_json_data["_corrections"]` (la sortie brute de l'IA reste intacte :
    c'est la base de calibration du score de confiance).

    Renvoie la liste des champs réellement modifiés.
    """
    from django.contrib.contenttypes.models import ContentType
    from django.utils import timezone

    from .events import publish_document_event
    from .models import DocumentLineItem

    changes = {}
    for name, value in fields.items():
        old = getattr(doc, name)
        if old != value:
            changes[name] = [_jsonable(old), _jsonable(value)]
            setattr(doc, name, value)

    changed = sorted(changes)
    if lines is not None:
        content_type = ContentType.objects.get_for_model(type(doc))
        DocumentLineItem.objects.filter(content_type=content_type, object_id=doc.pk).delete()
        DocumentLineItem.objects.bulk_create(
            DocumentLineItem(content_type=content_type, object_id=doc.pk,
                             position=index, **line)
            for index, line in enumerate(lines)
        )
        changed.append("lines")

    if not changed:
        return []

    raw = dict(doc.raw_json_data or {})
    raw.setdefault("_corrections", []).append({
        "at": timezone.now().isoformat(),
        "by": user.get_username() if user else None,
        "fields": changes,
        "lines_replaced": len(lines) if lines is not None else None,
    })
    doc.raw_json_data = raw
    # `status` est un FSMField protégé : on n'écrit QUE les champs concernés.
    doc.save(update_fields=[*changes, "raw_json_data", "updated_at"])

    message = "Champs corrigés : " + ", ".join(changed)
    log_document_event(doc, name="edit", actor=user, message=message)
    publish_document_event(doc, "updated")
    return changed


# ===========================================================================
# Reprise d'un document rejeté
# ===========================================================================
def reprocess(doc, *, user=None) -> None:
    """REJECTED -> PENDING (FSM, audité) puis ré-enfilage APRÈS le commit."""
    from django.db import transaction

    doc._fsm_request_user = user
    doc.reprocess()
    doc.save()
    doc_pk, source, doc_type = doc.pk, doc.source, doc.document_type
    transaction.on_commit(
        lambda: enqueue_document(doc_pk, source=source, document_type=doc_type)
    )


# ===========================================================================
# Corbeille & purge (RGPD)
# ===========================================================================
def trash_document(doc, *, user) -> None:
    from django.utils import timezone

    from .events import publish_document_event

    doc.deleted_at = timezone.now()
    doc.deleted_by = user
    doc.save(update_fields=["deleted_at", "deleted_by", "updated_at"])
    log_document_event(doc, name="trash", actor=user, message="Mis à la corbeille.")
    publish_document_event(doc, "trashed")


def restore_document(doc, *, user) -> None:
    from .events import publish_document_event

    doc.deleted_at = None
    doc.deleted_by = None
    doc.save(update_fields=["deleted_at", "deleted_by", "updated_at"])
    log_document_event(doc, name="restore", actor=user, message="Restauré depuis la corbeille.")
    publish_document_event(doc, "restored")


def purge_document(doc) -> None:
    """
    Suppression DÉFINITIVE : fichier original, lignes (GenericRelation, en
    cascade), historique d'audit et trace du File Watcher, puis le document.
    """
    from django.contrib.contenttypes.models import ContentType

    from .models import DocumentStatusLog, WatcherRecord

    content_type = ContentType.objects.get_for_model(type(doc))
    DocumentStatusLog.objects.filter(content_type=content_type, object_id=doc.pk).delete()
    WatcherRecord.objects.filter(document_type=doc.document_type, document_pk=doc.pk).delete()
    file_field = doc.original_file
    file_name = file_field.name if file_field else ""
    storage = file_field.storage if file_field else None
    doc.delete()
    if file_name:
        try:
            storage.delete(file_name)
        except OSError as exc:
            logger.warning("Fichier non supprimé (%s) : %s", file_name, exc)


def purge_expired_documents(*, now=None, dry_run: bool = False) -> dict:
    """
    Politique de rétention (tâche nocturne `documents.purge_documents` et
    `manage.py purge_documents`) :
      1. corbeille plus vieille que TRASH_RETENTION_DAYS -> purge ;
      2. si DOCUMENT_RETENTION_DAYS > 0 : documents terminés (VERIFIED /
         REJECTED) reçus avant cette limite -> purge.
    """
    from datetime import timedelta

    from django.utils import timezone

    from .models import DeliveryNote, Invoice, Quote

    now = now or timezone.now()
    terminal = [DocumentStatus.VERIFIED.value, DocumentStatus.REJECTED.value]
    counts = {"trash": 0, "retention": 0}
    for model in (Invoice, Quote, DeliveryNote):
        batches = [("trash", model.objects.trashed().filter(
            deleted_at__lt=now - timedelta(days=settings.TRASH_RETENTION_DAYS)))]
        if settings.DOCUMENT_RETENTION_DAYS > 0:
            batches.append(("retention", model.objects.alive().filter(
                status__in=terminal,
                uploaded_at__lt=now - timedelta(days=settings.DOCUMENT_RETENTION_DAYS))))
        for key, queryset in batches:
            for doc in list(queryset):
                counts[key] += 1
                if not dry_run:
                    purge_document(doc)
    logger.info("Purge %s : %s", "simulée" if dry_run else "effectuée", counts)
    return counts
