"""
Tests du jeu de démonstration « PME fictive ».

Ils verrouillent :
  - le déterminisme du générateur (même seed -> même jeu) ;
  - la présence des cas limites étiquetés ;
  - la cohérence des totaux (TTC = HT + TVA, multi-taux) ;
  - la génération PNG (rendu déterministe, titre relisible) ;
  - le bout en bout `demo_company` + audit (statuts, types, montants en base).
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import Decimal

import pytest
from django.core.management import call_command

from documents import demo_dataset
from documents.demo_dataset import (
    build_dataset,
    dataset_summary,
    duplicate_document,
    received_date,
    watcher_documents,
)
from documents.png import document_title, render_document

TODAY = date(2026, 12, 9)


# ---------------------------------------------------------------------------
# Générateur
# ---------------------------------------------------------------------------
def test_dataset_is_deterministic():
    a = build_dataset(seed="s1", today=TODAY)
    b = build_dataset(seed="s1", today=TODAY)
    c = build_dataset(seed="s2", today=TODAY)
    key = lambda doc: (doc.number, doc.document_type, str(doc.total_amount))
    assert [key(d) for d in a] == [key(d) for d in b]
    assert [key(d) for d in a] != [key(d) for d in c]


def test_dataset_periods_are_completed_months():
    docs = build_dataset(today=TODAY)
    # Une activité répartie sur 6 mois civils complets (juin → novembre 2026) ;
    # les documents émis fin mai peuvent être reçus en juin.
    issued = sorted({d.issue_date for d in docs})
    assert issued[0] >= date(2026, 5, 26) and issued[-1] < date(2026, 12, 1)
    received = {f"{received_date(d, TODAY):%Y-%m}" for d in docs}
    assert received <= {"2026-05", "2026-06", "2026-07", "2026-08",
                        "2026-09", "2026-10", "2026-11"}
    # Jours ouvrés uniquement (ni samedi/dimanche, ni férié fixe français)
    assert all(d.issue_date.weekday() < 5 for d in docs)


def test_dataset_contains_all_cases():
    summary = dataset_summary(build_dataset(today=TODAY))
    expected = {
        "multi_tva", "acompte", "avoir", "devise_mad", "date_ambigu",
        "scan_degrade", "remise_ligne", "doublon", "sans_tva", "urgent",
        "paiement_comptant", "devis_accepte",
    }
    assert expected <= set(summary["cases"]), expected - set(summary["cases"])


def test_ground_truth_totals_are_consistent():
    for doc in build_dataset(today=TODAY):
        assert doc.amount_ht == sum(l.net_ht for l in doc.lines)
        assert doc.total_amount == doc.amount_ht + doc.tax_amount
        vat = sum(doc.vat_breakdown.values(), Decimal("0.00"))
        assert vat == doc.tax_amount


def test_multi_vat_document_has_two_rates():
    docs = build_dataset(today=TODAY)
    multi = [d for d in docs if d.supplier_key == "energie"]
    assert multi and all(len(d.vat_breakdown) == 2 for d in multi)


def test_degraded_scan_is_low_confidence_and_partial():
    degraded = next(d for d in build_dataset(today=TODAY) if "scan_degrade" in d.tags)
    assert degraded.expected_confidence < 0.8
    assert "due_date" in degraded.missing_fields


def test_duplicate_invoice_pair():
    docs = build_dataset(today=TODAY)
    dup = duplicate_document(docs)
    assert dup is not None and dup.expected_status == "REJECTED"
    original = next(d for d in docs if d.number == dup.links[0])
    # Même fournisseur, même contenu, numéro voisin, reçue 2 jours après.
    assert original.partner.name == dup.partner.name
    assert original.total_amount == dup.total_amount
    assert dup.issue_date == original.issue_date + __import__("datetime").timedelta(days=2)


def test_watcher_documents_have_fixed_selection():
    docs = build_dataset(today=TODAY)
    picked = watcher_documents(docs, 12)
    assert len(picked) >= 10
    assert all(demo_dataset.is_watcher_document(doc) for doc in picked)
    assert picked == watcher_documents(docs, 12)  # stable


def test_filenames_are_unique():
    names = [d.filename for d in build_dataset(today=TODAY)]
    assert len(names) == len(set(names))


# ---------------------------------------------------------------------------
# PNG
# ---------------------------------------------------------------------------
def test_render_is_deterministic_and_title_is_readable(tmp_path):
    kwargs = dict(
        document_type="invoice", number="FA-2026-0001", issuer="Élec Ouest Énergie",
        recipient="Atelier Levasseur", date_label="05/06/2026", total_label="123,45 EUR",
        seed="demo",
    )
    first = render_document(**kwargs)
    second = render_document(**kwargs)
    assert hashlib.sha256(first).hexdigest() == hashlib.sha256(second).hexdigest()
    assert first.startswith(b"\x89PNG\r\n\x1a\n")

    # Titre interne (métadonnée tEXt) : lisible même si le fichier est renommé.
    from documents.demo_ai import _title_from_png

    path = tmp_path / "renamed.png"
    path.write_bytes(first)
    expected = document_title(
        number=kwargs["number"], issuer=kwargs["issuer"],
        date_label=kwargs["date_label"], total_label=kwargs["total_label"],
    )
    assert _title_from_png(str(path)) == expected


# ---------------------------------------------------------------------------
# Bout en bout : commande + audit
# ---------------------------------------------------------------------------
@pytest.mark.django_db
def test_demo_company_generates_and_audits(tmp_path, settings):
    settings.DEMO_DATASET_DIR = tmp_path / "demo-data"
    settings.WATCH_INBOX_DIR = tmp_path / "inbox"
    settings.DEMO_AI_ENABLED = True

    call_command("demo_company", "--scenario", "dataset", "--months", "3", stdout=None)
    manifest = json.loads((settings.DEMO_DATASET_DIR / "manifest.json").read_text())
    assert manifest["demo"] is True
    assert len(manifest["documents"]) > 20
    assert all("ground_truth" in entry for entry in manifest["documents"])

    call_command("demo_company", "--audit-only")  # ne lève pas = 100 % conforme

    # Le simulateur IA retrouve bien chaque fichier produit.
    from documents.demo_ai import lookup
    from documents.serializers import DOCUMENT_TYPE_MODELS

    entry = manifest["documents"][0]
    model = DOCUMENT_TYPE_MODELS[entry["document_type"]]
    doc = model.objects.get(pk=entry["id"])
    match = lookup(doc.original_file.path, filename=doc.original_file.name)
    assert match is not None
    assert match.ground_truth["document_number"] == entry["ground_truth"]["document_number"]


@pytest.mark.django_db
def test_demo_company_is_idempotent(tmp_path, settings):
    settings.DEMO_DATASET_DIR = tmp_path / "demo-data"
    settings.WATCH_INBOX_DIR = tmp_path / "inbox"
    settings.DEMO_AI_ENABLED = True
    from documents.models import Invoice, Quote, DeliveryNote

    call_command("demo_company", "--scenario", "dataset", "--months", "2")
    first = (Invoice.objects.count(), Quote.objects.count(), DeliveryNote.objects.count())
    call_command("demo_company", "--scenario", "dataset", "--months", "2")
    second = (Invoice.objects.count(), Quote.objects.count(), DeliveryNote.objects.count())
    assert first == second
