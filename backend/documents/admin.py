"""
Administration Django : pilotage opérationnel + dashboard FSM en lecture.

Les transitions ne sont PAS exposées dans l'admin : elles passent par l'API
(ou le shell) pour conserver une trace d'audit cohérente. L'admin sert à
l'inspection : JSONB, lignes, historique.
"""

from django.contrib import admin
from django.contrib.contenttypes.admin import GenericTabularInline
from django.utils.html import format_html

from .models import (
    DeliveryNote,
    DocumentLineItem,
    DocumentStatusLog,
    Invoice,
    Membership,
    Organization,
    PushSubscription,
    Quote,
)

STATUS_COLORS = {
    "PENDING": "#6c757d",
    "PROCESSING": "#0d6efd",
    "SUBMITTED": "#fd7e14",
    "VERIFIED": "#198754",
    "REJECTED": "#dc3545",
}


class MembershipInline(admin.TabularInline):
    model = Membership
    extra = 1
    autocomplete_fields = ("user",)


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    """Tenants : on y rattache les utilisateurs (un utilisateur = une organisation)."""

    list_display = ("name", "slug", "member_count", "created_at")
    search_fields = ("name", "slug")
    prepopulated_fields = {"slug": ("name",)}
    inlines = [MembershipInline]

    @admin.display(description="Membres")
    def member_count(self, obj):
        return obj.memberships.count()


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ("user", "organization", "created_at")
    list_filter = ("organization",)
    search_fields = ("user__username", "user__email", "organization__name")
    autocomplete_fields = ("user", "organization")


@admin.register(DocumentStatusLog)
class DocumentStatusLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "content_type", "object_id", "old_status",
                    "new_status", "transition_name", "actor_label")
    list_filter = ("new_status", "transition_name", "content_type")
    search_fields = ("object_id", "actor_label")
    readonly_fields = [f.name for f in DocumentStatusLog._meta.fields]

    def has_add_permission(self, request):
        return False  # journal immuable

    def has_change_permission(self, request, obj=None):
        return False


class LineItemInline(GenericTabularInline):
    """Lignes du document, affichées en lecture seule dans la fiche document."""

    model = DocumentLineItem
    extra = 0
    fields = ("position", "description", "quantity", "unit_price", "tax_rate", "total_amount")
    readonly_fields = fields
    can_delete = False

    @admin.display(description="Total HT")
    def total_amount(self, obj):
        return obj.total_amount


class BaseDocumentAdmin(admin.ModelAdmin):
    """Mixin commun aux trois documents."""

    list_display = ("id", "number", "status_badge", "organization", "source", "uploaded_at",
                    "confidence_score", "retry_count", "deleted_at")
    list_filter = ("organization", "status", "source", "extraction_status", "uploaded_at",
                   ("deleted_at", admin.EmptyFieldListFilter))
    list_select_related = ("organization",)
    search_fields = ("number", "uuid")
    readonly_fields = ("uuid", "deleted_at", "deleted_by", "status", "source", "raw_json_data", "extraction_status",
                       "confidence_score", "retry_count", "error_message",
                       "processed_at", "uploaded_at", "updated_at", "uploaded_by",
                       "organization")
    date_hierarchy = "uploaded_at"
    list_per_page = 25
    inlines = [LineItemInline]  # -> generic_inlineformset_factory(model=DocumentLineItem)

    @admin.display(description="Statut")
    def status_badge(self, obj):
        color = STATUS_COLORS.get(obj.status, "#6c757d")
        return format_html(
            '<span style="background:{};color:#fff;padding:2px 8px;border-radius:10px;'
            'font-size:11px">{}</span>', color, obj.status,
        )

    def has_add_permission(self, request):
        # Les documents n'arrivent que par l'API ou le File Watcher.
        return False


@admin.register(Invoice)
class InvoiceAdmin(BaseDocumentAdmin):
    list_display = BaseDocumentAdmin.list_display + ("supplier_name", "total_amount")
    list_filter = BaseDocumentAdmin.list_filter + ("currency",)
    search_fields = ("number", "supplier_name")


@admin.register(Quote)
class QuoteAdmin(BaseDocumentAdmin):
    list_display = BaseDocumentAdmin.list_display + ("client_name", "valid_until")
    search_fields = ("number", "client_name")


@admin.register(DeliveryNote)
class DeliveryNoteAdmin(BaseDocumentAdmin):
    list_display = BaseDocumentAdmin.list_display + ("carrier", "tracking_number")
    search_fields = ("number", "tracking_number", "carrier")


@admin.register(DocumentLineItem)
class DocumentLineItemAdmin(admin.ModelAdmin):
    list_display = ("position", "description", "quantity", "unit_price",
                    "tax_rate", "total_amount", "content_type", "object_id")
    list_filter = ("content_type",)
    search_fields = ("description",)


@admin.register(PushSubscription)
class PushSubscriptionAdmin(admin.ModelAdmin):
    list_display = ("user", "short_endpoint", "user_agent", "created_at")
    search_fields = ("user__username", "endpoint")
    readonly_fields = ("endpoint", "p256dh", "auth", "user_agent", "created_at")

    @admin.display(description="Endpoint")
    def short_endpoint(self, obj):
        return obj.endpoint[:60] + ("…" if len(obj.endpoint) > 60 else "")
