from decimal import Decimal

from django.conf import settings
from django.db import models


class Order(models.Model):
    """A single customer or staff-assisted order batch inside a TableSession."""

    class OrderType(models.TextChoices):
        DINE_IN = "dine_in", "Dine-In"
        TAKEAWAY = "takeaway", "Takeaway"

    class Status(models.TextChoices):
        AWAITING_KITCHEN = "awaiting_kitchen", "Awaiting Kitchen"
        ACCEPTED = "accepted", "Accepted"
        PREPARING = "preparing", "Preparing"
        READY = "ready", "Ready"
        SERVED = "served", "Served"
        CANCELLED = "cancelled", "Cancelled"

    class CancelledBy(models.TextChoices):
        KITCHEN = "kitchen", "Kitchen"
        CUSTOMER = "customer", "Customer"
        STAFF = "staff", "Staff"
        SYSTEM = "system", "System"

    session = models.ForeignKey(
        "tables.TableSession",
        on_delete=models.PROTECT,
        related_name="orders",
    )
    placed_by = models.ForeignKey(
        "accounts.Customer",
        on_delete=models.PROTECT,
        related_name="orders",
    )
    placed_by_staff = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assisted_orders",
    )
    order_type = models.CharField(max_length=16, choices=OrderType.choices)
    client_request_id = models.UUIDField(unique=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.AWAITING_KITCHEN,
    )
    cancel_reason = models.CharField(max_length=255, blank=True, default="")
    cancelled_by = models.CharField(
        max_length=16,
        choices=CancelledBy.choices,
        blank=True,
        default="",
    )
    accepted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="accepted_orders",
    )
    served_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="served_orders",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    ready_at = models.DateTimeField(null=True, blank=True)
    served_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created_at"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(order_type__in=["dine_in", "takeaway"]),
                name="chk_order_type",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    status__in=["awaiting_kitchen", "accepted", "preparing", "ready", "served", "cancelled"]
                ),
                name="chk_order_status",
            ),
            models.CheckConstraint(
                condition=models.Q(cancelled_by__in=["", "kitchen", "customer", "staff", "system"]),
                name="chk_order_cancelled_by",
            ),
        ]

    def __str__(self) -> str:
        return f"Order #{self.pk} ({self.get_status_display()})"


class OrderItem(models.Model):
    """Line item inside an Order, snapshotting server-side price_at_order."""

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    menu_item = models.ForeignKey(
        "menu.MenuItem",
        on_delete=models.PROTECT,
        related_name="order_items",
    )
    quantity = models.PositiveSmallIntegerField()
    price_at_order = models.DecimalField(max_digits=8, decimal_places=2)
    addon_total = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("0.00"))
    addons_snapshot = models.JSONField(default=list, blank=True)
    note = models.CharField(max_length=200, blank=True, default="")
    is_cancelled = models.BooleanField(default=False)
    cancel_reason = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(quantity__gte=1, quantity__lte=20),
                name="chk_orderitem_qty_1_to_20",
            ),
            models.CheckConstraint(
                condition=models.Q(price_at_order__gt=0),
                name="chk_orderitem_price_gt_0",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.quantity}x item #{self.menu_item_id} on Order #{self.order_id}"


class Bill(models.Model):
    """Single GST-calculated invoice and payment settlement record for a TableSession."""

    class PaymentMethod(models.TextChoices):
        CASH = "cash", "Cash"
        ONLINE = "online", "Online"

    class PaymentStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        PAID = "paid", "Paid"

    session = models.OneToOneField(
        "tables.TableSession",
        on_delete=models.PROTECT,
        related_name="bill",
    )
    invoice_number = models.CharField(max_length=20, unique=True)
    subtotal = models.DecimalField(max_digits=10, decimal_places=2)
    cgst_percent = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal("2.50"))
    sgst_percent = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal("2.50"))
    cgst_amount = models.DecimalField(max_digits=10, decimal_places=2)
    sgst_amount = models.DecimalField(max_digits=10, decimal_places=2)
    discount_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    total_amount = models.DecimalField(max_digits=10, decimal_places=2)
    points_redeemed = models.PositiveIntegerField(default=0)
    points_earned = models.PositiveIntegerField(default=0)
    payment_method = models.CharField(
        max_length=16,
        choices=PaymentMethod.choices,
        blank=True,
        default="",
    )
    payment_status = models.CharField(
        max_length=16,
        choices=PaymentStatus.choices,
        default=PaymentStatus.PENDING,
    )
    marked_paid_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="marked_paid_bills",
    )
    gateway_order_id = models.CharField(max_length=100, blank=True, default="")
    gateway_payment_id = models.CharField(max_length=100, null=True, blank=True, unique=True)
    needs_attention = models.BooleanField(default=False)
    attention_note = models.TextField(blank=True, default="")
    generated_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-generated_at"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(payment_method__in=["", "cash", "online"]),
                name="chk_bill_payment_method",
            ),
            models.CheckConstraint(
                condition=models.Q(payment_status__in=["pending", "paid"]),
                name="chk_bill_payment_status",
            ),
            models.CheckConstraint(
                condition=models.Q(subtotal__gte=0, total_amount__gte=0),
                name="chk_bill_amounts_non_negative",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.invoice_number} (₹{self.total_amount} - {self.payment_status})"


class Feedback(models.Model):
    """Per-item customer rating (1-5) and optional comment after order is served."""

    session = models.ForeignKey(
        "tables.TableSession",
        on_delete=models.PROTECT,
        related_name="feedbacks",
    )
    order_item = models.OneToOneField(
        OrderItem,
        on_delete=models.PROTECT,
        related_name="feedback",
    )
    rating = models.PositiveSmallIntegerField()
    comment = models.CharField(max_length=500, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(rating__gte=1, rating__lte=5),
                name="chk_feedback_rating_1_to_5",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.rating}/5 on OrderItem #{self.order_item_id}"
