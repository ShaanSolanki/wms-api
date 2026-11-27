"""
Dashboard numbers.

Daily occupancy definition (also shown under the chart and in DESIGN.md):
    occupied(D) = number of storage locations holding a pallet at the END of day D
                  (23:59:59.999999 Asia/Kolkata). For today, the live current state.
    free(D)     = 24 - occupied(D)

It is replayed from the append-only Movement log, so the chart always ends exactly at
the current map. At 24 locations this is a few small queries; at real scale we would
write a nightly snapshot table instead.
"""

from datetime import datetime, time, timedelta

from django.db.models import Count, Q, Sum
from django.utils import timezone

from .models import Location, Movement, Pallet


def storage_total() -> int:
    return Location.objects.filter(kind=Location.Kind.STORAGE).count()


def current_occupied() -> int:
    return Pallet.objects.filter(status=Pallet.Status.IN_STOCK).count()


def summary() -> dict:
    total = storage_total()
    occupied = current_occupied()
    today_start = timezone.make_aware(datetime.combine(timezone.localdate(), time.min))
    today = Movement.objects.filter(created_at__gte=today_start).aggregate(
        loaded=Count("id", filter=Q(type=Movement.Type.LOAD)),
        unloaded=Count("id", filter=Q(type=Movement.Type.UNLOAD)),
    )
    in_stock = Pallet.objects.filter(status=Pallet.Status.IN_STOCK)
    oldest = in_stock.order_by("loaded_at").select_related("location").first()
    return {
        "storage_total": total,
        "occupied": occupied,
        "free": total - occupied,
        "utilisation_percent": round(100 * occupied / total, 1) if total else 0.0,
        "loaded_today": today["loaded"],
        "unloaded_today": today["unloaded"],
        "total_quantity": in_stock.aggregate(q=Sum("quantity"))["q"] or 0,
        "distinct_items": in_stock.values("item_name").distinct().count(),
        "oldest_pallet": (
            {"pallet_number": oldest.pallet_number, "location": oldest.location.code, "loaded_at": oldest.loaded_at}
            if oldest
            else None
        ),
    }


def history(days: int = 7) -> list[dict]:
    """One point per day, oldest first, ending today."""
    total = storage_total()
    today = timezone.localdate()
    points = []
    for offset in range(days - 1, -1, -1):
        day = today - timedelta(days=offset)
        if offset == 0:
            occupied = current_occupied()
        else:
            end = timezone.make_aware(datetime.combine(day, time.max))
            counts = Movement.objects.filter(created_at__lte=end).aggregate(
                loads=Count("id", filter=Q(type=Movement.Type.LOAD)),
                unloads=Count("id", filter=Q(type=Movement.Type.UNLOAD)),
            )
            occupied = counts["loads"] - counts["unloads"]
        points.append({"date": day.isoformat(), "occupied": occupied, "free": total - occupied})
    return points
