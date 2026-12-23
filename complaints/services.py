from django.core.cache import cache
from django.db import transaction

from accounts.models import Customer
from complaints.models import Complaint, ComplaintCategory
from orders.models import Order
from tables.models import TableSession

COMPLAINT_RATE_LIMIT = 10
COMPLAINT_RATE_WINDOW_SECONDS = 600


class ComplaintError(Exception):
    """Expected complaint or Call Waiter validation/state error."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def get_real_complaints_queryset():
    """Exclude 'Call Waiter' service requests from complaint analytics (BR-41, T-16)."""
    return Complaint.objects.filter(category__is_service_request=False)


def session_can_complain(session: TableSession) -> bool:
    """True while session is open OR while a paid takeaway still has unserved orders (BR-40)."""
    if session.status in (TableSession.Status.ACTIVE, TableSession.Status.BILL_REQUESTED):
        return True
    if session.table_id is None and session.status == TableSession.Status.PAID:
        return session.orders.filter(
            status__in=[
                Order.Status.AWAITING_KITCHEN,
                Order.Status.ACCEPTED,
                Order.Status.PREPARING,
                Order.Status.READY,
            ]
        ).exists()
    return False


def serialize_session_complaint(comp: Complaint) -> dict:
    return {
        "id": comp.pk,
        "category_id": comp.category_id,
        "category_name": comp.category.name,
        "is_service_request": comp.category.is_service_request,
        "status": comp.status,
        "status_label": comp.get_status_display(),
        "description": comp.description,
        "resolution_note": comp.resolution_note,
        "raised_at": comp.raised_at.isoformat(),
    }


def raise_complaint_or_call(
    customer: Customer,
    session: TableSession,
    *,
    category_id,
    description: str,
) -> Complaint:
    """Create a complaint or 'Call Waiter' service request for an eligible session (BR-40..42, Section 11)."""
    if not session_can_complain(session):
        raise ComplaintError(
            "SESSION_CLOSED",
            "Complaints can only be submitted during an open visit or pending takeaway pickup.",
            status=409,
        )

    try:
        cat_pk = int(category_id)
    except (TypeError, ValueError):
        raise ComplaintError("INVALID_CATEGORY", "Choose a valid complaint category.", status=400)

    category = ComplaintCategory.objects.filter(pk=cat_pk).first()
    if category is None:
        raise ComplaintError("NOT_FOUND", "Complaint category not found.", status=404)

    rate_key = f"complaint:rate:{customer.pk}"
    hits = cache.get(rate_key, 0)
    if hits >= COMPLAINT_RATE_LIMIT:
        raise ComplaintError(
            "RATE_LIMITED",
            "Too many requests submitted recently. Please wait a few minutes.",
            status=429,
        )

    clean_desc = (description or "").strip()
    if len(clean_desc) > 500:
        raise ComplaintError("DESCRIPTION_TOO_LONG", "Description must be 500 characters or fewer.", status=400)

    if not category.is_service_request and not clean_desc:
        raise ComplaintError(
            "DESCRIPTION_REQUIRED",
            "Please describe your issue so our team can fix it.",
            status=400,
        )

    with transaction.atomic():
        if category.is_service_request:
            already_open = Complaint.objects.filter(
                session=session,
                category__is_service_request=True,
                status__in=[Complaint.Status.OPEN, Complaint.Status.ACKNOWLEDGED],
            ).exists()
            if already_open:
                raise ComplaintError(
                    "CALL_WAITER_ALREADY_OPEN",
                    "A waiter call is already active for your session.",
                    status=409,
                )

        comp = Complaint.objects.create(
            session=session,
            category=category,
            description=clean_desc,
            status=Complaint.Status.OPEN,
        )

    if hits == 0:
        cache.set(rate_key, 1, timeout=COMPLAINT_RATE_WINDOW_SECONDS)
    else:
        try:
            cache.incr(rate_key)
        except ValueError:
            cache.set(rate_key, hits + 1, timeout=COMPLAINT_RATE_WINDOW_SECONDS)

    return comp
