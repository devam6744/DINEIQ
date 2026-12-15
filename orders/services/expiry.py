from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from orders.models import Bill, Order
from tables.models import Table, TableSession

IDLE_SESSION_TIMEOUT = timedelta(minutes=30)
UNPAID_TAKEAWAY_TIMEOUT = timedelta(minutes=15)


def expire_stale() -> dict[str, int]:
    """
    Close stale sessions per BR-10 (30 min with no non-cancelled orders)
    and BR-24 (15 min unpaid takeaway after first accepted order).
    """
    now = timezone.now()
    idle_cutoff = now - IDLE_SESSION_TIMEOUT
    takeaway_cutoff = now - UNPAID_TAKEAWAY_TIMEOUT

    idle_closed = 0
    takeaway_expired = 0

    # BR-10: open sessions older than 30 min with zero non-cancelled orders
    idle_candidates = (
        TableSession.objects.filter(
            status__in=[TableSession.Status.ACTIVE, TableSession.Status.BILL_REQUESTED],
            started_at__lte=idle_cutoff,
        )
        .exclude(orders__status__in=[
            Order.Status.AWAITING_KITCHEN,
            Order.Status.ACCEPTED,
            Order.Status.PREPARING,
            Order.Status.READY,
            Order.Status.SERVED,
        ])
        .distinct()
    )

    for sess in idle_candidates:
        with transaction.atomic():
            if sess.orders.exclude(status=Order.Status.CANCELLED).exists():
                continue
            changed = TableSession.objects.filter(
                pk=sess.pk,
                status__in=[TableSession.Status.ACTIVE, TableSession.Status.BILL_REQUESTED],
            ).update(
                status=TableSession.Status.CLOSED,
                ended_at=now,
                close_reason="Auto-closed after 30 min with no active orders",
            )
            if changed:
                idle_closed += 1
                if sess.table_id:
                    Table.objects.filter(pk=sess.table_id).update(is_active_session=False)

    # BR-24: takeaway sessions still unpaid 15 min after first accepted order
    takeaway_candidates = TableSession.objects.filter(
        table__isnull=True,
        status__in=[TableSession.Status.ACTIVE, TableSession.Status.BILL_REQUESTED],
        orders__accepted_at__isnull=False,
        orders__accepted_at__lte=takeaway_cutoff,
    ).distinct()

    for sess in takeaway_candidates:
        with transaction.atomic():
            if Bill.objects.filter(session=sess, payment_status=Bill.PaymentStatus.PAID).exists():
                continue
            earliest_accepted = (
                sess.orders.filter(accepted_at__isnull=False)
                .exclude(status=Order.Status.CANCELLED)
                .order_by("accepted_at")
                .values_list("accepted_at", flat=True)
                .first()
            )
            if earliest_accepted is None or earliest_accepted > takeaway_cutoff:
                continue

            changed = TableSession.objects.filter(
                pk=sess.pk,
                status__in=[TableSession.Status.ACTIVE, TableSession.Status.BILL_REQUESTED],
            ).update(
                status=TableSession.Status.CLOSED,
                ended_at=now,
                close_reason="Expired: unpaid takeaway after 15 min",
            )
            if changed:
                takeaway_expired += 1
                Order.objects.filter(session=sess).exclude(
                    status__in=[Order.Status.SERVED, Order.Status.CANCELLED]
                ).update(
                    status=Order.Status.CANCELLED,
                    cancelled_by=Order.CancelledBy.SYSTEM,
                    cancel_reason="Expired: takeaway unpaid after 15 min",
                )

    return {"idle_closed": idle_closed, "takeaway_expired": takeaway_expired}
