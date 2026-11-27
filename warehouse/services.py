"""
Business rules for stock operations. Views stay thin and call these functions.

Safety layers, from cheapest to strongest:
  1. Friendly pre-checks (is the location free? is the pallet number in use?)
  2. select_for_update() on the location row inside a transaction
     (Postgres blocks a second writer until the first commits; SQLite locks the whole DB on write)
  3. The partial unique constraints in the database. If two requests still race past
     the checks, the second INSERT fails with IntegrityError and we return 409.
"""

from dataclasses import dataclass

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .errors import BadRequest, Conflict
from .models import Location, Movement, Pallet


@dataclass
class LoadResult:
    pallet: Pallet
    replayed: bool  # True when an Idempotency-Key repeat returned the original result


def _in_stock_at(location: Location):
    return Pallet.objects.filter(location=location, status=Pallet.Status.IN_STOCK)


def _get_location_for_update(code: str) -> Location:
    try:
        return Location.objects.select_for_update().get(code=code)
    except Location.DoesNotExist:
        raise ValidationError({"location": [f"Location {code} does not exist."]})


def _replay(idempotency_key: str | None, actor) -> LoadResult | None:
    """Return the original result if this Idempotency-Key was already used."""
    if not idempotency_key:
        return None
    movement = Movement.objects.select_related("pallet").filter(idempotency_key=idempotency_key).first()
    if movement is None:
        return None
    if movement.actor_id != actor.id:
        raise Conflict("This Idempotency-Key was already used by another request.")
    return LoadResult(pallet=movement.pallet, replayed=True)


def load_pallet(*, actor, data: dict, idempotency_key: str | None = None) -> LoadResult:
    """Palletize at A1 and move the pallet to `data["location"]`. Instant, per the brief."""
    replayed = _replay(idempotency_key, actor)
    if replayed:
        return replayed

    code = data["location"]
    try:
        with transaction.atomic():
            location = _get_location_for_update(code)
            if location.is_transfer:
                raise BadRequest("A1 is the transfer point. Choose a storage location (A2-E5).")
            if _in_stock_at(location).exists():
                raise Conflict(f"{code} is already occupied. Pick a free location.")

            in_use = Pallet.objects.filter(status=Pallet.Status.IN_STOCK)
            duplicate = in_use.filter(pallet_number=data["pallet_number"]).select_related("location").first()
            if duplicate:
                raise ValidationError(
                    {"pallet_number": [f"{duplicate.pallet_number} is already in stock at {duplicate.location}."]}
                )
            if in_use.filter(barcode=data["barcode"]).exists():
                raise ValidationError({"barcode": ["A pallet with this barcode is already in stock."]})

            now = timezone.now()
            pallet = Pallet.objects.create(
                pallet_number=data["pallet_number"],
                barcode=data["barcode"],
                item_name=data["item_name"],
                quantity=data["quantity"],
                location=location,
                loaded_at=now,
                loaded_by=actor,
            )
            Movement.objects.create(
                type=Movement.Type.LOAD,
                pallet=pallet,
                location=location,
                actor=actor,
                created_at=now,
                idempotency_key=idempotency_key or None,
            )
    except IntegrityError:
        # Someone else won the race between our check and our insert.
        replayed = _replay(idempotency_key, actor)  # same key sent twice in parallel
        if replayed:
            return replayed
        raise Conflict(
            f"{code} was just filled, or that pallet number/barcode was just used, by another user. "
            "The map has been refreshed; please try again."
        )
    return LoadResult(pallet=pallet, replayed=False)


def unload_pallet(*, actor, code: str, expected_pallet_id: int) -> Pallet:
    """Shuttle the pallet at `code` back to A1; it leaves stock immediately."""
    with transaction.atomic():
        location = _get_location_for_update(code)
        if location.is_transfer:
            raise BadRequest("A1 is the transfer point and holds no stored pallet.")

        pallet = _in_stock_at(location).select_for_update().first()
        if pallet is None:
            raise Conflict(f"{code} is already empty. Someone may have unloaded it.")
        if pallet.id != expected_pallet_id:
            # The location now holds a different pallet than the one the user saw.
            raise Conflict(
                f"{code} now holds {pallet.pallet_number}, not the pallet you selected. "
                "Review the refreshed details before unloading."
            )

        now = timezone.now()
        pallet.status = Pallet.Status.UNLOADED
        pallet.location = None
        pallet.unloaded_at = now
        pallet.unloaded_by = actor
        pallet.save(update_fields=["status", "location", "unloaded_at", "unloaded_by"])
        Movement.objects.create(
            type=Movement.Type.UNLOAD, pallet=pallet, location=location, actor=actor, created_at=now
        )
    return pallet
