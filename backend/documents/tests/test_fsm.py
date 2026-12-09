"""Tests de la machine à états (django-fsm) et de ses side-effects."""

import pytest
from django.contrib.contenttypes.models import ContentType
from django_fsm import TransitionNotAllowed

from documents.models import DocumentStatusLog, Invoice

from .factories import make_document

pytestmark = pytest.mark.django_db


def test_nominal_workflow_logs_every_transition():
    doc = make_document("invoice")
    assert doc.status == "PENDING"

    doc._fsm_actor = "celery:high@test"
    doc.process()
    doc.save()
    assert doc.status == "PROCESSING"
    assert doc.processed_at is not None

    doc.submit()
    doc.save()
    doc._fsm_actor = "user:alice"
    doc.verify()
    doc.save()
    assert doc.status == "VERIFIED"

    logs = DocumentStatusLog.objects.filter(
        content_type=ContentType.objects.get_for_model(Invoice), object_id=doc.pk
    ).order_by("created_at")
    assert [(log.old_status, log.new_status, log.transition_name) for log in logs] == [
        ("PENDING", "PROCESSING", "process"),
        ("PROCESSING", "SUBMITTED", "submit"),
        ("SUBMITTED", "VERIFIED", "verify"),
    ]
    assert logs[2].actor_label == "user:alice"


def test_status_is_protected_against_direct_assignment():
    doc = make_document("invoice")
    with pytest.raises(AttributeError):
        doc.status = "VERIFIED"


def test_illegal_transitions_are_refused():
    doc = make_document("invoice")
    with pytest.raises(TransitionNotAllowed):
        doc.verify()  # PENDING -> VERIFIED interdit
    with pytest.raises(TransitionNotAllowed):
        doc.reject()  # PENDING -> REJECTED interdit

    doc.process()
    with pytest.raises(TransitionNotAllowed):
        doc.verify()  # PROCESSING -> VERIFIED interdit (il faut passer par submit)


def test_verify_side_effect_computes_due_date():
    from datetime import date

    doc = make_document("invoice")
    doc.issue_date = date(2026, 1, 15)
    doc.process()
    doc.submit()
    doc.verify()
    assert doc.due_date == date(2026, 2, 14)


def test_delivery_note_verified_sets_delivered_at():
    doc = make_document("delivery_note")
    doc.process()
    doc.submit()
    doc.verify()
    doc.save()
    assert doc.delivered_at is not None


def test_reject_from_processing_and_submitted():
    a = make_document("quote", seed="a")
    a.process()
    a.reject()
    assert a.status == "REJECTED"

    b = make_document("quote", seed="b")
    b.process()
    b.submit()
    b.reject()
    assert b.status == "REJECTED"


def test_available_transitions_helper():
    doc = make_document("invoice")
    doc.process()
    doc.submit()
    assert set(doc.get_available_transitions()) == {"verify", "reject"}
