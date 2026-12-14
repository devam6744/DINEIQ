import uuid

from django.conf import settings
from django.db import models


class Table(models.Model):
    """Physical restaurant table addressed by a static QR UUID."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    table_number = models.PositiveIntegerField(unique=True)
    is_active_session = models.BooleanField(default=False)

    class Meta:
        ordering = ["table_number"]

    def __str__(self) -> str:
        return f"Table {self.table_number}"


class TableSession(models.Model):
    """Single dine-in (table set) or takeaway (table null) visit owned by one Customer."""

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        BILL_REQUESTED = "bill_requested", "Bill Requested"
        PAID = "paid", "Paid"
        CLOSED = "closed", "Closed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    table = models.ForeignKey(
        Table,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="sessions",
    )
    customer = models.ForeignKey(
        "accounts.Customer",
        on_delete=models.PROTECT,
        related_name="sessions",
    )
    session_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    join_code = models.CharField(max_length=4, blank=True, default="")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    started_at = models.DateTimeField(auto_now_add=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="closed_sessions",
    )
    close_reason = models.CharField(max_length=255, blank=True, default="")
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="verified_sessions",
    )

    class Meta:
        ordering = ["-started_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["table"],
                condition=models.Q(status__in=["active", "bill_requested"], table__isnull=False),
                name="uniq_open_session_per_table",
            ),
            models.UniqueConstraint(
                fields=["customer"],
                condition=models.Q(status__in=["active", "bill_requested"]),
                name="uniq_open_session_per_customer",
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=["active", "bill_requested", "paid", "closed"]),
                name="chk_tablesession_status",
            ),
        ]

    def __str__(self) -> str:
        kind = f"Table {self.table.table_number}" if self.table_id else "Takeaway"
        return f"{kind} ({self.get_status_display()})"
