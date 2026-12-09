"""
Pipeline d'extraction OCR + VLM.

Deux modes, sélectionnés par le réglage `PROCESSING_MODE` :

  * "mock" (défaut du MVP) : AUCUNE dépendance lourde. On calcule une "empreinte"
    du fichier (sha256) pour dériver un faux JSON STABLE et réaliste. Le même
    fichier produit toujours le même résultat : pratique pour les tests.

  * "real" : squelette prêt à brancher
        - rasterisation des PDF avec PyMuPDF (fitz) ;
        - OCR avec PaddleOCR (CPU) -> texte + bounding boxes ;
        - VLM Qwen 2.5-VL via un serveur compatible OpenAI (vLLM + guided JSON).
    Les paquets ne sont PAS dans requirements.txt : ils sont lourds et inutiles
    au MVP. Pour activer : `pip install pymupdf paddleocr openai` et lancez les
    workers sur une machine avec GPU (ou un serveur vLLM dédié).

Le contrat de sortie est IDENTIQUE dans les deux modes : un dict JSON
(`ExtractionResult.payload`) directement stocké dans `Document.raw_json_data`
(colonne JSONB).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import random
from dataclasses import dataclass, field
from decimal import Decimal

from django.conf import settings
from django.utils import timezone

logger = logging.getLogger("documents.ai")


# ---------------------------------------------------------------------------
# Contrat de sortie
# ---------------------------------------------------------------------------
@dataclass
class ExtractionResult:
    document_type: str                      # invoice | quote | delivery_note
    payload: dict                           # JSON complet stocké en base
    confidence: float                       # 0.0 -> 1.0 (score global)
    status: str                             # OK | PARTIAL | FAILED
    engine_meta: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Point d'entrée
# ---------------------------------------------------------------------------
def extract_document(file_path: str, *, filename: str = "", document_type_hint: str = "invoice") -> ExtractionResult:
    """Extrait les données d'un document. Lève `ExtractionError` en cas d'échec."""
    if getattr(settings, "DEMO_AI_ENABLED", False):
        # Démo « PME fictive » : si le fichier fait partie du jeu de
        # démonstration, on renvoie SA vérité terrain (type, montants, score,
        # latence des documents « en cours »). Sinon : pipeline normal.
        from .demo_ai import build_result

        demo_result = build_result(file_path, filename=filename)
        if demo_result is not None:
            return demo_result

    if settings.PROCESSING_MODE == "real":
        return _extract_real(file_path, filename=filename, hint=document_type_hint)
    return _extract_mock(file_path, filename=filename, hint=document_type_hint)


class ExtractionError(RuntimeError):
    """Erreur non récupérable : le document passera en REJECTED."""


# ---------------------------------------------------------------------------
# Mode MOCK (MVP)
# ---------------------------------------------------------------------------
def _extract_mock(file_path: str, *, filename: str, hint: str) -> ExtractionResult:
    """
    Simule PaddleOCR + Qwen 2.5-VL.

    Le "hash" du fichier sert de graine : les valeurs générées sont stables
    et reproductibles (utile pour les tests d'intégration), tout en variant
    d'un document à l'autre.
    """
    with open(file_path, "rb") as fh:
        digest = hashlib.sha256(fh.read()).hexdigest()
    rng = random.Random(digest)

    # Répartition ~70/20/10 (factures / devis / bons de livraison), typique
    # d'une PME. Le VLM fait ce typage en mode réel.
    document_type = rng.choices(
        ["invoice", "quote", "delivery_note"], weights=[70, 20, 10]
    )[0]

    today = timezone.localdate()
    issue_date = today - dt.timedelta(days=rng.randint(0, 45))
    confidence = round(rng.uniform(0.62, 0.99), 3)
    hour = rng.randint(8, 19)

    # --- En-tête commun ---------------------------------------------------
    suppliers = [
        {"name": "Fernel Distribution SARL", "tax_id": "FR32123456789",
         "address": "12 rue des Lilas, 75011 Paris"},
        {"name": "Atlas Fournitures SA", "tax_id": "MA001234567000098",
         "address": "45 bd Mohammed V, Casablanca"},
        {"name": "NovaTec Industrie", "tax_id": "FR44987654321",
         "address": "8 zone industrielle, 69100 Villeurbanne"},
        {"name": "Bureautique Pro", "tax_id": "FR11223344556",
         "address": "3 av. de la Gare, 33000 Bordeaux"},
    ]
    clients = [
        {"name": "PME Martin & Fils", "tax_id": "FR00998877665",
         "address": "1 place de l'Église, 44000 Nantes"},
        {"name": "Horizon Conseil", "tax_id": "FR55443322110",
         "address": "27 rue Victor Hugo, 13006 Marseille"},
    ]
    supplier = rng.choice(suppliers)
    client = rng.choice(clients)

    # --- Lignes -------------------------------------------------------------
    catalog = [
        ("Ramette papier A4 80g (x500)", "4.20", 20),
        ("Toner HP 26X noir", "89.90", 20),
        ("Licence logiciel comptable (1 an)", "240.00", 20),
        ("Main d'œuvre technicien", "55.00", 20),
        ("Consommables atelier", "12.35", 20),
        ("Frais de transport", "18.00", 20),
        ("Abonnement maintenance (10%)", "39.00", 10),
        ("Produit au taux réduit 5.5%", "15.40", 5.5),
    ]
    lines = []
    for idx, (desc, unit_price, rate) in enumerate(rng.sample(catalog, k=rng.randint(1, 4))):
        qty = rng.randint(1, 8)
        total_ht = (Decimal(unit_price) * qty).quantize(Decimal("0.01"))
        lines.append(
            {
                "position": idx,
                "description": desc,
                "quantity": qty,
                "unit_price": unit_price,
                "tax_rate": rate,
                "total_ht": str(total_ht),
                "confidence": round(rng.uniform(0.7, 1.0), 3),
            }
        )

    amount_ht = sum(Decimal(line["total_ht"]) for line in lines)
    tax_amount = sum(
        (Decimal(line["total_ht"]) * Decimal(str(line["tax_rate"])) / 100)
        for line in lines
    ).quantize(Decimal("0.01"))
    total_amount = (amount_ht + tax_amount).quantize(Decimal("0.01"))

    # Numérotation réaliste par type (FA/INV pour les factures, DEV pour un devis).
    serial = rng.randint(1000, 9999)
    invoice_number = f"{rng.choice(['FA', 'FAC', 'INV'])}-{issue_date:%Y}-{serial}"
    tracking = f"{rng.choice(['6A', 'JD', 'MH'])}{rng.randint(10**9, 10**10 - 1)}"

    payload: dict = {
        "schema_version": "1.0",
        "document_type": document_type,
        "issuer": supplier if document_type != "quote" else {
            "name": "Digidoc PME", "tax_id": "FR00000000000",
            "address": "9 rue de la Tech, 75002 Paris",
        },
        "customer": client,
        "date": issue_date.isoformat(),
        "currency": rng.choice(["EUR", "EUR", "EUR", "MAD"]),
        "line_items": lines,
        "totals": {
            "amount_ht": str(amount_ht),
            "tax_amount": str(tax_amount),
            "total_ttc": str(total_amount),
        },
        # La partie "confiance" reflète ce que retournerait le VLM en mode
        # contraint (schéma JSON) : un score par champ clé.
        "field_confidence": {
            "issuer.name": round(rng.uniform(0.75, 1.0), 3),
            "document_number": round(rng.uniform(0.7, 1.0), 3),
            "totals.total_ttc": round(rng.uniform(0.65, 1.0), 3),
        },
    }

    if document_type == "invoice":
        payload["document_number"] = invoice_number
        payload["due_date"] = (issue_date + dt.timedelta(days=30)).isoformat()
    elif document_type == "quote":
        payload["document_number"] = f"DEV-{issue_date:%Y}-{serial}"
        payload["valid_until"] = (issue_date + dt.timedelta(days=60)).isoformat()
    else:
        payload["document_number"] = f"BL-{issue_date:%Y}-{rng.randint(100, 999)}"
        payload["tracking_number"] = tracking
        payload["carrier"] = rng.choice(["DHL", "GLS", "Colissimo", "Chronopost"])
        payload["delivered_at"] = f"{issue_date.isoformat()}T{hour:02d}:{rng.randint(0, 59):02d}:00"

    # --- Traces "techniques" (ce que renverrait réellement le pipeline) -----
    payload["_meta"] = {
        "engine": "mock-ocr+vlm",
        "ocr_model": "PaddleOCR-PP-OCRv4",
        "vlm_model": "Qwen2.5-VL-7B-Instruct",
        "processing_mode": settings.PROCESSING_MODE,
        "sha256": digest,
        "filename": filename,
        "text_length": rng.randint(900, 4200),
        "page_count": 1 if filename.lower().endswith((".jpg", ".jpeg", ".png")) else rng.randint(1, 3),
        "duration_ms": rng.randint(1800, 9000),
    }

    # Règle HITL du cahier des charges : confiance < 80% => le VLM « n'ose pas »
    # renseigner un champ critique. Il est absent du JSON, l'opérateur devra le
    # saisir lors de la vérification.
    status = "OK" if confidence >= 0.80 else "PARTIAL"
    if confidence < 0.80:
        payload.pop("due_date", None)
        payload["_meta"]["missing_fields"] = ["due_date"]

    logger.info(
        "Extraction MOCK terminée upload=%s type=%s confiance=%.3f statut=%s",
        filename, document_type, confidence, status,
    )
    return ExtractionResult(
        document_type=document_type,
        payload=json.loads(json.dumps(payload, ensure_ascii=False)),  # garantit la sérialisation JSON
        confidence=confidence,
        status=status,
        engine_meta=payload["_meta"],
    )


# ---------------------------------------------------------------------------
# Mode REAL (squelette prêt à brancher)
# ---------------------------------------------------------------------------
def _extract_real(file_path: str, *, filename: str, hint: str) -> ExtractionResult:
    """
    Pipeline réel : PDF -> images -> PaddleOCR -> Qwen 2.5-VL -> JSON.

    Squelette volontairement minimal : chaque étape est isolée pour être
    testable et remplaçable indépendamment (DocTR à la place de PaddleOCR,
    Surya, etc.).
    """
    try:
        import fitz  # PyMuPDF  # noqa: F401
        from paddleocr import PaddleOCR  # noqa: F401
        from openai import OpenAI  # noqa: F401
    except ImportError as exc:  # pragma: no cover - dépend de l'environnement de prod
        raise ExtractionError(
            "PROCESSING_MODE=real mais les paquets IA ne sont pas installés "
            "(pymupdf, paddleocr, openai)."
        ) from exc

    raise ExtractionError(
        "Pipeline réel non câblé dans ce MVP : branchez ci-dessous "
        "`_pdf_to_images()` -> `_run_paddleocr()` -> `_call_qwen_vl()` "
        "et mappez la réponse sur `ExtractionResult`."
    )
