"""The role matrix from the brief, enforced by the API (not just hidden in the UI)."""

import pytest

pytestmark = pytest.mark.django_db

# (method, path, body) -> expected status per role.
# Write endpoints use bodies that would fail validation, so an allowed role gets 400
# (proving it got past the permission check) and a denied role gets 403.
MATRIX = [
    ("get", "/api/warehouse/", None, {"admin": 200, "auditor": 200, "technician": 200}),
    ("get", "/api/pallets/", None, {"admin": 200, "auditor": 200, "technician": 200}),
    ("get", "/api/shuttle/", None, {"admin": 200, "auditor": 200, "technician": 200}),
    ("get", "/api/dashboard/summary/", None, {"admin": 200, "auditor": 200, "technician": 403}),
    ("get", "/api/dashboard/history/", None, {"admin": 200, "auditor": 200, "technician": 403}),
    ("get", "/api/movements/", None, {"admin": 200, "auditor": 200, "technician": 403}),
    ("get", "/api/users/", None, {"admin": 200, "auditor": 403, "technician": 403}),
    ("post", "/api/users/", {}, {"admin": 400, "auditor": 403, "technician": 403}),
    ("post", "/api/pallets/load/", {}, {"admin": 400, "auditor": 403, "technician": 400}),
    ("post", "/api/locations/C3/unload/", {}, {"admin": 400, "auditor": 403, "technician": 400}),
]


@pytest.mark.parametrize("method,path,body,expected", MATRIX, ids=[f"{m} {p}" for m, p, _, _ in MATRIX])
@pytest.mark.parametrize("role", ["admin", "auditor", "technician"])
def test_role_matrix(method, path, body, expected, role, make_user, client_for, shuttle):
    client = client_for(make_user(role))
    response = getattr(client, method)(path, body, format="json") if body is not None else client.get(path)
    assert response.status_code == expected[role]
    if response.status_code == 403:
        assert response.json()["error"]["code"] == "permission_denied"


@pytest.mark.parametrize("path", ["/api/warehouse/", "/api/pallets/", "/api/shuttle/", "/api/auth/me/"])
def test_anonymous_requests_are_rejected(path, client_for):
    assert client_for(None).get(path).status_code == 401


def test_health_needs_no_auth(client_for):
    response = client_for(None).get("/health/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_origin_env_tolerates_trailing_slash(monkeypatch):
    from config.settings import env_origins

    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "http://127.0.0.1:5173/, https://ui.example.com")
    assert env_origins("CORS_ALLOWED_ORIGINS") == ["http://127.0.0.1:5173", "https://ui.example.com"]
