"""Authentification JWT et isolation multi-tenant de l'API."""

from unittest import mock

import pytest
from rest_framework.test import APIClient

from documents.models import Invoice, Membership, Organization

from .factories import make_document, make_upload, realize

pytestmark = pytest.mark.django_db

LIST_URL = "/api/documents/"


def _member(django_user_model, username: str, organization: Organization):
    user = django_user_model.objects.create_user(username, password="s3cret-pass")
    Membership.objects.create(user=user, organization=organization)
    return user


def _client_for(user) -> APIClient:
    client = APIClient()
    client.force_authenticate(user)
    return client


@pytest.fixture
def org_a():
    return Organization.get_default()


@pytest.fixture
def org_b():
    return Organization.objects.create(name="Concurrent SARL", slug="concurrent")


# ---------------------------------------------------------------------------
# JWT
# ---------------------------------------------------------------------------
def test_api_requires_authentication():
    client = APIClient()
    for url in (LIST_URL, "/api/documents/stats/", "/api/me/", "/api/documents/invoice/1/"):
        assert client.get(url).status_code == 401, url
    assert client.post("/api/documents/upload/", {}).status_code == 401


def test_version_stays_public():
    assert APIClient().get("/api/version/").status_code == 200


def test_legacy_demo_token_is_refused():
    client = APIClient()
    response = client.get(LIST_URL, HTTP_AUTHORIZATION="Bearer dev-mvp-token")
    assert response.status_code == 401


def test_token_obtain_refresh_and_use(django_user_model, org_a):
    _member(django_user_model, "alice", org_a)
    client = APIClient()

    bad = client.post("/api/token/", {"username": "alice", "password": "nope"}, format="json")
    assert bad.status_code == 401

    tokens = client.post(
        "/api/token/", {"username": "alice", "password": "s3cret-pass"}, format="json"
    ).json()
    assert {"access", "refresh"} <= tokens.keys()

    client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
    me = client.get("/api/me/").json()
    assert me["username"] == "alice"
    assert me["organization"] == {"slug": org_a.slug, "name": org_a.name}

    refreshed = APIClient().post(
        "/api/token/refresh/", {"refresh": tokens["refresh"]}, format="json"
    )
    assert refreshed.status_code == 200
    assert "access" in refreshed.json()


def test_user_without_organization_gets_403(django_user_model):
    user = django_user_model.objects.create_user("orphan", password="x")
    client = _client_for(user)
    assert client.get(LIST_URL).status_code == 403
    assert client.get("/api/me/").status_code == 403


# ---------------------------------------------------------------------------
# Isolation entre organisations
# ---------------------------------------------------------------------------
def test_list_and_stats_only_show_own_organization(django_user_model, org_a, org_b):
    make_document("invoice", seed="a1")           # organisation par défaut (A)
    make_document("quote", seed="a2")
    alice = _client_for(_member(django_user_model, "alice", org_a))
    bob = _client_for(_member(django_user_model, "bob", org_b))

    assert alice.get(LIST_URL).json()["count"] == 2
    assert bob.get(LIST_URL).json()["count"] == 0
    assert alice.get("/api/documents/stats/").json()["total"] == 2
    assert bob.get("/api/documents/stats/").json()["total"] == 0


def test_detail_and_transition_of_foreign_document_are_404(django_user_model, org_a, org_b):
    doc = make_document("invoice", seed="secret")
    doc.process(); doc.save()
    doc = realize(doc)
    doc.submit(); doc.save()

    bob = _client_for(_member(django_user_model, "bob", org_b))
    assert bob.get(f"/api/documents/invoice/{doc.pk}/").status_code == 404
    response = bob.post(
        f"/api/documents/invoice/{doc.pk}/transition/", {"action": "verify"}, format="json"
    )
    assert response.status_code == 404
    assert realize(doc).status == "SUBMITTED"   # rien n'a bougé


def test_upload_is_stored_in_uploader_organization(
    django_user_model, org_b, django_capture_on_commit_callbacks
):
    bob_user = _member(django_user_model, "bob", org_b)
    bob = _client_for(bob_user)
    with mock.patch("documents.tasks.process_document.apply_async"), \
         django_capture_on_commit_callbacks(execute=True):
        response = bob.post(
            "/api/documents/upload/",
            {"file": make_upload(), "source": "PWA", "document_type": "invoice"},
            format="multipart",
        )
    assert response.status_code == 201
    doc = Invoice.objects.get()
    assert doc.organization == org_b
    assert doc.uploaded_by == bob_user


def test_documents_without_user_go_to_default_organization():
    doc = make_document("invoice", seed="watcher", source="WATCHER")
    assert doc.organization.slug == "default"
