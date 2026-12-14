"""
P1 — robustesse produit :
UUID global, corrections HITL, reprise des rejetés, corbeille/purge (RGPD),
notifications (e-mail + Web Push) et événements temps réel (SSE).
"""

import json
from datetime import timedelta
from decimal import Decimal
from unittest import mock

import pytest
from django.core import mail
from django.utils import timezone
from rest_framework.test import APIClient

from documents.models import (
    DocumentLineItem,
    DocumentStatusLog,
    Invoice,
    Membership,
    Organization,
    PushSubscription,
)

from .factories import make_document, realize

pytestmark = pytest.mark.django_db


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture
def user(django_user_model):
    user = django_user_model.objects.create_user("operateur", password="x",
                                                 email="operateur@pme.test")
    Membership.objects.create(user=user, organization=Organization.get_default())
    return user


@pytest.fixture
def client(user):
    api_client = APIClient()
    api_client.force_authenticate(user)
    return api_client


@pytest.fixture
def outsider(django_user_model):
    other = Organization.objects.create(name="Autre PME", slug="autre")
    stranger = django_user_model.objects.create_user("intrus", password="x")
    Membership.objects.create(user=stranger, organization=other)
    api_client = APIClient()
    api_client.force_authenticate(stranger)
    return api_client


def submitted(seed="p1", uploaded_by=None):
    from documents.tasks import process_document

    doc = make_document("invoice", seed=seed)
    if uploaded_by is not None:
        Invoice.objects.filter(pk=doc.pk).update(uploaded_by=uploaded_by)
    process_document.apply(args=(doc.pk, "invoice")).get()
    doc = realize(doc)
    assert doc.status == "SUBMITTED"
    return doc


def rejected(client, seed="p1-rej"):
    doc = submitted(seed)
    response = client.post(url(doc, "transition/"), {"action": "reject", "reason": "flou"},
                           format="json")
    assert response.status_code == 200
    return realize(doc)


def url(doc, suffix=""):
    return f"/api/documents/{doc.uuid}/{suffix}"


# ---------------------------------------------------------------------------
# UUID global
# ---------------------------------------------------------------------------
def test_uuid_is_global_and_addresses_the_document(client):
    invoice = make_document("invoice", seed="u1")
    quote = make_document("quote", seed="u2")
    assert invoice.uuid != quote.uuid

    body = client.get(url(quote)).json()
    assert body["uuid"] == str(quote.uuid)
    assert body["document_type"] == "quote"
    # Route historique toujours valide
    assert client.get(f"/api/documents/quote/{quote.pk}/").json()["uuid"] == str(quote.uuid)
    # Présent dans la liste
    uuids = {row["uuid"] for row in client.get("/api/documents/").json()["results"]}
    assert {str(invoice.uuid), str(quote.uuid)} <= uuids


def test_uuid_of_another_organization_is_404(outsider):
    doc = make_document("invoice", seed="u3")
    assert outsider.get(url(doc)).status_code == 404
    assert outsider.patch(url(doc), {"fields": {"number": "X"}}, format="json").status_code == 404
    assert outsider.delete(url(doc)).status_code == 404


# ---------------------------------------------------------------------------
# HITL : corrections avant validation
# ---------------------------------------------------------------------------
def test_patch_corrects_fields_and_lines_with_audit(client):
    doc = submitted("edit")
    ai_number = doc.number
    response = client.patch(url(doc), {
        "fields": {"number": "FA-CORRIGE-1", "total_amount": "1234.50",
                   "issue_date": "2026-11-30"},
        "lines": [{"description": "Prestation", "quantity": "2", "unit_price": "100.00",
                   "tax_rate": "20"}],
    }, format="json")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["document_fields"]["number"] == "FA-CORRIGE-1"
    assert body["document_fields"]["total_amount"] == "1234.50"
    assert [line["description"] for line in body["lines"]] == ["Prestation"]
    assert body["history"][0]["transition"] == "edit"
    assert "number" in body["history"][0]["message"]

    doc = realize(doc)
    assert doc.status == "SUBMITTED"            # la correction ne valide pas
    assert doc.total_amount == Decimal("1234.50")
    correction = doc.raw_json_data["_corrections"][-1]
    assert correction["by"] == "operateur"
    assert correction["fields"]["number"] == [ai_number, "FA-CORRIGE-1"]
    assert DocumentLineItem.objects.filter(object_id=doc.pk).count() == 1


def test_patch_rejects_unknown_or_invalid_fields(client):
    doc = submitted("edit-bad")
    unknown = client.patch(url(doc), {"fields": {"status": "VERIFIED"}}, format="json")
    assert unknown.status_code == 400
    assert "status" in json.dumps(unknown.json())
    invalid = client.patch(url(doc), {"fields": {"total_amount": "beaucoup"}}, format="json")
    assert invalid.status_code == 400
    empty = client.patch(url(doc), {}, format="json")
    assert empty.status_code == 400
    assert realize(doc).status == "SUBMITTED"


def test_patch_refused_outside_submitted(client):
    doc = make_document("invoice", seed="edit-pending")  # PENDING
    response = client.patch(url(doc), {"fields": {"number": "X"}}, format="json")
    assert response.status_code == 409


# ---------------------------------------------------------------------------
# Reprise d'un document rejeté
# ---------------------------------------------------------------------------
def test_reprocess_rejected_document(client, django_capture_on_commit_callbacks):
    doc = rejected(client)
    assert "reprocess" in client.get(url(doc)).json()["available_transitions"]

    with mock.patch("documents.tasks.process_document.apply_async") as enqueue, \
            django_capture_on_commit_callbacks(execute=True):
        response = client.post(url(doc, "transition/"), {"action": "reprocess"}, format="json")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "PENDING"
    assert body["retry_count"] == 0 and body["error_message"] == ""
    assert body["history"][0]["transition"] == "reprocess"
    assert body["history"][0]["actor"] == "user:operateur"
    enqueue.assert_called_once()
    assert enqueue.call_args.kwargs["args"] == (doc.pk, "invoice")


def test_reprocess_only_from_rejected(client):
    doc = submitted("reproc-409")
    response = client.post(url(doc, "transition/"), {"action": "reprocess"}, format="json")
    assert response.status_code == 409


def test_reprocess_task_uses_fsm(client, django_capture_on_commit_callbacks):
    from documents.tasks import reprocess_document

    doc = rejected(client, "reproc-task")
    with mock.patch("documents.tasks.process_document.apply_async"), \
            django_capture_on_commit_callbacks(execute=True):
        assert reprocess_document.apply(args=(doc.pk, "invoice")).get()["result"] == "requeued"
    log = DocumentStatusLog.objects.filter(object_id=doc.pk).first()
    assert (log.transition_name, log.actor_label) == ("reprocess", "celery:reprocess")


# ---------------------------------------------------------------------------
# Corbeille
# ---------------------------------------------------------------------------
def test_trash_and_restore(client):
    doc = submitted("trash")
    response = client.delete(url(doc))
    assert response.status_code == 200
    assert response.json()["is_deleted"] is True
    assert response.json()["available_transitions"] == []

    listed = {row["uuid"] for row in client.get("/api/documents/").json()["results"]}
    assert str(doc.uuid) not in listed
    trash = client.get("/api/documents/", {"trash": "1"}).json()["results"]
    assert [row["uuid"] for row in trash] == [str(doc.uuid)]
    stats = client.get("/api/documents/stats/").json()
    assert stats["trash"] == 1 and stats["total"] == 0

    # Pas de transition ni de correction sur un document à la corbeille
    verify = client.post(url(doc, "transition/"), {"action": "verify"}, format="json")
    assert verify.status_code == 409
    assert client.patch(url(doc), {"fields": {"number": "X"}}, format="json").status_code == 409
    assert client.delete(url(doc)).status_code == 409

    restored = client.post(url(doc, "restore/"))
    assert restored.status_code == 200
    assert restored.json()["is_deleted"] is False
    assert restored.json()["history"][0]["transition"] == "restore"
    assert client.get("/api/documents/stats/").json()["trash"] == 0


def test_processing_document_cannot_be_trashed(client):
    doc = make_document("invoice", seed="trash-busy")
    doc.process()
    doc.save()
    assert client.delete(url(doc)).status_code == 409


def test_trashed_pending_document_is_not_processed():
    from documents.services import trash_document
    from documents.tasks import process_document

    doc = make_document("invoice", seed="trash-pending")
    trash_document(doc, user=None)
    result = process_document.apply(args=(doc.pk, "invoice")).get()
    assert result["status"] == "TRASHED"
    assert realize(doc).status == "PENDING"


# ---------------------------------------------------------------------------
# Purge & rétention (RGPD)
# ---------------------------------------------------------------------------
def test_purge_removes_expired_trash_with_file_and_audit(settings):
    from documents.services import purge_expired_documents, trash_document

    settings.TRASH_RETENTION_DAYS = 30
    old = submitted("purge-old")
    recent = make_document("invoice", seed="purge-recent")
    trash_document(old, user=None)
    trash_document(recent, user=None)
    Invoice.objects.filter(pk=old.pk).update(deleted_at=timezone.now() - timedelta(days=31))
    storage, name = old.original_file.storage, old.original_file.name
    assert storage.exists(name)

    assert purge_expired_documents(dry_run=True) == {"trash": 1, "retention": 0}
    assert Invoice.objects.filter(pk=old.pk).exists()

    assert purge_expired_documents() == {"trash": 1, "retention": 0}
    assert not Invoice.objects.filter(pk=old.pk).exists()
    assert not storage.exists(name)
    assert not DocumentStatusLog.objects.filter(object_id=old.pk,
                                                content_type__model="invoice").exists()
    assert not DocumentLineItem.objects.filter(object_id=old.pk,
                                               content_type__model="invoice").exists()
    assert Invoice.objects.filter(pk=recent.pk).exists()


def test_retention_policy_purges_old_finished_documents(settings, client):
    from documents.services import purge_expired_documents

    doc = rejected(client, "retention")
    young = submitted("retention-young")  # non terminé : jamais purgé par la rétention
    Invoice.objects.filter(pk__in=[doc.pk, young.pk]).update(
        uploaded_at=timezone.now() - timedelta(days=400))

    settings.DOCUMENT_RETENTION_DAYS = 0
    assert purge_expired_documents()["retention"] == 0
    settings.DOCUMENT_RETENTION_DAYS = 365
    assert purge_expired_documents()["retention"] == 1
    assert not Invoice.objects.filter(pk=doc.pk).exists()
    assert Invoice.objects.filter(pk=young.pk).exists()


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------
def test_submit_notifies_uploader_by_email(user, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        doc = submitted("notify-submit", uploaded_by=user)
    assert len(mail.outbox) == 1
    message = mail.outbox[0]
    assert message.to == ["operateur@pme.test"]
    assert "prêt à vérifier" in message.subject
    assert f"/documents/{doc.uuid}" in message.body


def test_reject_does_not_notify_the_actor_but_notifies_members(
        client, user, django_user_model, django_capture_on_commit_callbacks):
    colleague = django_user_model.objects.create_user("compta", password="x",
                                                      email="compta@pme.test")
    Membership.objects.create(user=colleague, organization=Organization.get_default())
    doc = submitted("notify-reject")       # canal sans auteur -> membres de l'organisation
    mail.outbox.clear()
    with django_capture_on_commit_callbacks(execute=True):
        client.post(url(doc, "transition/"), {"action": "reject", "reason": "Montant illisible"},
                    format="json")
    assert [m.to for m in mail.outbox] == [["compta@pme.test"]]
    assert "Montant illisible" in mail.outbox[0].body


def test_web_push_delivery_and_expired_subscription_cleanup(settings, user):
    from pywebpush import WebPushException

    from documents.notifications import deliver

    settings.VAPID_PUBLIC_KEY = "pub"
    settings.VAPID_PRIVATE_KEY = "priv"
    settings.NOTIFY_EMAIL_ENABLED = False
    alive = PushSubscription.objects.create(user=user, endpoint="https://push.test/a",
                                            p256dh="k", auth="a")
    PushSubscription.objects.create(user=user, endpoint="https://push.test/gone",
                                    p256dh="k", auth="a")
    doc = submitted("push", uploaded_by=user)

    def fake_webpush(subscription_info, data, **kwargs):
        if subscription_info["endpoint"].endswith("gone"):
            raise WebPushException("Gone", response=mock.Mock(status_code=410))
        payload = json.loads(data)
        assert payload["url"] == f"/documents/{doc.uuid}"

    with mock.patch("pywebpush.webpush", side_effect=fake_webpush):
        sent = deliver(doc, "submit")
    assert sent == {"email": 0, "push": 1}
    assert list(PushSubscription.objects.values_list("pk", flat=True)) == [alive.pk]


def test_push_subscription_endpoints(client, user, settings):
    settings.VAPID_PUBLIC_KEY, settings.VAPID_PRIVATE_KEY = "pub-key", "priv"
    assert client.get("/api/push/config/").json() == {"enabled": True, "public_key": "pub-key"}
    payload = {"endpoint": "https://push.test/x", "keys": {"p256dh": "k", "auth": "a"}}
    assert client.post("/api/push/subscriptions/", payload, format="json").status_code == 201
    assert client.post("/api/push/subscriptions/", payload, format="json").status_code == 201
    assert PushSubscription.objects.filter(user=user).count() == 1
    bad = {"endpoint": "http://insecure", "keys": {}}
    assert client.post("/api/push/subscriptions/", bad, format="json").status_code == 400
    client.delete("/api/push/subscriptions/", {"endpoint": payload["endpoint"]}, format="json")
    assert not PushSubscription.objects.exists()


# ---------------------------------------------------------------------------
# Temps réel
# ---------------------------------------------------------------------------
def test_transition_publishes_event_after_commit(settings, client,
                                                 django_capture_on_commit_callbacks):
    settings.REALTIME_EVENTS_ENABLED = True
    doc = submitted("event")
    with mock.patch("documents.events._publish") as publish, \
            django_capture_on_commit_callbacks(execute=True):
        client.post(url(doc, "transition/"), {"action": "verify"}, format="json")
    organization_id, payload = publish.call_args.args
    event = json.loads(payload)
    assert organization_id == doc.organization_id
    assert event["uuid"] == str(doc.uuid)
    assert event["status"] == "VERIFIED" and event["kind"] == "transition"


def test_event_stream_relays_organization_messages(settings, client, user):
    from documents import events

    settings.REALTIME_EVENTS_ENABLED = True
    settings.EVENTS_STREAM_SECONDS = 0.05
    messages = [{"type": "message", "data": b'{"uuid": "u", "status": "SUBMITTED"}'}]
    pubsub = mock.Mock()
    pubsub.get_message.side_effect = lambda timeout: messages.pop() if messages else None
    fake_redis = mock.Mock(pubsub=mock.Mock(return_value=pubsub))
    with mock.patch.object(events, "_redis", return_value=fake_redis):
        response = client.get("/api/events/", HTTP_ACCEPT="text/event-stream")
        body = b"".join(response.streaming_content).decode()

    assert response.status_code == 200
    assert response["Content-Type"] == "text/event-stream"
    pubsub.subscribe.assert_called_once_with(
        f"digidoc:events:{user.membership.organization_id}")
    assert 'event: document\ndata: {"uuid": "u", "status": "SUBMITTED"}' in body
    pubsub.close.assert_called_once()


def test_event_stream_unavailable_without_realtime(client):
    assert client.get("/api/events/").status_code == 503
