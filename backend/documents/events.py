"""
Événements temps réel (P1 « progression temps réel »).

Producteurs (API, workers Celery, watcher) :
    publish_document_event(doc, "transition")
        -> publié sur le canal Redis `digidoc:events:<organization_id>` APRÈS le
           commit de la transaction (un client ne peut pas recevoir un état que
           la base ne montre pas encore).

Consommateur : `GET /api/events/` (views.EventStreamView) relaie ces messages en
Server-Sent Events. Chaque connexion dure `EVENTS_STREAM_SECONDS`, puis le
client se reconnecte : un thread Gunicorn n'est jamais monopolisé longtemps.

Tout est « best effort » : si Redis est indisponible, rien n'est publié et la
PWA retombe sur son polling.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Iterator

from django.conf import settings
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger("documents.events")

_client = None


def channel_for(organization_id: int) -> str:
    return f"digidoc:events:{organization_id}"


def _redis():
    """Client Redis partagé (timeouts courts : un Redis lent ne bloque pas l'API)."""
    global _client
    if _client is None:
        import redis

        _client = redis.Redis.from_url(
            settings.REALTIME_REDIS_URL, socket_timeout=5, socket_connect_timeout=2
        )
    return _client


def document_event(doc, kind: str) -> dict:
    return {
        "kind": kind,
        "uuid": str(doc.uuid),
        "id": doc.pk,
        "document_type": doc.document_type,
        "status": doc.status,
        "deleted": doc.deleted_at is not None,
        "at": timezone.now().isoformat(),
    }


def publish_document_event(doc, kind: str) -> None:
    """Publie l'événement après le commit (immédiatement hors transaction)."""
    if not settings.REALTIME_EVENTS_ENABLED:
        return
    organization_id = doc.organization_id
    payload = json.dumps(document_event(doc, kind))
    transaction.on_commit(lambda: _publish(organization_id, payload))


def _publish(organization_id: int, payload: str) -> None:
    try:
        _redis().publish(channel_for(organization_id), payload)
    except Exception as exc:  # noqa: BLE001 - le temps réel ne doit rien casser
        logger.warning("Événement temps réel non publié : %s", exc)


def event_stream(organization_id: int, *, duration: float | None = None,
                 heartbeat: float | None = None) -> Iterator[bytes]:
    """
    Générateur SSE. La souscription Redis est ouverte AVANT le premier octet :
    si Redis est indisponible, l'exception remonte à la vue (503) au lieu
    d'un flux vide.
    """
    duration = settings.EVENTS_STREAM_SECONDS if duration is None else duration
    heartbeat = settings.EVENTS_HEARTBEAT_SECONDS if heartbeat is None else heartbeat
    pubsub = _redis().pubsub(ignore_subscribe_messages=True)
    pubsub.subscribe(channel_for(organization_id))

    def _generate() -> Iterator[bytes]:
        try:
            # `retry` : délai de reconnexion conseillé au client (ms).
            yield b"retry: 2000\n: connected\n\n"
            deadline = time.monotonic() + duration
            last_sent = time.monotonic()
            while time.monotonic() < deadline:
                message = pubsub.get_message(timeout=1.0)
                now = time.monotonic()
                if message and message.get("type") == "message":
                    data = message["data"]
                    if isinstance(data, bytes):
                        data = data.decode("utf-8")
                    yield f"event: document\ndata: {data}\n\n".encode()
                    last_sent = now
                elif now - last_sent >= heartbeat:
                    yield b": ping\n\n"  # garde la connexion ouverte (proxies)
                    last_sent = now
        finally:
            pubsub.close()

    return _generate()
