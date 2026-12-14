"""
Vues API (Django REST Framework).

    POST   /api/documents/upload/          upload PWA / watcher -> file Celery
    GET    /api/documents/                 liste paginée + filtres (statut, date, type, recherche)
    GET    /api/documents/stats/           agrégats pour les cartes du dashboard
    GET    /api/documents/<uuid>/          détail (JSON IA, lignes, historique, transitions)
    PATCH  /api/documents/<uuid>/          corrections humaines avant validation
    DELETE /api/documents/<uuid>/          mise à la corbeille
    POST   /api/documents/<uuid>/transition/   verify / reject / reprocess
    POST   /api/documents/<uuid>/restore/  sortie de corbeille
           (mêmes routes sous /api/documents/<type>/<id>/ pour compatibilité)
    GET    /api/events/                    flux temps réel (Server-Sent Events)
    GET    /api/push/config/ · POST|DELETE /api/push/subscriptions/   Web Push
    GET    /api/documents/choices/         métadonnées (statuts, types, sources) pour l'UI
    GET    /api/me/                        utilisateur connecté + organisation

Multi-tenant : chaque vue restreint ses querysets à l'organisation de
l'utilisateur (`tenancy.organization_for`). Un document d'une autre
organisation répond 404, comme s'il n'existait pas.
"""

from __future__ import annotations

import logging
from datetime import date

from django.db import transaction
from django.http import Http404 as _Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django_fsm import TransitionNotAllowed  # type: ignore[import-untyped]
from django.contrib.contenttypes.models import ContentType
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.renderers import BaseRenderer, JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import (
    DeliveryNote,
    DocumentStatus,
    DocumentStatusLog,
    ExtractionStatus,
    Invoice,
    PushSubscription,
    Quote,
    Source,
)
from .serializers import (
    DOCUMENT_TYPE_MODELS,
    DocumentCorrectionSerializer,
    DocumentDetailSerializer,
    DocumentListSerializer,
    DocumentUploadSerializer,
)
from .tenancy import organization_for
from .services import (
    apply_corrections,
    build_dashboard_stats,
    create_document_from_upload,
    enqueue_document,
    queue_for,
    reprocess,
    restore_document,
    trash_document,
)

logger = logging.getLogger("documents.api")

#: Chemin d'URL -> modèle concret.
TYPE_BY_SLUG = {
    "invoice": Invoice,
    "quote": Quote,
    "delivery-note": DeliveryNote,
}
MODEL_BY_TYPE = {model._meta.model_name: model for model in TYPE_BY_SLUG.values()}


# ===========================================================================
# Version (menu « À propos »)
# ===========================================================================
class VersionView(APIView):
    """
    GET /api/version/ — informations de version partagées par l'UI, la PWA et
    le back-office. Aucun contrôle d'accès : données strictement publiques.
    """

    authentication_classes = []
    permission_classes = []

    def get(self, request):
        from .version import version_info

        return Response(version_info())


# ===========================================================================
# Utilisateur courant (en-tête de la PWA)
# ===========================================================================
class MeView(APIView):
    """GET /api/me/ — identité et organisation de l'utilisateur connecté."""

    def get(self, request):
        organization = organization_for(request)
        user = request.user
        full_name = user.get_full_name().strip()
        return Response(
            {
                "username": user.get_username(),
                "full_name": full_name,
                "email": user.email,
                "is_staff": user.is_staff,
                "organization": {"slug": organization.slug, "name": organization.name},
            }
        )


# ===========================================================================
# Upload
# ===========================================================================
class DocumentUploadView(APIView):
    """
    POST /api/documents/upload/  (multipart/form-data)

        file          : JPEG / PNG / WebP / HEIC / PDF (≤ 20 Mo)   (requis)
        source        : "PWA" (défaut) | "WATCHER"
        document_type : "invoice" (défaut) | "quote" | "delivery_note"

    Réponse 201 :
        { "document": {...}, "task_id": "...", "queue": "HIGH_PRIORITY" }

    La tâche n'est envoyée qu'APRÈS le commit de la transaction : un worker ne
    peut jamais lire un document encore invisible pour les autres connexions.
    """

    parser_classes = [MultiPartParser, FormParser, JSONParser]
    serializer_class = DocumentUploadSerializer
    # NB : une fois l'upload enfilé, suivre l'avancement via
    # /api/documents/<type>/<id>/ (le `task_id` Celery est renvoyé aussi).

    def post(self, request):
        serializer = DocumentUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        organization = organization_for(request)

        # 1) Persistance dans une transaction : le document est créé atomiquement.
        with transaction.atomic():
            doc = create_document_from_upload(
                uploaded_file=data["file"],
                source=data["source"],
                document_type=data["document_type"],
                uploaded_by=request.user,
                organization=organization,
            )
        doc_type, doc_pk = doc.document_type, doc.pk
        queue = queue_for(doc.source)

        # 2) Envoi Celery APRÈS le commit. `transaction.on_commit` ne s'exécute
        #    qu'une fois la transaction validée : un worker ne peut pas lire un
        #    document encore invisible pour les autres connexions.
        task_id_holder: dict[str, str] = {}

        def _enqueue() -> None:
            task_id_holder["task_id"] = enqueue_document(
                doc_pk, source=doc.source, document_type=doc_type
            )

        transaction.on_commit(_enqueue)
        task_id = task_id_holder.get("task_id", "")

        logger.info(
            "Upload reçu : %s#%s source=%s file=%s taille=%so",
            doc.document_type, doc.pk, doc.source, doc.original_file.name,
            data["file"].size,
        )

        response_data = DocumentDetailSerializer(doc, context={"request": request}).data
        return Response(
            {"document": response_data, "task_id": task_id, "queue": queue},
            status=status.HTTP_201_CREATED,
        )


# ===========================================================================
# Liste + filtres
# ===========================================================================
class DocumentViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """
    GET /api/documents/

    Paramètres de requête :
        status        : PENDING, PROCESSING, SUBMITTED, VERIFIED, REJECTED (ou
                        liste séparée par des virgules)
        type          : invoice | quote | delivery_note
        source        : PWA | WATCHER
        date_from     : AAAA-MM-JJ (sur `uploaded_at`, incluse)
        date_to       : AAAA-MM-JJ (sur `uploaded_at`, incluse)
        search        : numéro, fournisseur / client / transporteur, nom de fichier
        trash         : 1 = uniquement la corbeille (défaut : hors corbeille)
        ordering      : -uploaded_at (défaut) | uploaded_at
        page, page_size

    Le tri et le filtrage s'appliquent AVANT la fusion des trois tables :
    chaque table est paginée séparément puis fusionnée en mémoire. C'est
    volontaire et sans coût à l'échelle MVP (filtre + slice SQL par table).
    """

    serializer_class = DocumentListSerializer
    http_method_names = ["get", "post", "head", "options"]

    # ------------------------------------------------------------------
    # Requêtes sur les 3 tables
    # ------------------------------------------------------------------
    ALLOWED_TYPES = ("invoice", "quote", "delivery_note")

    def _filtered_querysets(self, request) -> list:
        """
        Construit une queryset par sous-type, chacun filtré puis tronqué en SQL
        (`[:end]`), ce qui évite de charger toute la table en mémoire.
        """
        from django.db.models import Q

        requested_type = request.query_params.get("type", "").strip()
        if requested_type:
            if requested_type not in self.ALLOWED_TYPES:
                raise ValidationError({"type": f"Valeur invalide : {requested_type!r}."})
            types = [requested_type]
        else:
            types = list(self.ALLOWED_TYPES)

        status_param = request.query_params.get("status", "")
        statuses = [s for s in status_param.split(",") if s]
        for value in statuses:
            if value not in DocumentStatus.values():
                raise ValidationError({"status": f"Statut invalide : {value!r}."})

        source = request.query_params.get("source", "").strip()
        if source and source not in Source.values():
            raise ValidationError({"source": f"Source invalide : {source!r}."})

        organization = organization_for(request)
        date_from = self._parse_date(request, "date_from")
        date_to = self._parse_date(request, "date_to")
        search = request.query_params.get("search", "").strip()
        in_trash = request.query_params.get("trash", "") in ("1", "true")

        querysets = []
        for doc_type in types:
            model = DOCUMENT_TYPE_MODELS[doc_type]
            qs = model.objects.filter(organization=organization)
            qs = qs.trashed() if in_trash else qs.alive()
            if statuses:
                qs = qs.filter(status__in=statuses)
            if source:
                qs = qs.filter(source=source)
            if date_from:
                qs = qs.filter(uploaded_at__date__gte=date_from)
            if date_to:
                qs = qs.filter(uploaded_at__date__lte=date_to)
            if search:
                query = Q(number__icontains=search) | Q(original_file__icontains=search)
                if hasattr(model, "supplier_name"):
                    query |= Q(supplier_name__icontains=search)
                if hasattr(model, "client_name"):
                    query |= Q(client_name__icontains=search)
                if hasattr(model, "carrier"):
                    query |= Q(carrier__icontains=search) | Q(
                        tracking_number__icontains=search
                    )
                qs = qs.filter(query)
            querysets.append(qs)
        return querysets

    @staticmethod
    def _parse_date(request, param: str):
        raw = request.query_params.get(param, "").strip()
        if not raw:
            return None
        try:
            return date.fromisoformat(raw[:10])
        except ValueError as exc:
            raise ValidationError({param: "Format attendu : AAAA-MM-JJ."}) from exc

    # ------------------------------------------------------------------
    # GET /api/documents/
    # ------------------------------------------------------------------
    def list(self, request, *args, **kwargs):
        querysets = self._filtered_querysets(request)

        # Tri : nom de champ restreint (liste blanche) pour éviter tout injection.
        ordering = request.query_params.get("ordering", "-uploaded_at")
        reverse = ordering.startswith("-")
        field = ordering.lstrip("-")
        if field not in ("uploaded_at", "id"):
            field = "uploaded_at"
        sql_order = f"{'-' if reverse else ''}{field}"

        # Pagination : chaque table est tronquée à `end` puis la fusion est
        # re-tronquée. Coût O(page_size × nb_tables) en mémoire.
        try:
            page_number = max(int(request.query_params.get("page", 1)), 1)
        except ValueError as exc:
            raise ValidationError({"page": "Entier attendu."}) from exc
        try:
            page_size = int(request.query_params.get("page_size", 20))
        except ValueError as exc:
            raise ValidationError({"page_size": "Entier attendu."}) from exc
        page_size = min(max(page_size, 1), 100)

        total = sum(qs.count() for qs in querysets)
        start = (page_number - 1) * page_size
        end = start + page_size

        merged = []
        for qs in querysets:
            merged.extend(qs.order_by(sql_order)[:end])
        merged.sort(key=lambda doc: getattr(doc, field), reverse=reverse)
        page_items = merged[start:end]

        serializer = self.get_serializer(page_items, many=True)
        num_pages = max((total + page_size - 1) // page_size, 1)

        def _page_link(page: int) -> str:
            query = request.query_params.copy()
            query["page"] = page
            return f"{request.build_absolute_uri(request.path)}?{query.urlencode()}"

        return Response(
            {
                "count": total,
                "next": _page_link(page_number + 1) if page_number < num_pages else None,
                "previous": _page_link(page_number - 1) if page_number > 1 else None,
                "page": page_number,
                "page_size": page_size,
                "num_pages": num_pages,
                "results": serializer.data,
            }
        )

    # ------------------------------------------------------------------
    # GET /api/documents/stats/
    # ------------------------------------------------------------------
    @action(detail=False, methods=["get"], url_path="stats")
    def stats(self, request):
        return Response(build_dashboard_stats(organization_for(request)))

    # ------------------------------------------------------------------
    # GET /api/documents/choices/
    # ------------------------------------------------------------------
    @action(detail=False, methods=["get"], url_path="choices")
    def choices(self, request):
        return Response(
            {
                "statuses": [{"value": s, "label": DocumentStatus(s).label}
                             for s in DocumentStatus.values()],
                "sources": [{"value": s, "label": Source(s).label} for s in Source.values()],
                "extraction_statuses": [
                    {"value": s, "label": ExtractionStatus(s).label}
                    for s in ExtractionStatus.values()
                ],
                "document_types": [
                    {"value": "invoice", "label": "Facture", "slug": "invoice"},
                    {"value": "quote", "label": "Devis", "slug": "quote"},
                    {"value": "delivery_note", "label": "Bon de livraison",
                     "slug": "delivery-note"},
                ],
            }
        )


# ===========================================================================
# Détail, corrections, transitions, corbeille
# ===========================================================================
def get_document_for(request, *, slug: str | None = None, pk: int | None = None,
                     uuid=None, prefetch: bool = True):
    """
    Document de l'organisation courante, désigné par son `uuid` (identifiant
    global, préféré) ou par le couple historique (`slug` de type, `pk`).
    Hors organisation -> 404 (on ne révèle pas l'existence du document).
    Les documents à la corbeille restent accessibles (consultation, restauration).
    """
    organization = organization_for(request)
    if uuid is not None:
        models = list(TYPE_BY_SLUG.values())
        lookup = {"uuid": uuid}
    else:
        model = TYPE_BY_SLUG.get(slug or "")
        if model is None:
            raise _Http404("Type de document inconnu.")
        models = [model]
        lookup = {"pk": pk}
    for model in models:
        queryset = model.objects.filter(organization=organization, **lookup)
        if prefetch:
            queryset = queryset.prefetch_related("lines")
        doc = queryset.first()
        if doc is not None:
            return doc
    raise _Http404("Document introuvable.")


def _conflict(doc, detail: str):
    return Response(
        {
            "detail": detail,
            "current_status": doc.status,
            "available_transitions": doc.get_available_transitions(),
        },
        status=status.HTTP_409_CONFLICT,
    )


class DocumentDetailView(APIView):
    """
    GET    /api/documents/<uuid>/                détail complet
    PATCH  /api/documents/<uuid>/                corrections HITL (statut SUBMITTED)
    DELETE /api/documents/<uuid>/                mise à la corbeille
    POST   /api/documents/<uuid>/transition/     { "action": "verify" | "reject" | "reprocess" }

    Les mêmes routes existent sous /api/documents/<slug>/<pk>/ (compatibilité ;
    `slug` ∈ {invoice, quote, delivery-note}).
    """

    serializer_class = DocumentDetailSerializer

    def _respond(self, request, doc):
        doc.reload()
        # Lignes éventuellement remplacées : pas de cache de prefetch périmé.
        getattr(doc, "_prefetched_objects_cache", {}).clear()
        self._attach_history(doc)
        return Response(self.serializer_class(doc, context={"request": request}).data)

    def get(self, request, **kwargs):
        doc = get_document_for(request, **kwargs)
        self._attach_history(doc)
        return Response(self.serializer_class(doc, context={"request": request}).data)

    # ------------------------------------------------------------------
    # Human-in-the-Loop : correction des champs extraits
    # ------------------------------------------------------------------
    def patch(self, request, **kwargs):
        doc = get_document_for(request, prefetch=False, **kwargs)
        if not doc.is_editable:
            return _conflict(
                doc, "Seul un document « À vérifier » (SUBMITTED) hors corbeille "
                     "peut être corrigé.")
        serializer = DocumentCorrectionSerializer(data=request.data or {},
                                                  context={"document": doc})
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            # Verrou de ligne : une validation concurrente attend la fin de la
            # correction (pas de « verify » sur des données à moitié écrites).
            locked = type(doc).objects.select_for_update().get(pk=doc.pk)
            if not locked.is_editable:
                return _conflict(locked, "Le document a changé d'état entre-temps.")
            apply_corrections(locked, fields=serializer.validated_data["fields"],
                              lines=serializer.validated_data.get("lines"),
                              user=request.user)
        return self._respond(request, doc)

    # ------------------------------------------------------------------
    # Corbeille
    # ------------------------------------------------------------------
    def delete(self, request, **kwargs):
        doc = get_document_for(request, prefetch=False, **kwargs)
        if doc.is_deleted:
            return _conflict(doc, "Le document est déjà à la corbeille.")
        if doc.status == DocumentStatus.PROCESSING.value:
            return _conflict(doc, "Document en cours de traitement : réessayez dans "
                                  "quelques instants.")
        with transaction.atomic():
            trash_document(doc, user=request.user)
        return self._respond(request, doc)

    # ------------------------------------------------------------------
    # Transitions FSM
    # ------------------------------------------------------------------
    def post(self, request, **kwargs):
        doc = get_document_for(request, **kwargs)

        action_name = (request.data or {}).get("action", "")
        if action_name not in doc.TRANSITIONS:
            return Response(
                {"action": 'Valeurs acceptées : "verify", "reject" ou "reprocess".'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if doc.is_deleted:
            return _conflict(doc, "Document à la corbeille : restaurez-le d'abord.")

        user = request.user
        reason = str((request.data or {}).get("reason", ""))[:2000]
        try:
            with transaction.atomic():
                if action_name == "reprocess":
                    reprocess(doc, user=user)
                else:
                    if action_name == "reject":
                        # La raison est transportée par un attribut : les méthodes de
                        # transition du FSM n'acceptent aucun argument métier, et
                        # `signals.py` la récupère pour le journal d'audit.
                        doc.last_transition_reason = reason
                    # Résolu par signals.py : l'acteur survit au rechargement.
                    doc._fsm_request_user = user
                    getattr(doc, doc.transition_name(action_name))()
                    doc.save()
        except TransitionNotAllowed:
            return _conflict(
                doc, f"Transition '{action_name}' impossible depuis l'état {doc.status}.")
        # Rechargement compatible django-fsm 5 (voir Document.reload()) :
        # indispensable ici, le signal `post_transition` a déjà écrit en base.
        return self._respond(request, doc)

    @staticmethod
    def _attach_history(doc):
        logs = list(
            DocumentStatusLog.objects.filter(
                content_type=ContentType.objects.get_for_model(type(doc)),
                object_id=doc.pk,
            )[:50]
        )
        doc._prefetched_history = logs


class DocumentRestoreView(DocumentDetailView):
    """POST /api/documents/<uuid>/restore/ — sortie de corbeille."""

    http_method_names = ["post", "options"]

    def post(self, request, **kwargs):
        doc = get_document_for(request, prefetch=False, **kwargs)
        if not doc.is_deleted:
            return _conflict(doc, "Le document n'est pas à la corbeille.")
        with transaction.atomic():
            restore_document(doc, user=request.user)
        return self._respond(request, doc)


# ===========================================================================
# Temps réel : Server-Sent Events
# ===========================================================================
class EventStreamRenderer(BaseRenderer):
    media_type = "text/event-stream"
    format = "sse"
    charset = None

    def render(self, data, accepted_media_type=None, renderer_context=None):
        return data


class EventStreamView(APIView):
    """
    GET /api/events/ — flux SSE des changements de documents de l'organisation
    (`event: document`, `data: {kind, uuid, id, document_type, status, ...}`).

    La connexion se ferme d'elle-même après EVENTS_STREAM_SECONDS ; le client
    se reconnecte. Authentification JWT par en-tête : la PWA lit le flux avec
    `fetch()` (EventSource ne permet pas d'envoyer `Authorization`).
    """

    renderer_classes = [JSONRenderer, EventStreamRenderer]

    def get(self, request):
        from django.conf import settings
        from django.http import StreamingHttpResponse

        from .events import event_stream

        organization = organization_for(request)
        if not settings.REALTIME_EVENTS_ENABLED:
            return Response({"detail": "Temps réel désactivé."},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)
        try:
            stream = event_stream(organization.pk)
        except Exception as exc:  # noqa: BLE001 - Redis indisponible
            logger.warning("Flux SSE indisponible : %s", exc)
            return Response({"detail": "Temps réel indisponible."},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)
        response = StreamingHttpResponse(stream, content_type="text/event-stream")
        response["Cache-Control"] = "no-cache, no-transform"
        response["X-Accel-Buffering"] = "no"  # Nginx : pas de mise en tampon
        return response


# ===========================================================================
# Web Push : clé publique + abonnements du navigateur
# ===========================================================================
class PushConfigView(APIView):
    """GET /api/push/config/ — { enabled, public_key } (clé VAPID publique)."""

    def get(self, request):
        from django.conf import settings

        from .notifications import push_enabled

        enabled = push_enabled()
        return Response({"enabled": enabled,
                         "public_key": settings.VAPID_PUBLIC_KEY if enabled else ""})


class PushSubscriptionView(APIView):
    """
    POST   /api/push/subscriptions/  { endpoint, keys: { p256dh, auth } }  (idempotent)
    DELETE /api/push/subscriptions/  { endpoint }
    """

    def post(self, request):
        data = request.data or {}
        endpoint = str(data.get("endpoint", ""))
        keys = data.get("keys") or {}
        if not endpoint.startswith("https://") or not keys.get("p256dh") or not keys.get("auth"):
            raise ValidationError("Abonnement push invalide (endpoint HTTPS + clés requis).")
        PushSubscription.objects.update_or_create(
            endpoint=endpoint[:1000],
            defaults={
                "user": request.user,
                "p256dh": str(keys["p256dh"])[:255],
                "auth": str(keys["auth"])[:255],
                "user_agent": request.headers.get("User-Agent", "")[:255],
            },
        )
        return Response({"subscribed": True}, status=status.HTTP_201_CREATED)

    def delete(self, request):
        endpoint = str((request.data or {}).get("endpoint", ""))
        PushSubscription.objects.filter(user=request.user, endpoint=endpoint).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
