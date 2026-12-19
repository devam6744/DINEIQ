import uuid

from django.db import transaction
from django.utils import timezone

from accounts.models import Customer, StaffUser
from accounts.services.otp import OtpError, normalize_phone
from complaints.models import Complaint
from menu.models import MenuItem
from orders.models import Bill, Order
from orders.services.expiry import expire_stale
from orders.services.ordering import OrderingError, place_order
from tables.models import Table, TableSession
from tables.services.sessions import (
    OPEN_SESSION_STATUSES,
    SessionError,
    force_close_session,
    get_table_open_session,
    start_dinein_session,
    start_takeaway_session,
)


class WaiterError(Exception):
    """Expected waiter workflow or state conflict error."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _en_name(menu_item: MenuItem) -> str:
    translations = {t.language_code: t.name for t in menu_item.translations.all()}
    return translations.get("en") or next(iter(translations.values()), f"Item #{menu_item.pk}")


def get_waiter_feed_payload() -> dict:
    """Return live prioritized waiter floor queue, counts, active tables, and open takeaway sessions."""
    expire_stale()
    now = timezone.now()

    # 1. Unverified dine-in sessions (BR-50, BR-51: oldest first, urgent >= 3 min)
    unverified_qs = (
        TableSession.objects.filter(
            table__isnull=False,
            verified_by__isnull=True,
            status__in=OPEN_SESSION_STATUSES,
        )
        .select_related("table", "customer")
        .prefetch_related("orders__items__menu_item__translations")
        .order_by("started_at")
    )
    verifications = []
    for sess in unverified_qs:
        age_minutes = max(0, int((now - sess.started_at).total_seconds() // 60))
        pending_orders = [
            o for o in sess.orders.all() if o.status != Order.Status.CANCELLED
        ]
        preview_items = []
        for ord_obj in pending_orders:
            for oi in ord_obj.items.all():
                if not oi.is_cancelled:
                    preview_items.append(f"{oi.quantity}× {_en_name(oi.menu_item)}")
        verifications.append(
            {
                "session_id": str(sess.id),
                "table_number": sess.table.table_number,
                "customer_name": sess.customer.name or sess.customer.phone_number,
                "join_code": sess.join_code,
                "age_minutes": age_minutes,
                "is_urgent": age_minutes >= 3,
                "pending_order_count": len(pending_orders),
                "preview_items": preview_items[:6],
                "started_at": sess.started_at.isoformat(),
            }
        )

    # 2. Ready orders to serve or hand over (BR-26, Section 8.4)
    ready_qs = (
        Order.objects.filter(status=Order.Status.READY)
        .select_related("session__table", "placed_by")
        .prefetch_related("items__menu_item__translations")
        .order_by("ready_at", "created_at")
    )
    ready_orders = []
    for ord_obj in ready_qs:
        ref_time = ord_obj.ready_at or ord_obj.created_at
        ready_minutes = max(0, int((now - ref_time).total_seconds() // 60))
        is_takeaway_session = ord_obj.session.table_id is None
        is_parcel = ord_obj.order_type == Order.OrderType.TAKEAWAY
        if is_takeaway_session:
            badge_label = f"TAKEAWAY · #{ord_obj.pk}"
            badge_kind = "takeaway"
            location_label = f"Takeaway Token #{ord_obj.pk}"
        elif is_parcel:
            badge_label = f"PARCEL · Table {ord_obj.session.table.table_number}"
            badge_kind = "parcel"
            location_label = f"Table {ord_obj.session.table.table_number} · Order #{ord_obj.pk}"
        else:
            badge_label = f"DINE-IN · Table {ord_obj.session.table.table_number}"
            badge_kind = "dine_in"
            location_label = f"Table {ord_obj.session.table.table_number} · Order #{ord_obj.pk}"

        items = [
            {"name": _en_name(oi.menu_item), "quantity": oi.quantity, "note": oi.note}
            for oi in ord_obj.items.all()
            if not oi.is_cancelled
        ]
        ready_orders.append(
            {
                "id": ord_obj.pk,
                "badge_label": badge_label,
                "badge_kind": badge_kind,
                "location_label": location_label,
                "customer_name": ord_obj.placed_by.name or ord_obj.placed_by.phone_number,
                "is_takeaway_session": is_takeaway_session,
                "action_label": "Mark Picked Up" if is_takeaway_session else "Mark Served",
                "ready_minutes": ready_minutes,
                "items": items,
            }
        )

    # 3. Open & acknowledged service requests / complaints (BR-41..43)
    complaints_qs = (
        Complaint.objects.filter(status__in=[Complaint.Status.OPEN, Complaint.Status.ACKNOWLEDGED])
        .select_related("session__table", "session__customer", "category")
        .order_by("raised_at")
    )
    complaints = []
    for comp in complaints_qs:
        age_minutes = max(0, int((now - comp.raised_at).total_seconds() // 60))
        loc = (
            f"Table {comp.session.table.table_number}"
            if comp.session.table_id
            else f"Takeaway ({comp.session.customer.name or comp.session.customer.phone_number})"
        )
        complaints.append(
            {
                "id": comp.pk,
                "category_name": comp.category.name,
                "is_service_request": comp.category.is_service_request,
                "status": comp.status,
                "location_label": loc,
                "description": comp.description,
                "age_minutes": age_minutes,
                "is_urgent": age_minutes >= 5,
            }
        )

    # 4. Pending bills (ready for Phase 7 Mark Paid / Print Bill wiring)
    bills_qs = (
        Bill.objects.filter(
            payment_status=Bill.PaymentStatus.PENDING,
            session__status=TableSession.Status.BILL_REQUESTED,
        )
        .select_related("session__table", "session__customer")
        .order_by("generated_at")
    )
    cash_bills = []
    for bill in bills_qs:
        loc = (
            f"Table {bill.session.table.table_number}"
            if bill.session.table_id
            else f"Takeaway ({bill.session.customer.name or bill.session.customer.phone_number})"
        )
        cash_bills.append(
            {
                "id": bill.pk,
                "invoice_number": bill.invoice_number,
                "location_label": loc,
                "total_amount": f"{bill.total_amount:.2f}",
                "payment_method": bill.payment_method or "cash",
            }
        )

    # 5. Table status board + active orders summary
    open_sessions = list(
        TableSession.objects.filter(status__in=OPEN_SESSION_STATUSES)
        .select_related("table", "customer", "verified_by")
        .prefetch_related("orders")
        .order_by("started_at")
    )
    session_by_table = {s.table_id: s for s in open_sessions if s.table_id is not None}

    tables_data = []
    for table in Table.objects.order_by("table_number"):
        sess = session_by_table.get(table.pk)
        if sess is None:
            tables_data.append(
                {
                    "table_id": str(table.id),
                    "table_number": table.table_number,
                    "occupied": False,
                    "session_id": None,
                    "status_label": "Free",
                    "verified": False,
                    "active_orders": 0,
                    "customer_name": "",
                    "join_code": "",
                }
            )
        else:
            active_orders = [o for o in sess.orders.all() if o.status != Order.Status.CANCELLED]
            active_count = len(active_orders)
            is_assisted = any(o.placed_by_staff_id is not None for o in sess.orders.all())
            can_request_assisted_bill = (
                is_assisted
                and sess.status == TableSession.Status.ACTIVE
                and active_count > 0
                and all(o.status == Order.Status.SERVED for o in active_orders)
            )
            tables_data.append(
                {
                    "table_id": str(table.id),
                    "table_number": table.table_number,
                    "occupied": True,
                    "session_id": str(sess.id),
                    "status_label": "Bill Requested"
                    if sess.status == TableSession.Status.BILL_REQUESTED
                    else ("Verified" if sess.verified_by_id else "Awaiting Verify"),
                    "verified": sess.verified_by_id is not None,
                    "active_orders": active_count,
                    "is_assisted": is_assisted,
                    "can_request_assisted_bill": can_request_assisted_bill,
                    "customer_name": sess.customer.name or sess.customer.phone_number,
                    "join_code": sess.join_code,
                }
            )

    total_queue = len(verifications) + len(ready_orders) + len(complaints) + len(cash_bills)
    return {
        "verifications": verifications,
        "ready_orders": ready_orders,
        "complaints": complaints,
        "cash_bills": cash_bills,
        "tables": tables_data,
        "counts": {
            "all": total_queue,
            "verify": len(verifications),
            "serve": len(ready_orders),
            "complaints": len(complaints),
            "cash": len(cash_bills),
            "tables": len(tables_data),
        },
        "server_time": now.isoformat(),
    }


def verify_table_session(session_id, staff_user: StaffUser) -> TableSession:
    """Verify a dine-in TableSession once so kitchen can see and accept its orders (BR-50, T-19)."""
    with transaction.atomic():
        session = (
            TableSession.objects.select_related("table")
            .filter(pk=session_id)
            .first()
        )
        if session is None:
            raise WaiterError("NOT_FOUND", "Table session not found.", status=404)
        if session.table_id is None:
            raise WaiterError("NOT_DINE_IN", "Takeaway sessions do not require verification.", status=400)

        changed = TableSession.objects.filter(
            pk=session.pk,
            table__isnull=False,
            verified_by__isnull=True,
            status__in=OPEN_SESSION_STATUSES,
        ).update(verified_by=staff_user)
        if not changed:
            raise WaiterError(
                "STATE_CONFLICT",
                "Table session was already verified or closed. Refreshing queue.",
                status=409,
            )

        session.refresh_from_db()
        return session


def reject_table_session(session_id, staff_user: StaffUser, reason: str) -> TableSession:
    """Reject an unverified dine-in session with mandatory reason, cancelling orders & freeing table (BR-51, T-20)."""
    clean_reason = (reason or "").strip()
    if not clean_reason:
        raise WaiterError("REASON_REQUIRED", "A rejection reason is required.", status=400)

    with transaction.atomic():
        session = TableSession.objects.select_related("table").filter(pk=session_id).first()
        if session is None:
            raise WaiterError("NOT_FOUND", "Table session not found.", status=404)
        if session.table_id is None:
            raise WaiterError("NOT_DINE_IN", "Only dine-in sessions use table verification.", status=400)
        if session.status not in OPEN_SESSION_STATUSES:
            raise WaiterError("STATE_CONFLICT", "Table session is already closed or paid.", status=409)
        if session.verified_by_id is not None:
            raise WaiterError(
                "STATE_CONFLICT",
                "Table is already verified; use Close Table if guests left.",
                status=409,
            )

        try:
            return force_close_session(session.pk, staff_user, clean_reason)
        except SessionError as exc:
            raise WaiterError(exc.code, exc.message, status=exc.status) from exc


def mark_order_served(order_id: int, staff_user: StaffUser) -> Order:
    """Transition a READY order to SERVED atomically."""
    now = timezone.now()
    with transaction.atomic():
        order = Order.objects.filter(pk=order_id).first()
        if order is None:
            raise WaiterError("NOT_FOUND", "Order not found.", status=404)

        changed = Order.objects.filter(
            pk=order.pk,
            status=Order.Status.READY,
        ).update(
            status=Order.Status.SERVED,
            served_by=staff_user,
            served_at=now,
        )
        if not changed:
            raise WaiterError(
                "STATE_CONFLICT",
                "Only Ready orders can be marked served. Refreshing queue.",
                status=409,
            )

        order.refresh_from_db()
        return order


def place_assisted_order(
    *,
    staff_user: StaffUser,
    raw_phone: str,
    customer_name: str,
    mode: str,
    table_id: str | None,
    raw_items: list,
    order_type: str,
    client_request_id: str,
) -> tuple[TableSession, Order, bool]:
    """
    Create/lookup customer, open (and auto-verify if dine-in) session, and place staff-assisted order (BR-44, BR-50).
    """
    expire_stale()
    try:
        phone = normalize_phone(raw_phone)
    except OtpError as exc:
        raise WaiterError(exc.code, exc.message, status=exc.status) from exc

    clean_name = (customer_name or "").strip()
    if not clean_name:
        raise WaiterError("NAME_REQUIRED", "Customer name is required for assisted orders.", status=400)
    if len(clean_name) > 80:
        raise WaiterError("NAME_TOO_LONG", "Customer name must be 80 characters or fewer.", status=400)

    resolved_mode = (mode or "dine_in").strip()
    if resolved_mode not in ("dine_in", "takeaway"):
        raise WaiterError("INVALID_MODE", "Mode must be dine_in or takeaway.", status=400)

    with transaction.atomic():
        customer, _ = Customer.objects.get_or_create(
            phone_number=phone,
            defaults={"name": clean_name},
        )
        if not customer.name:
            customer.name = clean_name
            customer.save(update_fields=["name"])

        if resolved_mode == "dine_in":
            if not table_id:
                raise WaiterError("TABLE_REQUIRED", "Select a table for dine-in assisted orders.", status=400)
            try:
                table_uuid = uuid.UUID(str(table_id))
            except (ValueError, TypeError, AttributeError):
                raise WaiterError("INVALID_TABLE_ID", "Invalid table identifier.", status=400)
            table = Table.objects.filter(pk=table_uuid).first()
            if table is None:
                raise WaiterError("NOT_FOUND", "Selected table was not found.", status=404)

            table_open = get_table_open_session(table)
            if table_open is not None:
                if table_open.customer_id != customer.pk:
                    raise WaiterError(
                        "TABLE_OCCUPIED",
                        f"Table {table.table_number} already has an open session for another customer.",
                        status=409,
                    )
                session = table_open
                if session.verified_by_id is None:
                    TableSession.objects.filter(pk=session.pk, verified_by__isnull=True).update(
                        verified_by=staff_user
                    )
                    session.refresh_from_db()
            else:
                try:
                    session = start_dinein_session(customer, table)
                except SessionError as exc:
                    raise WaiterError(exc.code, exc.message, status=exc.status) from exc
                TableSession.objects.filter(pk=session.pk).update(verified_by=staff_user)
                session.refresh_from_db()
        else:
            try:
                session = start_takeaway_session(customer)
            except SessionError as exc:
                raise WaiterError(exc.code, exc.message, status=exc.status) from exc

        try:
            order, created = place_order(
                session=session,
                customer=customer,
                raw_items=raw_items,
                order_type=order_type,
                client_request_id=client_request_id,
                staff_user=staff_user,
            )
        except OrderingError as exc:
            raise WaiterError(exc.code, exc.message, status=exc.status) from exc

        return session, order, created


def acknowledge_complaint(complaint_id: int, staff_user: StaffUser) -> Complaint:
    """Transition an OPEN service request or complaint to ACKNOWLEDGED (Section 6.3, BR-43)."""
    now = timezone.now()
    with transaction.atomic():
        comp = Complaint.objects.filter(pk=complaint_id).first()
        if comp is None:
            raise WaiterError("NOT_FOUND", "Request or complaint not found.", status=404)

        changed = Complaint.objects.filter(
            pk=comp.pk,
            status=Complaint.Status.OPEN,
        ).update(
            status=Complaint.Status.ACKNOWLEDGED,
            acknowledged_by=staff_user,
            acknowledged_at=now,
        )
        if not changed:
            raise WaiterError(
                "STATE_CONFLICT",
                "Request is already acknowledged or resolved.",
                status=409,
            )
        comp.refresh_from_db()
        return comp


def resolve_complaint(complaint_id: int, staff_user: StaffUser, resolution_note: str) -> Complaint:
    """Resolve a complaint or service request (Section 6.3 & BR-43)."""
    clean_note = (resolution_note or "").strip()
    now = timezone.now()

    with transaction.atomic():
        comp = Complaint.objects.select_related("category").filter(pk=complaint_id).first()
        if comp is None:
            raise WaiterError("NOT_FOUND", "Request or complaint not found.", status=404)

        if not comp.category.is_service_request and not clean_note:
            raise WaiterError(
                "NOTE_REQUIRED",
                "A resolution note is required when resolving a complaint.",
                status=400,
            )

        allowed_statuses = (
            [Complaint.Status.ACKNOWLEDGED, Complaint.Status.OPEN]
            if staff_user.role == StaffUser.Role.ADMIN
            else [Complaint.Status.ACKNOWLEDGED]
        )
        changed = Complaint.objects.filter(
            pk=comp.pk,
            status__in=allowed_statuses,
        ).update(
            status=Complaint.Status.RESOLVED,
            resolved_by=staff_user,
            resolved_at=now,
            resolution_note=clean_note[:500],
        )
        if not changed:
            if comp.status == Complaint.Status.OPEN and staff_user.role != StaffUser.Role.ADMIN:
                raise WaiterError(
                    "STATE_CONFLICT",
                    "Please acknowledge the complaint before marking it resolved.",
                    status=409,
                )
            raise WaiterError("STATE_CONFLICT", "Request is already resolved.", status=409)

        comp.refresh_from_db()
        return comp
