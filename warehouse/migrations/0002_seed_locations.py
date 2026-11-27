"""Create the fixed 5x5 floor. Locations are reference data, so they belong in a migration."""

from django.db import migrations

COLUMNS = "ABCDE"


def create_locations(apps, schema_editor):
    Location = apps.get_model("warehouse", "Location")
    for row in range(1, 6):
        for col in COLUMNS:
            code = f"{col}{row}"
            Location.objects.get_or_create(
                code=code,
                defaults={"row": row, "col": col, "kind": "transfer" if code == "A1" else "storage"},
            )


class Migration(migrations.Migration):
    dependencies = [("warehouse", "0001_initial")]
    operations = [migrations.RunPython(create_locations, migrations.RunPython.noop)]
