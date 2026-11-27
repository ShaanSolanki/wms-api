"""
python manage.py reset_demo --yes

DESTRUCTIVE. Deletes all pallets and movements, then re-runs seed_demo.
Refuses unless the database is SQLite at an explicitly set SQLITE_PATH,
so it can never touch the hosted Postgres database.
"""

import os
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from warehouse.models import Movement, Pallet


class Command(BaseCommand):
    help = "Wipe warehouse data in the selected SQLite evaluation DB and re-seed. Needs --yes."

    def add_arguments(self, parser):
        parser.add_argument("--yes", action="store_true", help="Confirm the destructive reset.")

    def handle(self, *args, **options):
        db = settings.DATABASES["default"]
        sqlite_path = os.environ.get("SQLITE_PATH")
        if "sqlite3" not in db["ENGINE"] or not sqlite_path:
            raise CommandError("reset_demo only runs on SQLite with SQLITE_PATH explicitly set.")
        if Path(db["NAME"]).resolve() != Path(sqlite_path).resolve():
            raise CommandError("Configured database does not match SQLITE_PATH; refusing.")
        if not options["yes"]:
            raise CommandError(f"This deletes all pallets and movements in {sqlite_path}. Re-run with --yes.")

        with transaction.atomic():
            Movement.objects.all().delete()
            Pallet.objects.all().delete()
        self.stdout.write(self.style.WARNING(f"Warehouse data wiped in {sqlite_path}."))
        call_command("seed_demo")
