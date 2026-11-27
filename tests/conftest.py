import itertools

import pytest
from rest_framework.test import APIClient

from accounts.models import User
from warehouse.models import Location, Shuttle

PASSWORD = "correct-horse-battery-42"  # test-only value, never a real credential
_counter = itertools.count(1)


@pytest.fixture(autouse=True)
def fast_password_hashing(settings):
    # PBKDF2 is deliberately slow; tests don't need that protection.
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


@pytest.fixture
def make_user(db):
    def _make(role: str, username: str | None = None, **extra) -> User:
        user = User(username=username or f"{role}{next(_counter)}", role=role, **extra)
        user.set_password(PASSWORD)
        user.save()
        return user

    return _make


@pytest.fixture
def admin(make_user):
    return make_user("admin")


@pytest.fixture
def auditor(make_user):
    return make_user("auditor")


@pytest.fixture
def technician(make_user):
    return make_user("technician")


@pytest.fixture
def client_for():
    """APIClient authenticated as `user` (or anonymous for None)."""

    def _client(user=None) -> APIClient:
        client = APIClient()
        if user is not None:
            client.force_authenticate(user)
        return client

    return _client


@pytest.fixture
def shuttle(db):
    return Shuttle.objects.create(identifier="SH-01", status="idle", battery_percent=87)


@pytest.fixture
def payload():
    def _payload(location="C3", n=1, **overrides) -> dict:
        data = {
            "pallet_number": f"PLT-{100 + n}",
            "barcode": f"BC{100000 + n}",
            "item_name": "Steel bolts M8",
            "quantity": 40,
            "location": location,
        }
        data.update(overrides)
        return data

    return _payload


@pytest.fixture
def load(client_for, technician, payload):
    """Load a pallet as a technician and return the response JSON."""

    def _load(location="C3", n=1, **overrides) -> dict:
        response = client_for(technician).post("/api/pallets/load/", payload(location, n, **overrides), format="json")
        assert response.status_code == 201, response.json()
        return response.json()

    return _load


@pytest.fixture
def locations(db):
    return {loc.code: loc for loc in Location.objects.all()}
