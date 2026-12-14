"""Tests de l'API REST : upload, routage des files, liste/filtres, transitions."""

from unittest import mock

import pytest
from rest_framework.test import APIClient

from documents.models import Invoice, Quote

from .factories import make_upload, realize

pytestmark = pytest.mark.django_db

UPLOAD_URL = "/api/documents/upload/"
LIST_URL = "/api/documents/"


@pytest.fixture
def client(django_user_model):
    """
    Client authentifié, membre de l'organisation par défaut : celle où les
    fabriques (`make_document`) et le File Watcher créent leurs documents.
    """
    from documents.models import Membership, Organization

    user = django_user_model.objects.create_user("operateur", password="x")
    Membership.objects.create(user=user, organization=Organization.get_default())
    api_client = APIClient()
    api_client.force_authenticate(user)
    return api_client


# ---------------------------------------------------------------------------
# Upload & routage des files
# ---------------------------------------------------------------------------
def test_upload_pwa_enqueues_on_high_priority(client, django_capture_on_commit_callbacks):
    """
    L'envoi Celery a lieu dans `transaction.on_commit` : sous pytest, tout le
    test s'exécute dans une transaction (jamais commitée), on force donc le
    commit avec la fixture `django_capture_on_commit_callbacks`.
    """
    with mock.patch("documents.tasks.process_document.apply_async") as enqueue, \
         django_capture_on_commit_callbacks(execute=True):
        response = client.post(
            UPLOAD_URL,
            {"file": make_upload(), "source": "PWA", "document_type": "invoice"},
            format="multipart",
        )

    assert response.status_code == 201
    body = response.json()
    assert body["queue"] == "HIGH_PRIORITY"
    assert body["document"]["status"] == "PENDING"
    assert body["document"]["document_type"] == "invoice"

    kwargs = enqueue.call_args.kwargs
    assert kwargs["queue"] == "HIGH_PRIORITY"
    assert kwargs["args"] == (1, "invoice")
    assert kwargs["priority"] == 0
    assert Invoice.objects.count() == 1


def test_upload_watcher_enqueues_on_normal_priority(client, django_capture_on_commit_callbacks):
    with mock.patch("documents.tasks.process_document.apply_async") as enqueue, \
         django_capture_on_commit_callbacks(execute=True):
        response = client.post(
            UPLOAD_URL,
            {"file": make_upload(name="scan.pdf", data=b"%PDF-1.4 fake"),
             "source": "WATCHER", "document_type": "quote"},
            format="multipart",
        )
    assert response.status_code == 201
    assert response.json()["queue"] == "NORMAL_PRIORITY"
    assert enqueue.call_args.kwargs["queue"] == "NORMAL_PRIORITY"
    assert Quote.objects.count() == 1


@pytest.mark.parametrize("source", ["FTP", "pwa", "WATCHER "])
def test_upload_rejects_invalid_source(client, source):
    data = {"file": make_upload()}
    if source:
        data["source"] = source
    response = client.post(UPLOAD_URL, data, format="multipart")
    assert response.status_code == 400
    assert "source" in response.json()


def test_upload_rejects_disallowed_extension(client):
    response = client.post(
        UPLOAD_URL,
        {"file": make_upload(name="virus.exe", data=b"MZ....")},
        format="multipart",
    )
    assert response.status_code == 400
    assert "file" in response.json()


def test_upload_rejects_fake_content_type(client):
    # Extension .png mais contenu qui n'est ni PNG ni JPEG ni PDF
    response = client.post(
        UPLOAD_URL,
        {"file": make_upload(name="fake.png", data=b"<html>pas une image</html>")},
        format="multipart",
    )
    assert response.status_code == 400


def test_upload_rejects_oversize_file(client, settings):
    import documents.serializers as serializers

    with mock.patch.object(serializers, "MAX_UPLOAD_SIZE", 10):
        response = client.post(
            UPLOAD_URL, {"file": make_upload()}, format="multipart"
        )
    assert response.status_code == 400
    assert "volumineux" in str(response.json())


# ---------------------------------------------------------------------------
# Liste, filtres, pagination
# ---------------------------------------------------------------------------
def _seed():
    from documents.services import create_document_from_upload
    from .factories import png_bytes as pb

    docs = []
    for idx, (dtype, source) in enumerate(
        [("invoice", "PWA"), ("invoice", "WATCHER"), ("quote", "PWA"),
         ("delivery_note", "WATCHER"), ("invoice", "PWA")]
    ):
        docs.append(create_document_from_upload(
            uploaded_file=make_upload(name=f"d{idx}.png", data=pb(str(idx))),
            source=source, document_type=dtype,
        ))
    return docs


def test_list_is_paginated_and_merges_types(client):
    _seed()
    response = client.get(LIST_URL, {"page_size": 2})
    assert response.status_code == 200
    body = response.json()
    assert body["count"] == 5
    assert body["num_pages"] == 3
    assert len(body["results"]) == 2
    assert body["next"] is not None
    assert {row["document_type"] for row in body["results"]} <= {
        "invoice", "quote", "deliverynote"
    }


def test_list_filters_by_type_and_source(client):
    _seed()
    body = client.get(LIST_URL, {"type": "invoice"}).json()
    assert body["count"] == 3
    body = client.get(LIST_URL, {"source": "WATCHER"}).json()
    assert body["count"] == 2


def test_list_filters_by_status_and_date(client):
    import datetime as dt

    from django.utils import timezone

    _seed()
    body = client.get(LIST_URL, {"status": "PENDING"}).json()
    assert body["count"] == 5
    body = client.get(LIST_URL, {"status": "VERIFIED"}).json()
    assert body["count"] == 0

    today = timezone.localdate()
    body = client.get(LIST_URL, {"date_from": today.isoformat()}).json()
    assert body["count"] == 5
    tomorrow = (today + dt.timedelta(days=1)).isoformat()
    body = client.get(LIST_URL, {"date_from": tomorrow}).json()
    assert body["count"] == 0


def test_list_search_on_number(client):
    doc = _seed()[0]
    doc.number = "FAC-2026-0042"
    doc.save()
    body = client.get(LIST_URL, {"search": "0042"}).json()
    assert body["count"] == 1


@pytest.mark.parametrize("params", [{"status": "DONE"}, {"type": "contract"},
                                    {"date_from": "pas-une-date"}])
def test_list_invalid_filters_return_400(client, params):
    assert client.get(LIST_URL, params).status_code == 400


# ---------------------------------------------------------------------------
# Transitions via l'API
# ---------------------------------------------------------------------------
def _submitted_invoice():
    from documents.tasks import process_document

    from .factories import make_document

    doc = make_document("invoice", seed="api-transition")
    process_document.apply(args=(doc.pk, "invoice")).get()
    return realize(doc)


def test_verify_transition(client):
    doc = _submitted_invoice()
    response = client.post(
        f"/api/documents/invoice/{doc.pk}/transition/", {"action": "verify"}, format="json"
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "VERIFIED"
    # L'historique est trié du plus récent au plus ancien (DocumentStatusLog.Meta)
    assert body["history"][0]["transition"] == "verify"
    assert body["history"][0]["actor"] == "user:operateur"


def test_reject_transition(client):
    doc = _submitted_invoice()
    response = client.post(
        f"/api/documents/invoice/{doc.pk}/transition/",
        {"action": "reject", "reason": "Fournisseur inconnu"},
        format="json",
    )
    assert response.status_code == 200
    assert response.json()["status"] == "REJECTED"


def test_illegal_transition_returns_409(client):
    doc = _submitted_invoice()
    client.post(f"/api/documents/invoice/{doc.pk}/transition/", {"action": "verify"}, format="json")
    response = client.post(
        f"/api/documents/invoice/{doc.pk}/transition/", {"action": "verify"}, format="json"
    )
    assert response.status_code == 409
    assert response.json()["current_status"] == "VERIFIED"


def test_unknown_action_returns_400(client):
    doc = _submitted_invoice()
    response = client.post(
        f"/api/documents/invoice/{doc.pk}/transition/", {"action": "delete"}, format="json"
    )
    assert response.status_code == 400


def test_detail_returns_raw_json_lines_and_fields(client):
    doc = _submitted_invoice()
    body = client.get(f"/api/documents/invoice/{doc.pk}/").json()
    assert body["raw_json_data"]["document_type"] in {"invoice", "quote", "delivery_note"}
    assert isinstance(body["lines"], list)
    assert body["document_fields"]["number"]
    assert set(body["available_transitions"]) == {"verify", "reject"}


def test_unknown_document_returns_404(client):
    assert client.get("/api/documents/invoice/99999/").status_code == 404
    assert client.get("/api/documents/contract/1/").status_code == 404


def test_stats_and_choices(client):
    _seed()
    stats = client.get("/api/documents/stats/").json()
    assert stats["total"] == 5
    assert stats["by_status"]["PENDING"] == 5
    assert stats["processing_mode"] == "mock"

    choices = client.get("/api/documents/choices/").json()
    assert {c["value"] for c in choices["statuses"]} == {
        "PENDING", "PROCESSING", "SUBMITTED", "VERIFIED", "REJECTED"
    }


# ---------------------------------------------------------------------------
# Fichiers statiques de l'administration
# ---------------------------------------------------------------------------
def test_static_url_is_absolute():
    """Sans la barre initiale, l'admin génère des liens relatifs -> CSS cassé."""
    from django.conf import settings

    assert settings.STATIC_URL.startswith("/")


def test_admin_works_in_tests(client):
    """`testserver` doit être autorisé (client de test Django/DRF)."""
    assert client.get("/admin/login/").status_code == 200


@pytest.mark.django_db
def test_static_route_registered_in_debug(settings):
    """
    En DEBUG, une route `/static/…` doit exister (Django sert STATIC_ROOT).
    La page /admin/ « cassée » venait justement de /static/* en 404.
    """
    settings.DEBUG = True
    from importlib import reload

    from django.urls import clear_url_caches

    from config import urls as urls_module

    reload(urls_module)
    clear_url_caches()
    try:
        matching = [p for p in urls_module.urlpatterns if "static" in str(getattr(p, "pattern", ""))]
        assert matching, "aucune route /static/ alors que DEBUG=True"
    finally:
        reload(urls_module)
        clear_url_caches()


# ---------------------------------------------------------------------------
# Menu « À propos » : version + date de sortie
# ---------------------------------------------------------------------------
def test_version_endpoint_is_public_and_complete(client):
    response = client.get("/api/version/")
    assert response.status_code == 200
    body = response.json()
    assert body["version"] == body["label"].removeprefix("v")
    import re

    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", body["release_date"])
    assert body["backend"]["framework"].startswith("Django ")
    assert body["frontend"]["vue"].startswith("Vue 3")


def test_version_matches_package_json():
    """La version affichée doit suivre celle du paquet frontend."""
    import json
    from pathlib import Path

    from django.conf import settings

    from documents.version import APP_VERSION

    package = json.loads((Path(settings.BASE_DIR).parent / "frontend" / "package.json").read_text())
    assert package["version"] == APP_VERSION


def test_admin_shows_version_and_about_link(client):
    from datetime import date

    from documents.version import APP_VERSION, RELEASE_DATE

    html = client.get("/admin/login/").content.decode()
    release_fr = date.fromisoformat(RELEASE_DATE).strftime("%d/%m/%Y")
    assert f"v{APP_VERSION}" in html
    assert release_fr in html          # pied de page admin (format FR)
    assert "/api/version/" in html     # lien « À propos »
