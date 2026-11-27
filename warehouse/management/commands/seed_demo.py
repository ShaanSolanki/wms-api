"""
python manage.py seed_demo

Idempotent demo setup. Safe to run on every deploy:
  * creates/updates the 3 demo users from EVAL_<ROLE>_USERNAME / EVAL_<ROLE>_PASSWORD
    (a role without a password env var is skipped with a warning; there is no default password)
  * makes sure the 25 locations and the shuttle exist
  * creates 7 days of synthetic movement history ONLY if no movements exist yet
It never deletes anything.

The history is deterministic (random.seed(42)) and relative to the day you run it.
It is written as real Movement rows, so replaying it ends exactly at the current map.
"""

import os
import random
from datetime import datetime, time, timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from accounts.models import User
from warehouse.models import COLUMNS, ROWS, TRANSFER_CODE, Location, Movement, Pallet, Shuttle

DEMO_USERS = [
    ("ADMIN", "demo_admin", User.Role.ADMIN),
    ("AUDITOR", "demo_auditor", User.Role.AUDITOR),
    ("TECHNICIAN", "demo_technician", User.Role.TECHNICIAN),
]

# End-of-day occupancy targets for the 7 days, oldest first; the last one is "now".
DAILY_TARGETS = [8, 11, 14, 10, 13, 15, 12]

ITEMS = [
    "Steel bolts M8",
    "Copper wire 2.5mm",
    "Lab gloves (L)",
    "Printer paper A4",
    "Ethernet cable Cat6",
    "Solar panel 100W",
    "Safety helmets",
    "Glass beakers 250ml",
    "LED tube lights",
    "Arduino Uno boards",
    "Hand sanitiser 5L",
    "PVC pipes 1in",
]


class Command(BaseCommand):
    help = "Create/update demo users, locations, shuttle and (once) 7 days of sample history."

    def handle(self, *args, **options):
        with transaction.atomic():
            users = self.seed_users()
            self.seed_locations()
            self.seed_shuttle()
            if Movement.objects.exists():
                self.stdout.write("History: movements already exist, leaving warehouse data untouched.")
            else:
                actor = users.get(User.Role.TECHNICIAN) or users.get(User.Role.ADMIN)
                self.seed_history(actor)
        self.stdout.write(self.style.SUCCESS("seed_demo complete."))

    def seed_users(self) -> dict:
        users = {}
        for env_role, default_username, role in DEMO_USERS:
            username = os.environ.get(f"EVAL_{env_role}_USERNAME") or default_username
            password = os.environ.get(f"EVAL_{env_role}_PASSWORD")
            if not password:
                self.stderr.write(
                    self.style.WARNING(f"EVAL_{env_role}_PASSWORD not set; skipping user '{username}'.")
                )
                existing = User.objects.filter(username=username).first()
                if existing:
                    users[role] = existing
                continue
            user, created = User.objects.get_or_create(username=username, defaults={"role": role})
            user.role = role
            user.is_active = True
            user.is_staff = role == User.Role.ADMIN  # admin can also open /admin/
            user.set_password(password)
            user.save()
            users[role] = user
            self.stdout.write(f"User {'created' if created else 'updated'}: {username} ({role})")
        return users

    def seed_locations(self) -> None:
        for row in ROWS:
            for col in COLUMNS:
                code = f"{col}{row}"
                kind = Location.Kind.TRANSFER if code == TRANSFER_CODE else Location.Kind.STORAGE
                Location.objects.get_or_create(code=code, defaults={"row": row, "col": col, "kind": kind})

    def seed_shuttle(self) -> None:
        Shuttle.objects.get_or_create(
            identifier="SH-01", defaults={"status": Shuttle.Status.IDLE, "battery_percent": 87}
        )

    def seed_history(self, actor) -> None:
        rng = random.Random(42)
        storage = list(Location.objects.filter(kind=Location.Kind.STORAGE).order_by("row", "col"))
        occupied: dict[int, Pallet] = {}  # location.id -> pallet
        now = timezone.now()
        today = timezone.localdate()
        counter = 1000
        days = len(DAILY_TARGETS)

        for index, target in enumerate(DAILY_TARGETS):
            day = today - timedelta(days=days - 1 - index)
            # Plan: a few unloads (turnover), then loads/unloads to reach the target.
            unloads = min(len(occupied), rng.randint(1, 3))
            unloads += max(0, len(occupied) - unloads - target)
            loads = target - (len(occupied) - unloads)
            events = ["unload"] * unloads + ["load"] * loads
            timestamps = self._timestamps(day, len(events), now, rng)

            for event, when in zip(events, timestamps):
                if event == "unload":
                    location_id = rng.choice(sorted(occupied))
                    pallet = occupied.pop(location_id)
                    pallet.status = Pallet.Status.UNLOADED
                    pallet.location = None
                    pallet.unloaded_at = when
                    pallet.unloaded_by = actor
                    pallet.save()
                    Movement.objects.create(
                        type=Movement.Type.UNLOAD, pallet=pallet, location_id=location_id, actor=actor, created_at=when
                    )
                else:
                    location = rng.choice([loc for loc in storage if loc.id not in occupied])
                    counter += 1
                    pallet = Pallet.objects.create(
                        pallet_number=f"PLT-{counter}",
                        barcode=f"890{counter:010d}",
                        item_name=rng.choice(ITEMS),
                        quantity=rng.choice([10, 20, 24, 40, 50, 100, 120, 200, 500]),
                        location=location,
                        loaded_at=when,
                        loaded_by=actor,
                    )
                    occupied[location.id] = pallet
                    Movement.objects.create(
                        type=Movement.Type.LOAD, pallet=pallet, location=location, actor=actor, created_at=when
                    )
        self.stdout.write(f"History: {days} days created, {len(occupied)} of {len(storage)} locations occupied now.")

    @staticmethod
    def _timestamps(day, count: int, now, rng) -> list:
        """Working-hours times for past days; for today, times between midnight and `now`.

        Today's events must stay inside today even when seeding just after midnight,
        otherwise they would change yesterday's end-of-day value.
        """
        if day == timezone.localdate():
            midnight = timezone.make_aware(datetime.combine(day, time.min))
            gap = min(timedelta(minutes=9), (now - midnight) / (count + 1))
            return [now - gap * (count - i) for i in range(count)]
        start = timezone.make_aware(datetime.combine(day, time(9, 0)))
        return [start + timedelta(minutes=35 * i + rng.randint(0, 20)) for i in range(count)]
