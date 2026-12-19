from decimal import Decimal

from django.db.models import F

from accounts.models import Customer

REDEMPTION_POINTS_COST = 100
REDEMPTION_DISCOUNT_INR = Decimal("50.00")
POINTS_EARN_DIVISOR = Decimal("10")


class LoyaltyConflictError(Exception):
    """Raised when customer points balance changed concurrently before settlement."""

    def __init__(self, message: str = "Insufficient loyalty points at payment settlement."):
        super().__init__(message)
        self.code = "LOYALTY_CONFLICT"
        self.message = message
        self.status = 409


def compute_discount(customer_points: int, subtotal: Decimal, redeem_requested: bool) -> tuple[Decimal, int]:
    """Return (discount_inr, points_to_redeem) per BR-29."""
    if redeem_requested and customer_points >= REDEMPTION_POINTS_COST and subtotal >= REDEMPTION_DISCOUNT_INR:
        return REDEMPTION_DISCOUNT_INR, REDEMPTION_POINTS_COST
    return Decimal("0.00"), 0


def compute_points_earned(total_amount: Decimal) -> int:
    """Return integer loyalty points earned: 1 point per Rs 10 of final total (BR-34)."""
    if total_amount <= 0:
        return 0
    return int(total_amount // POINTS_EARN_DIVISOR)


def apply_loyalty_settlement(customer_id: int, points_redeemed: int, points_earned: int) -> int:
    """
    Atomically deduct redeemed points (conditional on >= points_redeemed) and credit earned points.
    Must be called inside settle_bill()'s transaction.atomic() block (BR-30, BR-34).
    """
    if points_redeemed > 0:
        deducted = Customer.objects.filter(
            pk=customer_id,
            loyalty_points__gte=points_redeemed,
        ).update(loyalty_points=F("loyalty_points") - points_redeemed)
        if not deducted:
            raise LoyaltyConflictError()

    if points_earned > 0:
        Customer.objects.filter(pk=customer_id).update(
            loyalty_points=F("loyalty_points") + points_earned
        )

    return (
        Customer.objects.filter(pk=customer_id)
        .values_list("loyalty_points", flat=True)
        .first()
        or 0
    )
