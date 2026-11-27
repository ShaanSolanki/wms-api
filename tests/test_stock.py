"""Load / unload workflow rules, validation and concurrency safeguards."""

import pytest
from django.db import IntegrityError
from django.utils import timezone

from warehouse import services
from warehouse.models import Movement, Pallet

pytestmark = pytest.mark.django_db


def cell(client, code):
    return next(c for c in client.get("/api/warehouse/").json()["cells"] if c["code"] == code)


# --- Load ---------------------------------------------------------------------


def test_load_stores_pallet_and_logs_movement(client_for, technician, payload):
    client = client_for(technician)
    response = client.post(
        "/api/pallets/load/", payload("C3", pallet_number=" plt-104 ", item_name="  Steel   bolts "), format="json"
    )

    assert response.status_code == 201
    body = response.json()
    assert body["pallet_number"] == "PLT-104"  # trimmed + uppercased
    assert body["item_name"] == "Steel bolts"  # whitespace collapsed
    assert body["location"] == "C3"
    assert body["loaded_by"] == technician.username

    assert cell(client, "C3")["occupied"] is True
    assert cell(client, "C3")["pallet"]["pallet_number"] == "PLT-104"
    movement = Movement.objects.get()
    assert (movement.type, movement.location.code, movement.actor) == ("load", "C3", technician)


def test_load_into_occupied_location_is_409_and_changes_nothing(client_for, technician, load, payload):
    first = load("C3", n=1)
    response = client_for(technician).post("/api/pallets/load/", payload("C3", n=2), format="json")

    assert response.status_code == 409
    assert "C3 is already occupied" in response.json()["error"]["message"]
    assert Pallet.objects.filter(status="in_stock").count() == 1
    assert cell(client_for(technician), "C3")["pallet"]["id"] == first["id"]


def test_load_into_transfer_point_is_400(client_for, technician, payload):
    response = client_for(technician).post("/api/pallets/load/", payload("A1"), format="json")
    assert response.status_code == 400
    assert "transfer point" in response.json()["error"]["message"]
    assert not Pallet.objects.exists()


@pytest.mark.parametrize(
    "field,value",
    [
        ("pallet_number", "ab"),  # too short
        ("pallet_number", "PLT 1"),  # space not allowed
        ("barcode", "12345"),  # too short
        ("item_name", "   "),  # blank after trimming
        ("item_name", "x" * 101),
        ("quantity", 0),
        ("quantity", -5),
        ("quantity", 100_001),
        ("quantity", "ten"),
        ("location", "F9"),
        ("location", ""),
    ],
)
def test_invalid_load_returns_field_error(field, value, client_for, technician, payload):
    response = client_for(technician).post("/api/pallets/load/", payload(**{field: value}), format="json")

    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert field in error["fields"]
    assert not Pallet.objects.exists()


def test_duplicate_in_stock_pallet_number_and_barcode_rejected(client_for, technician, load, payload):
    load("C3", n=1)
    client = client_for(technician)

    dup_number = client.post("/api/pallets/load/", payload("C4", n=2, pallet_number="PLT-101"), format="json")
    assert dup_number.status_code == 400
    assert "already in stock at C3" in dup_number.json()["error"]["fields"]["pallet_number"][0]

    dup_barcode = client.post("/api/pallets/load/", payload("C4", n=2, barcode="BC100001"), format="json")
    assert dup_barcode.status_code == 400
    assert "barcode" in dup_barcode.json()["error"]["fields"]


def test_pallet_number_can_be_reused_after_unload(client_for, technician, load, payload):
    first = load("C3", n=1)
    client = client_for(technician)
    client.post("/api/locations/C3/unload/", {"expected_pallet_id": first["id"]}, format="json")

    again = client.post("/api/pallets/load/", payload("D4", n=1), format="json")
    assert again.status_code == 201
    assert again.json()["pallet_number"] == first["pallet_number"]


def test_idempotency_key_prevents_double_load(client_for, technician, payload):
    client = client_for(technician)
    headers = {"HTTP_IDEMPOTENCY_KEY": "3f6c1a1e-double-click"}

    first = client.post("/api/pallets/load/", payload("C3"), format="json", **headers)
    second = client.post("/api/pallets/load/", payload("C3"), format="json", **headers)

    assert (first.status_code, second.status_code) == (201, 200)
    assert first.json()["id"] == second.json()["id"]
    assert Pallet.objects.count() == 1
    assert Movement.objects.count() == 1


def test_idempotency_key_from_another_user_is_409(client_for, technician, admin, payload):
    headers = {"HTTP_IDEMPOTENCY_KEY": "shared-key"}
    client_for(technician).post("/api/pallets/load/", payload("C3"), format="json", **headers)
    response = client_for(admin).post("/api/pallets/load/", payload("C4", n=2), format="json", **headers)
    assert response.status_code == 409


def test_race_lost_at_database_becomes_409(client_for, technician, payload, monkeypatch):
    """
    Simulates two users passing the 'is it free?' check at the same moment:
    the friendly check is skipped, so the DB unique constraint is what stops the second insert.
    """
    load = client_for(technician).post("/api/pallets/load/", payload("C3", n=1), format="json")
    assert load.status_code == 201

    class AlwaysEmpty:
        def exists(self):
            return False

    monkeypatch.setattr(services, "_in_stock_at", lambda location: AlwaysEmpty())
    response = client_for(technician).post("/api/pallets/load/", payload("C3", n=2), format="json")

    assert response.status_code == 409
    assert "just filled" in response.json()["error"]["message"]
    assert Pallet.objects.filter(status="in_stock").count() == 1


def test_database_rejects_second_pallet_in_same_location(locations, technician):
    common = {"item_name": "x", "quantity": 1, "loaded_at": timezone.now(), "location": locations["B2"]}
    Pallet.objects.create(pallet_number="P-1", barcode="BC0001", **common)
    with pytest.raises(IntegrityError):
        Pallet.objects.create(pallet_number="P-2", barcode="BC0002", **common)


# --- Unload -------------------------------------------------------------------


def test_unload_frees_location_and_keeps_history(client_for, technician, load):
    pallet = load("C3")
    client = client_for(technician)

    response = client.post("/api/locations/C3/unload/", {"expected_pallet_id": pallet["id"]}, format="json")

    assert response.status_code == 200
    body = response.json()
    assert (body["status"], body["location"], body["unloaded_by"]) == ("unloaded", None, technician.username)
    assert cell(client, "C3")["occupied"] is False
    assert list(Movement.objects.order_by("id").values_list("type", flat=True)) == ["load", "unload"]
    assert client.get("/api/pallets/?status=in_stock").json() == []


def test_unload_empty_location_is_409(client_for, technician):
    response = client_for(technician).post("/api/locations/C3/unload/", {"expected_pallet_id": 1}, format="json")
    assert response.status_code == 409
    assert "already empty" in response.json()["error"]["message"]


def test_unload_transfer_point_is_400(client_for, technician):
    response = client_for(technician).post("/api/locations/A1/unload/", {"expected_pallet_id": 1}, format="json")
    assert response.status_code == 400


def test_stale_unload_does_not_remove_a_different_pallet(client_for, technician, load):
    """User A opens C3 (pallet X). User B unloads X and loads Y into C3. A's unload must not remove Y."""
    x = load("C3", n=1)
    client = client_for(technician)
    client.post("/api/locations/C3/unload/", {"expected_pallet_id": x["id"]}, format="json")
    y = load("C3", n=2)

    response = client.post("/api/locations/C3/unload/", {"expected_pallet_id": x["id"]}, format="json")

    assert response.status_code == 409
    assert y["pallet_number"] in response.json()["error"]["message"]
    assert Pallet.objects.get(id=y["id"]).status == "in_stock"


# --- Reads --------------------------------------------------------------------


def test_warehouse_map_shape_and_etag(client_for, auditor, load):
    load("E5")
    client = client_for(auditor)
    first = client.get("/api/warehouse/")
    body = first.json()

    assert len(body["cells"]) == 25
    a1 = next(c for c in body["cells"] if c["code"] == "A1")
    assert a1["kind"] == "transfer"
    assert (body["occupied"], body["free"]) == (1, 23)

    etag = first.headers["ETag"]
    assert client.get("/api/warehouse/", HTTP_IF_NONE_MATCH=etag).status_code == 304


def test_pallet_search(client_for, auditor, load):
    load("C3", n=1, item_name="Copper wire")
    load("C4", n=2, item_name="Lab gloves")
    client = client_for(auditor)
    results = client.get("/api/pallets/?q=copper").json()
    assert [p["location"] for p in results] == ["C3"]
    assert len(client.get("/api/pallets/?location=c4").json()) == 1


def test_shuttle_status_from_database(client_for, technician, shuttle):
    body = client_for(technician).get("/api/shuttle/").json()
    assert body["identifier"] == "SH-01"
    assert body["status"] == "idle"
    assert body["battery_percent"] == 87
