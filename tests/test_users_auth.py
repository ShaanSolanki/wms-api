"""Login, token lifecycle and admin user management with its safety guards."""

import pytest

from accounts.models import User
from tests.conftest import PASSWORD

pytestmark = pytest.mark.django_db

NEW_PASSWORD = "another-long-passphrase-7"


def login(client, username, password=PASSWORD):
    return client.post("/api/auth/login/", {"username": username, "password": password}, format="json")


def test_login_returns_tokens_and_role(client_for, auditor):
    response = login(client_for(None), auditor.username)
    assert response.status_code == 200
    body = response.json()
    assert {"access", "refresh"} <= body.keys()
    assert body["user"]["role"] == "auditor"
    auditor.refresh_from_db()
    assert auditor.last_login is not None  # shown on the Users page


def test_wrong_password_is_401(client_for, auditor):
    response = login(client_for(None), auditor.username, "wrong-password-123")
    assert response.status_code == 401


def test_jwt_access_token_works_end_to_end(client_for, technician):
    client = client_for(None)
    access = login(client, technician.username).json()["access"]
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
    assert client.get("/api/auth/me/").json()["username"] == technician.username


def test_logout_blacklists_refresh_token(client_for, technician):
    client = client_for(None)
    refresh = login(client, technician.username).json()["refresh"]
    assert client.post("/api/auth/logout/", {"refresh": refresh}, format="json").status_code == 204
    assert client.post("/api/auth/refresh/", {"refresh": refresh}, format="json").status_code == 401


def test_admin_creates_user_who_can_log_in(client_for, admin):
    response = client_for(admin).post(
        "/api/users/", {"username": "ravi", "role": "auditor", "password": NEW_PASSWORD}, format="json"
    )
    assert response.status_code == 201
    assert response.json()["role"] == "auditor"
    assert "password" not in response.json()
    assert login(client_for(None), "ravi", NEW_PASSWORD).status_code == 200


@pytest.mark.parametrize("password", ["short1!", "123456789012345", "password1234"])
def test_weak_passwords_rejected(password, client_for, admin):
    response = client_for(admin).post(
        "/api/users/", {"username": "ravi", "role": "technician", "password": password}, format="json"
    )
    assert response.status_code == 400
    assert "password" in response.json()["error"]["fields"]


def test_duplicate_username_rejected(client_for, admin, auditor):
    response = client_for(admin).post(
        "/api/users/", {"username": auditor.username, "role": "auditor", "password": NEW_PASSWORD}, format="json"
    )
    assert response.status_code == 400
    assert "username" in response.json()["error"]["fields"]


def test_admin_changes_role(client_for, admin, technician):
    response = client_for(admin).patch(f"/api/users/{technician.id}/", {"role": "auditor"}, format="json")
    assert response.status_code == 200
    technician.refresh_from_db()
    assert technician.role == "auditor"


def test_deactivated_user_cannot_log_in_or_refresh(client_for, admin, technician):
    refresh = login(client_for(None), technician.username).json()["refresh"]

    response = client_for(admin).patch(f"/api/users/{technician.id}/", {"is_active": False}, format="json")

    assert response.status_code == 200
    assert login(client_for(None), technician.username).status_code == 401
    assert client_for(None).post("/api/auth/refresh/", {"refresh": refresh}, format="json").status_code == 401


def test_reset_password(client_for, admin, technician):
    old_refresh = login(client_for(None), technician.username).json()["refresh"]

    response = client_for(admin).post(
        f"/api/users/{technician.id}/reset-password/", {"password": NEW_PASSWORD}, format="json"
    )

    assert response.status_code == 204
    assert login(client_for(None), technician.username).status_code == 401
    assert login(client_for(None), technician.username, NEW_PASSWORD).status_code == 200
    assert client_for(None).post("/api/auth/refresh/", {"refresh": old_refresh}, format="json").status_code == 401


def test_admin_cannot_remove_own_admin_access(client_for, admin, make_user):
    make_user("admin")  # another admin exists, so only the self-guard applies
    client = client_for(admin)
    for change in ({"is_active": False}, {"role": "auditor"}):
        response = client.patch(f"/api/users/{admin.id}/", change, format="json")
        assert response.status_code == 400
        assert "your own admin access" in response.json()["error"]["message"]
    admin.refresh_from_db()
    assert admin.is_active and admin.role == "admin"


def test_last_active_admin_cannot_be_removed(client_for, admin, make_user):
    other = make_user("admin")
    client = client_for(admin)
    assert client.patch(f"/api/users/{other.id}/", {"is_active": False}, format="json").status_code == 200

    # Simulate a stale session of the now-inactive admin trying to remove the last one.
    response = client_for(other).patch(f"/api/users/{admin.id}/", {"role": "technician"}, format="json")
    assert response.status_code == 400
    assert "At least one active admin" in response.json()["error"]["message"]
    assert User.objects.filter(role="admin", is_active=True).count() == 1
