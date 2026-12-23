from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from complaints.models import Complaint, ComplaintCategory
from complaints.services import get_real_complaints_queryset
from menu.models import MenuItem, MenuItemTag, Tag
from orders.models import Bill, Order, OrderItem
from tables.models import TableSession


def _en_name(menu_item: MenuItem) -> str:
    translations = {t.language_code: t.name for t in menu_item.translations.all()}
    return translations.get("en") or next(iter(translations.values()), f"Item #{menu_item.pk}")


def _parse_date(raw: str | None, fallback: date) -> date:
    if not raw:
        return fallback
    try:
        return date.fromisoformat(str(raw).strip())
    except ValueError:
        return fallback


def _day_bounds(d: date) -> tuple[datetime, datetime]:
    tz = timezone.get_current_timezone()
    start_dt = timezone.make_aware(datetime.combine(d, time.min), tz)
    end_dt = timezone.make_aware(datetime.combine(d, time.max), tz)
    return start_dt, end_dt


def _parse_date_range(raw_start: str | None, raw_end: str | None) -> tuple[date, date, datetime, datetime]:
    today = timezone.localdate()
    default_start = today - timedelta(days=6)
    start_d = _parse_date(raw_start, default_start)
    end_d = _parse_date(raw_end, today)
    if start_d > end_d:
        start_d, end_d = end_d, start_d
    start_dt, _ = _day_bounds(start_d)
    _, end_dt = _day_bounds(end_d)
    return start_d, end_d, start_dt, end_dt


def get_analytics_payload(raw_start: str | None = None, raw_end: str | None = None) -> dict:
    """Compute revenue, top/worst dishes, real complaints (excl. Call Waiter), and attention bills (BR-47, T-16)."""
    start_d, end_d, start_dt, end_dt = _parse_date_range(raw_start, raw_end)

    paid_bills = list(
        Bill.objects.filter(
            payment_status=Bill.PaymentStatus.PAID,
            paid_at__range=(start_dt, end_dt),
        )
        .select_related("session__table", "session__customer")
        .order_by("paid_at")
    )

    total_rev = Decimal("0.00")
    cash_rev = Decimal("0.00")
    online_rev = Decimal("0.00")
    daily_rev: dict[date, Decimal] = defaultdict(lambda: Decimal("0.00"))
    daily_count: dict[date, int] = defaultdict(int)

    for b in paid_bills:
        total_rev += b.total_amount
        if b.payment_method == Bill.PaymentMethod.CASH:
            cash_rev += b.total_amount
        elif b.payment_method == Bill.PaymentMethod.ONLINE:
            online_rev += b.total_amount
        local_day = timezone.localtime(b.paid_at).date() if b.paid_at else start_d
        daily_rev[local_day] += b.total_amount
        daily_count[local_day] += 1

    labels = []
    rev_series = []
    count_series = []
    cursor = start_d
    while cursor <= end_d:
        labels.append(cursor.strftime("%d %b"))
        rev_series.append(float(daily_rev[cursor]))
        count_series.append(daily_count[cursor])
        cursor += timedelta(days=1)

    # BR-47: item sales count non-cancelled items in paid sessions only
    paid_items_qs = (
        OrderItem.objects.filter(
            is_cancelled=False,
            order__session__bill__payment_status=Bill.PaymentStatus.PAID,
            order__session__bill__paid_at__range=(start_dt, end_dt),
        )
        .exclude(order__status=Order.Status.CANCELLED)
        .values("menu_item_id", "price_at_order", "quantity")
    )

    qty_by_item: dict[int, int] = defaultdict(int)
    rev_by_item: dict[int, Decimal] = defaultdict(lambda: Decimal("0.00"))
    for row in paid_items_qs:
        mid = row["menu_item_id"]
        q = int(row["quantity"])
        qty_by_item[mid] += q
        rev_by_item[mid] += Decimal(row["price_at_order"]) * q

    all_items = list(
        MenuItem.objects.select_related("category")
        .prefetch_related("translations")
        .order_by("id")
    )
    item_rows = [
        {
            "id": mi.pk,
            "name": _en_name(mi),
            "category": mi.category.name,
            "quantity": qty_by_item[mi.pk],
            "revenue": f"{rev_by_item[mi.pk]:.2f}",
            "is_available": mi.is_available,
        }
        for mi in all_items
    ]

    sold_rows = sorted(
        (r for r in item_rows if r["quantity"] > 0),
        key=lambda r: (-r["quantity"], -Decimal(r["revenue"]), r["id"]),
    )
    worst_rows = sorted(
        item_rows,
        key=lambda r: (r["quantity"], Decimal(r["revenue"]), r["id"]),
    )

    # T-16: exclude Call Waiter service requests from complaint analytics
    real_complaints = list(
        get_real_complaints_queryset()
        .filter(raised_at__range=(start_dt, end_dt))
        .select_related("category")
    )
    comp_map: dict[str, dict[str, int]] = {}
    for cat in ComplaintCategory.objects.filter(is_service_request=False).order_by("name"):
        comp_map[cat.name] = {"open": 0, "acknowledged": 0, "resolved": 0, "total": 0}
    for comp in real_complaints:
        bucket = comp_map.setdefault(
            comp.category.name, {"open": 0, "acknowledged": 0, "resolved": 0, "total": 0}
        )
        bucket[comp.status] = bucket.get(comp.status, 0) + 1
        bucket["total"] += 1

    complaints_by_category = [
        {"category": name, **counts}
        for name, counts in comp_map.items()
        if counts["total"] > 0
    ]

    attention_bills = [
        {
            "id": b.pk,
            "invoice_number": b.invoice_number,
            "total_amount": f"{b.total_amount:.2f}",
            "location": f"Table {b.session.table.table_number}"
            if b.session.table_id
            else f"Takeaway ({b.session.customer.name or b.session.customer.phone_number})",
            "attention_note": b.attention_note,
            "payment_status": b.payment_status,
        }
        for b in Bill.objects.filter(needs_attention=True)
        .select_related("session__table", "session__customer")
        .order_by("-generated_at")
    ]

    paid_count = len(paid_bills)
    avg_bill = (total_rev / paid_count).quantize(Decimal("0.01")) if paid_count else Decimal("0.00")

    return {
        "start_date": start_d.isoformat(),
        "end_date": end_d.isoformat(),
        "summary": {
            "total_revenue": f"{total_rev:.2f}",
            "cash_revenue": f"{cash_rev:.2f}",
            "online_revenue": f"{online_rev:.2f}",
            "paid_bills": paid_count,
            "avg_bill": f"{avg_bill:.2f}",
            "real_complaints_count": len(real_complaints),
            "attention_count": len(attention_bills),
        },
        "daily_series": {
            "labels": labels,
            "revenue": rev_series,
            "bills": count_series,
        },
        "top_items": sold_rows[:5],
        "worst_items": worst_rows[:5],
        "complaints_by_category": complaints_by_category,
        "attention_bills": attention_bills,
    }


def refresh_bestsellers(days: int = 30) -> dict:
    """
    Replace all existing Bestseller tags with the top 5 sold items per category over last N days (BR-48).
    """
    cutoff = timezone.now() - timedelta(days=days)
    with transaction.atomic():
        MenuItemTag.objects.filter(tag__name="Bestseller").delete()

        sales = (
            OrderItem.objects.filter(
                is_cancelled=False,
                order__session__bill__payment_status=Bill.PaymentStatus.PAID,
                order__session__bill__paid_at__gte=cutoff,
            )
            .exclude(order__status=Order.Status.CANCELLED)
            .values("menu_item_id", "menu_item__category_id")
            .annotate(total_qty=Sum("quantity"))
            .order_by("menu_item__category_id", "-total_qty", "menu_item_id")
        )

        by_cat: dict[int, list[int]] = defaultdict(list)
        for row in sales:
            cid = row["menu_item__category_id"]
            if len(by_cat[cid]) < 5 and (row["total_qty"] or 0) > 0:
                by_cat[cid].append(row["menu_item_id"])

        tagged_count = 0
        for cid, item_ids in by_cat.items():
            tag, _ = Tag.objects.get_or_create(name="Bestseller", section_id=cid)
            for mid in item_ids:
                MenuItemTag.objects.get_or_create(menu_item_id=mid, tag=tag)
                tagged_count += 1

        return {"tagged_count": tagged_count, "categories_updated": len(by_cat)}


def get_day_end_report(raw_date: str | None = None) -> dict:
    """Generate operational Day-End reconciliation report for a given date (BR-49)."""
    target_date = _parse_date(raw_date, timezone.localdate())
    start_dt, end_dt = _day_bounds(target_date)

    paid_bills = list(
        Bill.objects.filter(
            payment_status=Bill.PaymentStatus.PAID,
            paid_at__range=(start_dt, end_dt),
        )
        .select_related("marked_paid_by")
        .order_by("paid_at")
    )

    cash_total = Decimal("0.00")
    online_total = Decimal("0.00")
    staff_cash: dict[str, dict] = {}

    for b in paid_bills:
        if b.payment_method == Bill.PaymentMethod.CASH:
            cash_total += b.total_amount
            uname = b.marked_paid_by.username if b.marked_paid_by_id else "unassigned"
            entry = staff_cash.setdefault(uname, {"username": uname, "count": 0, "total": Decimal("0.00")})
            entry["count"] += 1
            entry["total"] += b.total_amount
        elif b.payment_method == Bill.PaymentMethod.ONLINE:
            online_total += b.total_amount

    cash_by_staff = [
        {"username": row["username"], "count": row["count"], "total": f"{row['total']:.2f}"}
        for row in sorted(staff_cash.values(), key=lambda r: r["username"])
    ]

    cancellations = []
    for ord_obj in (
        Order.objects.filter(status=Order.Status.CANCELLED, created_at__range=(start_dt, end_dt))
        .select_related("session__table")
        .order_by("-created_at")
    ):
        cancellations.append(
            {
                "kind": "Order",
                "ref": f"Order #{ord_obj.pk}",
                "location": f"Table {ord_obj.session.table.table_number}"
                if ord_obj.session.table_id
                else "Takeaway",
                "by": ord_obj.cancelled_by or "staff",
                "reason": ord_obj.cancel_reason or "No reason recorded",
            }
        )

    for oi in (
        OrderItem.objects.filter(
            is_cancelled=True,
            order__created_at__range=(start_dt, end_dt),
        )
        .select_related("order__session__table")
        .prefetch_related("menu_item__translations")
        .order_by("-id")
    ):
        cancellations.append(
            {
                "kind": "Item",
                "ref": f"{oi.quantity}× {_en_name(oi.menu_item)} (Order #{oi.order_id})",
                "location": f"Table {oi.order.session.table.table_number}"
                if oi.order.session.table_id
                else "Takeaway",
                "by": "kitchen",
                "reason": oi.cancel_reason or "No reason recorded",
            }
        )

    unpaid_closed_sessions = [
        {
            "session_id": str(s.id),
            "location": f"Table {s.table.table_number}" if s.table_id else "Takeaway",
            "customer": s.customer.name or s.customer.phone_number,
            "closed_by": s.closed_by.username if s.closed_by_id else "system",
            "reason": s.close_reason or "Closed without payment",
        }
        for s in TableSession.objects.filter(
            status=TableSession.Status.CLOSED,
            ended_at__range=(start_dt, end_dt),
        )
        .select_related("table", "customer", "closed_by")
        .order_by("-ended_at")
    ]

    attention_bills = [
        {
            "id": b.pk,
            "invoice_number": b.invoice_number,
            "total_amount": f"{b.total_amount:.2f}",
            "attention_note": b.attention_note,
        }
        for b in Bill.objects.filter(needs_attention=True).order_by("-generated_at")
    ]

    return {
        "date": target_date.isoformat(),
        "cash_total": f"{cash_total:.2f}",
        "online_total": f"{online_total:.2f}",
        "grand_total": f"{(cash_total + online_total):.2f}",
        "paid_bills_count": len(paid_bills),
        "cash_by_staff": cash_by_staff,
        "cancellations": cancellations,
        "unpaid_closed_sessions": unpaid_closed_sessions,
        "attention_bills": attention_bills,
    }


def clear_bill_attention(bill_id: int) -> bool:
    return bool(Bill.objects.filter(pk=bill_id, needs_attention=True).update(needs_attention=False))
