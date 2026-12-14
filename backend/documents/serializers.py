"""
Serializers DRF.

Principes :
- un serializer "base" commun à la liste (léger) et un serializer "détail"
  (avec lignes + JSON IA) ;
- l'upload est validé (type MIME, extension, taille) AVANT d'écrire quoi que
  ce soit sur disque ;
- le type de document (`document_type`) est nécessaire à l'upload : on ne peut
  pas créer une instance d'un modèle abstrait.
"""

from decimal import Decimal

from rest_framework import serializers

from .models import (
    DeliveryNote,
    Document,
    DocumentLineItem,
    DocumentStatus,
    DocumentStatusLog,
    Invoice,
    Quote,
    Source,
)

#: Taille maximale d'un fichier (doit rester ≤ FILE_UPLOAD_MAX_MEMORY_SIZE).
MAX_UPLOAD_SIZE = 20 * 1024 * 1024  # 20 Mo

ALLOWED_CONTENT_TYPES = {
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/heic",
    "image/heif",
    "application/pdf",
}
ALLOWED_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".pdf")

#: Clé `document_type` -> classe de modèle concret.
DOCUMENT_TYPE_MODELS: dict[str, type[Document]] = {
    "invoice": Invoice,
    "quote": Quote,
    "delivery_note": DeliveryNote,
}


# ---------------------------------------------------------------------------
# Lignes
# ---------------------------------------------------------------------------
class DocumentLineItemSerializer(serializers.ModelSerializer):
    total_amount = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)

    class Meta:
        model = DocumentLineItem
        fields = (
            "id", "position", "description", "quantity",
            "unit_price", "tax_rate", "total_amount",
        )


# ---------------------------------------------------------------------------
# Champs métier par sous-type
# ---------------------------------------------------------------------------
class InvoiceFieldsSerializer(serializers.ModelSerializer):
    class Meta:
        model = Invoice
        fields = (
            "number", "supplier_name", "amount_ht", "tax_amount",
            "total_amount", "currency", "issue_date", "due_date",
        )


class QuoteFieldsSerializer(serializers.ModelSerializer):
    is_expired = serializers.BooleanField(read_only=True)

    class Meta:
        model = Quote
        fields = ("number", "client_name", "total_amount", "currency",
                  "valid_until", "is_expired")


class DeliveryNoteFieldsSerializer(serializers.ModelSerializer):
    class Meta:
        model = DeliveryNote
        fields = ("number", "tracking_number", "carrier", "delivered_at")


_FIELDS_SERIALIZERS = {
    "invoice": InvoiceFieldsSerializer,
    "quote": QuoteFieldsSerializer,
    "deliverynote": DeliveryNoteFieldsSerializer,
}


# ---------------------------------------------------------------------------
# Document : liste
# ---------------------------------------------------------------------------
class DocumentListSerializer(serializers.ModelSerializer):
    """
    Représentation compacte utilisée par `GET /api/documents/`.

    Les champs métier (numéro, fournisseur, montant…) sont DYNAMIQUES : ils
    dépendent du modèle concret. `get_metadata()` renvoie un dict aplati que le
    frontend affiche dans la colonne « Objet ».
    """

    status_label = serializers.SerializerMethodField()
    document_type_label = serializers.SerializerMethodField()
    source_label = serializers.SerializerMethodField()
    file_url = serializers.SerializerMethodField()
    metadata = serializers.SerializerMethodField()

    class Meta:
        model = Invoice  # n'importe quel sous-type : mêmes champs communs
        fields = (
            "id", "uuid", "document_type", "document_type_label", "status", "status_label",
            "source", "source_label", "uploaded_at", "processed_at",
            "extraction_status", "confidence_score", "retry_count", "error_message",
            "file_url", "metadata", "deleted_at", "is_deleted",
        )

    def get_status_label(self, obj) -> str:
        return DocumentStatus(obj.status).label

    def get_document_type_label(self, obj) -> str:
        return obj.document_type_label

    def get_source_label(self, obj) -> str:
        return Source(obj.source).label

    def get_file_url(self, obj) -> str | None:
        if not obj.original_file:
            return None
        request = self.context.get("request")
        url = obj.original_file.url
        return request.build_absolute_uri(url) if request else url

    def get_metadata(self, obj) -> dict:
        """Champs métier du sous-type, aplatis (le frontend ne connaît pas les modèles)."""
        common = {}

        # Les sous-types partagent la quasi totalité de leurs champs métier ;
        # on ne garde que ceux utiles à la liste.
        if isinstance(obj, Invoice):
            common = {
                "number": obj.number,
                "title": obj.supplier_name or obj.number,
                "counterparty_label": "Fournisseur",
                "counterparty": obj.supplier_name,
                "amount": obj.total_amount,
                "currency": obj.currency,
            }
        elif isinstance(obj, Quote):
            common = {
                "number": obj.number,
                "title": obj.client_name or obj.number,
                "counterparty_label": "Client",
                "counterparty": obj.client_name,
                "amount": obj.total_amount,
                "currency": obj.currency,
                "valid_until": obj.valid_until,
            }
        elif isinstance(obj, DeliveryNote):
            common = {
                "number": obj.number,
                "title": obj.number,
                "counterparty_label": "Transporteur",
                "counterparty": obj.carrier,
                "tracking_number": obj.tracking_number,
            }
        # Les Decimal ne sont pas sérialisables en JSON : on les convertit.
        return {
            key: (str(value) if isinstance(value, Decimal) else value)
            for key, value in common.items()
        }


# ---------------------------------------------------------------------------
# Document : détail
# ---------------------------------------------------------------------------
class DocumentDetailSerializer(DocumentListSerializer):
    lines = DocumentLineItemSerializer(many=True, read_only=True)
    available_transitions = serializers.SerializerMethodField()
    history = serializers.SerializerMethodField()
    document_fields = serializers.SerializerMethodField()

    is_editable = serializers.BooleanField(read_only=True)
    editable_fields = serializers.SerializerMethodField()

    class Meta(DocumentListSerializer.Meta):
        fields = DocumentListSerializer.Meta.fields + (
            "raw_json_data", "lines", "available_transitions", "history",
            "document_fields", "uploaded_at", "updated_at",
            "is_editable", "editable_fields",
        )

    def get_editable_fields(self, obj) -> list[str]:
        return list(obj.EDITABLE_FIELDS)

    def get_available_transitions(self, obj) -> list[str]:
        return obj.get_available_transitions()

    def get_document_fields(self, obj) -> dict:
        serializer_cls = _FIELDS_SERIALIZERS.get(obj.document_type)
        if not serializer_cls:
            return {}
        return serializer_cls(obj, context=self.context).data

    def get_history(self, obj) -> list[dict]:
        from django.contrib.contenttypes.models import ContentType

        # `logs` est préchargé par la vue via `to_attr` (voir views.py).
        logs = getattr(obj, "_prefetched_history", None)
        if logs is None:
            logs = DocumentStatusLog.objects.filter(
                content_type=ContentType.objects.get_for_model(type(obj)),
                object_id=obj.pk,
            )[:50]
        return [
            {
                "id": log.id,
                "old_status": log.old_status,
                "new_status": log.new_status,
                "transition": log.transition_name,
                "actor": log.actor_label,
                "message": log.message,
                "created_at": log.created_at,
            }
            for log in logs
        ]


# ---------------------------------------------------------------------------
# Correction humaine (PATCH)
# ---------------------------------------------------------------------------
class LineInputSerializer(serializers.Serializer):
    """Ligne saisie par l'opérateur (remplace l'ensemble des lignes extraites)."""

    description = serializers.CharField(max_length=500)
    quantity = serializers.DecimalField(max_digits=10, decimal_places=3,
                                        min_value=Decimal("0"), default=Decimal("1"))
    unit_price = serializers.DecimalField(max_digits=12, decimal_places=2,
                                          allow_null=True, required=False, default=None)
    tax_rate = serializers.DecimalField(max_digits=5, decimal_places=2,
                                        min_value=Decimal("0"), max_value=Decimal("100"),
                                        default=Decimal("20.00"))


def correction_fields_serializer(model):
    """ModelSerializer partiel limité aux `EDITABLE_FIELDS` du sous-type."""
    meta = type("Meta", (), {"model": model, "fields": model.EDITABLE_FIELDS,
                             "extra_kwargs": {"number": {"allow_blank": False}}})
    return type(f"{model.__name__}CorrectionSerializer",
                (serializers.ModelSerializer,), {"Meta": meta})


class DocumentCorrectionSerializer(serializers.Serializer):
    """
    Entrée de `PATCH /api/documents/<uuid>/` :

        { "fields": { "number": "FA-12", "total_amount": "120.00", ... },
          "lines":  [ { "description": ..., "quantity": ..., ... } ] }   (optionnel)

    Les clés inconnues de `fields` sont refusées (et non ignorées) : une faute
    de frappe côté client ne doit pas passer pour une correction enregistrée.
    """

    fields = serializers.DictField(required=False, default=dict)
    lines = LineInputSerializer(many=True, required=False, allow_null=True, default=None)

    def validate(self, attrs):
        doc = self.context["document"]
        unknown = sorted(set(attrs["fields"]) - set(doc.EDITABLE_FIELDS))
        if unknown:
            raise serializers.ValidationError(
                {"fields": f"Champs non modifiables : {', '.join(unknown)}."})
        inner = correction_fields_serializer(type(doc))(doc, data=attrs["fields"], partial=True)
        if not inner.is_valid():
            raise serializers.ValidationError({"fields": inner.errors})
        attrs["fields"] = inner.validated_data
        if not attrs["fields"] and attrs.get("lines") is None:
            raise serializers.ValidationError("Aucune correction fournie.")
        return attrs


# ---------------------------------------------------------------------------
# Upload
# ---------------------------------------------------------------------------
class DocumentUploadSerializer(serializers.Serializer):
    """
    Entrée de `POST /api/documents/upload/` (multipart/form-data) :

        file          : Image ou PDF (requis)
        source        : "PWA" (défaut) ou "WATCHER"
        document_type : "invoice" (défaut) | "quote" | "delivery_note"

    La validation porte sur le contenu réel (magic bytes) et non uniquement
    sur le nom de fichier, qu'un client malveillant peut falsifier.
    """

    file = serializers.FileField()
    source = serializers.ChoiceField(choices=Source.values(), default=Source.PWA.value)
    document_type = serializers.ChoiceField(
        choices=list(DOCUMENT_TYPE_MODELS), default="invoice"
    )

    MAGIC_PREFIXES = {
        b"\xff\xd8\xff": "image/jpeg",
        b"\x89PNG\r\n\x1a\n": "image/png",
        b"%PDF-": "application/pdf",
    }

    def validate_file(self, value):
        if value.size > MAX_UPLOAD_SIZE:
            raise serializers.ValidationError(
                f"Fichier trop volumineux ({value.size / 1e6:.1f} Mo). "
                f"Maximum : {MAX_UPLOAD_SIZE / 1e6:.0f} Mo."
            )
        name = value.name.lower()
        if not name.endswith(ALLOWED_EXTENSIONS):
            raise serializers.ValidationError(
                f"Extension non supportée. Autorisées : {', '.join(ALLOWED_EXTENSIONS)}."
            )
        content_type = getattr(value, "content_type", "") or ""
        if content_type and content_type not in ALLOWED_CONTENT_TYPES:
            raise serializers.ValidationError(
                f"Type MIME non supporté : {content_type}."
            )
        # Vérification du "magic number" : on lit les premiers octets puis on
        # remet le curseur au début pour que le stockage écrive tout le fichier.
        head = value.read(8)
        value.seek(0)
        if not any(head.startswith(prefix) for prefix in self.MAGIC_PREFIXES):
            # HEIC/WebP ont des signatures alternatives : on tolère si l'extension
            # correspond, et le pipeline renverra une erreur d'extraction sinon.
            if not name.endswith((".webp", ".heic", ".heif")):
                raise serializers.ValidationError(
                    "Contenu binaire non reconnu (attendu : JPEG, PNG ou PDF)."
                )
        return value

    def validate_source(self, value):
        # Garde-fou : la source WATCHER ne doit pas être utilisable depuis un
        # navigateur (seul le watcher serveur doit pouvoir la revendiquer).
        # En MVP on l'accepte pour faciliter les tests manuels ; à durcir en prod.
        return value
