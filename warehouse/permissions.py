"""
Role checks enforced by the API. The UI hides controls too, but this is the real gate:
a direct HTTP call from the wrong role gets 403 no matter what the UI shows.
"""

from rest_framework.permissions import BasePermission

ADMIN = "admin"
AUDITOR = "auditor"
TECHNICIAN = "technician"


class _RolePermission(BasePermission):
    allowed_roles: tuple[str, ...] = ()
    message = "Your role is not allowed to do this."

    def has_permission(self, request, view) -> bool:
        user = request.user
        return bool(user and user.is_authenticated and user.role in self.allowed_roles)


class IsAdmin(_RolePermission):
    allowed_roles = (ADMIN,)
    message = "Only admins can manage users."


class IsAuditorOrAdmin(_RolePermission):
    allowed_roles = (AUDITOR, ADMIN)
    message = "Only auditors and admins can view the dashboard and activity."


class IsTechnicianOrAdmin(_RolePermission):
    allowed_roles = (TECHNICIAN, ADMIN)
    message = "Only technicians and admins can load or unload pallets."
