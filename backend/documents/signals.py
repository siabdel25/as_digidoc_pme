"""
Side-effects des transitions de la machine à états.

django-fsm émet `post_transition` pour CHAQUE transition réussie, avec :
    sender, instance, name (nom de la méthode de transition), source, target,
    field, method_args, method_kwargs

On s'y abonne pour :
1. écrire une ligne dans `DocumentStatusLog` (audit : qui, quand, quoi) ;
2.émettre une notification (log structuré + hook extensible).

Exécution SYNCHRONE, dans la transaction du `.save()` qui a déclenché la
transition : rester "best effort", une exception annulerait le changement d'état.
"""

import logging

from django.contrib.contenttypes.models import ContentType
from django_fsm.signals import post_transition  # type: ignore[import-untyped]

logger = logging.getLogger("documents.fsm")

# Cache process-local : évite une requête ContentType à chaque transition.
_CONTENT_TYPE_CACHE: dict[str, ContentType] = {}

#: Référence FORTE au handler. Django ne garde qu'une *weakref* vers un
#: receiver passé en fonction : sans cette variable, le handler importé
#: dynamiquement dans `AppConfig.ready()` serait ramassé par le GC et le
#: signal n'aurait plus aucun abonné.
log_transition_handler = None


def _content_type_for(instance) -> ContentType:
    key = f"{instance._meta.app_label}.{instance._meta.model_name}"
    ct = _CONTENT_TYPE_CACHE.get(key)
    if ct is None:
        ct = ContentType.objects.get_for_model(instance.__class__)
        _CONTENT_TYPE_CACHE[key] = ct
    return ct


def _as_status(value) -> str:
    """`source`/`target` peuvent être des str, des membres d'enum ou None."""
    if value is None:
        return ""
    return getattr(value, "value", str(value))


def log_transition(sender, instance, name, source, target, **kwargs):
    """Journalise la transition et déclenche la notification associée."""
    from .models import Document, DocumentStatusLog

    # Ce module est importé pour toutes les apps : filtre sur les Documents.
    if not isinstance(instance, Document):
        return

    old_status = _as_status(source)
    new_status = _as_status(target) or instance.status
    # Acteur responsable de la transition. Priorité :
    #   1. `_fsm_actor` (posé explicitement par une tâche ou une vue) ;
    #   2. utilisateur authentifié attaché par la vue (`_fsm_request_user`) ;
    #   3. "system".
    actor_label = getattr(instance, "_fsm_actor", "") or "system"
    request_user = getattr(instance, "_fsm_request_user", None)
    if actor_label == "system" and request_user is not None:
        actor_label = f"user:{request_user}"

    DocumentStatusLog.objects.create(
        content_type=_content_type_for(instance),
        object_id=instance.pk or 0,
        old_status=old_status,
        new_status=new_status,
        transition_name=name,
        actor_label=actor_label[:120],
        message=str(getattr(instance, "last_transition_reason", "") or ""),
    )

    logger.info(
        "FSM %s#%s : %s -> %s (%s) par %s",
        instance._meta.model_name, instance.pk,
        old_status or "∅", new_status, name, actor_label,
    )
    notify_transition(instance, name, old_status, new_status)


# Branchement explicite du handler sur le signal django-fsm.
post_transition.connect(log_transition, dispatch_uid="documents.log_transition")
log_transition_handler = log_transition


def notify_transition(instance, name, old_status, new_status):
    """
    Side-effects externes d'une transition, tous différés APRÈS le commit :

      - événement temps réel (SSE) pour les dashboards ouverts (`events`) ;
      - `submit` / `reject` -> e-mail + Web Push (`notifications`, via Celery).

    Point d'extension restant : `verify` -> webhook ERP (Pennylane, Sage, SAP).
    """
    from .events import publish_document_event
    from .notifications import schedule_transition_notification

    logger.info(
        "NOTIFICATION | doc=%s#%s | transition=%s | %s -> %s",
        instance._meta.model_name, instance.pk, name, old_status or "∅", new_status,
    )
    publish_document_event(instance, "transition")
    schedule_transition_notification(instance, name)
