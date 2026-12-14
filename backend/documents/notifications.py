"""
Notifications des transitions métier (P1 « notification réelle »).

    submit  -> « Document prêt à vérifier »      (e-mail + Web Push)
    reject  -> « Document rejeté » + motif        (e-mail + Web Push)

Flux : `signals.log_transition` -> `schedule_transition_notification()` qui,
APRÈS le commit, enfile la tâche Celery `documents.send_document_notification`.
La tâche appelle `deliver()` : rien n'est envoyé dans la transaction de la
transition, et une panne SMTP / push ne peut jamais annuler un changement d'état.

Destinataires : l'auteur de l'upload s'il est connu, sinon (File Watcher, démo)
les membres actifs de l'organisation. L'utilisateur qui a lui-même déclenché la
transition (ex. : il vient de rejeter le document) n'est pas notifié.
"""

from __future__ import annotations

import json
import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.db import transaction

logger = logging.getLogger("documents.notifications")

#: Transitions notifiées -> (sujet, gabarit du corps).
MESSAGES = {
    "submit": (
        "Document prêt à vérifier",
        "{label} {number} a été analysé (confiance {confidence}).\n"
        "Vérifiez les données extraites puis validez-le :\n{url}",
    ),
    "reject": (
        "Document rejeté",
        "{label} {number} a été rejeté.\nMotif : {reason}\n\n{url}",
    ),
}


# ---------------------------------------------------------------------------
# Déclenchement (dans la transaction de la transition)
# ---------------------------------------------------------------------------
def schedule_transition_notification(doc, name: str) -> None:
    if name not in MESSAGES:
        return
    actor = getattr(doc, "_fsm_request_user", None)
    args = (doc.document_type, doc.pk, name, getattr(actor, "pk", None))

    def _enqueue():
        from .tasks import send_document_notification

        try:
            send_document_notification.apply_async(args=args, queue="NORMAL_PRIORITY")
        except Exception as exc:  # noqa: BLE001 - broker indisponible : on n'échoue pas
            logger.warning("Notification non enfilée (%s#%s) : %s", args[0], args[1], exc)

    transaction.on_commit(_enqueue)


# ---------------------------------------------------------------------------
# Envoi (dans la tâche Celery)
# ---------------------------------------------------------------------------
def recipients_for(doc, *, exclude_user_id=None) -> list:
    User = get_user_model()
    if doc.uploaded_by_id:
        users = User.objects.filter(pk=doc.uploaded_by_id, is_active=True)
    else:
        users = User.objects.filter(membership__organization_id=doc.organization_id,
                                    is_active=True)
    if exclude_user_id:
        users = users.exclude(pk=exclude_user_id)
    return list(users)


def document_url(doc) -> str:
    return f"{settings.FRONTEND_URL}/documents/{doc.uuid}"


def render(doc, name: str) -> tuple[str, str]:
    subject, body = MESSAGES[name]
    number = getattr(doc, "number", "") or f"#{doc.pk}"
    confidence = (f"{round(doc.confidence_score * 100)} %"
                  if doc.confidence_score is not None else "inconnue")
    return (
        f"[Digidoc] {subject} : {doc.document_type_label} {number}",
        body.format(
            label=doc.document_type_label,
            number=number,
            confidence=confidence,
            reason=doc.error_message or _last_reason(doc) or "non précisé",
            url=document_url(doc),
        ),
    )


def _last_reason(doc) -> str:
    from django.contrib.contenttypes.models import ContentType

    from .models import DocumentStatusLog

    log = DocumentStatusLog.objects.filter(
        content_type=ContentType.objects.get_for_model(type(doc)),
        object_id=doc.pk, transition_name="reject",
    ).first()
    return log.message if log else ""


def deliver(doc, name: str, *, exclude_user_id=None) -> dict:
    """Envoie e-mails et push. Renvoie des compteurs (journalisés par la tâche)."""
    users = recipients_for(doc, exclude_user_id=exclude_user_id)
    subject, body = render(doc, name)
    sent = {"email": 0, "push": 0}

    if settings.NOTIFY_EMAIL_ENABLED:
        emails = sorted({u.email for u in users if u.email})
        for email in emails:  # un envoi par destinataire : pas d'adresses croisées
            try:
                send_mail(subject, body, None, [email], fail_silently=False)
                sent["email"] += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("E-mail non envoyé à %s : %s", email, exc)

    if push_enabled():
        payload = {
            "title": subject.removeprefix("[Digidoc] "),
            "body": body.split("\n")[0],
            "url": f"/documents/{doc.uuid}",
            "tag": f"doc-{doc.uuid}",
        }
        sent["push"] = send_push([u.pk for u in users], payload)
    return sent


# ---------------------------------------------------------------------------
# Web Push (pywebpush + VAPID)
# ---------------------------------------------------------------------------
def push_enabled() -> bool:
    return bool(settings.VAPID_PUBLIC_KEY and settings.VAPID_PRIVATE_KEY)


def send_push(user_ids: list[int], payload: dict) -> int:
    from .models import PushSubscription

    try:
        from pywebpush import WebPushException, webpush
    except ImportError:
        logger.warning("pywebpush absent : notifications push désactivées.")
        return 0

    delivered = 0
    for sub in PushSubscription.objects.filter(user_id__in=user_ids):
        try:
            webpush(
                subscription_info={"endpoint": sub.endpoint,
                                   "keys": {"p256dh": sub.p256dh, "auth": sub.auth}},
                data=json.dumps(payload),
                vapid_private_key=settings.VAPID_PRIVATE_KEY,
                vapid_claims={"sub": settings.VAPID_SUBJECT},
                ttl=24 * 3600,
                timeout=10,
            )
            delivered += 1
        except WebPushException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (404, 410):  # abonnement expiré / révoqué côté navigateur
                sub.delete()
                logger.info("Abonnement push expiré supprimé (user=%s).", sub.user_id)
            else:
                logger.warning("Push non délivré (user=%s) : %s", sub.user_id, exc)
        except Exception as exc:  # noqa: BLE001 - réseau, service de push…
            logger.warning("Push non délivré (user=%s) : %s", sub.user_id, exc)
    return delivered
