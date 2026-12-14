"""
Modèles métier de Digidoc PME.

Architecture :
    Invoice / Quote / DeliveryNote   (héritent du modèle ABSTRAIT `Document`)
    DocumentLineItem                 (FK générique vers l'un des trois)
    DocumentStatusLog                (audit trail de la machine à états)

Machine à états (django-fsm) — transitions STRICTES :

    ┌─────────┐  process()  ┌────────────┐  submit()  ┌───────────┐  verify()  ┌──────────┐
    │ PENDING │ ──────────▶ │ PROCESSING │ ─────────▶ │ SUBMITTED │ ─────────▶ │ VERIFIED │
    └─────────┘             └─────┬──────┘            └─────┬─────┘            └──────────┘
          ▲                       │                       │
          │                       │  reject()             │  reject()
          ├───── retry Celery ────┘                       ▼
          │                                        ┌──────────┐
          └──────────── reprocess() ─────────────  │ REJECTED │
                        (relance par un opérateur) └──────────┘

Chaque transition : vérifie l'état source (django-fsm), exécute un side-effect
local, puis des signaux (signals.py) alimentent le journal d'audit et les
notifications.
"""

from __future__ import annotations

import os
import uuid
from datetime import timedelta
from decimal import Decimal
from enum import Enum

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey, GenericRelation
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.utils import timezone
from django_fsm import FSMField, transition  # type: ignore[import-untyped]

from .choices import choices_for


# ===========================================================================
# Énumérations (héritent de `str` : sérialisables JSON telles quelles)
# ===========================================================================
class DocumentStatus(str, Enum):
    PENDING = "PENDING"        # reçu, en file d'attente Celery
    PROCESSING = "PROCESSING"  # OCR / VLM en cours dans un worker
    SUBMITTED = "SUBMITTED"    # JSON extrait, en attente de validation humaine
    VERIFIED = "VERIFIED"      # validé par un opérateur (Human-in-the-Loop)
    REJECTED = "REJECTED"      # refusé (décision métier ou échec définitif)

    @property
    def label(self) -> str:
        return _STATUS_LABELS[self.value]

    @classmethod
    def values(cls) -> list[str]:
        return [member.value for member in cls]


_STATUS_LABELS = {
    "PENDING": "En attente",
    "PROCESSING": "Traitement en cours",
    "SUBMITTED": "À vérifier",
    "VERIFIED": "Validé",
    "REJECTED": "Rejeté",
}


class Source(str, Enum):
    """Canal d'ingestion : détermine la file Celery (priorité) utilisée."""

    PWA = "PWA"          # upload mobile/web  -> HIGH_PRIORITY
    WATCHER = "WATCHER"  # répertoire surveillé -> NORMAL_PRIORITY

    @property
    def label(self) -> str:
        return {"PWA": "Application mobile", "WATCHER": "Répertoire surveillé"}[self.value]

    @classmethod
    def values(cls) -> list[str]:
        return [member.value for member in cls]


class ExtractionStatus(str, Enum):
    OK = "OK"
    PARTIAL = "PARTIAL"  # champs manquants ou confiance faible -> vérification humaine
    FAILED = "FAILED"

    @property
    def label(self) -> str:
        return {
            "OK": "Extraction réussie",
            "PARTIAL": "Extraction partielle",
            "FAILED": "Extraction échouée",
        }[self.value]

    @classmethod
    def values(cls) -> list[str]:
        return [member.value for member in cls]


# ===========================================================================
# Utilitaires
# ===========================================================================
def document_upload_path(instance: "Document", filename: str) -> str:
    """
    Stockage : media/documents/AAAA/MM/<uuid>_<nom_sécurisé>.<ext>

    - l'UUID évite toute collision entre deux scanners qui pousseraient
      « scan001.pdf » au même moment ;
    - l'extension est PRÉSERVÉE : le pipeline s'en sert pour choisir le décodeur
      (PDF -> rasterisation, JPEG/PNG -> lecture directe).
    """
    ext = os.path.splitext(filename)[1].lower().lstrip(".") or "bin"
    name = os.path.basename(filename).replace(" ", "_")
    return f"documents/{timezone.now():%Y/%m}/{uuid.uuid4().hex}_{name}"


# ===========================================================================
# Multi-tenant : organisation (PME cliente) et appartenance des utilisateurs
# ===========================================================================
class Organization(models.Model):
    """
    Locataire (« tenant ») : une PME cliente de la plateforme.

    Chaque document appartient à exactement une organisation ; l'API ne montre
    à un utilisateur QUE les documents de son organisation (voir
    `documents.tenancy`). Les canaux sans utilisateur (File Watcher, jeux de
    démo) écrivent dans l'organisation par défaut (`DEFAULT_ORGANIZATION_SLUG`).
    """

    name = models.CharField(max_length=150, verbose_name="Nom")
    slug = models.SlugField(max_length=60, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Organisation"
        verbose_name_plural = "Organisations"
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name

    @classmethod
    def get_default(cls) -> "Organization":
        """Organisation des canaux sans utilisateur (créée à la volée si absente)."""
        slug = settings.DEFAULT_ORGANIZATION_SLUG
        org, _ = cls.objects.get_or_create(
            slug=slug, defaults={"name": settings.DEFAULT_ORGANIZATION_NAME}
        )
        return org


class Membership(models.Model):
    """
    Rattachement d'un utilisateur à SON organisation (un seul tenant par
    utilisateur : suffisant pour une PME, et sans ambiguïté côté API).
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="membership",
        verbose_name="Utilisateur",
    )
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="memberships",
        verbose_name="Organisation",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Appartenance"
        verbose_name_plural = "Appartenances"

    def __str__(self) -> str:
        return f"{self.user} → {self.organization}"


class PushSubscription(models.Model):
    """
    Abonnement Web Push d'un navigateur (un utilisateur peut en avoir plusieurs :
    téléphone, poste de bureau…). Alimenté par `POST /api/push/subscriptions/`,
    consommé par `documents.notifications`. Un endpoint expiré (HTTP 404/410
    du service de push) est supprimé automatiquement.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="push_subscriptions",
        verbose_name="Utilisateur",
    )
    endpoint = models.URLField(max_length=1000, unique=True)
    p256dh = models.CharField(max_length=255)
    auth = models.CharField(max_length=255)
    user_agent = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Abonnement push"
        verbose_name_plural = "Abonnements push"

    def __str__(self) -> str:
        return f"{self.user} · {self.endpoint[:40]}…"


# ===========================================================================
# Document (modèle ABSTRAIT)
# ===========================================================================
class DocumentQuerySet(models.QuerySet):
    """`alive()` = hors corbeille (comportement par défaut de l'API)."""

    def alive(self):
        return self.filter(deleted_at__isnull=True)

    def trashed(self):
        return self.filter(deleted_at__isnull=False)


class Document(models.Model):
    """
    Coquille commune portée par chaque type de document.

    Un modèle abstrait ne crée pas de table : Invoice, Quote et DeliveryNote
    ont chacun leurs colonnes. Cela permet à la FSM, aux uploads et aux
    timestamps d'être écrits UNE seule fois.
    """

    objects = DocumentQuerySet.as_manager()

    # Identifiant GLOBAL : unique sur les trois tables (les `id` ne le sont
    # pas). C'est la clé publique d'un document dans l'API et l'UI.
    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False,
                            verbose_name="Identifiant global")

    # FK générique inverse : `invoice.lines.all()` retourne ses DocumentLineItem.
    # (Ce manager sert aussi à `prefetch_related("lines")` dans la liste API.)
    # (Ce manager sert aussi à `prefetch_related("lines")` dans la liste API.)
    lines = GenericRelation(
        "documents.DocumentLineItem",
        content_type_field="content_type",
        object_id_field="object_id",
        related_query_name="document",
    )

    # --- Identité & fichier ----------------------------------------------
    original_file = models.FileField(
        upload_to=document_upload_path,
        max_length=255,
        verbose_name="Fichier original",
        help_text="Image (JPEG/PNG) ou PDF, tel que reçu via la PWA ou le watcher.",
    )
    source = models.CharField(
        max_length=20,
        choices=choices_for(Source),
        default=Source.PWA.value,
        db_index=True,
        verbose_name="Canal d'ingestion",
    )
    # Tenant propriétaire : TOUTES les requêtes API filtrent sur ce champ.
    organization = models.ForeignKey(
        Organization,
        on_delete=models.PROTECT,
        related_name="+",
        verbose_name="Organisation",
    )
    uploaded_at = models.DateTimeField(auto_now_add=True, db_index=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="Téléversé par",
    )

    # --- Machine à états ---------------------------------------------------
    # protected=True : `doc.status = "VERIFIED"` lève AttributeError.
    # Seul `doc.verify(); doc.save()` peut faire avancer l'état.
    status = FSMField(
        max_length=20,
        choices=choices_for(DocumentStatus),
        default=DocumentStatus.PENDING.value,
        protected=True,
        db_index=True,
        verbose_name="Statut",
    )

    # --- Résultats de l'IA -------------------------------------------------
    # JSONField -> colonne JSONB sous PostgreSQL (requêtes/index GIN possibles).
    raw_json_data = models.JSONField(
        null=True,
        blank=True,
        default=dict,
        verbose_name="Données brutes IA (JSONB)",
        help_text="JSON structuré retourné par le pipeline OCR + Qwen 2.5-VL.",
    )
    extraction_status = models.CharField(
        max_length=10,
        choices=choices_for(ExtractionStatus),
        blank=True,
        default="",
        verbose_name="Qualité d'extraction",
    )
    confidence_score = models.FloatField(
        null=True, blank=True, verbose_name="Score de confiance (0 → 1)"
    )

    # --- Robustesse & audit ------------------------------------------------
    retry_count = models.PositiveSmallIntegerField(default=0, verbose_name="Tentatives")
    error_message = models.TextField(blank=True, default="")
    processed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    # --- Corbeille (suppression douce, purge définitive différée) ---------
    deleted_at = models.DateTimeField(null=True, blank=True, db_index=True,
                                      verbose_name="Mis à la corbeille le")
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="Mis à la corbeille par",
    )

    class Meta:
        abstract = True
        ordering = ["-uploaded_at"]
        indexes = [
            models.Index(fields=["status", "-uploaded_at"], name="%(class)s_status_date_idx"),
        ]

    # ------------------------------------------------------------------
    # Transitions FSM
    # ------------------------------------------------------------------
    # `source` accepte une liste : on déclare une transition par état source.
    # (Cela évite les wildcards "*", plus difficiles à relire et à auditer.)
    @transition(field=status, source=[DocumentStatus.PENDING.value],
                target=DocumentStatus.PROCESSING.value)
    def process(self):
        """PENDING -> PROCESSING.

        Side-effect : purge des informations d'erreur d'une tentative précédente
        et horodatage du début de traitement.
        """
        self.error_message = ""
        self.processed_at = timezone.now()

    @transition(
        field=status,
        source=DocumentStatus.PROCESSING.value,
        target=DocumentStatus.SUBMITTED.value,
    )
    def submit(self):
        """PROCESSING -> SUBMITTED.

        Side-effect : horodatage de fin de pipeline IA (durée observée).
        """
        self.processed_at = timezone.now()

    @transition(
        field=status,
        source=DocumentStatus.SUBMITTED.value,
        target=DocumentStatus.VERIFIED.value,
    )
    def verify(self):
        """SUBMITTED -> VERIFIED (validation humaine).

        Side-effect : `mark_verified()` — surchargée par chaque sous-classe pour
        figer certains champs métier (échéance, date de livraison…).
        """
        self.mark_verified()

    @transition(
        field=status,
        source=[DocumentStatus.SUBMITTED.value, DocumentStatus.PROCESSING.value],
        target=DocumentStatus.REJECTED.value,
    )
    def reject(self):
        """SUBMITTED ou PROCESSING -> REJECTED.

        Side-effect : `mark_rejected()` — surchargée par les sous-classes.
        """
        self.mark_rejected()

    @transition(
        field=status,
        source=DocumentStatus.REJECTED.value,
        target=DocumentStatus.PENDING.value,
    )
    def reprocess(self):
        """REJECTED -> PENDING (relance du pipeline par un opérateur).

        Side-effect : remise à zéro du compteur de tentatives et de l'erreur ;
        l'appelant ré-enfile la tâche APRÈS le commit (`services.enqueue_document`).
        Les données extraites précédemment seront écrasées par le nouveau passage.
        """
        self.error_message = ""
        self.retry_count = 0

    # --- Hooks surchargeables ---------------------------------------------
    def mark_verified(self) -> None:
        """Appelé par `verify()` ; no-op par défaut."""

    def mark_rejected(self) -> None:
        """Appelé par `reject()` ; no-op par défaut."""

    #: Nom public d'action (API/UI) -> nom de la méthode de transition FSM.
    #: Les deux coïncident ici, mais ce dictionnaire permet de renommer une
    #: action métier (ex. "validate" -> "verify") sans casser des clients.
    TRANSITIONS = {"verify": "verify", "reject": "reject", "reprocess": "reprocess"}

    #: Champs métier modifiables par un opérateur avant validation (HITL).
    EDITABLE_FIELDS: tuple[str, ...] = ()

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None

    @property
    def is_editable(self) -> bool:
        """Correction manuelle autorisée : uniquement en attente de vérification."""
        return self.status == DocumentStatus.SUBMITTED.value and not self.is_deleted

    # --- Helpers exposés à l'API -------------------------------------------
    @property
    def document_type(self) -> str:
        """Type métier déduit du modèle concret (`invoice`, `quote`, `deliverynote`)."""
        return self._meta.model_name

    @property
    def document_type_label(self) -> str:
        return {
            "invoice": "Facture",
            "quote": "Devis",
            "deliverynote": "Bon de livraison",
        }.get(self.document_type, "Document")

    def reload(self) -> "Document":
        """
        Recharge l'instance depuis la base et renvoie la MÊME référence (utile
        dans les vues : le queryset prefetché reste valide).

        Pourquoi ne pas utiliser `refresh_from_db()` ? Avec django-fsm 5 et
        `protected=True`, `refresh_from_db` tente un `setattr(self, "status", …)`
        qui lève AttributeError dès que l'état a changé en base. On vide donc
        les champs FSM chargés avant de recopier les valeurs (opération
        équivalente mais compatible avec le champ protégé).
        """
        for field in self._meta.fields:
            if isinstance(field, FSMField):
                self.__dict__.pop(field.attname, None)
        fresh = type(self).objects.get(pk=self.pk)
        for field in self._meta.concrete_fields:
            if isinstance(field, FSMField):
                continue
            setattr(self, field.attname, getattr(fresh, field.attname))
        # Le champ FSM doit être réinjecté après les autres : il est alors
        # considéré comme "initial" par le descripteur protégé.
        for field in self._meta.fields:
            if isinstance(field, FSMField):
                setattr(self, field.attname, getattr(fresh, field.attname))
        return self

    @classmethod
    def transition_name(cls, action: str) -> str:
        """Nom de la méthode de transition associé à une action publique."""
        return cls.TRANSITIONS.get(action, action)

    def get_available_transitions(self) -> list[str]:
        """Transitions légales tenable depuis l'état courant (consommé par l'UI)."""
        from django_fsm import can_proceed  # import local : évite un cycle models<->fsm

        if self.is_deleted:
            return []  # restaurer d'abord le document
        available = []
        for name in self.TRANSITIONS:
            method = getattr(self, self.transition_name(name), None)
            if method is not None and can_proceed(method):
                available.append(name)
        return available

    def __str__(self) -> str:
        return f"{self.document_type_label} #{self.pk} [{self.status}]"


# ===========================================================================
# Sous-types concrets
# ===========================================================================
class Invoice(Document):
    """Facture fournisseur ou client."""

    number = models.CharField(max_length=64, db_index=True, verbose_name="Numéro")
    supplier_name = models.CharField(max_length=255, blank=True, verbose_name="Fournisseur")
    amount_ht = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True, verbose_name="Montant HT"
    )
    tax_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True, verbose_name="TVA"
    )
    total_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True, verbose_name="Total TTC"
    )
    currency = models.CharField(max_length=3, default="EUR", verbose_name="Devise")
    issue_date = models.DateField(null=True, blank=True, verbose_name="Date d'émission")
    due_date = models.DateField(null=True, blank=True, verbose_name="Date d'échéance")

    EDITABLE_FIELDS = ("number", "supplier_name", "amount_ht", "tax_amount",
                       "total_amount", "currency", "issue_date", "due_date")

    class Meta(Document.Meta):
        verbose_name = "Facture"
        verbose_name_plural = "Factures"

    def mark_verified(self) -> None:
        # Si l'IA n'a pas lu l'échéance, on la déduit (30 jours) : le suivi de
        # trésorerie peut alors fonctionner dès la validation.
        if self.issue_date and not self.due_date:
            self.due_date = self.issue_date + timedelta(days=30)


class Quote(Document):
    """Devis commercial."""

    number = models.CharField(max_length=64, db_index=True, verbose_name="Numéro")
    client_name = models.CharField(max_length=255, blank=True, verbose_name="Client")
    total_amount = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True, verbose_name="Montant TTC"
    )
    currency = models.CharField(max_length=3, default="EUR", verbose_name="Devise")
    valid_until = models.DateField(null=True, blank=True, verbose_name="Valide jusqu'au")

    EDITABLE_FIELDS = ("number", "client_name", "total_amount", "currency", "valid_until")

    class Meta(Document.Meta):
        verbose_name = "Devis"
        verbose_name_plural = "Devis"

    @property
    def is_expired(self) -> bool:
        return bool(self.valid_until and self.valid_until < timezone.localdate())

    def mark_verified(self) -> None:
        # Un devis validé aujourd'hui ne peut plus être « expiré ».
        if self.valid_until and self.valid_until < timezone.localdate():
            self.valid_until = timezone.localdate()


class DeliveryNote(Document):
    """Bon de livraison / bon de transport."""

    number = models.CharField(max_length=64, db_index=True, verbose_name="Numéro")
    tracking_number = models.CharField(
        max_length=128, blank=True, db_index=True, verbose_name="Numéro de suivi"
    )
    carrier = models.CharField(max_length=128, blank=True, verbose_name="Transporteur")
    delivered_at = models.DateTimeField(null=True, blank=True, verbose_name="Livré le")

    EDITABLE_FIELDS = ("number", "tracking_number", "carrier", "delivered_at")

    class Meta(Document.Meta):
        verbose_name = "Bon de livraison"
        verbose_name_plural = "Bons de livraison"

    def mark_verified(self) -> None:
        # La validation humaine vaut confirmation de réception.
        if not self.delivered_at:
            self.delivered_at = timezone.now()


# ===========================================================================
# Lignes de document (relation polymorphique via contenttypes)
# ===========================================================================
class DocumentLineItem(models.Model):
    """
    Ligne d'un document : Invoice, Quote OU DeliveryNote.

    FK génériques : (`content_type`, `object_id`). Côté Document, la propriété
    `lines` (GenericRelation) donne `doc.lines.all()`.
    """

    content_type = models.ForeignKey(
        ContentType, on_delete=models.CASCADE, verbose_name="Type de document"
    )
    object_id = models.PositiveIntegerField(verbose_name="ID du document")
    # `line.document` -> instance réelle (Invoice / Quote / DeliveryNote).
    # GenericForeignKey ne crée AUCUNE colonne : rien de nouveau en base.
    document = GenericForeignKey("content_type", "object_id")

    position = models.PositiveSmallIntegerField(default=0, verbose_name="Ordre")
    description = models.CharField(max_length=500, verbose_name="Désignation")
    quantity = models.DecimalField(
        max_digits=10, decimal_places=3, default=Decimal("1"), verbose_name="Quantité"
    )
    unit_price = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True, verbose_name="Prix unitaire HT"
    )
    tax_rate = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("20.00"), verbose_name="Taux TVA (%)"
    )

    class Meta:
        ordering = ["position", "id"]
        indexes = [
            models.Index(fields=["content_type", "object_id"], name="lineitem_doctype_id_idx"),
        ]
        verbose_name = "Ligne de document"
        verbose_name_plural = "Lignes de document"

    @property
    def total_amount(self) -> Decimal | None:
        """Montant HT de la ligne (None si le prix unitaire est inconnu)."""
        if self.unit_price is None:
            return None
        return (self.quantity * self.unit_price).quantize(Decimal("0.01"))

    def __str__(self) -> str:
        return f"{self.description} × {self.quantity}"


# ===========================================================================
# Journal d'audit de la FSM
# ===========================================================================
class DocumentStatusLog(models.Model):
    """
    Trace immuable de chaque transition : qui, quand, et de quel état vers quel
    état. Alimenté par le signal `django-fsm.signals.post_transition`.
    """

    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.PositiveIntegerField()
    old_status = models.CharField(max_length=20, blank=True)
    new_status = models.CharField(max_length=20)
    transition_name = models.CharField(max_length=50, blank=True)
    actor_label = models.CharField(max_length=120, blank=True)
    message = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(
                fields=["content_type", "object_id", "-created_at"],
                name="statuslog_doctype_idx",
            ),
        ]
        verbose_name = "Historique de statut"
        verbose_name_plural = "Historiques de statut"

    def __str__(self) -> str:
        return f"{self.old_status or '∅'} → {self.new_status} @ {self.created_at:%Y-%m-%d %H:%M}"


# ===========================================================================
# Mémoire du File Watcher
# ===========================================================================
class WatcherRecord(models.Model):
    """
    Trace des fichiers déjà ingérés par `manage.py watch_inbox`.

    Dédoublonnage par hash SHA-256 : re-copier le même scan (même sous un autre
    nom) ne crée pas de doublon, et un redémarrage du watcher ne réimporte pas
    tout le répertoire.
    """

    sha256 = models.CharField(max_length=64, unique=True)
    filename = models.CharField(max_length=255)
    imported_at = models.DateTimeField(auto_now_add=True)
    document_type = models.CharField(max_length=20)
    document_pk = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        verbose_name = "Fichier importé par le watcher"
        verbose_name_plural = "Fichiers importés par le watcher"

    def __str__(self) -> str:
        return f"{self.filename} ({self.imported_at:%Y-%m-%d %H:%M})"


# ===========================================================================
# Jeu de données fictif de démonstration
# ===========================================================================
class DemoDataset(models.Model):
    """
    Trace de la dernière génération du jeu de données fictif PME
    (`manage.py demo_company`).

    Sert à rendre l'opération IDEMPOTENTE : relancer `demo_company` remplace
    les documents de démonstration sans toucher aux documents réels, et sans
    créer de doublons. Le `seed`/version invalide le jeu précédent.
    """

    company_name = models.CharField(max_length=120)
    seed = models.CharField(max_length=32)
    scenario = models.CharField(max_length=20, default="full")
    reference_date = models.DateField()
    document_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Jeu de démonstration"
        verbose_name_plural = "Jeux de démonstration"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.company_name} ({self.seed}, {self.document_count} docs)"
