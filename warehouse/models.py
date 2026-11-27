"""
Warehouse data model.

Integrity rules live in the database (constraints), not only in Python, so two
users racing each other can never put two pallets in one location.
"""

from django.conf import settings
from django.db import models
from django.db.models import Q

TRANSFER_CODE = "A1"
COLUMNS = "ABCDE"
ROWS = range(1, 6)


class Location(models.Model):
    class Kind(models.TextChoices):
        TRANSFER = "transfer", "Transfer point"
        STORAGE = "storage", "Storage"

    code = models.CharField(max_length=2, unique=True)  # "A1".."E5"
    row = models.PositiveSmallIntegerField()  # 1..5
    col = models.CharField(max_length=1)  # "A".."E"
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.STORAGE)

    class Meta:
        ordering = ["row", "col"]
        constraints = [
            models.UniqueConstraint(fields=["row", "col"], name="location_unique_cell"),
            models.CheckConstraint(condition=Q(row__gte=1, row__lte=5), name="location_row_1_5"),
            models.CheckConstraint(condition=Q(col__in=list(COLUMNS)), name="location_col_a_e"),
        ]

    @property
    def is_transfer(self) -> bool:
        return self.kind == self.Kind.TRANSFER

    def __str__(self) -> str:
        return self.code


class Pallet(models.Model):
    """
    A pallet record. It stays in the table after unload (status=unloaded) so the
    history and the "who did what" attribution are never lost.
    """

    class Status(models.TextChoices):
        IN_STOCK = "in_stock", "In stock"
        UNLOADED = "unloaded", "Unloaded"

    pallet_number = models.CharField(max_length=20)
    barcode = models.CharField(max_length=32)
    item_name = models.CharField(max_length=100)
    quantity = models.PositiveIntegerField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.IN_STOCK)
    location = models.ForeignKey(
        Location, null=True, blank=True, on_delete=models.PROTECT, related_name="pallets"
    )

    loaded_at = models.DateTimeField()
    loaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    unloaded_at = models.DateTimeField(null=True, blank=True)
    unloaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["-loaded_at"]
        constraints = [
            # One pallet per location, but only counting pallets still in stock.
            models.UniqueConstraint(
                fields=["location"],
                condition=Q(status="in_stock"),
                name="one_in_stock_pallet_per_location",
            ),
            # A pallet number / barcode may be reused after the old pallet left.
            models.UniqueConstraint(
                fields=["pallet_number"],
                condition=Q(status="in_stock"),
                name="unique_in_stock_pallet_number",
            ),
            models.UniqueConstraint(
                fields=["barcode"],
                condition=Q(status="in_stock"),
                name="unique_in_stock_barcode",
            ),
            models.CheckConstraint(condition=Q(quantity__gt=0), name="pallet_quantity_positive"),
            # In stock <=> has a location. Unloaded pallets have none.
            models.CheckConstraint(
                condition=(Q(status="in_stock", location__isnull=False))
                | (Q(status="unloaded", location__isnull=True)),
                name="pallet_location_matches_status",
            ),
        ]

    def __str__(self) -> str:
        return self.pallet_number


class Movement(models.Model):
    """Append-only event log. The occupancy history chart is replayed from this."""

    class Type(models.TextChoices):
        LOAD = "load", "Load"
        UNLOAD = "unload", "Unload"

    type = models.CharField(max_length=10, choices=Type.choices)
    pallet = models.ForeignKey(Pallet, on_delete=models.PROTECT, related_name="movements")
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="movements")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="movements"
    )
    created_at = models.DateTimeField(db_index=True)
    # Set on loads sent with an Idempotency-Key header; repeats return the original.
    idempotency_key = models.CharField(max_length=64, null=True, blank=True, unique=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"{self.type} {self.pallet} @ {self.location}"


class Shuttle(models.Model):
    class Status(models.TextChoices):
        IDLE = "idle", "Idle"
        MOVING = "moving", "Moving"
        CHARGING = "charging", "Charging"
        MAINTENANCE = "maintenance", "Maintenance"
        OFFLINE = "offline", "Offline"

    identifier = models.CharField(max_length=20, unique=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.IDLE)
    battery_percent = models.PositiveSmallIntegerField()
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(battery_percent__gte=0, battery_percent__lte=100),
                name="shuttle_battery_0_100",
            ),
        ]

    def __str__(self) -> str:
        return self.identifier
