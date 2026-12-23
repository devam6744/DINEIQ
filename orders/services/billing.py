from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.http import HttpResponse
from django.template.loader import render_to_string

from accounts.models import Customer, StaffUser
from menu.services.catalog import normalize_language
from orders.models import Bill, Feedback, Order, OrderItem
from orders.services.loyalty import compute_discount, compute_points_earned
from tables.models import TableSession

GST_RATE_PER_COMPONENT = Decimal("0.025")


class BillingError(Exception):
    """Expected billing, invoice, or reorder rule violation."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _round2(amount: Decimal) -> Decimal:
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _en_name(menu_item) -> str:
    translations = {t.language_code: t.name for t in menu_item.translations.all()}
    return translations.get("en") or next(iter(translations.values()), f"Item #{menu_item.pk}")


def _collect_billable_lines(session: TableSession) -> tuple[list[dict], Decimal]:
    orders = (
        session.orders.exclude(status=Order.Status.CANCELLED)
        .prefetch_related("items__menu_item__translations")
        .order_by("created_at")
    )
    lines = []
    subtotal = Decimal("0.00")
    for ord_obj in orders:
        for oi in ord_obj.items.all():
            if oi.is_cancelled:
                continue
            line_total = _round2(oi.price_at_order * oi.quantity)
            subtotal += line_total
            lines.append(
                {
                    "order_id": ord_obj.pk,
                    "name": _en_name(oi.menu_item),
                    "quantity": oi.quantity,
                    "unit_price": f"{oi.price_at_order:.2f}",
                    "line_total": f"{line_total:.2f}",
                }
            )
    return lines, _round2(subtotal)


def _next_invoice_number() -> str:
    """Assign sequential DIQ-xxxxxx invoice number inside an atomic transaction."""
    last_num = 0
    for inv in Bill.objects.values_list("invoice_number", flat=True):
        if inv.startswith("DIQ-"):
            try:
                last_num = max(last_num, int(inv.split("-", 1)[1]))
            except (ValueError, IndexError):
                continue
    candidate = max(last_num + 1, Bill.objects.count() + 1)
    while Bill.objects.filter(invoice_number=f"DIQ-{candidate:06d}").exists():
        candidate += 1
    return f"DIQ-{candidate:06d}"


def serialize_bill(bill: Bill, lines: list[dict] | None = None) -> dict:
    if lines is None:
        lines, _ = _collect_billable_lines(bill.session)
    taxable = _round2(bill.subtotal - bill.discount_amount)
    earned_preview = bill.points_earned if bill.payment_status == Bill.PaymentStatus.PAID else compute_points_earned(bill.total_amount)
    return {
        "id": bill.pk,
        "session_id": str(bill.session_id),
        "invoice_number": bill.invoice_number,
        "subtotal": f"{bill.subtotal:.2f}",
        "discount_amount": f"{bill.discount_amount:.2f}",
        "taxable_amount": f"{taxable:.2f}",
        "cgst_amount": f"{bill.cgst_amount:.2f}",
        "sgst_amount": f"{bill.sgst_amount:.2f}",
        "total_amount": f"{bill.total_amount:.2f}",
        "points_redeemed": bill.points_redeemed,
        "points_earned": bill.points_earned,
        "points_earned_preview": earned_preview,
        "payment_method": bill.payment_method,
        "payment_status": bill.payment_status,
        "gateway_order_id": bill.gateway_order_id,
        "needs_attention": bill.needs_attention,
        "lines": lines,
        "generated_at": bill.generated_at.isoformat() if bill.generated_at else None,
        "paid_at": bill.paid_at.isoformat() if bill.paid_at else None,
    }


def request_bill(
    session: TableSession,
    *,
    is_owner: bool = True,
    staff_user: StaffUser | None = None,
    redeem_points: bool = False,
) -> Bill:
    """
    Generate or recalculate the Bill for a TableSession and transition it to BILL_REQUESTED (BR-27..29, BR-44, T-05..08, T-11).
    """
    if staff_user is not None:
        if staff_user.role not in (StaffUser.Role.WAITER, StaffUser.Role.ADMIN):
            raise BillingError("FORBIDDEN", "Only waiter or admin can request an assisted bill.", status=403)
        if not session.orders.filter(placed_by_staff__isnull=False).exists():
            raise BillingError(
                "OWNER_ONLY",
                "Waiter can only request bills for waiter-assisted sessions.",
                status=403,
            )
        redeem_requested = False
    else:
        if not is_owner:
            raise BillingError("OWNER_ONLY", "Only the table owner can request the bill or redeem points.", status=403)
        redeem_requested = bool(redeem_points)

    if session.status not in (TableSession.Status.ACTIVE, TableSession.Status.BILL_REQUESTED):
        raise BillingError("SESSION_CLOSED", "Bill cannot be requested for a paid or closed session.", status=409)

    existing_paid = Bill.objects.filter(session=session, payment_status=Bill.PaymentStatus.PAID).exists()
    if existing_paid:
        raise BillingError("ALREADY_PAID", "This session bill has already been paid.", status=409)

    # Validate order completion prerequisites per BR-27
    non_cancelled_orders = list(session.orders.exclude(status=Order.Status.CANCELLED))
    if session.table_id is not None:
        if not non_cancelled_orders:
            raise BillingError("NO_ORDERS", "Place at least one order before requesting the bill.", status=409)
        unserved = [o for o in non_cancelled_orders if o.status != Order.Status.SERVED]
        if unserved:
            raise BillingError(
                "ORDERS_IN_PROGRESS",
                "All active orders must be served before requesting the dine-in bill.",
                status=409,
            )
    else:
        has_awaiting = any(o.status == Order.Status.AWAITING_KITCHEN for o in non_cancelled_orders)
        has_accepted = any(
            o.status in (Order.Status.ACCEPTED, Order.Status.PREPARING, Order.Status.READY, Order.Status.SERVED)
            for o in non_cancelled_orders
        )
        if has_awaiting or not has_accepted:
            raise BillingError(
                "AWAITING_KITCHEN",
                "Kitchen must accept or reject all waiting takeaway orders before billing.",
                status=409,
            )

    with transaction.atomic():
        locked_session = TableSession.objects.select_related("customer").filter(pk=session.pk).first()
        if locked_session is None or locked_session.status not in (
            TableSession.Status.ACTIVE,
            TableSession.Status.BILL_REQUESTED,
        ):
            raise BillingError("STATE_CONFLICT", "Session state changed.", status=409)

        _, subtotal = _collect_billable_lines(locked_session)
        if subtotal <= Decimal("0.00"):
            raise BillingError("EMPTY_BILL", "No billable items remain in this session.", status=409)

        discount_amount, points_redeemed = compute_discount(
            locked_session.customer.loyalty_points,
            subtotal,
            redeem_requested,
        )
        taxable = _round2(subtotal - discount_amount)
        cgst_amount = _round2(taxable * GST_RATE_PER_COMPONENT)
        sgst_amount = _round2(taxable * GST_RATE_PER_COMPONENT)
        total_amount = _round2(taxable + cgst_amount + sgst_amount)

        bill = Bill.objects.filter(session=locked_session).first()
        if bill is None:
            bill = Bill.objects.create(
                session=locked_session,
                invoice_number=_next_invoice_number(),
                subtotal=subtotal,
                cgst_percent=Decimal("2.50"),
                sgst_percent=Decimal("2.50"),
                cgst_amount=cgst_amount,
                sgst_amount=sgst_amount,
                discount_amount=discount_amount,
                total_amount=total_amount,
                points_redeemed=points_redeemed,
                points_earned=0,
                payment_status=Bill.PaymentStatus.PENDING,
            )
        else:
            if bill.payment_status == Bill.PaymentStatus.PAID:
                raise BillingError("ALREADY_PAID", "Bill is already paid.", status=409)
            bill.subtotal = subtotal
            bill.cgst_amount = cgst_amount
            bill.sgst_amount = sgst_amount
            bill.discount_amount = discount_amount
            bill.total_amount = total_amount
            bill.points_redeemed = points_redeemed
            bill.gateway_order_id = ""
            bill.save(
                update_fields=[
                    "subtotal",
                    "cgst_amount",
                    "sgst_amount",
                    "discount_amount",
                    "total_amount",
                    "points_redeemed",
                    "gateway_order_id",
                ]
            )

        if locked_session.status == TableSession.Status.ACTIVE:
            TableSession.objects.filter(
                pk=locked_session.pk,
                status=TableSession.Status.ACTIVE,
            ).update(status=TableSession.Status.BILL_REQUESTED)

        bill.refresh_from_db()
        return bill


def cancel_bill_request(session: TableSession, *, is_owner: bool) -> Bill | None:
    """Return a BILL_REQUESTED session to ACTIVE if unpaid so customer can order more (BR-31)."""
    if not is_owner:
        raise BillingError("OWNER_ONLY", "Only the table owner can cancel the bill request.", status=403)

    with transaction.atomic():
        bill = Bill.objects.filter(session=session).first()
        if bill is not None and bill.payment_status == Bill.PaymentStatus.PAID:
            raise BillingError("ALREADY_PAID", "Paid bills cannot be cancelled.", status=409)

        changed = TableSession.objects.filter(
            pk=session.pk,
            status=TableSession.Status.BILL_REQUESTED,
        ).update(status=TableSession.Status.ACTIVE)
        if not changed:
            raise BillingError("STATE_CONFLICT", "No active bill request to cancel.", status=409)

        if bill is not None and bill.gateway_order_id:
            bill.gateway_order_id = ""
            bill.save(update_fields=["gateway_order_id"])

        return bill


def render_invoice_response(bill: Bill) -> HttpResponse:
    """
    Serve PDF invoice via WeasyPrint if Pango/GTK are present, or clean print-friendly HTML fallback (BR-37).
    """
    if bill.payment_status != Bill.PaymentStatus.PAID:
        raise BillingError("UNPAID_BILL", "Invoice is available only after payment.", status=409)

    lines, _ = _collect_billable_lines(bill.session)
    taxable = _round2(bill.subtotal - bill.discount_amount)
    html = render_to_string(
        "orders/invoice.html",
        {
            "bill": bill,
            "session": bill.session,
            "customer": bill.session.customer,
            "taxable": f"{taxable:.2f}",
            "lines": lines,
        },
    )
    try:
        import weasyprint

        pdf_bytes = weasyprint.HTML(string=html).write_pdf()
        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = f'inline; filename="{bill.invoice_number}.pdf"'
        return response
    except (ImportError, OSError):
        return HttpResponse(html, content_type="text/html; charset=utf-8")


def get_customer_history_payload(customer: Customer) -> list[dict]:
    """Return customer's own sessions and orders for /orders/history/ (BR-38)."""
    sessions = (
        TableSession.objects.filter(customer=customer)
        .select_related("table")
        .prefetch_related("orders__items__menu_item__translations", "orders__items__feedback")
        .order_by("-started_at")
    )
    bills_by_session = {
        b.session_id: b
        for b in Bill.objects.filter(session__customer=customer)
    }

    history = []
    for sess in sessions:
        bill = bills_by_session.get(sess.id)
        orders_list = []
        for ord_obj in sess.orders.all():
            is_owner = sess.customer_id == customer.pk
            can_rate_order = ord_obj.status == Order.Status.SERVED and (
                is_owner or ord_obj.placed_by_id == customer.pk
            )
            items = []
            for oi in ord_obj.items.all():
                try:
                    fb = oi.feedback
                except Feedback.DoesNotExist:
                    fb = None
                items.append(
                    {
                        "id": oi.pk,
                        "name": _en_name(oi.menu_item),
                        "quantity": oi.quantity,
                        "price_at_order": f"{oi.price_at_order:.2f}",
                        "note": oi.note,
                        "is_cancelled": oi.is_cancelled,
                        "can_rate": can_rate_order and not oi.is_cancelled and fb is None,
                        "feedback": {"rating": fb.rating, "comment": fb.comment} if fb else None,
                    }
                )
            orders_list.append(
                {
                    "id": ord_obj.pk,
                    "status": ord_obj.status,
                    "status_label": ord_obj.get_status_display(),
                    "order_type": ord_obj.order_type,
                    "can_reorder": ord_obj.placed_by_id == customer.pk
                    and any(not i["is_cancelled"] for i in items),
                    "created_at": ord_obj.created_at,
                    "items": items,
                }
            )
        history.append(
            {
                "session_id": str(sess.id),
                "kind_label": f"Table {sess.table.table_number} · Dine-In" if sess.table_id else "Takeaway",
                "status": sess.status,
                "status_label": sess.get_status_display(),
                "started_at": sess.started_at,
                "bill": serialize_bill(bill) if bill else None,
                "orders": orders_list,
            }
        )
    return history


def build_reorder_payload(order_id: int, customer: Customer, lang: str = "en") -> dict:
    """
    Build cart items from a past order owned by this customer using current prices/availability (BR-52, T-21).
    Returns 404 for another customer's order.
    """
    lang = normalize_language(lang)
    order = (
        Order.objects.prefetch_related("items__menu_item__translations")
        .filter(pk=order_id, placed_by=customer)
        .first()
    )
    if order is None:
        raise BillingError("NOT_FOUND", "Order not found.", status=404)

    items_to_add = []
    skipped_items = []
    for oi in order.items.all():
        if oi.is_cancelled:
            continue
        mi = oi.menu_item
        translations = {t.language_code: t.name for t in mi.translations.all()}
        display_name = translations.get(lang) or translations.get("en") or f"Item #{mi.pk}"
        if not mi.is_available:
            skipped_items.append(display_name)
            continue
        items_to_add.append(
            {
                "menu_item_id": mi.pk,
                "name": display_name,
                "quantity": oi.quantity,
                "price": f"{mi.price:.2f}",
                "note": oi.note,
            }
        )

    return {
        "order_id": order.pk,
        "items": items_to_add,
        "skipped_items": skipped_items,
    }
