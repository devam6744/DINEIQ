from django.contrib.auth.models import AbstractUser, UserManager
from django.core.validators import RegexValidator
from django.db import models


class StaffUserManager(UserManager):
    """Ensure staff users always carry a valid role and superusers default to admin."""

    def create_user(self, username, email=None, password=None, **extra_fields):
        if not extra_fields.get("role"):
            extra_fields["role"] = StaffUser.Role.WAITER
        return super().create_user(username, email=email, password=password, **extra_fields)

    def create_superuser(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault("role", StaffUser.Role.ADMIN)
        return super().create_superuser(username, email=email, password=password, **extra_fields)


class StaffUser(AbstractUser):
    """Authenticated restaurant staff user (admin, waiter, or kitchen)."""

    class Role(models.TextChoices):
        ADMIN = "admin", "Admin"
        WAITER = "waiter", "Waiter"
        KITCHEN = "kitchen", "Kitchen"

    role = models.CharField(max_length=16, choices=Role.choices)

    objects = StaffUserManager()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(role__in=["admin", "waiter", "kitchen"]),
                name="chk_staffuser_role",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.username} ({self.get_role_display()})"


class Customer(models.Model):
    """OTP-verified dining customer identified by a normalised 10-digit phone number."""

    phone_number = models.CharField(
        max_length=10,
        unique=True,
        validators=[RegexValidator(r"^\d{10}$", "Enter a valid 10-digit mobile number.")],
    )
    name = models.CharField(max_length=80, blank=True, default="")
    loyalty_points = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        label = self.name or "New Customer"
        return f"{label} ({self.phone_number})"
