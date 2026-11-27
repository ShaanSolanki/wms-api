from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    """A warehouse user. Exactly one role; `is_active=False` means access removed."""

    class Role(models.TextChoices):
        ADMIN = "admin", "Admin"
        AUDITOR = "auditor", "Auditor"
        TECHNICIAN = "technician", "Technician"

    role = models.CharField(max_length=20, choices=Role.choices, default=Role.TECHNICIAN)

    @property
    def is_admin_role(self) -> bool:
        return self.role == self.Role.ADMIN

    def __str__(self) -> str:
        return f"{self.username} ({self.role})"
