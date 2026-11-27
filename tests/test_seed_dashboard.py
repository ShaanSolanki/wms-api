"""seed_demo is idempotent and the history chart agrees with the live map."""

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from accounts.models import User
from warehouse.models import Movement, Pallet, Shuttle

pytestmark = pytest.mark.django_db

ENV = {
    "EVAL_ADMIN_USERNAME": "eval_admin",
    "EVAL_ADMIN_PASSWORD": "eval-admin-pass-123",
    "EVAL_AUDITOR_USERNAME": "eval_auditor",
    "EVAL_AUDITOR_PASSWORD": "eval-auditor-pass-123",
    "EVAL_TECHNICIAN_USERNAME": "eval_tech",
    "EVAL_TECHNICIAN_PASSWORD": "eval-tech-pass-123",
}


@pytest.fixture
def eval_env(monkeypatch):
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)


def test_seed_creates_users_from_env_and_is_idempotent(eval_env, client_for):
    call_command("seed_demo")
    counts = (User.objects.count(), Pallet.objects.count(), Movement.objects.count(), Shuttle.objects.count())
    call_command("seed_demo")

    assert (User.objects.count(), Pallet.objects.count(), Movement.objects.count(), Shuttle.objects.count()) == counts
    assert dict(User.objects.values_list("username", "role")) == {
        "eval_admin": "admin",
        "eval_auditor": "auditor",
        "eval_tech": "technician",
    }
    login = client_for(None).post(
        "/api/auth/login/", {"username": "eval_tech", "password": ENV["EVAL_TECHNICIAN_PASSWORD"]}, format="json"
    )
    assert login.status_code == 200


def test_seed_updates_password_on_rerun(eval_env, monkeypatch, client_for):
    call_command("seed_demo")
    monkeypatch.setenv("EVAL_AUDITOR_PASSWORD", "rotated-password-456")
    call_command("seed_demo")
    login = client_for(None).post(
        "/api/auth/login/", {"username": "eval_auditor", "password": "rotated-password-456"}, format="json"
    )
    assert login.status_code == 200


def test_seed_skips_user_without_password(monkeypatch):
    for key in ENV:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("EVAL_ADMIN_PASSWORD", "only-admin-pass-123")
    call_command("seed_demo")
    assert list(User.objects.values_list("username", flat=True)) == ["demo_admin"]


def test_seed_keeps_existing_warehouse_data(eval_env, make_user, locations):
    from django.utils import timezone

    user = make_user("technician")
    pallet = Pallet.objects.create(
        pallet_number="KEEP-1", barcode="KEEP0001", item_name="x", quantity=1,
        location=locations["E5"], loaded_at=timezone.now(), loaded_by=user,
    )
    Movement.objects.create(type="load", pallet=pallet, location=locations["E5"], actor=user, created_at=pallet.loaded_at)

    call_command("seed_demo")

    assert Pallet.objects.count() == 1  # no sample history added on top of real data
    assert Pallet.objects.get().pallet_number == "KEEP-1"


def test_history_has_7_points_and_ends_at_live_state(eval_env, client_for, auditor):
    call_command("seed_demo")
    client = client_for(auditor)
    points = client.get("/api/dashboard/history/").json()["points"]
    summary = client.get("/api/dashboard/summary/").json()
    warehouse = client.get("/api/warehouse/").json()

    assert len(points) == 7
    assert all(p["occupied"] + p["free"] == 24 for p in points)
    assert points[-1]["occupied"] == summary["occupied"] == warehouse["occupied"]
    # The seed is deterministic: the same daily values every time.
    assert [p["occupied"] for p in points] == [8, 11, 14, 10, 13, 15, 12]


def test_history_follows_new_operations(eval_env, client_for, auditor, technician):
    call_command("seed_demo")
    pallet = Pallet.objects.filter(status="in_stock").first()
    client_for(technician).post(
        f"/api/locations/{pallet.location.code}/unload/", {"expected_pallet_id": pallet.id}, format="json"
    )
    points = client_for(auditor).get("/api/dashboard/history/").json()["points"]
    assert points[-1]["occupied"] == 11


def test_reset_demo_refuses_without_explicit_sqlite_path(monkeypatch):
    monkeypatch.delenv("SQLITE_PATH", raising=False)
    with pytest.raises(CommandError):
        call_command("reset_demo", "--yes")


def test_seed_just_after_midnight_keeps_today_inside_today(eval_env, client_for, auditor, monkeypatch):
    """Seeding at 00:03 IST must not push today's sample events into yesterday."""
    from datetime import datetime, timedelta

    from django.utils import timezone

    fake_now = timezone.make_aware(datetime.combine(timezone.localdate(), datetime.min.time())) + timedelta(minutes=3)
    monkeypatch.setattr(timezone, "now", lambda: fake_now)
    call_command("seed_demo")
    today = timezone.localdate(fake_now)
    assert all(timezone.localdate(m.created_at) <= today for m in Movement.objects.all())
    assert Movement.objects.filter(created_at__date=today).exists()
    points = client_for(auditor).get("/api/dashboard/history/").json()["points"]
    assert [p["occupied"] for p in points] == [8, 11, 14, 10, 13, 15, 12]
