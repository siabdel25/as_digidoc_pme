"""
Écriture de PNG « document » minimale, SANS dépendance (ni Pillow ni fonts).

Utilisée par `manage.py demo_company` pour produire des justificatifs FICTIFS
crédibles : en-tête, lignes de texte simulées, montants, QR-like. Ce sont de
vraies images PNG (magic bytes corrects) que l'on peut :
  - télécharger depuis le dashboard (aperçu réel dans le détail) ;
  - déposer dans le File Watcher ;
  - remplacer plus tard par de vrais scans si on passe `PROCESSING_MODE=real`
    (les zones de texte correspondent aux champs que le VLM devra lire).

Chaque PNG encode une graine dans un chunk `tEXt` : le pipeline MOCK lit le
SHA-256 de tout le fichier, donc deux documents = deux extractions distinctes.
"""

from __future__ import annotations

import struct
import zlib

# ---------------------------------------------------------------------------
# Rendu par bandes de lignes (aucune police : les « textes » sont des barres)
# ---------------------------------------------------------------------------
INK = (33, 37, 41, 255)
INK_LIGHT = (108, 117, 125, 255)
PAPER = (255, 255, 255, 255)
ACCENT = (13, 110, 253, 255)
GREEN = (25, 135, 84, 255)
RED = (220, 53, 69, 255)
WATERMARK = (255, 236, 179, 255)


class _Canvas:
    def __init__(self, width: int, height: int):
        self.width = width
        self.height = height
        self.rows = [bytearray(PAPER * width) for _ in range(height)]
        self.title = ""

    # -- primitives ------------------------------------------------------
    def blend(self, x: int, y: int, color) -> None:
        if 0 <= x < self.width and 0 <= y < self.height:
            i = x * 4
            self.rows[y][i:i + 4] = bytes(color)

    def rect(self, x: int, y: int, w: int, h: int, color) -> None:
        for yy in range(max(y, 0), min(y + h, self.height)):
            row = self.rows[yy]
            for xx in range(max(x, 0), min(x + w, self.width)):
                i = xx * 4
                row[i:i + 4] = bytes(color)

    def frame(self, x: int, y: int, w: int, h: int, color, thickness: int = 1) -> None:
        self.rect(x, y, w, thickness, color)
        self.rect(x, y + h - thickness, w, thickness, color)
        self.rect(x, y, thickness, h, color)
        self.rect(x + w - thickness, y, thickness, h, color)

    def band(self, x: int, y: int, w: int, h: int = 7, color=INK) -> None:
        """Barre « texte » stylisée à partir d'une graine de longueur."""
        self.rect(x, y, w, h, color)
        self.rect(x, y, int(w * 0.22), h, color)  # accent de graisse

    def text_placeholder(self, x: int, y: int, length_px: int, *, header: bool = False) -> None:
        """Ligne de texte : gros trait pour un titre, plusieurs petits pour un paragraphe."""
        if header:
            self.band(x, y, length_px, 10, INK)
            return
        remaining = length_px
        offset = 0
        widths = (0.44, 0.26, 0.30, 0.18)
        index = (length_px // 7) % len(widths)
        while remaining > 0:
            chunk = max(12, int(length_px * widths[index % len(widths)]))
            chunk = min(chunk, remaining)
            self.band(x + offset, y, chunk, 6, INK_LIGHT)
            offset += chunk + 10
            remaining -= chunk + 10
            index += 1
            if offset > self.width - x - 20:
                break

    # -- encodage ----------------------------------------------------------
    def to_png(self, title: str) -> bytes:
        self.title = title  # exposé à l'appelant (cf. render_document)
        raw = b"".join(b"\x00" + bytes(row) for row in self.rows)
        ihdr = struct.pack(">IIBBBBB", self.width, self.height, 8, 6, 0, 0, 0)
        text = b"Title\x00" + _title_bytes(title)
        return (
            b"\x89PNG\r\n\x1a\n"
            + _chunk(b"IHDR", ihdr)
            + _chunk(b"tEXt", text)
            + _chunk(b"IDAT", zlib.compress(raw, 6))
            + _chunk(b"IEND", b"")
        )


def _crc32(data: bytes) -> int:
    """CRC-32 (même polynôme que zlib.crc32) : évite d'importer zlib pour ça."""
    crc = 0xFFFFFFFF
    for byte in data:
        crc = _CRC_TABLE[(crc ^ byte) & 0xFF] ^ (crc >> 8)
    return crc ^ 0xFFFFFFFF


def _build_crc_table() -> list[int]:
    table = []
    for value in range(256):
        crc = value
        for _ in range(8):
            crc = (0xEDB88320 ^ (crc >> 1)) if crc & 1 else crc >> 1
        table.append(crc)
    return table


_CRC_TABLE = _build_crc_table()


def _title_bytes(title: str) -> bytes:
    """
    Les chunks `tEXt` du PNG sont en **Latin-1** (norme PNG). On décompose donc
    les accents (« Éléo » -> « Eleo ») pour ne jamais corrompre le titre : il
    sert d'identifiant interne du document (cf. `demo_ai.py`).
    """
    import unicodedata

    ascii_title = (
        unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii")
    )
    return ascii_title[:120].encode("latin-1", "replace")


def _chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", _crc32(kind + data))
    )


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------
def render_document(
    *,
    document_type: str,
    number: str,
    issuer: str,
    recipient: str,
    date_label: str,
    total_label: str,
    watermark: str = "FICTIF",
    stamp: str | None = None,
    width: int = 900,
    height: int = 1200,
    seed: str = "",
) -> bytes:
    """
    Rend un justificatif fictif. La mise en page imite un document PME :
    en-tête émetteur, bloc numéro/date, tableau de lignes, totaux, filigrane.
    """
    canvas = _Canvas(width, height)
    margin = 64

    # Bandeau supérieur coloré (type de document)
    accent = {"invoice": ACCENT, "quote": (13, 110, 253 - 40, 253), "delivery_note": GREEN}.get(
        document_type, ACCENT
    )
    canvas.rect(0, 0, width, 14, accent)

    # En-tête : émetteur (gauche) et mini logo (droite)
    canvas.text_placeholder(margin, 62, 300, header=True)
    canvas.text_placeholder(margin, 88, 260)
    canvas.text_placeholder(margin, 104, 220)
    canvas.rect(width - margin - 96, 58, 96, 96, accent)
    canvas.rect(width - margin - 72, 82, 48, 48, PAPER)

    # Bloc destinataire + numéro / date
    canvas.band(margin, 200, 110, 6, INK)
    canvas.text_placeholder(margin, 218, 300)
    canvas.text_placeholder(margin, 234, 250)
    canvas.text_placeholder(margin, 250, 280)

    box_w = 300
    box_x = width - margin - box_w
    canvas.rect(box_x, 196, box_w, 104, (248, 249, 250, 255))
    canvas.frame(box_x, 196, box_w, 104, (222, 226, 230, 255))
    canvas.text_placeholder(box_x + 18, 214, 200, header=False)
    canvas.text_placeholder(box_x + 18, 246, 170)

    # Tableau des lignes
    table_y = 348
    canvas.rect(margin, table_y, width - 2 * margin, 34, accent)
    canvas.band(margin + 14, table_y + 13, 220, 8, PAPER)
    canvas.band(width - margin - 200, table_y + 13, 160, 8, PAPER)

    rows = 7
    row_h = 54
    for index in range(rows):
        y = table_y + 34 + index * row_h
        canvas.rect(margin, y, width - 2 * margin, 1, (222, 226, 230, 255))
        canvas.text_placeholder(margin + 14, y + 18, 300 + (index * 37) % 120)
        canvas.band(width - margin - 190, y + 18, 100 + (index * 23) % 60, 7, INK)
        canvas.band(width - margin - 70, y + 18, 56, 7, INK_LIGHT)

    bottom = table_y + 34 + rows * row_h

    # Totaux
    totals_x = width - margin - 300
    for offset, label_len in ((0, 90), (1, 110), (2, 130)):
        y = bottom + 36 + offset * 34
        canvas.band(totals_x, y, label_len, 7, INK_LIGHT)
        canvas.band(width - margin - 120, y, 120, 7, INK)

    # Montant TTC encadré
    canvas.rect(totals_x - 12, bottom + 36 + 2 * 34 - 8, 312, 50, (248, 249, 250, 255))
    canvas.frame(totals_x - 12, bottom + 36 + 2 * 34 - 8, 312, 50, accent, 2)

    # Code « QR-like » (référence document)
    qr_x, qr_y, cell = margin, height - 230, 9
    payload = (seed + number).encode("utf-8")
    for row in range(14):
        for col in range(14):
            in_finder = (row < 7 and col < 7) or (row >= 7 and col >= 7)
            if in_finder:
                # Repères « finder » aux coins supérieur-gauche et inférieur-droit
                edge = row % 7 in (0, 6) or col % 7 in (0, 6)
                center = 2 <= row % 7 <= 4 and 2 <= col % 7 <= 4
                if edge or center:
                    canvas.rect(qr_x + col * cell, qr_y + row * cell, cell, cell, INK)
            elif (zlib.crc32(payload + bytes([row, col])) >> (col % 8)) & 1:
                canvas.rect(qr_x + col * cell, qr_y + row * cell, cell, cell, INK)

    # Mentions légales + pied de page
    canvas.text_placeholder(margin + 160, height - 214, 380)
    canvas.text_placeholder(margin + 160, height - 190, 340)
    canvas.text_placeholder(margin + 160, height - 166, 300)
    canvas.rect(margin, height - 90, width - 2 * margin, 1, (222, 226, 230, 255))
    canvas.text_placeholder(margin, height - 70, 260)

    # Filigrane diagonal « FICTIF » (bande translucide claire)
    _diagonal_watermark(canvas, watermark)

    # Tampon (optionnel) : VERIFIE / REFUSE / DEVIS / BON DE LIVRAISON
    if stamp:
        color = GREEN if stamp in ("VERIFIE", "LIVRE") else (ACCENT if stamp == "DEVIS" else RED)
        sx, sy = width - margin - 250, bottom - 60
        canvas.frame(sx, sy, 240, 70, color, 3)
        canvas.band(sx + 24, sy + 24, 160, 12, color)
        canvas.band(sx + 24, sy + 42, 110, 8, color)

    # Rendu DÉTERMINISTE : mêmes entrées -> mêmes octets. Les métadonnées
    # (titre) décrivent le contenu, jamais l'horodatage du rendu. Ainsi un
    # document ré-imprimé/retéléchargé aura le même SHA-256, ce qui permet au
    # File Watcher de le reconnaître comme doublon (démo « même doc, 2 canaux »).
    title = f"{date_label} {number} — {issuer} — {total_label}"
    return canvas.to_png(title)


def document_title(
    *, number: str, issuer: str, date_label: str, total_label: str
) -> str:
    """
    Titre interne NORMALISÉ (ASCII) écrit dans le PNG et journalisé dans le
    manifeste. Sert d'identifiant quand un fichier est renommé par un outil
    externe (File Watcher, e-mail…) : `demo_ai` le retrouve dans le manifeste.
    """
    import unicodedata

    raw = f"{date_label} {number} — {issuer} — {total_label}"
    return unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode("ascii")


def _diagonal_watermark(canvas: _Canvas, text: str) -> None:
    """
    Filigrane simple : petites barres diagonales réparties, légèrement teintées.
    Pas de police → on dessine une croix répétée, suffisante pour signaler
    « FICTIF » et éviter qu'un document de démo soit pris pour un vrai.
    """
    step = 190
    for y in range(240, canvas.height - 120, step):
        for x in range(80, canvas.width - 80, step):
            offset = (y // step) % 2
            xx = x + offset * (step // 2)
            for k in range(0, 26):
                canvas.blend(xx + k, y + 26 - k, WATERMARK)
                canvas.blend(xx + k, y + k, WATERMARK)
