"""
Jeu de données fictif « PME » — VÉRITÉ TERRAIN (ground truth).

Une seule source de vérité, consommée par :
  * `manage.py demo_company`  -> images PNG + documents en base + File Watcher ;
  * `manage.py demo_company --audit-only` -> score mesuré vs vérité terrain.

Le nom de la société et le jeu de fournisseurs/clients sont **fictifs**. Les
siret/TVA ne sont pas des identifiants réels. Toute ressemblance est fortuite.

Contenu (180 documents = 6 mois d'activité d'une PME de 12 salariés) :
  - 126 factures fournisseurs (achats : matière, sous-traitance, énergie, services) ;
  -  36 factures clients (ventes, 2 devis transformés) ;
  -  18 devis clients ;
  -  24 bons de livraison (exécution des commandes fournisseurs) ;
  - cas limites : doublons, TVA à plusieurs taux, avoirs, devises MAD, dates
    ambiguës, montants manquants, remises, encre/tampons, scans basse confiance.
"""

from __future__ import annotations

import calendar
import hashlib
import re
import random
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

# ===========================================================================
# Entreprise (fictive)
# ===========================================================================
COMPANY = {
    "name": "Atelier Levasseur SARL",
    "trade": "Menuiserie & agencement",
    "siret": "000 000 123 45678",          # fictif
    "vat_id": "FR00 000012345",
    "address": "14 rue des Tanneurs, 44400 Rezé",
    "phone": "02 00 00 00 00",
    "email": "compta@atelier-levasseur.example",
    "bank_iban": "FR00 0000 0000 0000 0000 0000 X00",  # fictif
    "employees": 12,
    "activity": "Agencement de commerces, mobilier sur mesure, rénovation bois.",
    "sector_naf": "4332B — Travaux de menuiserie bois et PVC",
}

#: Sources d'achats et de ventes. `vat_rates` = taux pratiqués par le fournisseur.
SUPPLIERS = [
    {"key": "bois", "name": "Boiserie Nantaise", "city": "Nantes (44)",
     "sector": "Matières premières", "vat_rates": [20], "monthly": (4200, 9800),
     "payment_days": 30,
     "lines": [("Panneaux MDF 19 mm 2800x1220", "78.40", "u", (8, 40)),
               ("Plan de travail chêne massif", "312.00", "u", (1, 4)),
               ("Chant ABS 22 mm chêne", "0.85", "m", (150, 600)),
               ("Vis inox 5x50 (boîte 200)", "9.60", "bt", (4, 20))]},
    {"key": "quincaillerie", "name": "Quincaillerie du Val", "city": "Rennes (35)",
     "sector": "Fournitures", "vat_rates": [20], "monthly": (600, 2100),
     "payment_days": 30,
     "lines": [("Charnières invisibles (paire)", "6.20", "u", (20, 120)),
               ("Glissières tandem 500 mm", "18.90", "u", (4, 30)),
               ("Poignées aluminium", "4.75", "u", (10, 80)),
               ("Colle PU 310 ml", "7.40", "u", (6, 40))]},
    {"key": "peinture", "name": "Sico Ouest Distribution", "city": "Saint-Herblain (44)",
     "sector": "Peintures & finitions", "vat_rates": [20], "monthly": (300, 1500),
     "payment_days": 30,
     "lines": [("Lasure satinée 5 L (chêne clair)", "52.90", "u", (2, 10)),
               ("Vernis bi-composant 5 L", "96.00", "u", (1, 4)),
               ("Papier abrasif grain 120 (rouleau)", "14.20", "u", (2, 12)),
               ("Masque de protection FFP2 (boîte 20)", "23.50", "bt", (1, 6))]},
    {"key": "transports", "name": "Transport Ligerien", "city": "Angers (49)",
     "sector": "Logistique", "vat_rates": [20], "monthly": (250, 900),
     "payment_days": 15,
     "lines": [("Livraison fournisseur porte", "85.00", "forfait", (1, 6)),
               ("Location nacelle 1/2 journée", "145.00", "forfait", (0, 2))]},
    {"key": "soustraitance", "name": "Atelier Morvan Sous-traitance", "city": "Vannes (56)",
     "sector": "Sous-traitance", "vat_rates": [20], "monthly": (1800, 6500),
     "payment_days": 45,
     "lines": [("Usinage pièces sur mesure (heure)", "52.00", "h", (10, 60)),
               ("Pose panneaux acoustiques (m²)", "38.00", "m²", (10, 80))]},
    {"key": "energie", "name": "Élec Ouest Énergie", "city": "Nantes (44)",
     "sector": "Énergie", "vat_rates": [5.5, 20], "monthly": (180, 420),
     "payment_days": 15,
     "lines": [("Consommation électricité (kWh)", "0.21", "kWh", (450, 1600)),
               ("Abonnement compteur (mois)", "42.00", "mois", (1, 1)),
               ("Contribution raccordement", "12.40", "forfait", (1, 1))]},
    {"key": "maintenance", "name": "TechniSoft Services", "city": "Paris (75)",
     "sector": "Services numériques", "vat_rates": [20], "monthly": (89, 340),
     "payment_days": 30,
     "lines": [("Licence logiciel CAO (utilisateur/mois)", "34.00", "u", (3, 6)),
               ("Intervention technicien (heure)", "89.00", "h", (0, 3))]},
    {"key": "loyer", "name": "SCI Les Tanneurs", "city": "Rezé (44)",
     "sector": "Immobilier", "vat_rates": [20], "monthly": (2400, 2400),
     "payment_days": 5,
     "lines": [("Loyer atelier 320 m² (mois)", "2150.00", "mois", (1, 1)),
               ("Charges locatives", "250.00", "mois", (1, 1))]},
    {"key": "dechets", "name": "EcoBois Recyclage", "city": "Nantes (44)",
     "sector": "Environnement", "vat_rates": [20], "monthly": (90, 310),
     "payment_days": 30,
     "lines": [("Collecte bench (m³)", "48.00", "m³", (1, 4)),
               ("Location benne 8 m³", "115.00", "u", (0, 1))]},
]

CLIENTS = [
    {"name": "Brasserie du Mail", "city": "Nantes (44)"},
    {"name": "Pharmacie Bellamy", "city": "Rezé (44)"},
    {"name": "Cabinet Dentaire Saint-Jacques", "city": "Nantes (44)"},
    {"name": "Boutique Maelis", "city": "Saint-Nazaire (44)"},
    {"name": "Ébéniste Horizon", "city": "Clisson (44)"},
    {"name": "Médiathèque La Source", "city": "Vertou (44)"},
    {"name": "Restaurant Le Comptoir", "city": "Nantes (44)"},
    {"name": "Studio Archi Un", "city": "Rennes (35)"},
]

SALES_CATALOG = [
    ("Agencement comptoir sur mesure", "1850.00", "u", (1, 3)),
    ("Banque d'accueil chêne massif", "2400.00", "u", (1, 1)),
    ("Vitrine intérieure sur mesure (m²)", "420.00", "m²", (2, 14)),
    ("Mobilier bibliothèque sur mesure", "980.00", "u", (1, 4)),
    ("Pose & installation chantier (jour)", "560.00", "j", (1, 5)),
    ("Étude & plans d'exécution", "390.00", "forfait", (1, 2)),
]

#: Fournisseurs dont les justificatifs arrivent par le File Watcher (e-mails/scanner).
WATCHER_SUPPLIERS = {"dechets", "soustraitance"}

#: Caractéristiques des cas limites (étiquetées dans le manifeste).
CASE_TAGS = [
    "multi_tva", "acompte", "avoir", "devise_mad", "date_ambigu", "montant_manquant",
    "remise_ligne", "doublon", "scan_degrade", "sans_tva", "urgent", "paiement_comptant",
]

MONTH_LABELS = [
    "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
]


# ===========================================================================
# Structures
# ===========================================================================
@dataclass
class Line:
    description: str
    quantity: Decimal
    unit: str
    unit_price: Decimal
    vat_rate: Decimal
    discount_percent: Decimal = Decimal("0")

    @property
    def net_ht(self) -> Decimal:
        gross = self.quantity * self.unit_price
        return (gross * (100 - self.discount_percent) / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)


@dataclass
class Party:
    name: str
    siret: str
    vat_id: str
    address: str
    city: str


@dataclass
class DemoDoc:
    """Un document fictif, avec sa vérité terrain complète."""

    seq: int
    document_type: str                      # invoice | quote | delivery_note
    invoice_kind: str                       # supplier | customer | ""
    number: str
    issue_date: date
    partner: Party
    lines: list[Line]
    currency: str = "EUR"
    payment_terms: int = 30
    due_date: date | None = None
    valid_until: date | None = None
    tracking_number: str = ""
    carrier: str = ""
    delivered_at: date | None = None
    tags: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)   # ex. ["BL-…", "DEV-…"]
    missing_fields: list[str] = field(default_factory=list)
    expected_status: str = "SUBMITTED"
    expected_confidence: float = 0.95
    supplier_key: str = ""
    received_date: date | None = None   # date de réception réelle (canal-dépendante)

    # -- totaux ----------------------------------------------------------
    @property
    def amount_ht(self) -> Decimal:
        return sum((line.net_ht for line in self.lines), Decimal("0.00"))

    @property
    def vat_breakdown(self) -> dict[str, Decimal]:
        """{taux: montant_tva} — gère plusieurs taux (cas limite)."""
        totals: dict[str, Decimal] = {}
        for line in self.lines:
            rate = line.vat_rate
            key = f"{rate.normalize():f}"
            totals[key] = totals.get(key, Decimal("0.00")) + (
                line.net_ht * rate / 100
            ).quantize(Decimal("0.01"), ROUND_HALF_UP)
        return totals

    @property
    def tax_amount(self) -> Decimal:
        return sum(self.vat_breakdown.values(), Decimal("0.00"))

    @property
    def total_amount(self) -> Decimal:
        return self.amount_ht + self.tax_amount

    @property
    def ground_truth(self) -> dict:
        """Ce que le pipeline « idéal » DEVRAIT extraire (et ce qui est volontairement absent)."""
        data = {
            "schema_version": "1.0",
            "document_type": self.document_type,
            "document_number": self.number,
            "date": self.issue_date.isoformat(),
            "currency": self.currency,
            "issuer": {"name": self.partner.name, "tax_id": self.partner.vat_id},
            "line_items": [
                {
                    "position": index,
                    "description": line.description,
                    "quantity": str(line.quantity),
                    "unit": line.unit,
                    "unit_price": str(line.unit_price),
                    "tax_rate": str(line.vat_rate),
                    "discount_percent": str(line.discount_percent),
                }
                for index, line in enumerate(self.lines)
            ],
            "totals": {
                "amount_ht": str(self.amount_ht),
                "tax_amount": str(self.tax_amount),
                "total_ttc": str(self.total_amount),
            },
            "vat_breakdown": {rate: str(value) for rate, value in self.vat_breakdown.items()},
        }
        if self.document_type == "invoice" or self.document_type == "quote":
            if "due_date" not in self.missing_fields and self.due_date:
                data["due_date"] = self.due_date.isoformat()
        if self.document_type == "quote" and self.valid_until:
            data["valid_until"] = self.valid_until.isoformat()
        if self.document_type == "delivery_note":
            data["tracking_number"] = self.tracking_number
            data["carrier"] = self.carrier
            if self.delivered_at:
                data["delivered_at"] = self.delivered_at.isoformat()
        return data

    @property
    def filename(self) -> str:
        kind = {
            "invoice": "FA" if self.invoice_kind == "supplier" else "FC",
            "quote": "DEV",
            "delivery_note": "BL",
        }[self.document_type]
        safe = re.sub(r"[^A-Za-z0-9]+", "_", self.partner.name).strip("_")
        return f"{kind}_{self.issue_date:%Y%m%d}_{self.seq:03d}_{safe}.png"


# ===========================================================================
# Génération
# ===========================================================================
def _money(value: Decimal | str) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"), ROUND_HALF_UP)


def _vat_id(name: str) -> str:
    seed = int(hashlib.sha256(name.encode()).hexdigest()[:10], 16)
    return f"FR{seed % 100:02d} {seed % 10**9:09d}"


def _party(data: dict) -> Party:
    seed = int(hashlib.sha256(data["name"].encode()).hexdigest()[:8], 16)
    return Party(
        name=data["name"],
        siret=f"{seed % 10**3:03d} {seed % 10**6:06d} {seed % 10**5:05d}",
        vat_id=_vat_id(data["name"]),
        address=f"{2 + seed % 80} {['rue', 'avenue', 'bd', 'chemin'][seed % 4]} "
                f"{['des Artisans', 'de la Gare', 'Victor Hugo', 'du Stade', 'des Lilas'][seed % 5]}",
        city=data.get("city", ""),
    )


def _month_span(start: date, months: int = 6) -> list[date]:
    """Premier jour de chaque mois, du plus ancien au plus récent."""
    values = []
    year, month = start.year, start.month
    for _ in range(months):
        values.append(date(year, month, 1))
        month += 1
        if month == 13:
            month, year = 1, year + 1
    return values


#: Jours fériés fixes français (2026) : un document n'est jamais émis ces jours-là.
FRENCH_HOLIDAYS_2026 = {
    date(2026, 1, 1), date(2026, 5, 1), date(2026, 5, 8), date(2026, 7, 14),
    date(2026, 8, 15), date(2026, 11, 1), date(2026, 11, 11), date(2026, 12, 25),
}


def is_working_day(day: date) -> bool:
    return day.weekday() < 5 and day not in FRENCH_HOLIDAYS_2026


def _working_day(rng: random.Random, month_start: date, day: int) -> date:
    last = calendar.monthrange(month_start.year, month_start.month)[1]
    d = date(month_start.year, month_start.month, min(day, last))
    # Jamais le week-end ni un jour férié : un document est émis un jour ouvré.
    while not is_working_day(d):
        d -= timedelta(days=1)
    return d


def received_date(doc: "DemoDoc", today: date) -> date:
    """
    Date de RÉCEPTION par la PME, ordonne le flux de traitement :
      - canal PWA / courriel : le jour même ;
      - File Watcher (e-mails/rescans) : 1 à 3 jours ouvrés plus tard ;
      - documents émis par la PME (devis, BL) : le jour d'émission.
    C'est elle qui porte l'horodatage `uploaded_at` en base.
    """
    if doc.received_date is not None:
        return doc.received_date
    # Les devis (émis par la PME) et les BL (téléchargés le jour même) sont reçus
    # à la date de leur émission ; une facture fournisseur arrive 0 à 2 jours
    # ouvrés après (transmission, e-mail/scanner).
    if doc.document_type in ("quote", "delivery_note"):
        return doc.issue_date
    days = {0: 0, 1: 1, 2: 2}.get(doc.seq % 3, 1)
    received = doc.issue_date
    while days > 0:
        received += timedelta(days=1)
        if received.weekday() < 5:
            days -= 1
    return received


def _pick_lines(rng: random.Random, catalog, count: int, *, allowed_rates=None,
                rate_index: int | None = None) -> list[Line]:
    """
    Tire `count` lignes du catalogue. `rate_index` force un taux bien précis
    (utilisé pour les factures multi-TVA : 1re ligne 20 %, suivantes 5,5 %).
    """
    lines = []
    for description, price, unit, (lo, hi) in rng.sample(catalog, k=min(count, len(catalog))):
        if unit == "u":
            qty = Decimal(rng.randint(max(lo, 1), max(hi, 1)))
        elif unit in ("forfait", "mois"):
            qty = Decimal(1)
        elif unit == "h":
            qty = Decimal(rng.choice([2, 4, 6, 8, 10.5, 12])).quantize(Decimal("0.01"))
        else:
            qty = Decimal(rng.randint(max(lo, 1), max(hi, 1)))
        if rate_index is not None:
            rate = Decimal(str(allowed_rates[rate_index])).quantize(Decimal("0.01"))
        else:
            rate = Decimal(str(rng.choice(allowed_rates or [20]))).quantize(Decimal("0.01"))
        lines.append(Line(description, qty, unit, _money(price), rate))
    return lines


def build_dataset(seed: int | str = "digidoc-demo", months: int = 6,
                  today: date | None = None) -> list[DemoDoc]:
    """
    Construit le jeu complet, DÉTERMINISTE pour un `seed` donné.
    `today` fixe la période (par défaut : le mois courant recule de `months`).
    """
    rng = random.Random(str(seed))
    today = today or date.today()
    anchor = date(today.year, today.month, 1) - timedelta(days=1)  # fin du mois précédent
    # Période = N mois civils COMPLETS avant le mois courant (ex. juin → nov.).
    first_year, first_month = anchor.year, anchor.month - (months - 1)
    while first_month <= 0:
        first_month += 12
        first_year -= 1
    month_starts = _month_span(date(first_year, first_month, 1), months)
    span_end = _working_day(rng, month_starts[-1], 27)

    docs: list[DemoDoc] = []
    seq = 0

    def next_seq() -> int:
        nonlocal seq
        seq += 1
        return seq

    suppliers = {s["key"]: (_party(s), s) for s in SUPPLIERS}
    supplier_invoices_by_month: dict[str, list[DemoDoc]] = {}

    # --- 1) Factures fournisseurs (achats) ---------------------------------
    counters: dict[str, int] = {}
    for month_start in month_starts:
        for key, (party, spec) in suppliers.items():
            lo, hi = spec["monthly"]
            target = rng.uniform(lo, hi) * (0.65 if month_start.month in (8, 12) else 1.0)
            if key in ("loyer", "energie"):
                count = 1  # facture mensuelle unique
            else:
                count = max(1, min(5, round(target / 1500) + 1))
            rates = spec["vat_rates"]
            for index in range(count):
                # L'énergie a toujours au moins 2 lignes (multi-TVA garanti).
                if len(rates) > 1:
                    # Facture multi-TVA : 1re ligne = abonnement au taux normal
                    # (20 %), les suivantes = consommation au taux réduit (5,5 %),
                    # exactement comme une facture d'électricité réelle.
                    normal, reduced = Decimal(str(rates[0])), Decimal(str(rates[1]))
                    lines = [Line("Abonnement compteur (mois)", Decimal("1"), "mois",
                                  Decimal("42.00"), normal)]
                    for extra in _pick_lines(rng, spec["lines"], rng.randint(1, 3),
                                             allowed_rates=rates, rate_index=1):
                        extra.vat_rate = reduced
                        lines.append(extra)
                else:
                    lines = _pick_lines(rng, spec["lines"], rng.randint(1, 4), allowed_rates=rates)
                counters[key] = counters.get(key, 0) + 1
                issue = _working_day(rng, month_start, rng.randint(1, 27))
                prefix = {"bois": "BN", "quincaillerie": "QV", "peinture": "SO",
                          "transports": "TL", "soustraitance": "AM", "energie": "EO",
                          "maintenance": "TS", "loyer": "SCI", "dechets": "EB"}[key]
                doc = DemoDoc(
                    seq=next_seq(),
                    document_type="invoice",
                    invoice_kind="supplier",
                    number=f"{prefix}-{issue.year % 100:02d}{issue.month:02d}-{counters[key]:04d}",
                    issue_date=issue,
                    partner=party,
                    lines=lines,
                    payment_terms=spec["payment_days"],
                    due_date=issue + timedelta(days=spec["payment_days"]),
                    supplier_key=key,
                )
                docs.append(doc)
                supplier_invoices_by_month.setdefault(f"{issue.year}-{issue.month}", []).append(doc)

    # --- 2) Bons de livraison (exécution des achats bois) -------------------
    carriers = ["DHL Express", "GLS", "Chronopost", "Transport Ligerien", "Geodis"]
    for month_start in month_starts:
        for index in range(4):
            party, spec = suppliers["bois"]
            issue = _working_day(rng, month_start, rng.randint(2, 26))
            lines = _pick_lines(rng, spec["lines"], rng.randint(1, 3))
            docs.append(DemoDoc(
                seq=next_seq(),
                document_type="delivery_note",
                invoice_kind="",
                number=f"BL-{issue.year}-{rng.randint(1000, 9999)}",
                issue_date=issue,
                partner=party,
                lines=lines,
                carrier=rng.choice(carriers),
                tracking_number=f"{rng.choice(['6A', 'JD', 'MH', 'GE'])}{rng.randint(10**9, 10**10 - 1)}",
                delivered_at=issue + timedelta(days=rng.randint(1, 3)),
                supplier_key="bois",
            ))

    # --- 3) Devis clients ---------------------------------------------------
    quotes: list[DemoDoc] = []
    for _ in range(18):
        month_start = rng.choice(month_starts)
        client = _party(rng.choice(CLIENTS))
        issue = _working_day(rng, month_start, rng.randint(1, 26))
        lines = _pick_lines(rng, SALES_CATALOG, rng.randint(1, 4), allowed_rates=[20])
        quote = DemoDoc(
            seq=next_seq(),
            document_type="quote",
            invoice_kind="",
            number=f"DEV-{issue.year}-{rng.randint(100, 999)}",
            issue_date=issue,
            partner=client,
            lines=lines,
            valid_until=issue + timedelta(days=60),
        )
        quotes.append(quote)
        docs.append(quote)

    # --- 4) Factures clients (ventes), dont 2 issues de devis ---------------
    accepted = rng.sample([q for q in quotes if q.issue_date <= span_end - timedelta(days=25)], k=2)
    for quote in accepted:
        quote.tags.append("devis_accepte")
        issue = quote.issue_date + timedelta(days=rng.randint(12, 24))
        while issue.weekday() >= 5:
            issue += timedelta(days=1)
        invoice = DemoDoc(
            seq=next_seq(),
            document_type="invoice",
            invoice_kind="customer",
            number=f"FC-{issue.year}-{rng.randint(100, 999)}",
            issue_date=issue,
            partner=quote.partner,
            lines=[Line(l.description, l.quantity, l.unit, l.unit_price, l.vat_rate) for l in quote.lines],
            payment_terms=30,
            due_date=issue + timedelta(days=30),
            links=[quote.number],
        )
        docs.append(invoice)

    # Ventes : ~5 factures clients par mois (le reste, 2, vient des devis acceptés).
    customer_slots = [(m, i) for m in month_starts for i in range(5)]
    for month_start, _slot in customer_slots:
        client = _party(rng.choice(CLIENTS))
        issue = _working_day(rng, month_start, rng.randint(1, 26))
        lines = _pick_lines(rng, SALES_CATALOG, rng.randint(1, 3), allowed_rates=[20])
        terms = rng.choice([30, 30, 30, 45, 0])
        docs.append(DemoDoc(
            seq=next_seq(),
            document_type="invoice",
            invoice_kind="customer",
            number=f"FC-{issue.year}-{rng.randint(100, 999)}",
            issue_date=issue,
            partner=client,
            lines=lines,
            payment_terms=terms,
            due_date=issue + timedelta(days=terms) if terms else issue,
            tags=["paiement_comptant"] if terms == 0 else [],
        ))

    # --- 5) Cas limites explicites (annotés) --------------------------------
    def supplier_doc(key: str, issue: date, lines: list[Line], tags: list[str], **kw) -> DemoDoc:
        party, spec = suppliers[key]
        doc = DemoDoc(
            seq=next_seq(), document_type="invoice", invoice_kind="supplier",
            number=kw.pop("number"), issue_date=issue, partner=party, lines=lines,
            payment_terms=spec["payment_days"], due_date=issue + timedelta(days=spec["payment_days"]),
            supplier_key=key, tags=tags, **kw,
        )
        docs.append(doc)
        return doc

    # Index de mois bornés : le jeu reste valable avec --months 2 ou 3.
    def _month(index: int) -> date:
        return month_starts[max(0, min(index, len(month_starts) - 1))]

    mid = _month(2)
    # a) TVA à plusieurs taux (issu du générateur, marqué)
    for doc in docs:
        if len(doc.vat_breakdown) > 1:
            doc.tags.append("multi_tva")
    # b) Acompte + solde sur le même chantier (facture client)
    acompte = next(d for d in docs if d.document_type == "invoice" and d.invoice_kind == "customer")
    acompte.tags.append("acompte")
    solde_date = acompte.issue_date + timedelta(days=20)
    while solde_date.weekday() >= 5:   # le solde est émis un jour ouvré
        solde_date += timedelta(days=1)
    solde = DemoDoc(
        seq=next_seq(), document_type="invoice", invoice_kind="customer",
        number=f"FC-{acompte.issue_date.year}-{acompte.number[-3:] if acompte.number[-3:].isdigit() else '777'}",
        issue_date=solde_date, partner=acompte.partner,
        lines=acompte.lines[:2], payment_terms=30,
        due_date=solde_date + timedelta(days=30), links=[acompte.number],
        tags=["acompte", "solde_du_chantier"],
    )
    docs.append(solde)
    # c) Avoir fournisseur (montants négatifs)
    have_lines = [Line(l.description, l.quantity, l.unit, -l.unit_price, l.vat_rate) for l in _pick_lines(rng, suppliers["bois"][1]["lines"], 1)]
    avoir = supplier_doc("bois", _working_day(rng, _month(-1), 18), have_lines,
                         ["avoir"], number=f"BN-{_month(-1).year % 100:02d}{_month(-1).month:02d}-AV01")
    avoir.tags = list({"multi_tva", "avoir"} & set(avoir.tags)) or ["avoir"]
    # d) Devis en MAD (conversion FX)
    devis_mad = DemoDoc(
        seq=next_seq(), document_type="quote", invoice_kind="",
        number=f"DEV-{mid.year}-MAD", issue_date=_working_day(rng, mid, 12),
        partner=_party({"name": "Riad Mobilier SARL", "city": "Casablanca (MA)"}),
        lines=_pick_lines(rng, SALES_CATALOG, 2, allowed_rates=[20]),
        valid_until=_working_day(rng, mid, 12) + timedelta(days=60),
        currency="MAD", tags=["devise_mad"],
    )
    docs.append(devis_mad)
    # e) Date ambiguë + montant manquant + scan dégradé
    degrade = supplier_doc(
        "soustraitance", _working_day(rng, _month(0), 9),
        _pick_lines(rng, suppliers["soustraitance"][1]["lines"], 2),
        ["date_ambigu", "scan_degrade"], number="AM-0001-SCAN",
        expected_status="SUBMITTED", expected_confidence=0.54,
    )
    degrade.missing_fields += ["due_date", "amount_ht"]
    # f) Remise ligne (10 %) + paiement comptant
    remise = supplier_doc(
        "peinture", _working_day(rng, _month(3), 21),
        [Line("Peinture acrylique mate 10 L", Decimal("4"), "u", Decimal("89.00"), Decimal("20.00"),
              discount_percent=Decimal("10")),
         Line("Petit matériel (pinceaux, bacs)", Decimal("1"), "bt", Decimal("38.00"), Decimal("20.00"))],
        ["remise_ligne", "paiement_comptant"],
        number=f"SO-{_month(3).year % 100:02d}{_month(3).month:02d}-R10",
    )
    remise.due_date = remise.issue_date
    # g) Doublon : même WRAB, numéro différent, 2 jours d'écart
    doublon_base = supplier_doc(
        "quincaillerie", _working_day(rng, _month(-1), 17),
        _pick_lines(rng, suppliers["quincaillerie"][1]["lines"], 2),
        ["doublon"], number=f"QV-{_month(-1).year % 100:02d}{_month(-1).month:02d}-D01",
    )
    doublon = supplier_doc(
        # x2 [7] : « doublon » = même facture remise à la compta 2 jours plus tard
        "quincaillerie", doublon_base.issue_date + timedelta(days=2),
        [Line(l.description, l.quantity, l.unit, l.unit_price, l.vat_rate) for l in doublon_base.lines],
        ["doublon", "doublon_de_" + doublon_base.number],
        number=f"QV-{doublon_base.issue_date.year % 100:02d}{doublon_base.issue_date.month:02d}-D01F",
    )
    doublon.links.append(doublon_base.number)
    # h) Facture sans TVA (auto-entrepreneur, art. 293 B)
    supplier_doc(
        "maintenance", _working_day(rng, _month(-1), 6),
        [Line("Dépannage serveur (forfait)", Decimal("1"), "forfait", Decimal("280.00"), Decimal("0.00"))],
        ["sans_tva"], number=f"TS-{_month(-1).year % 100:02d}{_month(-1).month:02d}-ST",
    )
    # i) Urgence : sous-traitance livrée le lendemain, échéance 7 jours
    urgent = supplier_doc(
        "soustraitance", _working_day(rng, _month(-1), 23),
        _pick_lines(rng, suppliers["soustraitance"][1]["lines"], 1),
        ["urgent"], number=f"AM-{_month(-1).year % 100:02d}{_month(-1).month:02d}-U07",
    )
    urgent.payment_terms = 7
    urgent.due_date = urgent.issue_date + timedelta(days=7)

    # --- 6) Statuts attendus (par DATE DE RÉCEPTION, pas par date d'émission) -
    # Les 2 derniers mois d'activité sont « à traiter » (comptabilité en retard),
    # les précédents sont traités : VERIFIED / REJECTED.
    statuses_by_month: dict[str, list[DemoDoc]] = {}
    for doc in docs:
        statuses_by_month.setdefault(f"{received_date(doc, today):%Y-%m}", []).append(doc)
    month_keys = sorted(statuses_by_month)
    # « Récent » = mois de réception terminant après (aujourd'hui − 62 jours) ≈ 2 mois.
    recent = {
        key for key in month_keys
        if date.fromisoformat(f"{key}-01") + timedelta(days=31) > today - timedelta(days=62)
    }

    for month_key in month_keys:
        bucket = statuses_by_month[month_key]
        rng.shuffle(bucket)
        if month_key in recent:
            # En cours : 25 % reçus, 10 % en traitement, 65 % à vérifier.
            n_pending = max(1, round(len(bucket) * 0.25))
            n_processing = max(1, round(len(bucket) * 0.10))
            for index, doc in enumerate(bucket):
                doc.expected_status = (
                    "PENDING" if index < n_pending
                    else "PROCESSING" if index < n_pending + n_processing
                    else "SUBMITTED"
                )
        else:
            # Historique : 92 % validés, 8 % rejetés (dont les doublons).
            n_rejected = max(1, round(len(bucket) * 0.08))
            for index, doc in enumerate(bucket):
                doc.expected_status = "REJECTED" if index < n_rejected else "VERIFIED"

    # Le doublon est justement le cas typique d'un rejet humain.
    doublon.expected_status = "REJECTED"
    doublon.tags.append("motif_rejet:doublon")

    # --- 7) Date de RÉCEPTION (canal-dépendante) ---------------------------
    for doc in docs:
        doc.received_date = received_date(doc, today)

    # --- 8) Confiance attendue ---------------------------------------------
    for doc in docs:
        if "scan_degrade" in doc.tags:
            doc.expected_confidence = 0.54
        elif "sans_tva" in doc.tags or "avoir" in doc.tags:
            doc.expected_confidence = 0.72
        elif not doc.expected_confidence or doc.expected_confidence == 0.95:
            doc.expected_confidence = round(rng.uniform(0.86, 0.99), 3)

    # Seuls les mois ENTIÈREMENT passés sont « traités » : on ne garde pas les
    # 1-2 documents du mois courant (quelques jours d'activité seulement).
    current_key = f"{today:%Y-%m}"
    completed_keys = [k for k in month_keys if k != current_key]
    if len(completed_keys) >= 2:
        docs = [d for d in docs if f"{d.issue_date:%Y-%m}" in completed_keys]

    docs.sort(key=lambda d: (d.issue_date, d.seq))
    for index, doc in enumerate(docs, start=1):
        doc.seq = index
    return docs


#: Documents du canal File Watcher : environ 1 document fournisseur sur 6
#: (factures ÉcoBois / sous-traitance, bons de livraison) arrive par e-mail ou
#: scanner. Choisi de façon DÉTERMINISTE (opérateur modulo) pour que `full`
#: et `watcher` déposent exactement les mêmes fichiers.
_WATCHER_ELIGIBLE = re.compile(r"^(AM|EB|BL)-")
WATCHER_SHARE = 6


def is_watcher_document(doc: "DemoDoc") -> bool:
    if doc.document_type == "quote":
        return False
    return (
        doc.document_type == "delivery_note"
        or bool(_WATCHER_ELIGIBLE.match(doc.number))
    ) and doc.seq % WATCHER_SHARE == 0


def watcher_documents(docs: list[DemoDoc], count: int) -> list[DemoDoc]:
    """
    Sélectionne les documents du canal File Watcher (e-mails/scanner) :
    sélection déterministe, rejouable à l'identique par `--scenario full`
    et `--scenario watcher`.
    """
    pool = [doc for doc in docs if is_watcher_document(doc)]
    return pool[:count]


def duplicate_document(docs: list[DemoDoc]) -> DemoDoc | None:
    """La facture REJETÉE dont le lien pointe vers son original (cas « doublon »)."""
    return next(
        (doc for doc in docs if "motif_rejet:doublon" in doc.tags),
        next((doc for doc in docs if doc.tags and doc.tags[0] == "doublon" and doc.links), None),
    )


def dataset_summary(docs: list[DemoDoc]) -> dict:
    """Statistiques pour l'écran d'accueil / le manifeste / les tests."""
    from collections import Counter

    by_type = Counter(d.document_type for d in docs)
    by_kind = Counter(d.invoice_kind for d in docs if d.document_type == "invoice")
    by_status = Counter(d.expected_status for d in docs)
    tags = Counter(tag for d in docs for tag in d.tags)
    return {
        "company": COMPANY["name"],
        "total": len(docs),
        "by_type": dict(by_type),
        "by_invoice_kind": dict(by_kind),
        "by_status": dict(by_status),
        "cases": {k: v for k, v in sorted(tags.items()) if not k.startswith("doublon_de_")},
        "activity_by_month": activity_by_month(docs),
    }


def activity_by_month(docs: list[DemoDoc]) -> dict[str, dict[str, str]]:
    """Chiffre d'affaires (factures clients) et achats (fournisseurs) par mois."""
    buckets: dict[str, dict[str, Decimal]] = {}
    for doc in docs:
        if doc.document_type != "invoice":
            continue
        key = f"{doc.issue_date:%Y-%m}"
        bucket = buckets.setdefault(key, {"sales": Decimal("0"), "purchases": Decimal("0")})
        if doc.invoice_kind == "supplier":
            bucket["purchases"] += doc.total_amount
        else:
            bucket["sales"] += doc.total_amount
    return {k: {kk: str(v.quantize(Decimal("0.01"))) for kk, v in vv.items()} for k, vv in sorted(buckets.items())}
