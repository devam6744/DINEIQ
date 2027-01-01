from itertools import combinations

from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from menu.models import MenuItem
from orders.models import Order, OrderItem
from orders.services.expiry import expire_stale
from recommendations.models import ItemCombination
from tables.models import TableSession

ACTIVE_KITCHEN_STATUSES = [
    Order.Status.AWAITING_KITCHEN,
    Order.Status.ACCEPTED,
    Order.Status.PREPARING,
    Order.Status.READY,
]


class KitchenError(Exception):
    """Expected kitchen workflow or state conflict error."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _en_name(menu_item: MenuItem) -> str:
    translations = {t.language_code: t.name for t in menu_item.translations.all()}
    return translations.get("en") or next(iter(translations.values()), f"Item #{menu_item.pk}")


def _ensure_verified_for_kitchen(order: Order) -> None:
    if order.session.table_id is not None and order.session.verified_by_id is None:
        raise KitchenError(
            "TABLE_UNVERIFIED",
            "Waiter must verify this table before kitchen can handle its orders.",
            status=409,
        )


def _badge_for_order(order: Order) -> tuple[str, str]:
    if order.session.table_id is None:
        return f"TAKEAWAY · #{order.pk} · PACK", "takeaway"
    table_num = order.session.table.table_number
    if order.order_type == Order.OrderType.TAKEAWAY:
        return f"DINE-IN · Table {table_num} · PARCEL", "parcel"
    return f"DINE-IN · Table {table_num}", "dine_in"


def serialize_kitchen_order(order: Order, now=None) -> dict:
    now = now or timezone.now()
    age_minutes = max(0, int((now - order.created_at).total_seconds() // 60))
    badge_label, badge_kind = _badge_for_order(order)
    is_takeaway_session = order.session.table_id is None
    is_takeaway_paid = is_takeaway_session and order.session.status == TableSession.Status.PAID

    items = []
    for oi in order.items.all():
        items.append(
            {
                "id": oi.pk,
                "name": _en_name(oi.menu_item),
                "quantity": oi.quantity,
                "note": oi.note,
                "is_cancelled": oi.is_cancelled,
                "cancel_reason": oi.cancel_reason,
            }
        )

    return {
        "id": order.pk,
        "status": order.status,
        "status_label": order.get_status_display(),
        "badge_label": badge_label,
        "badge_kind": badge_kind,
        "header_title": f"Order #{order.pk}" if is_takeaway_session else f"Table {order.session.table.table_number}",
        "age_minutes": age_minutes,
        "is_urgent": age_minutes >= 10,
        "is_takeaway_session": is_takeaway_session,
        "is_takeaway_paid": is_takeaway_paid,
        "can_start_preparing": order.status == Order.Status.ACCEPTED and (not is_takeaway_session or is_takeaway_paid),
        "created_at": order.created_at.isoformat(),
        "items": items,
    }


def get_kitchen_feed_payload() -> dict:
    expire_stale()
    now = timezone.now()

    orders_qs = (
        Order.objects.filter(status__in=ACTIVE_KITCHEN_STATUSES)
        .filter(Q(session__table__isnull=True) | Q(session__verified_by__isnull=False))
        .select_related("session__table")
        .prefetch_related("items__menu_item__translations")
        .order_by("created_at")
    )

    orders = [serialize_kitchen_order(o, now=now) for o in orders_qs]
    counts = {
        "all": len(orders),
        "awaiting_kitchen": sum(1 for o in orders if o["status"] == Order.Status.AWAITING_KITCHEN),
        "accepted": sum(1 for o in orders if o["status"] == Order.Status.ACCEPTED),
        "preparing": sum(1 for o in orders if o["status"] == Order.Status.PREPARING),
        "ready": sum(1 for o in orders if o["status"] == Order.Status.READY),
    }

    menu_items = [
        {
            "id": item.pk,
            "name": _en_name(item),
            "category_name": item.category.name,
            "food_type": item.food_type,
            "is_available": item.is_available,
        }
        for item in MenuItem.objects.select_related("category")
        .prefetch_related("translations")
        .order_by("category__name", "id")
    ]

    return {
        "orders": orders,
        "counts": counts,
        "menu_items": menu_items,
        "server_time": now.isoformat(),
    }


def accept_order(order_id: int, staff_user) -> Order:
    now = timezone.now()
    with transaction.atomic():
        order = (
            Order.objects.select_related("session__table")
            .prefetch_related("items")
            .filter(pk=order_id)
            .first()
        )
        if order is None:
            raise KitchenError("NOT_FOUND", "Order not found.", status=404)

        _ensure_verified_for_kitchen(order)

        changed = Order.objects.filter(
            pk=order.pk,
            status=Order.Status.AWAITING_KITCHEN,
        ).update(
            status=Order.Status.ACCEPTED,
            accepted_by=staff_user,
            accepted_at=now,
        )
        if not changed:
            raise KitchenError(
                "STATE_CONFLICT",
                "Order was already accepted or cancelled. Refreshing feed.",
                status=409,
            )

        # BR-19: increment ItemCombination once per unique non-cancelled item pair (item_a_id < item_b_id)
        unique_item_ids = sorted(
            {oi.menu_item_id for oi in order.items.all() if not oi.is_cancelled}
        )
        for item_a_id, item_b_id in combinations(unique_item_ids, 2):
            combo, _ = ItemCombination.objects.get_or_create(
                item_a_id=item_a_id,
                item_b_id=item_b_id,
                defaults={"count": 0},
            )
            ItemCombination.objects.filter(pk=combo.pk).update(count=F("count") + 1)

        order.refresh_from_db()
        return order


def reject_order(order_id: int, staff_user, reason: str) -> Order:
    clean_reason = (reason or "").strip()
    if not clean_reason:
        raise KitchenError("REASON_REQUIRED", "A rejection reason is required.", status=400)

    with transaction.atomic():
        order = Order.objects.select_related("session").filter(pk=order_id).first()
        if order is None:
            raise KitchenError("NOT_FOUND", "Order not found.", status=404)

        _ensure_verified_for_kitchen(order)

        changed = Order.objects.filter(
            pk=order.pk,
            status=Order.Status.AWAITING_KITCHEN,
        ).update(
            status=Order.Status.CANCELLED,
            cancelled_by=Order.CancelledBy.KITCHEN,
            cancel_reason=clean_reason[:255],
        )
        if not changed:
            raise KitchenError("STATE_CONFLICT", "Order can no longer be rejected.", status=409)

        if order.session.status == TableSession.Status.BILL_REQUESTED:
            TableSession.objects.filter(
                pk=order.session_id,
                status=TableSession.Status.BILL_REQUESTED,
            ).update(status=TableSession.Status.ACTIVE)

        order.refresh_from_db()
        return order


def start_preparing(order_id: int, staff_user) -> Order:
    with transaction.atomic():
        order = Order.objects.select_related("session").filter(pk=order_id).first()
        if order is None:
            raise KitchenError("NOT_FOUND", "Order not found.", status=404)

        _ensure_verified_for_kitchen(order)

        # BR-23 & T-09: takeaway-session orders stay locked until paid
        if order.session.table_id is None and order.session.status != TableSession.Status.PAID:
            raise KitchenError(
                "TAKEAWAY_UNPAID",
                "Takeaway order must be paid before kitchen can start preparing.",
                status=409,
            )

        changed = Order.objects.filter(
            pk=order.pk,
            status=Order.Status.ACCEPTED,
        ).update(status=Order.Status.PREPARING)
        if not changed:
            raise KitchenError("STATE_CONFLICT", "Order must be in Accepted state first.", status=409)

        order.refresh_from_db()
        return order


def mark_ready(order_id: int, staff_user) -> Order:
    now = timezone.now()
    with transaction.atomic():
        order = Order.objects.select_related("session").filter(pk=order_id).first()
        if order is None:
            raise KitchenError("NOT_FOUND", "Order not found.", status=404)

        _ensure_verified_for_kitchen(order)

        # BR-23 & T-09: takeaway-session orders stay locked until paid
        if order.session.table_id is None and order.session.status != TableSession.Status.PAID:
            raise KitchenError(
                "TAKEAWAY_UNPAID",
                "Takeaway order must be paid before kitchen can mark it ready.",
                status=409,
            )

        changed = Order.objects.filter(
            pk=order.pk,
            status__in=[Order.Status.ACCEPTED, Order.Status.PREPARING],
        ).update(status=Order.Status.READY, ready_at=now)
        if not changed:
            raise KitchenError("STATE_CONFLICT", "Order must be Accepted or Preparing before marking Ready.", status=409)

        order.refresh_from_db()
        return order


def cancel_order_item(item_id: int, staff_user, reason: str) -> dict:
    clean_reason = (reason or "").strip()
    if not clean_reason:
        raise KitchenError("REASON_REQUIRED", "A cancellation reason is required.", status=400)

    with transaction.atomic():
        oi = (
            OrderItem.objects.select_related("order__session")
            .filter(pk=item_id)
            .first()
        )
        if oi is None:
            raise KitchenError("NOT_FOUND", "Order item not found.", status=404)

        order = oi.order
        _ensure_verified_for_kitchen(order)

        if order.session.table_id is None and order.session.status == TableSession.Status.PAID:
            raise KitchenError(
                "PAID_TAKEAWAY_LOCKED",
                "Paid takeaway orders cannot be cancelled in app.",
                status=409,
            )

        if order.status in (Order.Status.SERVED, Order.Status.CANCELLED):
            raise KitchenError("STATE_CONFLICT", "Order is already served or cancelled.", status=409)

        changed = OrderItem.objects.filter(pk=oi.pk, is_cancelled=False).update(
            is_cancelled=True,
            cancel_reason=clean_reason[:255],
        )
        if not changed:
            raise KitchenError("STATE_CONFLICT", "Item was already cancelled.", status=409)

        order_cancelled = False
        if not OrderItem.objects.filter(order=order, is_cancelled=False).exists():
            Order.objects.filter(pk=order.pk).exclude(
                status__in=[Order.Status.SERVED, Order.Status.CANCELLED]
            ).update(
                status=Order.Status.CANCELLED,
                cancelled_by=Order.CancelledBy.KITCHEN,
                cancel_reason=clean_reason[:255],
            )
            order_cancelled = True

        if order.session.status == TableSession.Status.BILL_REQUESTED:
            TableSession.objects.filter(
                pk=order.session_id,
                status=TableSession.Status.BILL_REQUESTED,
            ).update(status=TableSession.Status.ACTIVE)

        return {"item_id": oi.pk, "order_id": order.pk, "order_cancelled": order_cancelled}


def toggle_menu_item_availability(menu_item_id: int) -> dict:
    with transaction.atomic():
        item = MenuItem.objects.filter(pk=menu_item_id).first()
        if item is None:
            raise KitchenError("NOT_FOUND", "Menu item not found.", status=404)
        item.is_available = not item.is_available
        item.save(update_fields=["is_available"])
        return {"menu_item_id": item.pk, "is_available": item.is_available}
