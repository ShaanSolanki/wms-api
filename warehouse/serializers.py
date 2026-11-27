"""
Input validation and output shapes. Rules here are mirrored by the UI's zod schema.

    pallet_number  trimmed, uppercased, ^[A-Z0-9-]{3,20}$
    barcode        trimmed, ^[0-9A-Za-z-]{6,32}$
    item_name      1..100 chars after trimming
    quantity       integer 1..100000
    location       a storage location code (A1 is rejected by the service)
"""

import re

from django.utils import timezone
from rest_framework import serializers

from .models import Movement, Pallet, Shuttle

PALLET_NUMBER_RE = re.compile(r"^[A-Z0-9-]{3,20}$")
BARCODE_RE = re.compile(r"^[0-9A-Za-z-]{6,32}$")
LOCATION_RE = re.compile(r"^[A-E][1-5]$")
MAX_QUANTITY = 100_000


class LoadSerializer(serializers.Serializer):
    pallet_number = serializers.CharField(max_length=40)
    barcode = serializers.CharField(max_length=64)
    item_name = serializers.CharField(max_length=200)
    quantity = serializers.IntegerField(min_value=1, max_value=MAX_QUANTITY)
    location = serializers.CharField(max_length=4)

    def validate_pallet_number(self, value: str) -> str:
        value = value.strip().upper()
        if not PALLET_NUMBER_RE.match(value):
            raise serializers.ValidationError("Use 3-20 letters, digits or dashes, e.g. PLT-104.")
        return value

    def validate_barcode(self, value: str) -> str:
        value = value.strip()
        if not BARCODE_RE.match(value):
            raise serializers.ValidationError("Use 6-32 letters, digits or dashes.")
        return value

    def validate_item_name(self, value: str) -> str:
        value = " ".join(value.split())  # trim and collapse inner whitespace
        if not 1 <= len(value) <= 100:
            raise serializers.ValidationError("Item name must be 1-100 characters.")
        return value

    def validate_location(self, value: str) -> str:
        value = value.strip().upper()
        if not LOCATION_RE.match(value):
            raise serializers.ValidationError("Location must be A1-E5, e.g. C3.")
        return value


class UnloadSerializer(serializers.Serializer):
    # Optimistic concurrency: the pallet the user was looking at when they pressed Unload.
    expected_pallet_id = serializers.IntegerField(min_value=1)


class PalletSerializer(serializers.ModelSerializer):
    location = serializers.CharField(source="location.code", default=None, read_only=True)
    loaded_by = serializers.CharField(source="loaded_by.username", default=None, read_only=True)
    unloaded_by = serializers.CharField(source="unloaded_by.username", default=None, read_only=True)
    age_hours = serializers.SerializerMethodField()

    class Meta:
        model = Pallet
        fields = [
            "id",
            "pallet_number",
            "barcode",
            "item_name",
            "quantity",
            "status",
            "location",
            "loaded_at",
            "loaded_by",
            "unloaded_at",
            "unloaded_by",
            "age_hours",
        ]

    def get_age_hours(self, obj: Pallet) -> float:
        end = obj.unloaded_at or timezone.now()
        return round((end - obj.loaded_at).total_seconds() / 3600, 1)


class MovementSerializer(serializers.ModelSerializer):
    pallet_number = serializers.CharField(source="pallet.pallet_number", read_only=True)
    item_name = serializers.CharField(source="pallet.item_name", read_only=True)
    location = serializers.CharField(source="location.code", read_only=True)
    actor = serializers.CharField(source="actor.username", default=None, read_only=True)

    class Meta:
        model = Movement
        fields = ["id", "type", "pallet", "pallet_number", "item_name", "location", "actor", "created_at"]


class ShuttleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Shuttle
        fields = ["identifier", "status", "battery_percent", "updated_at"]
