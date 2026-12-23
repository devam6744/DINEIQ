from django.db import IntegrityError, transaction

from accounts.models import Customer
from orders.models import Feedback, Order, OrderItem


class FeedbackError(Exception):
    """Expected per-item feedback validation, permission, or state error."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def submit_item_feedback(
    customer: Customer,
    *,
    order_item_id,
    rating,
    comment: str = "",
    joined_session_id: str | None = None,
) -> Feedback:
    """
    Record 1-5 rating for a single served non-cancelled OrderItem once (BR-39).
    Owner may rate any item in the session; member only their own; stranger gets 404.
    """
    try:
        oi_pk = int(order_item_id)
    except (TypeError, ValueError):
        raise FeedbackError("INVALID_ORDER_ITEM", "Invalid order item ID.", status=400)

    try:
        parsed_rating = int(rating)
    except (TypeError, ValueError):
        raise FeedbackError("INVALID_RATING", "Rating must be a whole number from 1 to 5.", status=400)

    if parsed_rating < 1 or parsed_rating > 5:
        raise FeedbackError("INVALID_RATING", "Rating must be between 1 and 5.", status=400)

    clean_comment = (comment or "").strip()
    if len(clean_comment) > 500:
        raise FeedbackError("COMMENT_TOO_LONG", "Comment must be 500 characters or fewer.", status=400)

    oi = (
        OrderItem.objects.select_related("order__session")
        .filter(pk=oi_pk)
        .first()
    )
    if oi is None:
        raise FeedbackError("NOT_FOUND", "Order item not found.", status=404)

    order = oi.order
    session = order.session
    is_session_owner = session.customer_id == customer.pk
    is_item_placer = order.placed_by_id == customer.pk
    is_joined_member = bool(joined_session_id and str(joined_session_id) == str(session.id))

    if not is_session_owner and not is_item_placer:
        if is_joined_member:
            raise FeedbackError("FORBIDDEN", "Table members can only rate items they ordered.", status=403)
        raise FeedbackError("NOT_FOUND", "Order item not found.", status=404)

    if order.status != Order.Status.SERVED or oi.is_cancelled:
        raise FeedbackError(
            "NOT_RATEABLE",
            "Only served, non-cancelled items can be rated.",
            status=409,
        )

    with transaction.atomic():
        if Feedback.objects.filter(order_item=oi).exists():
            raise FeedbackError("ALREADY_RATED", "You have already rated this item.", status=409)
        try:
            return Feedback.objects.create(
                session=session,
                order_item=oi,
                rating=parsed_rating,
                comment=clean_comment,
            )
        except IntegrityError as exc:
            raise FeedbackError("ALREADY_RATED", "You have already rated this item.", status=409) from exc
