import uuid
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.models import Customer, StaffUser
from complaints.models import Complaint, ComplaintCategory
from complaints.services import serialize_session_complaint, session_can_complain
from menu.models import MenuAddOn, MenuItem
from menu.services.catalog import normalize_language
from orders.models import Bill, Feedback, Order, OrderItem
from orders.services.billing import serialize_bill
from tables.models import TableSession

MAX_LINES_PER_ORDER = 30
MAX_QTY_PER_LINE = 20
MAX_NOTE_LENGTH = 200
CUSTOMER_CANCEL_WINDOW_SECONDS = 120


class OrderingError(Exception):
    """Expected ordering validation or state conflict error."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _item_display_name(menu_item: MenuItem, lang: str = "en") -> str:
    translations = {t.language_code: t for t in menu_item.translations.all()}
    chosen = translations.get(lang) or translations.get("en")
    return chosen.name if chosen else f"Item #{menu_item.pk}"


def serialize_order(
    order: Order,
    customer: Customer | None = None,
    is_owner: bool = False,
    lang: str = "en",
) -> dict:
    lang = normalize_language(lang)
    items_data = []
    subtotal = Decimal("0.00")
    can_rate_order = (
        order.status == Order.Status.SERVED
        and customer is not None
        and (is_owner or order.placed_by_id == customer.pk)
    )
    for oi in order.items.all():
        line_total = oi.price_at_order * oi.quantity
        if not oi.is_cancelled:
            subtotal += line_total
        try:
            fb = oi.feedback
        except Feedback.DoesNotExist:
            fb = None
        addons_list = [
            {
                "id": a.get("id"),
                "name": (a.get("name_hi") or a.get("name") or "") if lang == "hi" else (a.get("name") or ""),
                "price": str(a.get("price") or "0.00"),
            }
            for a in (oi.addons_snapshot or [])
        ]
        items_data.append(
            {
                "id": oi.pk,
                "menu_item_id": oi.menu_item_id,
                "name": _item_display_name(oi.menu_item, lang=lang),
                "quantity": oi.quantity,
                "price_at_order": f"{oi.price_at_order:.2f}",
                "addon_total": f"{oi.addon_total:.2f}",
                "addons": addons_list,
                "line_total": f"{line_total:.2f}",
                "note": oi.note,
                "is_cancelled": oi.is_cancelled,
                "cancel_reason": oi.cancel_reason,
                "can_rate": can_rate_order and not oi.is_cancelled and fb is None,
                "feedback": {"rating": fb.rating, "comment": fb.comment} if fb else None,
            }
        )

    elapsed_secs = max(0.0, (timezone.now() - order.created_at).total_seconds())
    cancel_seconds_left = max(0, int(CUSTOMER_CANCEL_WINDOW_SECONDS - elapsed_secs))
    can_cancel = (
        order.status in (Order.Status.AWAITING_KITCHEN, Order.Status.ACCEPTED)
        and cancel_seconds_left > 0
        and customer is not None
        and (is_owner or order.placed_by_id == customer.pk)
    )
    return {
        "id": order.pk,
        "order_type": order.order_type,
        "status": order.status,
        "status_label": order.get_status_display(),
        "cancel_reason": order.cancel_reason,
        "cancelled_by": order.cancelled_by,
        "placed_by_name": order.placed_by.name or order.placed_by.phone_number,
        "is_mine": customer is not None and order.placed_by_id == customer.pk,
        "can_cancel": can_cancel,
        "cancel_seconds_left": cancel_seconds_left,
        "subtotal": f"{subtotal:.2f}",
        "created_at": order.created_at.isoformat(),
        "items": items_data,
    }


def place_order(
    session: TableSession,
    customer: Customer,
    raw_items: list,
    order_type: str,
    client_request_id: str | uuid.UUID,
    staff_user: StaffUser | None = None,
) -> tuple[Order, bool]:
    """
    Create an Order atomically using server-side MenuItem prices & availability (BR-11..15, BR-22, T-03, T-04).
    Returns (order, created).
    """
    try:
        req_uuid = uuid.UUID(str(client_request_id))
    except (ValueError, TypeError, AttributeError):
        raise OrderingError("INVALID_REQUEST_ID", "Invalid client_request_id UUID.", status=400)

    # BR-13 / T-04: idempotency check before state/cart validation
    existing = (
        Order.objects.prefetch_related("items__menu_item__translations")
        .select_related("placed_by")
        .filter(client_request_id=req_uuid)
        .first()
    )
    if existing is not None:
        if existing.session_id != session.id:
            raise OrderingError(
                "REQUEST_ID_CONFLICT",
                "This request ID already belongs to a different session.",
                status=409,
            )
        return existing, False

    if session.status != TableSession.Status.ACTIVE:
        raise OrderingError(
            "SESSION_NOT_ACTIVE",
            "New orders can only be placed while the session is active.",
            status=409,
        )

    if session.table_id is None:
        resolved_type = Order.OrderType.TAKEAWAY
    else:
        resolved_type = (order_type or Order.OrderType.DINE_IN).strip()
        if resolved_type not in (Order.OrderType.DINE_IN, Order.OrderType.TAKEAWAY):
            raise OrderingError("INVALID_ORDER_TYPE", "Order type must be dine_in or takeaway.", status=400)

    if not isinstance(raw_items, list) or len(raw_items) == 0:
        raise OrderingError("EMPTY_CART", "Add at least one dish before placing an order.", status=400)
    if len(raw_items) > MAX_LINES_PER_ORDER:
        raise OrderingError(
            "TOO_MANY_LINES",
            f"An order can contain at most {MAX_LINES_PER_ORDER} line items.",
            status=400,
        )

    parsed_lines: list[tuple[int, int, str, list[int]]] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            raise OrderingError("INVALID_ITEM", "Each cart line must be an object.", status=400)
        try:
            item_id = int(raw.get("menu_item_id"))
            qty = int(raw.get("quantity"))
        except (TypeError, ValueError):
            raise OrderingError("INVALID_ITEM", "Invalid menu item ID or quantity.", status=400)

        if qty < 1 or qty > MAX_QTY_PER_LINE:
            raise OrderingError(
                "INVALID_QUANTITY",
                f"Quantity per line must be between 1 and {MAX_QTY_PER_LINE}.",
                status=400,
            )
        note = str(raw.get("note") or "").strip()
        if len(note) > MAX_NOTE_LENGTH:
            raise OrderingError(
                "NOTE_TOO_LONG",
                f"Cooking note must be {MAX_NOTE_LENGTH} characters or fewer.",
                status=400,
            )
        raw_addons = raw.get("addon_ids") or []
        addon_ids: list[int] = []
        if isinstance(raw_addons, list):
            for aid in raw_addons:
                try:
                    addon_ids.append(int(aid))
                except (TypeError, ValueError):
                    raise OrderingError("INVALID_ADDON", "Invalid add-on ID.", status=400)
        parsed_lines.append((item_id, qty, note, list(dict.fromkeys(addon_ids))))

    item_ids = list({line[0] for line in parsed_lines})
    all_addon_ids = list({aid for line in parsed_lines for aid in line[3]})

    with transaction.atomic():
        # Re-check idempotency inside transaction for simultaneous double-taps
        existing_in_tx = (
            Order.objects.prefetch_related("items__menu_item__translations")
            .select_related("placed_by")
            .filter(client_request_id=req_uuid)
            .first()
        )
        if existing_in_tx is not None:
            if existing_in_tx.session_id != session.id:
                raise OrderingError("REQUEST_ID_CONFLICT", "Request ID belongs to another session.", status=409)
            return existing_in_tx, False

        menu_map = {
            m.pk: m
            for m in MenuItem.objects.prefetch_related("translations").filter(pk__in=item_ids)
        }
        missing = [str(mid) for mid in item_ids if mid not in menu_map]
        if missing:
            raise OrderingError("INVALID_ITEM", "One or more selected menu items do not exist.", status=400)

        unavailable_names = [
            _item_display_name(menu_map[mid], "en")
            for mid in item_ids
            if not menu_map[mid].is_available
        ]
        if unavailable_names:
            raise OrderingError(
                "ITEM_UNAVAILABLE",
                f"Currently out of stock: {', '.join(unavailable_names)}. Remove unavailable items to continue.",
                status=409,
            )

        try:
            order = Order.objects.create(
                session=session,
                placed_by=customer,
                placed_by_staff=staff_user,
                order_type=resolved_type,
                client_request_id=req_uuid,
                status=Order.Status.AWAITING_KITCHEN,
            )
        except IntegrityError:
            dup = Order.objects.filter(client_request_id=req_uuid).first()
            if dup and dup.session_id == session.id:
                return dup, False
            raise OrderingError("REQUEST_ID_CONFLICT", "Duplicate client_request_id.", status=409)

        addon_map = {
            a.pk: a
            for a in MenuAddOn.objects.filter(pk__in=all_addon_ids, is_available=True)
        } if all_addon_ids else {}

        order_items = []
        for mid, qty, note, addon_ids in parsed_lines:
            menu_obj = menu_map[mid]
            addon_total = Decimal("0.00")
            addons_snapshot = []
            for aid in addon_ids:
                addon = addon_map.get(aid)
                if addon is None or addon.menu_item_id != mid:
                    raise OrderingError(
                        "INVALID_ADDON",
                        "Selected add-on is unavailable or does not belong to this dish.",
                        status=400,
                    )
                addon_total += addon.price
                addons_snapshot.append(
                    {
                        "id": addon.pk,
                        "name": addon.name,
                        "name_hi": addon.name_hi,
                        "price": f"{addon.price:.2f}",
                    }
                )
            unit_price = (menu_obj.price + addon_total).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            order_items.append(
                OrderItem(
                    order=order,
                    menu_item=menu_obj,
                    quantity=qty,
                    price_at_order=unit_price,  # T-03: always authoritative server price
                    addon_total=addon_total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                    addons_snapshot=addons_snapshot,
                    note=note,
                )
            )
        OrderItem.objects.bulk_create(order_items)

        order = (
            Order.objects.prefetch_related("items__menu_item__translations")
            .select_related("placed_by")
            .get(pk=order.pk)
        )
        return order, True


def cancel_customer_order(
    order_id: int,
    session: TableSession,
    customer: Customer,
    is_owner: bool,
    reason: str = "",
) -> Order:
    """Cancel an order within the 2-minute window (owner: any in session; member: own only)."""
    order = Order.objects.filter(pk=order_id, session=session).first()
    if order is None:
        raise OrderingError("NOT_FOUND", "Order not found.", status=404)

    if not is_owner and order.placed_by_id != customer.pk:
        raise OrderingError("FORBIDDEN", "Table members can only cancel their own orders.", status=403)

    if session.status == TableSession.Status.PAID:
        raise OrderingError("ORDER_ALREADY_PAID", "Paid orders cannot be cancelled.", status=409)

    if timezone.now() - order.created_at > timedelta(seconds=CUSTOMER_CANCEL_WINDOW_SECONDS):
        raise OrderingError(
            "CANCEL_WINDOW_EXPIRED",
            "Orders can only be cancelled within 2 minutes of placing.",
            status=409,
        )

    clean_reason = (reason or "Cancelled by customer").strip()[:255]
    changed = Order.objects.filter(
        pk=order.pk,
        status__in=[Order.Status.AWAITING_KITCHEN, Order.Status.ACCEPTED],
    ).update(
        status=Order.Status.CANCELLED,
        cancelled_by=Order.CancelledBy.CUSTOMER,
        cancel_reason=clean_reason,
    )
    if not changed:
        raise OrderingError(
            "ORDER_ALREADY_HANDLED",
            "This order is already ready/served or cancelled and cannot be cancelled now.",
            status=409,
        )

    return (
        Order.objects.prefetch_related("items__menu_item__translations")
        .select_related("placed_by")
        .get(pk=order.pk)
    )


def get_session_status_payload(
    session: TableSession,
    customer: Customer,
    is_owner: bool,
    lang: str = "en",
) -> dict:
    """Return full session + order timeline snapshot for customer polling (BR-50, section 10)."""
    lang = normalize_language(lang)
    orders_qs = (
        session.orders.select_related("placed_by")
        .prefetch_related("items__menu_item__translations", "items__feedback")
        .order_by("-created_at")
    )
    orders_data = [
        serialize_order(o, customer=customer, is_owner=is_owner, lang=lang)
        for o in orders_qs
    ]
    running_subtotal = sum(
        (Decimal(o["subtotal"]) for o in orders_data if o["status"] != Order.Status.CANCELLED),
        Decimal("0.00"),
    )
    is_verified = session.table_id is None or session.verified_by_id is not None
    bill_obj = Bill.objects.filter(session=session).first()
    non_cancelled_orders = [o for o in orders_data if o["status"] != Order.Status.CANCELLED]
    if session.table_id is not None:
        can_request_bill = (
            is_owner
            and session.status == TableSession.Status.ACTIVE
            and len(non_cancelled_orders) > 0
            and all(o["status"] == Order.Status.SERVED for o in non_cancelled_orders)
        )
    else:
        can_request_bill = (
            is_owner
            and session.status == TableSession.Status.ACTIVE
            and not any(o["status"] == Order.Status.AWAITING_KITCHEN for o in non_cancelled_orders)
            and any(
                o["status"] in (Order.Status.ACCEPTED, Order.Status.PREPARING, Order.Status.READY, Order.Status.SERVED)
                for o in non_cancelled_orders
            )
        )

    session_complaints = [
        serialize_session_complaint(c)
        for c in session.complaints.select_related("category").order_by("-raised_at")
    ]
    categories_data = [
        {
            "id": cat.pk,
            "name": cat.name,
            "is_service_request": cat.is_service_request,
        }
        for cat in ComplaintCategory.objects.order_by("-is_service_request", "name")
    ]
    has_open_call_waiter = any(
        c["is_service_request"] and c["status"] in (Complaint.Status.OPEN, Complaint.Status.ACKNOWLEDGED)
        for c in session_complaints
    )

    return {
        "session_id": str(session.id),
        "status": session.status,
        "is_dine_in": session.table_id is not None,
        "table_number": session.table.table_number if session.table_id else None,
        "is_owner": is_owner,
        "table_verified": is_verified,
        "running_subtotal": f"{running_subtotal:.2f}",
        "customer_loyalty_points": customer.loyalty_points,
        "can_request_bill": can_request_bill,
        "can_complain": session_can_complain(session),
        "has_open_call_waiter": has_open_call_waiter,
        "complaints": session_complaints,
        "complaint_categories": categories_data,
        "payment_provider": getattr(settings, "PAYMENT_PROVIDER", "mock").strip().lower(),
        "bill": serialize_bill(bill_obj) if bill_obj else None,
        "orders": orders_data,
    }
