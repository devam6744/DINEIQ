import base64
import hashlib
import hmac
import json
import urllib.error
import urllib.request
import uuid
from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from accounts.models import Customer, StaffUser
from orders.models import Bill
from orders.services.billing import serialize_bill
from orders.services.loyalty import LoyaltyConflictError, apply_loyalty_settlement, compute_points_earned
from tables.models import Table, TableSession


class PaymentError(Exception):
    """Expected payment gateway, signature, or settlement state conflict error."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _checkout_secret() -> str:
    secret = getattr(settings, "RAZORPAY_KEY_SECRET", "").strip()
    if secret:
        return secret
    if getattr(settings, "PAYMENT_PROVIDER", "mock").strip().lower() == "mock":
        return "mock_local_secret"
    return ""


def _verify_hmac_sha256(secret: str, payload_bytes: bytes, signature: str) -> bool:
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip().lower())


def _amount_paise(amount: Decimal) -> int:
    return int((amount * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _create_razorpay_order_http(amount_paise: int, receipt: str) -> str:
    key_id = getattr(settings, "RAZORPAY_KEY_ID", "").strip()
    key_secret = getattr(settings, "RAZORPAY_KEY_SECRET", "").strip()
    if not key_id or not key_secret:
        raise PaymentError(
            "GATEWAY_NOT_CONFIGURED",
            "Razorpay keys are missing. Configure them in .env or use cash.",
            status=503,
        )

    body = json.dumps(
        {
            "amount": amount_paise,
            "currency": "INR",
            "receipt": receipt,
        }
    ).encode("utf-8")
    creds = base64.b64encode(f"{key_id}:{key_secret}".encode("utf-8")).decode("ascii")
    req = urllib.request.Request(
        "https://api.razorpay.com/v1/orders",
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Basic {creds}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            order_id = payload.get("id")
            if not order_id:
                raise PaymentError("GATEWAY_ERROR", "Razorpay did not return an order ID.", status=502)
            return str(order_id)
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise PaymentError(
            "GATEWAY_ERROR",
            f"Unable to reach payment gateway right now ({type(exc).__name__}). Retry or pay cash.",
            status=502,
        ) from exc


def create_online_payment_order(session: TableSession, customer: Customer) -> dict:
    """Create a Razorpay or mock gateway order for exactly bill.total_amount (BR-33)."""
    if session.customer_id != customer.pk:
        raise PaymentError("OWNER_ONLY", "Only the table owner can pay the bill.", status=403)
    if session.status != TableSession.Status.BILL_REQUESTED:
        raise PaymentError("BILL_NOT_REQUESTED", "Request your bill before paying online.", status=409)

    bill = Bill.objects.filter(session=session).first()
    if bill is None:
        raise PaymentError("NOT_FOUND", "No bill found for this session.", status=404)
    if bill.payment_status == Bill.PaymentStatus.PAID:
        raise PaymentError("ALREADY_PAID", "This bill is already paid.", status=409)

    paise = _amount_paise(bill.total_amount)
    provider = getattr(settings, "PAYMENT_PROVIDER", "mock").strip().lower()
    if provider == "razorpay":
        gw_order_id = _create_razorpay_order_http(paise, bill.invoice_number)
    else:
        gw_order_id = f"order_mock_{uuid.uuid4().hex[:14]}"

    bill.gateway_order_id = gw_order_id
    bill.payment_method = Bill.PaymentMethod.ONLINE
    bill.save(update_fields=["gateway_order_id", "payment_method"])

    return {
        "provider": provider,
        "key_id": getattr(settings, "RAZORPAY_KEY_ID", ""),
        "gateway_order_id": gw_order_id,
        "amount_paise": paise,
        "currency": "INR",
        "invoice_number": bill.invoice_number,
        "customer_name": customer.name or "DineIQ Guest",
        "customer_phone": customer.phone_number,
        "bill": serialize_bill(bill),
    }


def _flag_bill_attention(bill_id: int, note: str) -> None:
    bill = Bill.objects.filter(pk=bill_id).first()
    if bill is None:
        return
    combined = f"{bill.attention_note}\n{note}".strip() if bill.attention_note else note
    Bill.objects.filter(pk=bill.pk).update(needs_attention=True, attention_note=combined)


def settle_bill(
    bill_id: int,
    *,
    payment_method: str,
    marked_paid_by: StaffUser | None = None,
    gateway_payment_id: str | None = None,
) -> tuple[Bill, bool]:
    """
    Single atomic settlement path (BR-34, T-07):
    Transitions PENDING -> PAID once, deducts redeemed points conditionally,
    credits points_earned with F(), marks session PAID, and frees the table.
    Returns (bill, already_settled).
    """
    now = timezone.now()
    with transaction.atomic():
        bill = (
            Bill.objects.select_related("session__table", "session__customer")
            .filter(pk=bill_id)
            .first()
        )
        if bill is None:
            raise PaymentError("NOT_FOUND", "Bill not found.", status=404)

        if bill.payment_status == Bill.PaymentStatus.PAID:
            return bill, True

        if bill.session.status != TableSession.Status.BILL_REQUESTED:
            _flag_bill_attention(
                bill.pk,
                f"Settlement attempted while session was '{bill.session.status}' ({payment_method}).",
            )
            raise PaymentError(
                "SESSION_NOT_BILL_REQUESTED",
                "Session is not awaiting payment.",
                status=409,
            )

        earned = compute_points_earned(bill.total_amount)
        changed = Bill.objects.filter(
            pk=bill.pk,
            payment_status=Bill.PaymentStatus.PENDING,
        ).update(
            payment_status=Bill.PaymentStatus.PAID,
            payment_method=payment_method,
            marked_paid_by=marked_paid_by,
            gateway_payment_id=gateway_payment_id,
            points_earned=earned,
            paid_at=now,
        )
        if not changed:
            bill.refresh_from_db()
            return bill, True

        try:
            apply_loyalty_settlement(bill.session.customer_id, bill.points_redeemed, earned)
        except LoyaltyConflictError as exc:
            raise PaymentError(exc.code, exc.message, status=exc.status) from exc

        TableSession.objects.filter(
            pk=bill.session_id,
            status=TableSession.Status.BILL_REQUESTED,
        ).update(
            status=TableSession.Status.PAID,
            ended_at=now,
        )

        if bill.session.table_id:
            Table.objects.filter(pk=bill.session.table_id).update(is_active_session=False)

        bill.refresh_from_db()
        return bill, False


def verify_checkout_payment(
    customer: Customer,
    *,
    razorpay_order_id: str,
    razorpay_payment_id: str,
    razorpay_signature: str,
) -> Bill:
    """Verify Razorpay/mock checkout HMAC signature and settle the bill atomically (BR-33, BR-36, T-18)."""
    gw_order_id = (razorpay_order_id or "").strip()
    gw_pay_id = (razorpay_payment_id or "").strip()
    if not gw_order_id or not gw_pay_id:
        raise PaymentError("INVALID_PAYLOAD", "Payment ID and order ID are required.", status=400)

    bill = (
        Bill.objects.select_related("session")
        .filter(gateway_order_id=gw_order_id, session__customer=customer)
        .first()
    )
    if bill is None:
        # Check if stale order ID belongs to another bill of this customer before raising 404 vs anomaly
        raise PaymentError("NOT_FOUND", "Matching pending payment order was not found.", status=404)

    secret = _checkout_secret()
    signed_msg = f"{gw_order_id}|{gw_pay_id}".encode("utf-8")
    if not _verify_hmac_sha256(secret, signed_msg, razorpay_signature):
        raise PaymentError("INVALID_SIGNATURE", "Payment signature verification failed.", status=400)

    if bill.payment_status == Bill.PaymentStatus.PAID:
        if bill.gateway_payment_id == gw_pay_id:
            return bill
        _flag_bill_attention(
            bill.pk,
            f"Duplicate online payment {gw_pay_id} arrived after bill was already paid via {bill.payment_method}.",
        )
        raise PaymentError("PAYMENT_NEEDS_ATTENTION", "Bill already paid; staff notified.", status=409)

    if bill.session.status != TableSession.Status.BILL_REQUESTED:
        _flag_bill_attention(
            bill.pk,
            f"Online payment {gw_pay_id} verified while session status was '{bill.session.status}'.",
        )
        raise PaymentError("PAYMENT_NEEDS_ATTENTION", "Bill state changed during payment; staff notified.", status=409)

    settled, _ = settle_bill(
        bill.pk,
        payment_method=Bill.PaymentMethod.ONLINE,
        gateway_payment_id=gw_pay_id,
    )
    return settled


def mock_complete_checkout(session: TableSession, customer: Customer, succeed: bool) -> Bill:
    """Offline demo/mock checkout simulator running the exact HMAC verification path (Section 16)."""
    if getattr(settings, "PAYMENT_PROVIDER", "mock").strip().lower() != "mock":
        raise PaymentError("FORBIDDEN", "Mock checkout endpoint is only enabled in mock mode.", status=403)
    if session.customer_id != customer.pk:
        raise PaymentError("OWNER_ONLY", "Only the table owner can pay.", status=403)

    bill = Bill.objects.filter(session=session).first()
    if bill is None or not bill.gateway_order_id:
        raise PaymentError("NOT_FOUND", "Start online payment first.", status=404)

    if not succeed:
        raise PaymentError("PAYMENT_FAILED", "Mock payment marked as failed. Retry or switch to cash.", status=400)

    gw_pay_id = f"pay_mock_{uuid.uuid4().hex[:14]}"
    secret = _checkout_secret()
    # Note: if RAZORPAY_KEY_SECRET is unset locally in mock mode, generate using the same key verify checks
    sig = hmac.new(
        secret.encode("utf-8"),
        f"{bill.gateway_order_id}|{gw_pay_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return verify_checkout_payment(
        customer,
        razorpay_order_id=bill.gateway_order_id,
        razorpay_payment_id=gw_pay_id,
        razorpay_signature=sig,
    )


def handle_webhook_event(raw_body: bytes, signature: str) -> dict:
    """Verify Razorpay webhook signature and safely settle or flag anomalies (BR-33, BR-36)."""
    wh_secret = getattr(settings, "RAZORPAY_WEBHOOK_SECRET", "").strip()
    if not wh_secret:
        raise PaymentError("WEBHOOK_NOT_CONFIGURED", "Webhook secret is not configured.", status=503)

    if not _verify_hmac_sha256(wh_secret, raw_body, signature):
        raise PaymentError("INVALID_SIGNATURE", "Invalid webhook signature.", status=400)

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise PaymentError("INVALID_JSON", "Invalid JSON webhook payload.", status=400)

    event = payload.get("event")
    if event not in ("order.paid", "payment.captured"):
        return {"ignored": True, "event": event}

    entity = payload.get("payload", {}).get("payment", {}).get("entity", {})
    gw_order_id = str(entity.get("order_id") or "").strip()
    gw_pay_id = str(entity.get("id") or "").strip()
    paid_paise = entity.get("amount")

    bill = Bill.objects.select_related("session").filter(gateway_order_id=gw_order_id).first()
    if bill is None:
        return {"ignored": True, "reason": "unknown_order"}

    if bill.payment_status == Bill.PaymentStatus.PAID:
        if bill.gateway_payment_id and bill.gateway_payment_id == gw_pay_id:
            return {"settled": False, "duplicate": True}
        _flag_bill_attention(
            bill.pk,
            f"Webhook payment {gw_pay_id} arrived after bill was already settled ({bill.payment_method}).",
        )
        return {"needs_attention": True}

    if bill.session.status != TableSession.Status.BILL_REQUESTED or paid_paise != _amount_paise(bill.total_amount):
        _flag_bill_attention(
            bill.pk,
            f"Webhook anomaly: payment={gw_pay_id}, amount_paise={paid_paise}, expected={_amount_paise(bill.total_amount)}, session={bill.session.status}.",
        )
        return {"needs_attention": True}

    settle_bill(
        bill.pk,
        payment_method=Bill.PaymentMethod.ONLINE,
        gateway_payment_id=gw_pay_id,
    )
    return {"settled": True, "bill_id": bill.pk}


def mark_cash_bill_paid(bill_id: int, staff_user: StaffUser) -> Bill:
    """Waiter or Admin marks a pending bill paid by cash via settle_bill() (BR-32, BR-34)."""
    bill, already = settle_bill(
        bill_id,
        payment_method=Bill.PaymentMethod.CASH,
        marked_paid_by=staff_user,
        gateway_payment_id=None,
    )
    if already:
        raise PaymentError("ALREADY_PAID", "Bill has already been settled.", status=409)
    return bill
