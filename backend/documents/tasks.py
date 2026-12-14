"""
Tâches Celery de Digidoc PME.

Files d'attente :
  * HIGH_PRIORITY   -> uploads PWA (téléphone, attente utilisateur)
  * NORMAL_PRIORITY -> File Watcher (scanner, e-mails, reprises)

La priorité réelle vient de la SÉPARATION DES WORKERS (un processus dédié par
file). On utilise aussi `priority=` dans `apply_async` : combiné au broker Redis
(QoS redis) si activé, cela ordonne les messages au sein d'une même file.

Flux de `process_document` :
    PENDING --process()--> PROCESSING --(OCR/VLM)--> SUBMITTED
                       \\-- erreur --+--> retry (état remis à PENDING)
                                     \\--> erreur définitive --> REJECTED

La tâche est idempotente : si le document n'est plus PENDING (déjà traité, ou
rejoué par `acks_late`), elle sort sans rien faire.
"""

from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation

from celery import shared_task
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger("documents.tasks")

#: Nombre de tentatives max avant rejet automatique.
MAX_RETRIES = 3


class RequeuedSentinel(Exception):
    """
    Levée quand la tâche s'est elle-même REDISPATCHÉE (nouveau message dans la
    file d'origine) au lieu d'appeler `self.retry()`.

    Pourquoi ? Avec le pool `prefork` (défaut de Celery), `self.retry()` relance
    bien la tâche pour une exception NON sérialisable, mais pour une exception
    picklable (TimeoutError, OSError…) le pool renvoie un simple résultat
    d'erreur au Master -> le retry est PERDU et la tâche finit en échec.

    Cette sentinelle — elle aussi picklable — est re-levée par le pool jusqu'au
    Master, qui reconnaît la tâche comme « à ne pas relancer » : le message a
    déjà été ré-enfilé par `apply_async()` (technique documentée par Celery
    pour les retries personnalisés). L'exception est volontairement vide pour
    ne pas transporter d'objet non sérialisable.
    """


# ===========================================================================
# Utilitaires
# ===========================================================================
def _get_document(doc_id: int, document_type: str | None = None):
    """
    Retrouve le document derrière son ID, quel que soit son sous-type.

    L'API ne connaît que `id` + `document_type` ; côté worker il faut la table
    concrète. Les séquences `id` sont indépendantes par table : le même nombre
    peut désigner une facture ET un devis. C'est pourquoi `enqueue_document()`
    transmet systématiquement `document_type` (cf. services.py) ; `_get_document`
    tolère l'absence de ce paramètre pour les tâches temporisées (retry) mais
    reste strict s'il est fourni.
    """
    from .models import DeliveryNote, Invoice, Quote

    models_by_type = {"invoice": Invoice, "quote": Quote, "deliverynote": DeliveryNote}

    if document_type:
        model = models_by_type.get(document_type)
        if model is None:
            raise LookupError(f"Type de document inconnu : {document_type!r}.")
        obj = model.objects.filter(pk=doc_id).first()
        if obj is None:
            raise LookupError(f"{model.__name__} #{doc_id} introuvable.")
        return obj

    # Pas de type fourni (appel manuel) : on cherche dans les trois tables et
    # on retient le plus récent.
    candidates = [
        obj
        for model in models_by_type.values()
        if (obj := model.objects.filter(pk=doc_id).first()) is not None
    ]
    if not candidates:
        raise LookupError(f"Document #{doc_id} introuvable.")
    return max(candidates, key=lambda d: d.uploaded_at)


def _as_decimal(value) -> Decimal | None:
    """Convertit une valeur JSON (str/float/int) en Decimal, ou None."""
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value).replace(" ", "").replace(",", ".")).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None


def _parse_iso_date(value):
    from datetime import date

    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _parse_iso_datetime(value):
    from datetime import datetime

    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed


def _apply_payload_to_instance(doc, payload: dict):
    """
    Copie le JSON extrait dans les champs métier du modèle concret.

    Le type détecté par le VLM peut différer du sous-type créé à l'upload
    (ex. : l'utilisateur téléverse une « facture » qui est en réalité un devis).
    Dans le MVP on ne change pas de table : on conserve le sous-type d'origine
    et on stocke malgré tout l'ensemble du JSON dans `raw_json_data`.
    """
    from .models import DeliveryNote, Invoice, Quote

    totals = payload.get("totals") or {}
    issuer = payload.get("issuer") or {}
    # Le type est celui de la table choisie à l'ingestion ; le VLM peut avoir
    # typé autrement (voir process_document) mais `document_number` est commun.
    number = payload.get("document_number") or ""

    if isinstance(doc, Invoice):
        doc.number = number or doc.number or "N/A"
        doc.supplier_name = issuer.get("name", "") or doc.supplier_name
        doc.amount_ht = _as_decimal(totals.get("amount_ht"))
        doc.tax_amount = _as_decimal(totals.get("tax_amount"))
        doc.total_amount = _as_decimal(totals.get("total_ttc"))
        doc.currency = payload.get("currency") or doc.currency
        doc.issue_date = _parse_iso_date(payload.get("date")) or doc.issue_date
        doc.due_date = _parse_iso_date(payload.get("due_date")) or doc.due_date
    elif isinstance(doc, Quote):
        doc.number = number or doc.number or "N/A"
        doc.client_name = (payload.get("customer") or {}).get("name", "") or doc.client_name
        doc.total_amount = _as_decimal(totals.get("total_ttc"))
        doc.currency = payload.get("currency") or doc.currency
        doc.valid_until = _parse_iso_date(payload.get("valid_until")) or doc.valid_until
    elif isinstance(doc, DeliveryNote):
        doc.number = number or doc.number or "N/A"
        doc.tracking_number = payload.get("tracking_number", "") or doc.tracking_number
        doc.carrier = payload.get("carrier", "") or doc.carrier
        doc.delivered_at = _parse_iso_datetime(payload.get("delivered_at"))


def apply_ai_result(doc, result) -> None:
    """
    Applique un `ExtractionResult` à un document déjà en état PROCESSING :
    JSONB, score, champs métier, puis transition `submit()` et lignes.

    Utilisé par `process_document` (pipeline réel/mock) ET par
    `manage.py demo_company` (flux File Watcher de la démo), pour garantir
    exactement le même comportement des deux côtés.
    """
    doc.raw_json_data = result.payload
    doc.confidence_score = result.confidence
    doc.extraction_status = result.status
    _apply_payload_to_instance(doc, result.payload)
    doc.save()

    fresh = _get_document(doc.pk, doc.document_type)
    fresh._fsm_actor = getattr(doc, "_fsm_actor", "") or "celery:pipeline"
    fresh.submit()
    fresh.save()
    _replace_line_items(fresh, result.payload)


def _replace_line_items(doc, payload: dict):
    """Remplace les lignes du document par celles extraites (idempotent)."""
    from django.contrib.contenttypes.models import ContentType

    from .models import DocumentLineItem

    doc_content_type = ContentType.objects.get_for_model(doc.__class__)
    DocumentLineItem.objects.filter(content_type=doc_content_type, object_id=doc.pk).delete()

    items = payload.get("line_items") or []
    new_lines = []
    for idx, item in enumerate(items):
        new_lines.append(
            DocumentLineItem(
                content_type=doc_content_type,
                object_id=doc.pk,
                position=item.get("position", idx),
                description=str(item.get("description", ""))[:500],
                quantity=_as_decimal(item.get("quantity")) or Decimal("1"),
                unit_price=_as_decimal(item.get("unit_price")),
                tax_rate=_as_decimal(item.get("tax_rate")) or Decimal("20.00"),
            )
        )
    if new_lines:
        DocumentLineItem.objects.bulk_create(new_lines)


# ===========================================================================
# Tâche principale
# ===========================================================================
@shared_task(
    bind=True,
    max_retries=MAX_RETRIES,
    name="documents.process_document",
)
# NB : la file est fixée à l'envoi (`apply_async(queue=...)`), pas ici : la
# même tâche doit pouvoir être consommée par le worker HIGH ou le NORMAL.
def process_document(self, doc_id: int, document_type: str | None = None):
    """
    Cycle complet OCR + VLM pour un document.

    Signature `bind=True` : `self` est la tâche, ce qui donne accès à
    `self.request.retries`, `self.retry()` et à l'identifiant du worker
    (`self.request.hostname`) utilisé comme acteur dans le journal d'audit.
    """
    from .ai_pipeline import ExtractionError, extract_document
    from .models import DocumentStatus

    logger.info(
        "process_document début doc_id=%s type=%s tentative=%s",
        doc_id, document_type, self.request.retries,
    )
    try:
        doc = _get_document(doc_id, document_type)
    except LookupError as exc:
        # Document supprimé entre l'enqueue et l'exécution : rien à retenter.
        logger.warning("process_document: %s", exc)
        return {"doc_id": doc_id, "result": "not_found"}

    # --- Idempotence ------------------------------------------------------
    if doc.deleted_at is not None:
        logger.info("process_document: doc %s à la corbeille, ignoré.", doc_id)
        return {"doc_id": doc_id, "result": "skipped", "status": "TRASHED"}
    if doc.status != DocumentStatus.PENDING.value:
        logger.info("process_document: doc %s déjà en %s, ignoré.", doc_id, doc.status)
        return {"doc_id": doc_id, "result": "skipped", "status": doc.status}

    # --- 1. PENDING -> PROCESSING (FSM) -------------------------------------
    # On sauvegarde en premier : la transition est ainsi visible immédiatement
    # dans le dashboard, pendant que l'IA travaille (potentiellement 1 minute).
    doc._fsm_actor = f"celery:{self.request.hostname}"
    doc.process()
    doc.save(update_fields=["status", "error_message", "processed_at", "updated_at"])

    # --- 2. Extraction OCR + VLM --------------------------------------------
    try:
        result = extract_document(
            doc.original_file.path,
            filename=doc.original_file.name,
            document_type_hint=doc.document_type,
        )

        # --- 3. PROCESSING -> SUBMITTED (FSM) ------------------------------
        # `apply_ai_result` écrit les champs métier, puis recharge l'instance
        # avant `submit()` (django-fsm 5 : une instance qui a déjà transitionné
        # ne peut pas en transitionner une seconde sans rechargement).
        # La transaction garantit qu'aucun état partiel n'est visible.
        with transaction.atomic():
            apply_ai_result(doc, result)

        logger.info(
            "process_document OK doc=%s type=%s confiance=%.3f",
            doc_id, type(doc).__name__, result.confidence,
        )
        return {
            "doc_id": doc_id,
            "result": "submitted",
            "document_type": type(doc).__name__,
            "confidence": result.confidence,
        }

    except ExtractionError as exc:
        # Erreur NON récupérable (fichier corrompu, format inattendu) :
        # rejet immédiat, inutile de consommer les tentatives.
        logger.error("process_document: extraction impossible doc=%s : %s", doc_id, exc)
        return _finalize_reject(doc, str(exc), document_type=document_type)

    except Exception as exc:  # noqa: BLE001 - frontière d'erreur volontairement large
        logger.exception("process_document: erreur inattendue doc=%s", doc_id)
        return _handle_retryable_error(self, doc, exc, document_type=document_type)


def _handle_retryable_error(task, doc, exc: Exception, *, document_type: str | None):
    """
    Erreur transitoire (timeout GPU, broker, disque plein…) :
      1. on repasse le document en PENDING (la FSM n'a pas d'état ERROR dans le
         MVP, cf. cahier des charges) ;
      2. on ré-enfile la tâche avec backoff exponentiel (10s, 20s, 40s) ;
      3. au-delà de MAX_RETRIES : REJECTED avec message d'erreur.
    """
    from .models import DocumentStatus

    doc.retry_count = task.request.retries + 1
    doc.error_message = f"{type(exc).__name__}: {exc}"[:2000]

    doc.__class__.objects.filter(pk=doc.pk).update(
        retry_count=doc.retry_count, error_message=doc.error_message
    )
    if task.request.retries >= MAX_RETRIES:
        return _finalize_reject(doc, doc.error_message, document_type=document_type)

    # Remise en PENDING : on ne peut pas assigner `status` directement
    # (protected=True), on utilise donc queryset.update, équivalent à un
    # "rollback FSM" contrôlé et explicite (l'objet en mémoire est périmé :
    # on le recharge pour rester cohérent).
    doc.__class__.objects.filter(pk=doc.pk).update(
        status=DocumentStatus.PENDING.value,
        retry_count=doc.retry_count,
        error_message=doc.error_message,
    )
    countdown = 10 * (2 ** task.request.retries)  # 10s, 20s, 40s
    logger.warning(
        "process_document: retry %s/%s dans %ss (doc=%s)",
        doc.retry_count, MAX_RETRIES, countdown, doc.pk,
    )
    # Re-enfilage dans la MÊME file que le message courant, avec compteur
    # incrémenté. Le message d'origine sera acquitté par Celery une fois la
    # sentinelle `RequeuedSentinel` remontée au Master.
    process_document.apply_async(
        args=(doc.pk, document_type),
        retries=task.request.retries + 1,
        countdown=countdown,
        queue=task.request.delivery_info.get("routing_key") or "NORMAL_PRIORITY",
        priority=0,  # une reprise passe devant le reste de la file
    )
    raise RequeuedSentinel(
        f"process_document({doc.pk}) ré-enfilé (tentative {doc.retry_count}/{MAX_RETRIES})."
    )


def _finalize_reject(doc, reason: str, *, document_type: str | None = None):
    """
    Marque le document REJECTED via la FSM et persiste la raison.

    On recharge l'instance depuis la base : cela évite de sauvegarder des
    champs métier partiellement remplis par l'extraction qui a échoué.
    """
    try:
        fresh = _get_document(doc.pk, document_type) if document_type else doc
        fresh.error_message = reason[:2000]
        fresh._fsm_actor = "celery:pipeline"
        fresh.reject()
        fresh.save()
        return {"doc_id": fresh.pk, "result": "rejected", "reason": reason[:200]}
    except Exception:  # pragma: no cover - ne doit pas masquer l'erreur d'origine
        logger.exception("_finalize_reject: rejet impossible pour doc=%s", doc.pk)
        return {"doc_id": doc.pk, "result": "reject_failed", "reason": reason[:200]}


# ===========================================================================
# Tâches annexes
# ===========================================================================
@shared_task(name="documents.reprocess_document")
def reprocess_document(doc_id: int, document_type: str | None = None):
    """
    Relance un document REJECTED via la transition FSM `reprocess()`
    (REJECTED -> PENDING, auditée). Même chemin que l'action API
    `{"action": "reprocess"}` ; utile depuis un shell ou un script d'exploitation.
    """
    from .models import DocumentStatus
    from .services import reprocess

    try:
        doc = _get_document(doc_id, document_type)
    except LookupError:
        return {"doc_id": doc_id, "result": "not_found"}

    if doc.status != DocumentStatus.REJECTED.value or doc.deleted_at is not None:
        return {"doc_id": doc_id, "result": "skipped", "status": doc.status}

    with transaction.atomic():
        doc._fsm_actor = "celery:reprocess"
        reprocess(doc)
    return {"doc_id": doc_id, "result": "requeued"}


@shared_task(
    name="documents.send_document_notification",
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=30,
    max_retries=3,
)
def send_document_notification(document_type: str, doc_id: int, transition: str,
                                actor_id: int | None = None):
    """E-mail + Web Push d'une transition (voir documents.notifications)."""
    from .notifications import deliver

    try:
        doc = _get_document(doc_id, document_type)
    except LookupError:
        return {"doc_id": doc_id, "result": "not_found"}
    if doc.deleted_at is not None:
        return {"doc_id": doc_id, "result": "skipped"}
    sent = deliver(doc, transition, exclude_user_id=actor_id)
    logger.info("Notification %s doc=%s#%s : %s", transition, document_type, doc_id, sent)
    return {"doc_id": doc_id, "result": "sent", **sent}


@shared_task(name="documents.purge_documents")
def purge_documents():
    """Tâche nocturne (celery-beat) : corbeille expirée + politique de rétention."""
    from .services import purge_expired_documents

    return purge_expired_documents()
