"""
Pipeline d'extraction RÉEL (`PROCESSING_MODE=real`).

    fichier ─▶ pages (PyMuPDF pour les PDF, Pillow pour les photos)
           ─▶ OCR PaddleOCR (texte brut : indice + contrôle croisé, optionnel)
           ─▶ Qwen 2.5-VL via un serveur compatible OpenAI (vLLM), sortie
              CONTRAINTE par un schéma JSON (`response_format: json_schema`)
           ─▶ normalisation + contrôles de cohérence ─▶ `ExtractionResult`

Le contrat de sortie est celui du mode mock (`ai_pipeline._extract_mock`) :
`tasks._apply_payload_to_instance` consomme le même payload sans distinction.

Erreurs :
  * `ExtractionError`  : non récupérable (fichier illisible, requête refusée par
    le VLM, rien d'exploitable) -> le document passe en REJECTED ;
  * `VLMUnavailable`   : transitoire (serveur VLM injoignable, 5xx, 429,
    timeout) -> la tâche Celery est ré-enfilée (retries bornés).

Dépendances (requirements-ai.txt, image `INSTALL_GROUP=ai`) : pymupdf, pillow,
paddleocr + paddlepaddle. Le client HTTP est celui de la bibliothèque standard
(aucune dépendance `openai`). Seul PyMuPDF est indispensable, et seulement pour
les PDF ; sans PaddleOCR, le VLM travaille seul (OCR_ENGINE=none).
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from decimal import Decimal, InvalidOperation

from django.conf import settings

from .ai_pipeline import ExtractionError, ExtractionResult

logger = logging.getLogger("documents.ai")

DOCUMENT_TYPES = ("invoice", "quote", "delivery_note")
#: Seuil HITL du cahier des charges : en dessous, vérification humaine renforcée.
CONFIDENCE_OK = 0.80


class VLMUnavailable(RuntimeError):
    """Serveur VLM momentanément indisponible : la tâche sera rejouée."""


# ===========================================================================
# Schéma JSON imposé au VLM (décodage guidé vLLM)
# ===========================================================================
_STR = {"type": ["string", "null"]}
_AMOUNT = {"type": ["number", "string", "null"]}
_PARTY = {
    "type": ["object", "null"],
    "properties": {"name": _STR, "tax_id": _STR, "address": _STR},
    "required": ["name", "tax_id", "address"],
    "additionalProperties": False,
}
_SCORE = {"type": ["number", "null"], "minimum": 0, "maximum": 1}

EXTRACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "document_type": {"type": "string", "enum": [*DOCUMENT_TYPES, "other"]},
        "document_number": _STR,
        "date": _STR,
        "due_date": _STR,
        "valid_until": _STR,
        "currency": _STR,
        "issuer": _PARTY,
        "customer": _PARTY,
        "line_items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "description": _STR,
                    "quantity": _AMOUNT,
                    "unit_price": _AMOUNT,
                    "tax_rate": _AMOUNT,
                    "total_ht": _AMOUNT,
                },
                "required": ["description", "quantity", "unit_price", "tax_rate", "total_ht"],
                "additionalProperties": False,
            },
        },
        "totals": {
            "type": "object",
            "properties": {"amount_ht": _AMOUNT, "tax_amount": _AMOUNT, "total_ttc": _AMOUNT},
            "required": ["amount_ht", "tax_amount", "total_ttc"],
            "additionalProperties": False,
        },
        "carrier": _STR,
        "tracking_number": _STR,
        "delivered_at": _STR,
        "field_confidence": {
            "type": "object",
            "properties": {
                "document_number": _SCORE,
                "issuer_name": _SCORE,
                "date": _SCORE,
                "total_ttc": _SCORE,
            },
            "required": ["document_number", "issuer_name", "date", "total_ttc"],
            "additionalProperties": False,
        },
    },
    "required": [
        "document_type", "document_number", "date", "due_date", "valid_until",
        "currency", "issuer", "customer", "line_items", "totals", "carrier",
        "tracking_number", "delivered_at", "field_confidence",
    ],
    "additionalProperties": False,
}

SYSTEM_PROMPT = (
    "Tu es un moteur d'extraction de documents commerciaux de PME (France, Maroc). "
    "Tu lis des factures, devis et bons de livraison et tu renvoies UNIQUEMENT un "
    "objet JSON conforme au schéma imposé. N'invente jamais une valeur : si un "
    "champ est absent ou illisible, mets null et baisse son score dans "
    "field_confidence (0 = illisible, 1 = certain)."
)

DEFAULT_INSTRUCTIONS = """Extrais les données de ce document ({pages} page(s)).
Type présumé à l'ingestion : {hint} (corrige-le si le document est d'un autre type).

Règles :
- document_type : invoice (facture), quote (devis), delivery_note (bon de livraison), other.
- issuer = émetteur du document (fournisseur) ; customer = destinataire.
- Dates au format AAAA-MM-JJ ; delivered_at au format AAAA-MM-JJTHH:MM:SS si l'heure figure.
- Montants : nombres décimaux avec un point, sans symbole ni séparateur de milliers.
- tax_rate en pourcentage (20 pour 20 %). total_ht = quantité × prix unitaire HT.
- currency : code ISO 4217 (EUR, MAD…).
{ocr_block}"""


# ===========================================================================
# Point d'entrée
# ===========================================================================
def extract_real(file_path: str, *, filename: str = "", hint: str = "invoice") -> ExtractionResult:
    started = time.monotonic()
    hint = normalize_document_type(hint) or "invoice"

    with open(file_path, "rb") as fh:
        raw = fh.read()
    digest = hashlib.sha256(raw).hexdigest()

    pages = load_pages(raw, max_pages=settings.VLM_MAX_PAGES, dpi=settings.PDF_RENDER_DPI)
    ocr_text = run_ocr(pages)
    answer, usage = call_vlm(pages, ocr_text=ocr_text, hint=hint)

    payload, confidence, status = build_payload(answer, hint=hint, ocr_text=ocr_text)
    payload["_meta"].update(
        {
            "engine": "paddleocr+vlm" if ocr_text else "vlm",
            "ocr_engine": settings.OCR_ENGINE if ocr_text else "none",
            "vlm_model": settings.VLM_MODEL,
            "processing_mode": "real",
            "sha256": digest,
            "filename": filename,
            "page_count": len(pages),
            "text_length": len(ocr_text),
            "duration_ms": int((time.monotonic() - started) * 1000),
            "vlm_usage": usage,
        }
    )
    logger.info(
        "Extraction REAL terminée upload=%s type=%s confiance=%.3f statut=%s pages=%s %sms",
        filename, payload["document_type"], confidence, status, len(pages),
        payload["_meta"]["duration_ms"],
    )
    return ExtractionResult(
        document_type=payload["document_type"],
        payload=payload,
        confidence=confidence,
        status=status,
        engine_meta=payload["_meta"],
    )


def normalize_document_type(value) -> str | None:
    """`deliverynote` (nom de modèle), `delivery-note` (slug) -> `delivery_note`."""
    if not value:
        return None
    key = str(value).strip().lower().replace("-", "_")
    key = {"deliverynote": "delivery_note"}.get(key, key)
    return key if key in DOCUMENT_TYPES else None


# ===========================================================================
# 1. Pages : PDF -> PNG, photos -> JPEG redressé et réduit
# ===========================================================================
_MAX_IMAGE_SIDE = 2048


def load_pages(raw: bytes, *, max_pages: int, dpi: int) -> list[tuple[bytes, str]]:
    """Retourne [(octets, type MIME)] prêts à envoyer au VLM."""
    if raw.startswith(b"%PDF"):
        return _pdf_pages(raw, max_pages=max_pages, dpi=dpi)
    return [_prepare_image(raw)]


def _pdf_pages(raw: bytes, *, max_pages: int, dpi: int) -> list[tuple[bytes, str]]:
    try:
        import fitz  # PyMuPDF
    except ImportError as exc:
        raise ExtractionError(
            "PDF reçu mais PyMuPDF n'est pas installé (requirements-ai.txt)."
        ) from exc
    try:
        pdf = fitz.open(stream=raw, filetype="pdf")
    except Exception as exc:  # noqa: BLE001 - PyMuPDF lève des types variés
        raise ExtractionError(f"PDF illisible : {exc}") from exc
    with pdf:
        if pdf.needs_pass:
            raise ExtractionError("PDF protégé par mot de passe.")
        if pdf.page_count == 0:
            raise ExtractionError("PDF sans aucune page.")
        if pdf.page_count > max_pages:
            logger.warning("PDF de %s pages : seules les %s premières sont analysées.",
                           pdf.page_count, max_pages)
        return [
            (pdf[index].get_pixmap(dpi=dpi).tobytes("png"), "image/png")
            for index in range(min(pdf.page_count, max_pages))
        ]


def _sniff_mime(raw: bytes) -> str | None:
    if raw.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return None


def _prepare_image(raw: bytes) -> tuple[bytes, str]:
    """
    Photo de téléphone -> JPEG redressé (EXIF), RGB, ≤ 2048 px de côté.

    Sans Pillow, les formats que le VLM sait lire (JPEG/PNG/WebP) passent tels
    quels ; les autres (HEIC…) sont refusés.
    """
    try:
        from PIL import Image, ImageOps
    except ImportError:
        mime = _sniff_mime(raw)
        if mime is None:
            raise ExtractionError("Format d'image non supporté (Pillow absent).") from None
        return raw, mime

    try:  # HEIC/HEIF des iPhone, si pillow-heif est installé
        from pillow_heif import register_heif_opener

        register_heif_opener()
    except ImportError:
        pass

    try:
        with Image.open(io.BytesIO(raw)) as image:
            image = ImageOps.exif_transpose(image).convert("RGB")
            image.thumbnail((_MAX_IMAGE_SIDE, _MAX_IMAGE_SIDE))
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=90)
    except Exception as exc:  # noqa: BLE001 - Pillow : UnidentifiedImageError, OSError…
        raise ExtractionError(f"Image illisible ou format non supporté : {exc}") from exc
    return buffer.getvalue(), "image/jpeg"


# ===========================================================================
# 2. OCR PaddleOCR (optionnel)
# ===========================================================================
_OCR_LOCK = threading.Lock()
_OCR_ENGINE = None          # instance PaddleOCR, chargée une fois par worker
_OCR_DISABLED_REASON = ""   # évite de re-tenter un import qui a échoué
_MAX_OCR_CHARS = 6000


def run_ocr(pages: list[tuple[bytes, str]]) -> str:
    """
    Texte OCR concaténé des pages ("" si OCR désactivé ou indisponible).

    L'OCR est un AUXILIAIRE : il guide le VLM et permet un contrôle croisé du
    numéro de document. Une panne d'OCR ne doit donc jamais rejeter un document.
    """
    engine = _get_ocr_engine()
    if engine is None:
        return ""
    try:
        import numpy as np
        from PIL import Image

        lines: list[str] = []
        for data, _mime in pages:
            with Image.open(io.BytesIO(data)) as image:
                array = np.array(image.convert("RGB"))[:, :, ::-1]  # RGB -> BGR (Paddle)
            lines.extend(_ocr_lines(engine, array))
    except Exception:  # noqa: BLE001 - l'OCR ne doit pas faire échouer l'extraction
        logger.exception("OCR PaddleOCR en échec : extraction poursuivie sans OCR.")
        return ""
    return "\n".join(line for line in lines if line)[:_MAX_OCR_CHARS]


def _get_ocr_engine():
    global _OCR_ENGINE, _OCR_DISABLED_REASON
    if settings.OCR_ENGINE != "paddle" or _OCR_DISABLED_REASON:
        return None
    with _OCR_LOCK:
        if _OCR_ENGINE is not None:
            return _OCR_ENGINE
        try:
            from paddleocr import PaddleOCR
        except ImportError:
            _OCR_DISABLED_REASON = "paddleocr non installé"
            logger.warning("OCR_ENGINE=paddle mais paddleocr est absent : VLM seul.")
            return None
        device = "gpu" if settings.OCR_DEVICE in ("cuda", "gpu") else "cpu"
        try:  # PaddleOCR 3.x
            _OCR_ENGINE = PaddleOCR(
                lang=settings.OCR_LANG, device=device,
                use_doc_orientation_classify=False, use_doc_unwarping=False,
            )
        except (TypeError, ValueError):  # PaddleOCR 2.x
            _OCR_ENGINE = PaddleOCR(
                lang=settings.OCR_LANG, use_angle_cls=True,
                use_gpu=device == "gpu", show_log=False,
            )
        return _OCR_ENGINE


def _ocr_lines(engine, image) -> list[str]:
    """Textes reconnus, compatibles PaddleOCR 3.x (`predict`) et 2.x (`ocr`)."""
    if hasattr(engine, "predict"):
        texts: list[str] = []
        for result in engine.predict(image):
            for getter in (lambda r: r["rec_texts"], lambda r: r.json["res"]["rec_texts"]):
                try:
                    texts.extend(str(t) for t in getter(result))
                    break
                except (KeyError, TypeError, AttributeError):
                    continue
        return texts
    result = engine.ocr(image, cls=True) or []
    return [line[1][0] for page in result if page for line in page]


# ===========================================================================
# 3. Appel du VLM (API OpenAI « chat/completions » servie par vLLM)
# ===========================================================================
def call_vlm(pages, *, ocr_text: str, hint: str) -> tuple[dict, dict]:
    """Retourne (réponse JSON du VLM, usage tokens)."""
    template = settings.VLM_PROMPT or DEFAULT_INSTRUCTIONS
    ocr_block = (
        f"\nTexte OCR (peut contenir des erreurs, l'image fait foi) :\n<<<\n{ocr_text}\n>>>"
        if ocr_text else ""
    )
    instructions = template.format(pages=len(pages), hint=hint, ocr_block=ocr_block)

    content = [
        {
            "type": "image_url",
            "image_url": {"url": f"data:{mime};base64,{base64.b64encode(data).decode()}"},
        }
        for data, mime in pages
    ]
    content.append({"type": "text", "text": instructions})
    body = {
        "model": settings.VLM_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": content},
        ],
        "temperature": 0,
        "max_tokens": settings.VLM_MAX_TOKENS,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "digidoc_extraction", "schema": EXTRACTION_SCHEMA},
        },
    }
    url = settings.VLM_BASE_URL.rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if settings.VLM_API_KEY:
        headers["Authorization"] = f"Bearer {settings.VLM_API_KEY}"

    try:
        response = _http_post(url, body, headers=headers, timeout=settings.VLM_TIMEOUT)
    except urllib.error.HTTPError as exc:
        detail = exc.read()[:500].decode(errors="replace") if exc.fp else ""
        if exc.code == 429 or exc.code >= 500:
            raise VLMUnavailable(f"VLM HTTP {exc.code} : {detail}") from exc
        raise ExtractionError(f"Requête refusée par le VLM (HTTP {exc.code}) : {detail}") from exc
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        raise VLMUnavailable(f"VLM injoignable ({url}) : {exc}") from exc

    try:
        choice = response["choices"][0]
        text = choice["message"]["content"] or ""
    except (KeyError, IndexError, TypeError) as exc:
        raise ExtractionError("Réponse du VLM inattendue (pas de choices[0].message).") from exc
    if choice.get("finish_reason") == "length":
        raise ExtractionError(
            "Réponse du VLM tronquée (VLM_MAX_TOKENS atteint) : document trop long."
        )
    return _parse_json_answer(text), response.get("usage") or {}


def _http_post(url: str, body: dict, *, headers: dict, timeout: float) -> dict:
    """POST JSON -> dict (isolé pour être remplacé dans les tests)."""
    request = urllib.request.Request(
        url, data=json.dumps(body).encode(), headers=headers, method="POST"
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - URL de config
        return json.load(response)


def _parse_json_answer(text: str) -> dict:
    cleaned = text.strip()
    fenced = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, flags=re.S)
    if fenced:  # sans décodage guidé, certains modèles entourent le JSON de ```
        cleaned = fenced.group(1)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ExtractionError(f"Le VLM n'a pas renvoyé de JSON valide : {text[:200]!r}") from exc
    if not isinstance(data, dict):
        raise ExtractionError("Le VLM a renvoyé un JSON qui n'est pas un objet.")
    return data


# ===========================================================================
# 4. Normalisation, contrôles de cohérence, score de confiance
# ===========================================================================
_REQUIRED_FIELDS = {
    "invoice": ("document_number", "date", "issuer.name", "totals.total_ttc"),
    "quote": ("document_number", "date", "totals.total_ttc"),
    "delivery_note": ("document_number", "date"),
}
_CURRENCY_ALIASES = {"€": "EUR", "EURO": "EUR", "EUROS": "EUR", "DH": "MAD", "DHS": "MAD"}


def build_payload(answer: dict, *, hint: str, ocr_text: str) -> tuple[dict, float, str]:
    """Réponse brute du VLM -> (payload du contrat, confiance, statut OK|PARTIAL)."""
    document_type = normalize_document_type(answer.get("document_type")) or hint

    lines = []
    for index, item in enumerate(answer.get("line_items") or []):
        if not isinstance(item, dict):
            continue
        quantity = to_decimal(item.get("quantity"))
        unit_price = to_decimal(item.get("unit_price"))
        total_ht = to_decimal(item.get("total_ht"))
        if total_ht is None and quantity is not None and unit_price is not None:
            total_ht = (quantity * unit_price).quantize(Decimal("0.01"))
        description = _clean_str(item.get("description"))
        if not description and total_ht is None:
            continue
        lines.append({
            "position": index,
            "description": description or "",
            "quantity": _num(quantity if quantity is not None else Decimal("1")),
            "unit_price": _dec_str(unit_price),
            "tax_rate": _num(to_decimal(item.get("tax_rate"))),
            "total_ht": _dec_str(total_ht),
        })

    totals_raw = answer.get("totals") or {}
    amount_ht = to_decimal(totals_raw.get("amount_ht"))
    tax_amount = to_decimal(totals_raw.get("tax_amount"))
    total_ttc = to_decimal(totals_raw.get("total_ttc"))
    line_sum = sum((Decimal(line["total_ht"]) for line in lines if line["total_ht"]), Decimal("0"))
    if amount_ht is None and lines and all(line["total_ht"] for line in lines):
        amount_ht = line_sum
    if total_ttc is None and amount_ht is not None and tax_amount is not None:
        total_ttc = amount_ht + tax_amount
    if tax_amount is None and amount_ht is not None and total_ttc is not None:
        tax_amount = total_ttc - amount_ht

    payload: dict = {
        "schema_version": "1.0",
        "document_type": document_type,
        "document_number": _clean_str(answer.get("document_number")),
        "issuer": _party(answer.get("issuer")),
        "customer": _party(answer.get("customer")),
        "date": to_iso_date(answer.get("date")),
        "currency": _currency(answer.get("currency")),
        "line_items": lines,
        "totals": {
            "amount_ht": _dec_str(amount_ht),
            "tax_amount": _dec_str(tax_amount),
            "total_ttc": _dec_str(total_ttc),
        },
    }
    if document_type == "invoice":
        payload["due_date"] = to_iso_date(answer.get("due_date"))
    elif document_type == "quote":
        payload["valid_until"] = to_iso_date(answer.get("valid_until"))
    else:
        payload["carrier"] = _clean_str(answer.get("carrier"))
        payload["tracking_number"] = _clean_str(answer.get("tracking_number"))
        payload["delivered_at"] = to_iso_datetime(answer.get("delivered_at"))

    scores_raw = answer.get("field_confidence") or {}
    field_confidence = {
        key: _clamp(scores_raw.get(source))
        for key, source in (
            ("issuer.name", "issuer_name"),
            ("document_number", "document_number"),
            ("date", "date"),
            ("totals.total_ttc", "total_ttc"),
        )
        if _clamp(scores_raw.get(source)) is not None
    }
    payload["field_confidence"] = field_confidence

    # --- Qualité ------------------------------------------------------------
    missing = [path for path in _REQUIRED_FIELDS[document_type] if not _lookup(payload, path)]
    warnings: list[str] = []
    if not any([payload["document_number"], total_ttc, lines, payload["issuer"]["name"]]):
        raise ExtractionError(
            "Aucune donnée exploitable : document illisible ou hors périmètre."
        )
    if None not in (amount_ht, tax_amount, total_ttc) and abs(amount_ht + tax_amount - total_ttc) > Decimal("0.02"):
        warnings.append("totals_inconsistent")
    if lines and amount_ht is not None and all(line["total_ht"] for line in lines) \
            and abs(line_sum - amount_ht) > Decimal("0.05"):
        warnings.append("lines_do_not_sum_to_amount_ht")
    if ocr_text and payload["document_number"] and \
            _alnum(payload["document_number"]) not in _alnum(ocr_text):
        warnings.append("document_number_not_found_in_ocr")

    base = (sum(field_confidence.values()) / len(field_confidence)) if field_confidence else 0.7
    penalty = 0.10 * len(missing) + 0.15 * ("totals_inconsistent" in warnings) \
        + 0.10 * ("lines_do_not_sum_to_amount_ht" in warnings) \
        + 0.10 * ("document_number_not_found_in_ocr" in warnings)
    confidence = round(min(max(base - penalty, 0.0), 1.0), 3)
    status = "OK" if confidence >= CONFIDENCE_OK and not missing else "PARTIAL"

    payload["_meta"] = {"missing_fields": missing, "warnings": warnings}
    if document_type != hint:
        payload["_meta"]["type_mismatch"] = {"ingested_as": hint, "detected": document_type}
    return payload, confidence, status


# --- Utilitaires de normalisation ---------------------------------------------
def to_decimal(value) -> Decimal | None:
    """`1 234,56 €`, `1.234,56`, `1,234.56`, 99.9 -> Decimal ; illisible -> None."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value))
    text = re.sub(r"[^\d,.\-]", "", str(value))
    if not text or text in "-.,":
        return None
    if "," in text and "." in text:
        # Le séparateur le plus à droite est le séparateur décimal.
        decimal_sep = "," if text.rfind(",") > text.rfind(".") else "."
        thousands = "." if decimal_sep == "," else ","
        text = text.replace(thousands, "").replace(decimal_sep, ".")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def to_iso_date(value) -> str | None:
    text = _clean_str(value)
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(text[:10] if fmt == "%Y-%m-%d" else text, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def to_iso_datetime(value) -> str | None:
    text = _clean_str(value)
    if not text:
        return None
    try:
        return datetime.fromisoformat(text).replace(microsecond=0).isoformat()
    except ValueError:
        day = to_iso_date(text)
        return f"{day}T00:00:00" if day else None


def _clean_str(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _party(value) -> dict:
    value = value if isinstance(value, dict) else {}
    return {key: _clean_str(value.get(key)) for key in ("name", "tax_id", "address")}


def _currency(value) -> str | None:
    text = (_clean_str(value) or "").upper()
    text = _CURRENCY_ALIASES.get(text, text)
    return text if re.fullmatch(r"[A-Z]{3}", text) else None


def _dec_str(value: Decimal | None) -> str | None:
    return None if value is None else str(value.quantize(Decimal("0.01")))


def _num(value: Decimal | None):
    if value is None:
        return None
    return int(value) if value == value.to_integral_value() else float(value)


def _clamp(value) -> float | None:
    try:
        return round(min(max(float(value), 0.0), 1.0), 3)
    except (TypeError, ValueError):
        return None


def _lookup(payload: dict, path: str):
    current = payload
    for part in path.split("."):
        current = current.get(part) if isinstance(current, dict) else None
    return current


def _alnum(text: str) -> str:
    return re.sub(r"[^0-9a-z]", "", text.lower())


__all__ = [
    "EXTRACTION_SCHEMA", "VLMUnavailable", "build_payload", "call_vlm",
    "extract_real", "load_pages", "normalize_document_type", "run_ocr",
    "to_decimal", "to_iso_date",
]
