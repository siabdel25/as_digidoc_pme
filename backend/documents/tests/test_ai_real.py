"""
Pipeline réel (`PROCESSING_MODE=real`) avec un serveur VLM SIMULÉ.

Le GPU, vLLM et PaddleOCR ne sont pas nécessaires : on remplace
`ai_real._http_post` (l'unique point de sortie réseau) et on désactive l'OCR.
"""

import io
import json
import struct
import urllib.error
import zlib
from decimal import Decimal
from unittest import mock

import pytest

from documents import ai_real
from documents.ai_pipeline import ExtractionError, extract_document
from documents.models import Invoice

from django.core.files.base import ContentFile

from documents.services import create_document_from_upload

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def real_mode(settings):
    settings.PROCESSING_MODE = "real"
    settings.DEMO_AI_ENABLED = False
    settings.OCR_ENGINE = "none"
    settings.VLM_BASE_URL = "http://vlm.test/v1"
    settings.VLM_MODEL = "Qwen/Qwen2.5-VL-7B-Instruct-AWQ"


def vlm_answer(**overrides) -> dict:
    answer = {
        "document_type": "invoice",
        "document_number": "FA-2026-0042",
        "date": "14/11/2026",
        "due_date": "2026-12-14",
        "valid_until": None,
        "currency": "€",
        "issuer": {"name": "Fernel Distribution SARL", "tax_id": "FR32123456789", "address": None},
        "customer": {"name": "PME Martin & Fils", "tax_id": None, "address": None},
        "line_items": [
            {"description": "Toner HP 26X", "quantity": 2, "unit_price": "89,90",
             "tax_rate": 20, "total_ht": None},
            {"description": "Ramette A4", "quantity": "10", "unit_price": 4.2,
             "tax_rate": 20, "total_ht": 42},
        ],
        "totals": {"amount_ht": "221,80", "tax_amount": "44.36", "total_ttc": "266,16 €"},
        "carrier": None, "tracking_number": None, "delivered_at": None,
        "field_confidence": {"document_number": 0.97, "issuer_name": 0.95,
                             "date": 0.9, "total_ttc": 0.93},
    }
    answer.update(overrides)
    return answer


def completion(answer, finish_reason="stop") -> dict:
    return {
        "choices": [{"message": {"content": json.dumps(answer)}, "finish_reason": finish_reason}],
        "usage": {"prompt_tokens": 1200, "completion_tokens": 300},
    }


def valid_png(width: int = 8, height: int = 8) -> bytes:
    """
    Vrai PNG décodable (blanc, RGB). Le PNG des fabriques (`TINY_PNG`) suffit
    au mode mock, qui ne fait que le hacher, mais Pillow le refuse.
    """
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(
            ">I", zlib.crc32(kind + data) & 0xFFFFFFFF
        )

    raw = b"".join(b"\x00" + b"\xff" * (3 * width) for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _png_file(tmp_path):
    path = tmp_path / "facture.png"
    path.write_bytes(valid_png())
    return str(path)


def _document(seed: str):
    return create_document_from_upload(
        uploaded_file=ContentFile(valid_png(), name=f"{seed}.png"),
        source="PWA", document_type="invoice",
    )


# ---------------------------------------------------------------------------
# Requête envoyée au VLM + contrat de sortie
# ---------------------------------------------------------------------------
def test_extract_real_builds_contract_payload(tmp_path):
    with mock.patch.object(ai_real, "_http_post", return_value=completion(vlm_answer())) as post:
        result = extract_document(_png_file(tmp_path), filename="facture.png",
                                  document_type_hint="invoice")

    url, body = post.call_args.args
    assert url == "http://vlm.test/v1/chat/completions"
    assert body["model"] == "Qwen/Qwen2.5-VL-7B-Instruct-AWQ"
    assert body["temperature"] == 0
    assert body["response_format"]["type"] == "json_schema"
    user_content = body["messages"][1]["content"]
    assert user_content[0]["image_url"]["url"].startswith("data:image/")

    payload = result.payload
    assert result.status == "OK" and result.confidence >= 0.8
    assert payload["document_number"] == "FA-2026-0042"
    assert payload["date"] == "2026-11-14"                # JJ/MM/AAAA normalisé
    assert payload["currency"] == "EUR"                   # « € » -> EUR
    assert payload["totals"] == {"amount_ht": "221.80", "tax_amount": "44.36",
                                 "total_ttc": "266.16"}
    assert payload["line_items"][0]["total_ht"] == "179.80"   # 2 × 89,90 recalculé
    assert payload["_meta"]["processing_mode"] == "real"
    assert payload["_meta"]["warnings"] == []
    assert json.loads(json.dumps(payload)) == payload     # sérialisable en JSONB


def test_process_document_end_to_end_in_real_mode():
    doc = _document("real-e2e")
    with mock.patch.object(ai_real, "_http_post", return_value=completion(vlm_answer())):
        from documents.tasks import process_document

        process_document.apply(args=(doc.pk, "invoice"))

    doc = Invoice.objects.get(pk=doc.pk)
    assert doc.status == "SUBMITTED"
    assert doc.number == "FA-2026-0042"
    assert doc.supplier_name == "Fernel Distribution SARL"
    assert doc.total_amount == Decimal("266.16")
    assert doc.lines.count() == 2


def test_delivery_note_hint_from_model_name_is_normalized():
    assert ai_real.normalize_document_type("deliverynote") == "delivery_note"
    assert ai_real.normalize_document_type("delivery-note") == "delivery_note"
    assert ai_real.normalize_document_type("other") is None


# ---------------------------------------------------------------------------
# Qualité : champs manquants, incohérences -> PARTIAL (vérification humaine)
# ---------------------------------------------------------------------------
def test_inconsistent_totals_and_missing_fields_are_partial():
    payload, confidence, status = ai_real.build_payload(
        vlm_answer(document_number=None,
                   totals={"amount_ht": "100", "tax_amount": "20", "total_ttc": "150"}),
        hint="invoice", ocr_text="",
    )
    assert status == "PARTIAL"
    assert confidence < 0.8
    assert payload["_meta"]["missing_fields"] == ["document_number"]
    assert "totals_inconsistent" in payload["_meta"]["warnings"]


def test_document_number_absent_from_ocr_is_flagged():
    payload, _, _ = ai_real.build_payload(
        vlm_answer(), hint="invoice", ocr_text="FACTURE N° FA-2026-0043 Fernel"
    )
    assert "document_number_not_found_in_ocr" in payload["_meta"]["warnings"]


def test_type_mismatch_is_recorded():
    payload, _, _ = ai_real.build_payload(vlm_answer(document_type="quote"),
                                          hint="invoice", ocr_text="")
    assert payload["document_type"] == "quote"
    assert payload["_meta"]["type_mismatch"] == {"ingested_as": "invoice", "detected": "quote"}


def test_empty_answer_is_rejected():
    empty = vlm_answer(document_number=None, issuer=None, line_items=[],
                       totals={"amount_ht": None, "tax_amount": None, "total_ttc": None})
    with pytest.raises(ExtractionError, match="Aucune donnée exploitable"):
        ai_real.build_payload(empty, hint="invoice", ocr_text="")


@pytest.mark.parametrize("raw, expected", [
    ("1 234,56 €", Decimal("1234.56")),
    ("1.234,56", Decimal("1234.56")),
    ("1,234.56", Decimal("1234.56")),
    (99.9, Decimal("99.9")),
    ("illisible", None),
    (None, None),
])
def test_to_decimal(raw, expected):
    assert ai_real.to_decimal(raw) == expected


# ---------------------------------------------------------------------------
# Erreurs : transitoires (retry) vs définitives (REJECTED)
# ---------------------------------------------------------------------------
def _http_error(code):
    return urllib.error.HTTPError("http://vlm.test", code, "err", {}, io.BytesIO(b"boom"))


@pytest.mark.parametrize("error", [
    urllib.error.URLError("connection refused"),
    TimeoutError("timed out"),
    _http_error(503),
    _http_error(429),
])
def test_unreachable_vlm_is_transient(tmp_path, error):
    with mock.patch.object(ai_real, "_http_post", side_effect=error):
        with pytest.raises(ai_real.VLMUnavailable):
            extract_document(_png_file(tmp_path), filename="f.png")


def test_vlm_client_error_is_definitive(tmp_path):
    with mock.patch.object(ai_real, "_http_post", side_effect=_http_error(400)):
        with pytest.raises(ExtractionError, match="HTTP 400"):
            extract_document(_png_file(tmp_path), filename="f.png")


def test_truncated_answer_is_definitive(tmp_path):
    with mock.patch.object(ai_real, "_http_post",
                           return_value=completion(vlm_answer(), finish_reason="length")):
        with pytest.raises(ExtractionError, match="tronquée"):
            extract_document(_png_file(tmp_path), filename="f.png")


def test_fenced_json_answer_is_accepted():
    assert ai_real._parse_json_answer('```json\n{"a": 1}\n```') == {"a": 1}


def test_unsupported_file_is_definitive(tmp_path):
    path = tmp_path / "scan.bin"
    path.write_bytes(b"not an image at all")
    with mock.patch.object(ai_real, "_http_post") as post:
        with pytest.raises(ExtractionError):
            extract_document(str(path), filename="scan.bin")
    post.assert_not_called()


def test_vlm_unavailable_retries_instead_of_rejecting():
    doc = _document("real-retry")
    with mock.patch.object(ai_real, "_http_post", side_effect=urllib.error.URLError("down")), \
         mock.patch("documents.tasks.process_document.apply_async") as requeue:
        from documents.tasks import process_document

        process_document.apply(args=(doc.pk, "invoice"))

    doc = Invoice.objects.get(pk=doc.pk)
    assert doc.status != "REJECTED"
    assert doc.retry_count == 1
    assert requeue.called


def test_pdf_pages_are_rendered(tmp_path):
    fitz = pytest.importorskip("fitz")
    pdf = fitz.open()
    pdf.new_page().insert_text((72, 72), "FACTURE FA-2026-0042")
    pages = ai_real.load_pages(pdf.tobytes(), max_pages=3, dpi=72)
    assert len(pages) == 1 and pages[0][1] == "image/png"
