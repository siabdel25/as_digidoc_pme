"""
Simulateur IA de la démo « PME fictive ».

Le MVP tourne en `PROCESSING_MODE=mock` : le pipeline dérive un faux JSON du
hash du fichier. Ce simulateur va plus loin pour la DÉMO : il retrouve le
document dans le manifeste de vérité terrain (`demo-data/manifest.json`), puis
renvoie :

  * le JSON attendu (vérité terrain) — comme un VLM qui aurait parfaitement lu ;
  * le score et le statut d'extraction attendus (dont un « scan dégradé ») ;
  * pour les documents prévus en `PROCESSING`, une latence simulée : le worker
    reste bloqué quelques secondes pour que le dashboard montre le spinner.

Usage : pipeline `documents.ai_pipeline.extract_document()` (priorité absolue
quand `DEMO_AI_ENABLED=true`, qui est le défaut en `DEBUG`).
"""

from __future__ import annotations

import hashlib
import json
import logging
import random
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from django.conf import settings

logger = logging.getLogger("documents.demo_ai")


@dataclass
class DemoMatch:
    sha256: str
    ground_truth: dict
    params: dict
    demo_seed: str


@lru_cache(maxsize=4)
def _load_index(path: str, mtime_ns: int) -> dict[str, dict]:
    """
    Index SHA-256 -> entrée du manifeste. `mtime_ns` fait partie de la clé de
    cache : le manifeste est rechargé automatiquement quand `demo_company` le
    réécrit.
    """
    manifest = json.loads(Path(path).read_text(encoding="utf-8"))
    return {entry["sha256"]: entry for entry in manifest.get("documents", []) if entry.get("sha256")}


#: Le chunk tEXt (en-tête 4 octets + "Title\0") ATTEND son CRC au décalage
#: 8 + 3*4 ; on ne lit que les octets du texte, délimités par le CRC.
_TITLE_PREFIX = b"Title\x00"


def _title_from_png(file_path: str) -> str | None:
    """Le watcher renomme les fichiers : le titre interne est plus fiable."""
    try:
        data = Path(file_path).read_bytes()
    except OSError:
        return None
    # Chunk PNG : [longueur:4][type:4]["Title\0" + texte][crc:4].
    # `data.find(marker)` renvoie la position du TYPE ; la longueur se lit
    # 4 octets AVANT, et les données commencent 4 octets APRÈS le type.
    for marker in (b"tEXt" + _TITLE_PREFIX, b"iTXt" + _TITLE_PREFIX):
        type_pos = data.find(marker)
        if type_pos < 0:
            continue
        length = int.from_bytes(data[type_pos - 4:type_pos], "big")
        payload = data[type_pos + 4: type_pos + 4 + length]
        text = payload[len(_TITLE_PREFIX):]
        if marker.startswith(b"iTXt"):
            # iTXt : flag[1] méthode[1] langue[\0] clé[\0] texte UTF-8
            parts = text.split(b"\x00", 2)
            return parts[2].decode("utf-8", errors="replace") if len(parts) == 3 else None
        return text.decode("latin-1", errors="replace")
    return None


def _entry_by_title(title: str, manifest_path: Path) -> dict | None:
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    return next(
        (entry for entry in manifest.get("documents", []) if entry.get("render_title") == title),
        None,
    )


def _find_in_manifest(sha256: str) -> dict | None:
    manifest_path = Path(settings.DEMO_DATASET_DIR) / "manifest.json"
    if not manifest_path.exists():
        return None
    try:
        index = _load_index(str(manifest_path), manifest_path.stat().st_mtime_ns)
    except (json.JSONDecodeError, OSError):
        return None
    return index.get(sha256)


def lookup(file_path: str, filename: str = "") -> DemoMatch | None:
    """Retrouve le document fictif correspondant au fichier (hash ou nom)."""
    if not getattr(settings, "DEMO_AI_ENABLED", False):
        return None
    digest = hashlib.sha256(Path(file_path).read_bytes()).hexdigest()
    entry = _find_in_manifest(digest)
    if entry is None:
        # 1) identification par métadonnée interne (le fichier a pu être renommé)
        title = _title_from_png(file_path)
        manifest_path = Path(settings.DEMO_DATASET_DIR) / "manifest.json"
        if title and manifest_path.exists():
            entry = _entry_by_title(title, manifest_path)
    if entry is None:
        # 2) repli par nom de fichier (collecteur « demo_HHMMSS_<nom> »)
        entry = _collector_lookup(filename)
    if entry is None and filename:
        # Repli : certains outils de découpe peuvent changer le hash du fichier
        # (ex. recadrage) ; on cherche par nom de document.
        manifest_path = Path(settings.DEMO_DATASET_DIR) / "manifest.json"
        if manifest_path.exists():
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            entry = next(
                (e for e in manifest.get("documents", [])
                 if Path(e.get("file", "")).name == filename),
                None,
            )
    if entry is None:
        return None
    return DemoMatch(
        sha256=digest,
        ground_truth=entry["ground_truth"],
        params={
            "document_type": entry["document_type"],
            "confidence": entry.get("confidence", 0.95),
            "expected_status": entry.get("expected_status", "SUBMITTED"),
            # Le document courant est traité par un worker : c'est l'ingestion,
            # pas la génération, qui décide du statut. On simule donc le délai
            # de traitement seulement si le document de DÉMO est « en cours ».
            "simulate_processing": entry.get("expected_status") == "PROCESSING",
        },
        demo_seed=entry.get("demo_seed", ""),
    )


def _collector_lookup(filename: str) -> dict | None:
    """
    Repli pour les fichiers déposés directement dans le watcher (« collector ») :
    `demo_HHMMSS_<nom d'origine>` -> on retrouve le document par son nom.
    """
    name = Path(filename).name
    if not name.startswith("demo_"):
        return None
    manifest_path = Path(settings.DEMO_DATASET_DIR) / "manifest.json"
    if not manifest_path.exists():
        return None
    # ex. demo_095551_FC_20260605_010_Restaurant_Le_Comptoir.png
    stripped = name[len("demo_"):]
    stripped = stripped[7:] if len(stripped) > 7 and stripped[:6].isdigit() else stripped
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    for entry in manifest.get("documents", []):
        rendered = entry.get("rendered_name")
        if rendered and (rendered == name or rendered == stripped or rendered.endswith(stripped)):
            return entry
    return None


def build_result(file_path: str, filename: str = ""):
    """
    Construit l'`ExtractionResult` équivalent à ce que renverrait le pipeline
    réel, à partir de la vérité terrain (import local : évite un cycle).
    """
    match = lookup(file_path, filename=filename)
    if match is None:
        return None

    from .ai_pipeline import ExtractionResult

    payload = json.loads(json.dumps(match.ground_truth))  # copie profonde
    payload["_meta"] = {
        "engine": "demo-ai",
        "vlm_model": "Qwen2.5-VL-7B-Instruct",
        "processing_mode": "demo",
        "sha256": match.sha256,
        "filename": filename,
        "duration_ms": random.randint(1200, 4800),
    }
    confidence = float(match.params.get("confidence") or 0.95)
    status = "OK" if confidence >= 0.8 else "PARTIAL"

    if match.params.get("simulate_processing"):
        # Le worker « travaille » : le temps que le dashboard soit consulté,
        # le document reste visible en PROCESSING avec un spinner.
        delay = float(getattr(settings, "DEMO_AI_PROCESSING_DELAY", 45))
        logger.info(
            "[demo-ai] %s est un document de démonstration « en cours » : "
            "simulation de %s s de traitement.", filename, delay,
        )
        deadline = time.monotonic() + delay
        while time.monotonic() < deadline:
            time.sleep(1.0)

    logger.info(
        "[demo-ai] vérité terrain trouvée pour %s (type=%s, confiance=%.3f)",
        filename, match.params.get("document_type"), confidence,
    )
    return ExtractionResult(
        document_type=match.params.get("document_type") or "invoice",
        payload=payload,
        confidence=confidence,
        status=status,
        engine_meta=payload["_meta"],
    )
