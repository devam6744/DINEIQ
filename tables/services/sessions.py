import hmac
import re
import secrets
from datetime import datetime, timedelta

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.models import Customer, StaffUser
from orders.models import Order
from orders.services.expiry import expire_stale
from tables.models import Table, TableSession

OPEN_SESSION_STATUSES = [TableSession.Status.ACTIVE, TableSession.Status.BILL_REQUESTED]
JOIN_MAX_ATTEMPTS = 5
JOIN_LOCKOUT_SECONDS = 10 * 60


class SessionError(Exception):
    """Expected table/session state error mapped to Blueprint HTTP & JSON error codes."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class SessionConflictError(SessionError):
    def __init__(self, code: str, message: str):
        super().__init__(code=code, message=message, status=409)


class JoinLockoutError(SessionError):
    def __init__(self, code: str, message: str):
        super().__init__(code=code, message=message, status=429)


def generate_join_code() -> str:
    return f"{secrets.randbelow(10_000):04d}"


def get_owned_open_session(customer: Customer) -> TableSession | None:
    return (
        TableSession.objects.select_related("table", "verified_by")
        .filter(customer=customer, status__in=OPEN_SESSION_STATUSES)
        .first()
    )


def get_table_open_session(table: Table) -> TableSession | None:
    return (
        TableSession.objects.select_related("table", "customer", "verified_by")
        .filter(table=table, status__in=OPEN_SESSION_STATUSES)
        .first()
    )


def get_participant_session(request, customer: Customer) -> tuple[TableSession | None, bool]:
    """
    Resolve active session for this customer as (session, is_owner).
    Owners restore from DB across devices; members restore via HTTP session (BR-09).
    """
    owned = get_owned_open_session(customer)
    if owned is not None:
        return owned, True

    joined_id = request.session.get("joined_session_id")
    if joined_id:
        joined = (
            TableSession.objects.select_related("table", "customer", "verified_by")
            .filter(pk=joined_id, status__in=OPEN_SESSION_STATUSES)
            .first()
        )
        if joined is not None:
            return joined, False
        request.session.pop("joined_session_id", None)

    return None, False


def get_latest_trackable_session(request, customer: Customer) -> tuple[TableSession | None, bool]:
    """
    Resolve open participant session, OR a paid takeaway session still awaiting pickup (Section 8.2).
    """
    session, is_owner = get_participant_session(request, customer)
    if session is not None:
        return session, is_owner

    paid_takeaway = (
        TableSession.objects.select_related("table", "customer", "verified_by")
        .filter(
            customer=customer,
            table__isnull=True,
            status=TableSession.Status.PAID,
            orders__status__in=[
                Order.Status.ACCEPTED,
                Order.Status.PREPARING,
                Order.Status.READY,
            ],
        )
        .order_by("-started_at")
        .first()
    )
    if paid_takeaway is not None:
        return paid_takeaway, True
    return None, False


def _ensure_customer_can_open_new(customer: Customer, now) -> None:
    """Close empty open session or block with actionable guidance if orders exist (BR-10)."""
    existing = get_owned_open_session(customer)
    if existing is None:
        return

    if existing.orders.exclude(status=Order.Status.CANCELLED).exists():
        if existing.table_id:
            msg = (
                f"You already have an active dine-in session on Table {existing.table.table_number} "
                "with orders. To pack food to go, use the Parcel option inside your current session, "
                "or ask a waiter to close your previous table."
            )
        else:
            msg = (
                "You already have an active Takeaway session with orders. "
                "Please complete payment or cancel waiting orders on your current takeaway, or ask staff."
            )
        raise SessionConflictError("ACTIVE_SESSION_EXISTS", msg)

    changed = TableSession.objects.filter(
        pk=existing.pk,
        status__in=OPEN_SESSION_STATUSES,
    ).update(
        status=TableSession.Status.CLOSED,
        ended_at=now,
        close_reason="Closed automatically when customer started a new session",
    )
    if changed and existing.table_id:
        Table.objects.filter(pk=existing.table_id).update(is_active_session=False)


def start_dinein_session(customer: Customer, table: Table) -> TableSession:
    """Open a new dine-in TableSession if table is free (BR-06, BR-10)."""
    expire_stale()
    now = timezone.now()

    with transaction.atomic():
        table_open = get_table_open_session(table)
        if table_open is not None:
            if table_open.customer_id == customer.pk:
                return table_open
            raise SessionConflictError(
                "TABLE_OCCUPIED",
                f"Table {table.table_number} already has an active session. Enter the 4-digit join code to join.",
            )

        _ensure_customer_can_open_new(customer, now)

        try:
            session = TableSession.objects.create(
                table=table,
                customer=customer,
                join_code=generate_join_code(),
                status=TableSession.Status.ACTIVE,
            )
        except IntegrityError:
            raise SessionConflictError(
                "TABLE_OCCUPIED",
                f"Table {table.table_number} was just opened by another guest. Enter the join code to join.",
            )

        Table.objects.filter(pk=table.pk).update(is_active_session=True)
        return session


def start_takeaway_session(customer: Customer) -> TableSession:
    """Open a new takeaway TableSession with table=None (BR-21, BR-10)."""
    expire_stale()
    now = timezone.now()

    with transaction.atomic():
        existing = get_owned_open_session(customer)
        if existing is not None and existing.table_id is None:
            return existing

        _ensure_customer_can_open_new(customer, now)
        return TableSession.objects.create(
            table=None,
            customer=customer,
            join_code="",
            status=TableSession.Status.ACTIVE,
        )


def _join_tries_key(customer_id: int, session_id) -> str:
    return f"join:tries:{customer_id}:{session_id}"


def _join_lock_key(customer_id: int, session_id) -> str:
    return f"join:lock:{customer_id}:{session_id}"


def join_table_session(request, customer: Customer, table: Table, raw_code: str) -> TableSession:
    """Admit a member to an occupied dine-in TableSession using its 4-digit join code (BR-07, T-02)."""
    expire_stale()
    session = get_table_open_session(table)
    if session is None:
        raise SessionError(
            "NO_ACTIVE_SESSION",
            f"Table {table.table_number} has no open session yet. Start a new dine-in session instead.",
            status=404,
        )

    if session.customer_id == customer.pk:
        return session

    now = timezone.now()
    lock_key = _join_lock_key(customer.pk, session.id)
    tries_key = _join_tries_key(customer.pk, session.id)

    lock_until_iso = cache.get(lock_key)
    if lock_until_iso:
        lock_until = datetime.fromisoformat(lock_until_iso)
        if lock_until > now:
            mins = max(1, int((lock_until - now).total_seconds() // 60) + 1)
            raise JoinLockoutError(
                "JOIN_LOCKED",
                f"Too many incorrect codes. Joining this table is locked for about {mins} minute(s).",
            )
        cache.delete(lock_key)

    code = re.sub(r"\s+", "", (raw_code or "").strip())
    if not re.fullmatch(r"\d{4}", code):
        raise SessionError("INVALID_JOIN_CODE", "Enter the 4-digit table join code.", status=400)

    if not hmac.compare_digest(code, session.join_code):
        tries = cache.get(tries_key, 0) + 1
        if tries >= JOIN_MAX_ATTEMPTS:
            lock_until = now + timedelta(seconds=JOIN_LOCKOUT_SECONDS)
            cache.set(lock_key, lock_until.isoformat(), timeout=JOIN_LOCKOUT_SECONDS + 30)
            cache.delete(tries_key)
            raise JoinLockoutError(
                "JOIN_LOCKED",
                "Too many incorrect join codes (5 attempts). Joining this table is locked for 10 minutes.",
            )
        cache.set(tries_key, tries, timeout=JOIN_LOCKOUT_SECONDS)
        remaining = JOIN_MAX_ATTEMPTS - tries
        raise SessionError(
            "INVALID_JOIN_CODE",
            f"Incorrect join code. {remaining} attempt{'s' if remaining > 1 else ''} remaining.",
            status=400,
        )

    cache.delete(tries_key)
    cache.delete(lock_key)
    request.session["joined_session_id"] = str(session.id)
    return session


def force_close_session(session_id, staff_user: StaffUser, reason: str) -> TableSession:
    """Force-close an unpaid open session with a mandatory reason and cancel unserved orders (BR-10, T-17)."""
    clean_reason = (reason or "").strip()
    if not clean_reason:
        raise SessionError("REASON_REQUIRED", "A close reason is required.", status=400)

    now = timezone.now()
    with transaction.atomic():
        session = TableSession.objects.select_related("table").filter(pk=session_id).first()
        if session is None:
            raise SessionError("NOT_FOUND", "Session not found.", status=404)

        changed = TableSession.objects.filter(
            pk=session.pk,
            status__in=OPEN_SESSION_STATUSES,
        ).update(
            status=TableSession.Status.CLOSED,
            ended_at=now,
            closed_by=staff_user,
            close_reason=clean_reason[:255],
        )
        if not changed:
            raise SessionConflictError("ALREADY_CLOSED", "Session is already paid or closed.")

        Order.objects.filter(session=session).exclude(
            status__in=[Order.Status.SERVED, Order.Status.CANCELLED]
        ).update(
            status=Order.Status.CANCELLED,
            cancelled_by=Order.CancelledBy.STAFF,
            cancel_reason=clean_reason[:255],
        )

        if session.table_id:
            Table.objects.filter(pk=session.table_id).update(is_active_session=False)

        session.refresh_from_db()
        return session
