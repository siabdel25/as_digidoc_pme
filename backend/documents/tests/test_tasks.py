"""Tests de la tâche Celery `process_document` (exécution eager, sans broker)."""

from unittest import mock

import pytest

from documents.ai_pipeline import ExtractionError
from documents.models import DocumentLineItem, Invoice, Quote
from documents.tasks import MAX_RETRIES, RequeuedSentinel, process_document

from .factories import make_document, realize

pytestmark = pytest.mark.django_db


def test_process_document_nominal_fills_jsonb_and_line_items():
    doc = make_document("invoice", seed="nominal")
    result = process_document.apply(args=(doc.pk, "invoice")).get()

    doc = realize(doc)
    assert result["result"] == "submitted"
    assert doc.status == "SUBMITTED"
    assert doc.raw_json_data["_meta"]["engine"] == "mock-ocr+vlm"
    assert doc.raw_json_data["schema_version"] == "1.0"
    assert doc.confidence_score is not None
    assert doc.extraction_status in {"OK", "PARTIAL"}
    # Champs métier recopiés depuis le JSON
    assert doc.number != "EN-ATTENTE"
    assert doc.total_amount is not None
    # Lignes créées
    assert doc.lines.count() >= 1
    assert doc.lines.first().description


def test_process_document_is_idempotent():
    doc = make_document("invoice", seed="idem")
    process_document.apply(args=(doc.pk, "invoice")).get()
    again = process_document.apply(args=(doc.pk, "invoice")).get()
    assert again["result"] == "skipped"


def test_process_document_unknown_id_does_not_raise():
    assert process_document.apply(args=(999999, "invoice")).get()["result"] == "not_found"


def test_document_type_disambiguates_ids():
    """Facture #1 et devis #1 partagent le même ID : le type doit trancher."""
    invoice = make_document("invoice", seed="dis")
    quote = make_document("quote", seed="dis")
    assert invoice.pk == quote.pk  # séquences indépendantes par table

    process_document.apply(args=(quote.pk, "quote")).get()
    invoice, quote = realize(invoice), realize(quote)
    assert invoice.status == "PENDING"   # intacte
    assert quote.status == "SUBMITTED"   # c'est bien le devis qui a été traité


def test_extraction_error_rejects_immediately():
    doc = make_document("invoice", seed="boom")
    with mock.patch("documents.ai_pipeline.extract_document",
                    side_effect=ExtractionError("fichier corrompu")):
        result = process_document.apply(args=(doc.pk, "invoice")).get()
    doc = realize(doc)
    assert result["result"] == "rejected"
    assert doc.status == "REJECTED"
    assert "corrompu" in doc.error_message


def test_transient_error_requeues_then_rejects():
    doc = make_document("invoice", seed="retry")
    with mock.patch("documents.ai_pipeline.extract_document",
                    side_effect=TimeoutError("GPU timeout")), \
         mock.patch.object(process_document, "apply_async") as requeue:
        with pytest.raises(RequeuedSentinel):
            # Eager : la sentinelle est directement levée au test.
            process_document.apply(args=(doc.pk, "invoice"), throw=True)

    doc = realize(doc)
    # Retour en PENDING via rollback contrôlé (pas d'état ERROR dans le MVP)
    assert doc.status == "PENDING"
    assert doc.retry_count == 1
    assert "GPU timeout" in doc.error_message

    # Un nouveau message, avec compteur incrémenté, a été déposé en file.
    kwargs = requeue.call_args.kwargs
    assert kwargs["args"] == (doc.pk, "invoice")
    assert kwargs["retries"] == 1
    assert kwargs["countdown"] == 10

    # Les retries sont épuisés -> REJECTED
    with mock.patch("documents.ai_pipeline.extract_document",
                    side_effect=TimeoutError("GPU timeout")):
        result = process_document.apply(args=(doc.pk, "invoice"), retries=MAX_RETRIES).get()
    doc = realize(doc)
    assert result["result"] == "rejected"
    assert doc.status == "REJECTED"
    # Après le rejet, la tentative courante (MAX_RETRIES + 1) est enregistrée.
    assert doc.retry_count == MAX_RETRIES + 1


def test_enqueue_document_routes_to_queue_and_returns_task_id():
    from documents.services import enqueue_document

    with mock.patch("documents.tasks.process_document.apply_async") as enqueue:
        enqueue.return_value.id = "task-123"
        task_id = enqueue_document(7, source="PWA", document_type="invoice")
    assert task_id == "task-123"
    assert enqueue.call_args.kwargs["queue"] == "HIGH_PRIORITY"

    with mock.patch("documents.tasks.process_document.apply_async") as enqueue:
        enqueue.return_value.id = "task-456"
        enqueue_document(8, source="WATCHER", document_type="quote")
    assert enqueue.call_args.kwargs["queue"] == "NORMAL_PRIORITY"
    assert enqueue.call_args.kwargs["priority"] == 5
