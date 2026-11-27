import hashlib
import json

from django.db import connection
from django.db.models import Q
from django.http import JsonResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import generics, status
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView

from . import dashboard, services
from .models import Location, Movement, Pallet, Shuttle
from .permissions import IsAuditorOrAdmin, IsTechnicianOrAdmin
from .serializers import (
    LoadSerializer,
    MovementSerializer,
    PalletSerializer,
    ShuttleSerializer,
    UnloadSerializer,
)


def health(request):
    """Readiness probe: 200 when the DB answers. No auth."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return JsonResponse({"status": "ok"})


def root(request):
    return JsonResponse({"service": "wms-api", "docs": "/api/docs/", "health": "/health/"})


class WarehouseView(APIView):
    """The whole 5x5 floor in one response. Polled by the UI every few seconds."""

    @extend_schema(responses=OpenApiTypes.OBJECT, summary="Warehouse map (25 cells). Supports If-None-Match / ETag.")
    def get(self, request):
        in_stock = {
            p.location_id: p
            for p in Pallet.objects.filter(status=Pallet.Status.IN_STOCK).select_related("loaded_by")
        }
        cells = []
        for loc in Location.objects.all():
            pallet = in_stock.get(loc.id)
            cells.append(
                {
                    "code": loc.code,
                    "row": loc.row,
                    "col": loc.col,
                    "kind": loc.kind,
                    "occupied": pallet is not None,
                    "pallet": (
                        {
                            "id": pallet.id,
                            "pallet_number": pallet.pallet_number,
                            "item_name": pallet.item_name,
                            "quantity": pallet.quantity,
                        }
                        if pallet
                        else None
                    ),
                }
            )
        occupied = len(in_stock)
        storage = sum(1 for c in cells if c["kind"] == Location.Kind.STORAGE)
        body = {"cells": cells, "occupied": occupied, "free": storage - occupied}

        # ETag = hash of the content. If nothing changed, the poll costs a 304 with no body.
        etag = '"' + hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:16] + '"'
        if request.headers.get("If-None-Match") == etag:
            return Response(status=status.HTTP_304_NOT_MODIFIED, headers={"ETag": etag})
        body["version"] = etag.strip('"')
        return Response(body, headers={"ETag": etag})


class LoadView(APIView):
    permission_classes = [IsTechnicianOrAdmin]

    @extend_schema(
        request=LoadSerializer,
        responses={201: PalletSerializer, 200: PalletSerializer},
        parameters=[OpenApiParameter("Idempotency-Key", str, OpenApiParameter.HEADER, required=False)],
        summary="Load a pallet into a free storage location",
    )
    def post(self, request):
        serializer = LoadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        key = (request.headers.get("Idempotency-Key") or "").strip()[:64] or None
        result = services.load_pallet(actor=request.user, data=serializer.validated_data, idempotency_key=key)
        code = status.HTTP_200_OK if result.replayed else status.HTTP_201_CREATED
        return Response(PalletSerializer(result.pallet).data, status=code)


class UnloadView(APIView):
    permission_classes = [IsTechnicianOrAdmin]

    @extend_schema(request=UnloadSerializer, responses={200: PalletSerializer}, summary="Unload a location to A1")
    def post(self, request, code: str):
        serializer = UnloadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        pallet = services.unload_pallet(
            actor=request.user,
            code=code.strip().upper(),
            expected_pallet_id=serializer.validated_data["expected_pallet_id"],
        )
        return Response(PalletSerializer(pallet).data)


class PalletListView(generics.ListAPIView):
    """All roles. ?status=in_stock|unloaded  ?q=search  ?location=C3"""

    serializer_class = PalletSerializer

    @extend_schema(
        parameters=[
            OpenApiParameter("status", str, enum=["in_stock", "unloaded"]),
            OpenApiParameter("q", str, description="Search pallet number, barcode or item"),
            OpenApiParameter("location", str),
        ]
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        qs = Pallet.objects.select_related("location", "loaded_by", "unloaded_by")
        params = self.request.query_params
        if params.get("status") in Pallet.Status.values:
            qs = qs.filter(status=params["status"])
        if params.get("location"):
            qs = qs.filter(location__code=params["location"].upper())
        if q := params.get("q", "").strip():
            qs = qs.filter(Q(pallet_number__icontains=q) | Q(barcode__icontains=q) | Q(item_name__icontains=q))
        return qs[:500]


class PalletDetailView(generics.RetrieveAPIView):
    serializer_class = PalletSerializer
    queryset = Pallet.objects.select_related("location", "loaded_by", "unloaded_by")


class MovementListView(generics.ListAPIView):
    """Activity feed. Auditors and admins."""

    serializer_class = MovementSerializer
    permission_classes = [IsAuditorOrAdmin]

    @extend_schema(parameters=[OpenApiParameter("limit", int, description="1-200, default 50")])
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        try:
            limit = max(1, min(200, int(self.request.query_params.get("limit", 50))))
        except ValueError:
            limit = 50
        return Movement.objects.select_related("pallet", "location", "actor")[:limit]


class ShuttleView(APIView):
    @extend_schema(responses=ShuttleSerializer, summary="The warehouse shuttle (all roles)")
    def get(self, request):
        shuttle = Shuttle.objects.order_by("id").first()
        if shuttle is None:
            raise NotFound("No shuttle configured. Run `python manage.py seed_demo`.")
        return Response(ShuttleSerializer(shuttle).data)


class DashboardSummaryView(APIView):
    permission_classes = [IsAuditorOrAdmin]

    @extend_schema(responses=OpenApiTypes.OBJECT, summary="Current occupancy statistics")
    def get(self, request):
        return Response(dashboard.summary())


class DashboardHistoryView(APIView):
    permission_classes = [IsAuditorOrAdmin]

    @extend_schema(
        parameters=[OpenApiParameter("days", int, description="1-30, default 7")],
        responses=OpenApiTypes.OBJECT,
        summary="Occupied/free at end of each day (Asia/Kolkata), replayed from movements",
    )
    def get(self, request):
        try:
            days = max(1, min(30, int(request.query_params.get("days", 7))))
        except ValueError:
            days = 7
        return Response(
            {
                "definition": "Occupied = storage locations holding a pallet at 23:59:59 Asia/Kolkata "
                "on that day; today uses the live state. Free = 24 - occupied.",
                "points": dashboard.history(days),
            }
        )
