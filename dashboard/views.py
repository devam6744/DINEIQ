import re

from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from accounts.decorators import staff_role_required
from accounts.models import Customer, StaffUser
from accounts.responses import json_error, json_ok
from complaints.models import Complaint, ComplaintCategory
from dashboard.admin_crud import (
    AdminCrudError,
    admin_adjust_customer_points,
    admin_cancel_order,
    admin_delete_feedback,
    create_category,
    create_complaint_category,
    create_menu_addon,
    create_menu_item,
    create_staff_account,
    create_table_with_qr,
    create_tag,
    delete_menu_addon,
    reset_staff_password,
    toggle_menu_item_availability,
    toggle_staff_active,
    update_menu_item,
)
from dashboard.services import (
    clear_bill_attention,
    get_analytics_payload,
    get_day_end_report,
    refresh_bestsellers,
)
from menu.models import Category, MenuAddOn, MenuItem, Tag
from orders.models import Bill, Feedback, Order
from orders.services.payments import PaymentError, mark_cash_bill_paid
from orders.services.waiter import WaiterError, acknowledge_complaint, resolve_complaint
from tables.models import Table, TableSession
from tables.qr import generate_all_qr_codes, generate_table_qr, generate_takeaway_qr
from tables.services.sessions import SessionError, force_close_session


@staff_role_required(StaffUser.Role.ADMIN)
@require_http_methods(["GET"])
def dashboard_home_view(request):
    start_q = request.GET.get("start")
    end_q = request.GET.get("end")
    initial_data = get_analytics_payload(start_q, end_q)
    return render(
        request,
        "dashboard/index.html",
        {
            "staff_user": request.user,
            "initial_analytics": initial_data,
        },
    )


@staff_role_required(StaffUser.Role.ADMIN, api=True)
@require_http_methods(["GET"])
def api_dashboard_analytics_view(request):
    start_q = request.GET.get("start")
    end_q = request.GET.get("end")
    return json_ok(get_analytics_payload(start_q, end_q))


@staff_role_required(StaffUser.Role.ADMIN, api=True)
@require_http_methods(["POST"])
def api_dashboard_refresh_bestsellers_view(request):
    result = refresh_bestsellers(days=30)
    return json_ok(result)


@staff_role_required(StaffUser.Role.ADMIN, api=True)
@require_http_methods(["POST"])
def api_dashboard_clear_attention_view(request, bill_id: int):
    cleared = clear_bill_attention(bill_id)
    if not cleared:
        return json_error("NOT_FOUND", "Flagged bill not found.", status=404)
    return json_ok({"bill_id": bill_id, "needs_attention": False})


@staff_role_required(StaffUser.Role.ADMIN)
@require_http_methods(["GET"])
def dashboard_day_end_view(request):
    date_q = request.GET.get("date")
    report = get_day_end_report(date_q)
    return render(
        request,
        "dashboard/day_end.html",
        {
            "staff_user": request.user,
            "report": report,
        },
    )


@staff_role_required(StaffUser.Role.ADMIN, api=True)
@require_http_methods(["GET"])
def api_dashboard_day_end_view(request):
    date_q = request.GET.get("date")
    return json_ok(get_day_end_report(date_q))


@staff_role_required(StaffUser.Role.ADMIN)
@require_http_methods(["GET", "POST"])
def dashboard_qr_view(request):
    regenerated_count = None
    if request.method == "POST":
        paths = generate_all_qr_codes()
        regenerated_count = len(paths)

    tables = list(Table.objects.order_by("table_number"))
    return render(
        request,
        "dashboard/qr_codes.html",
        {
            "staff_user": request.user,
            "tables": tables,
            "regenerated_count": regenerated_count,
        },
    )


@staff_role_required(StaffUser.Role.ADMIN)
@require_http_methods(["GET"])
def dashboard_qr_download_view(request):
    target = (request.GET.get("target") or "").strip().lower()
    if target == "takeaway":
        path = generate_takeaway_qr()
        filename = "dineiq-takeaway-qr.png"
    else:
        raw_num = (request.GET.get("table_number") or "").strip()
        if not re.fullmatch(r"\d+", raw_num):
            return json_error("INVALID_TARGET", "Specify target=takeaway or a valid table_number.", status=400)
        table = Table.objects.filter(table_number=int(raw_num)).first()
        if table is None:
            return json_error("NOT_FOUND", "Table not found.", status=404)
        path = generate_table_qr(table)
        filename = f"dineiq-table-{table.table_number}-qr.png"

    png_bytes = path.read_bytes()
    resp = HttpResponse(png_bytes, content_type="image/png")
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp


def _menu_item_rows():
    items = (
        MenuItem.objects.select_related("category")
        .prefetch_related("translations", "item_tags__tag")
        .order_by("category__name", "id")
    )
    rows = []
    for item in items:
        trans = {t.language_code: t for t in item.translations.all()}
        en = trans.get("en")
        hi = trans.get("hi")
        tags = [it.tag for it in item.item_tags.all()]
        rows.append(
            {
                "id": item.pk,
                "category_id": item.category_id,
                "category_name": item.category.name,
                "price": f"{item.price:.2f}",
                "food_type": item.food_type,
                "food_type_label": item.get_food_type_display(),
                "is_available": item.is_available,
                "image_url": item.image.url if item.image else "",
                "en_name": en.name if en else f"Item #{item.pk}",
                "en_description": en.description if en else "",
                "hi_name": hi.name if hi else "",
                "hi_description": hi.description if hi else "",
                "tag_ids": [t.pk for t in tags],
                "tag_names": [t.name for t in tags],
            }
        )
    return rows


@staff_role_required(StaffUser.Role.ADMIN)
@require_http_methods(["GET", "POST"])
def dashboard_menu_view(request):
    status_code = 200
    success_message = ""
    error_message = ""
    edit_item_id = request.GET.get("edit")

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        try:
            if action == "create_category":
                cat = create_category(request.POST.get("name", ""))
                success_message = f"Added category '{cat.name}'."
            elif action == "create_tag":
                tag = create_tag(request.POST.get("category_id", ""), request.POST.get("name", ""))
                success_message = f"Added tag '{tag.name}' under {tag.section.name}."
            elif action == "create_item":
                payload = {
                    "category_id": request.POST.get("category_id"),
                    "price": request.POST.get("price"),
                    "food_type": request.POST.get("food_type"),
                    "is_available": request.POST.get("is_available") == "on",
                    "en_name": request.POST.get("en_name"),
                    "en_description": request.POST.get("en_description"),
                    "hi_name": request.POST.get("hi_name"),
                    "hi_description": request.POST.get("hi_description"),
                    "tag_ids": request.POST.getlist("tag_ids"),
                }
                create_menu_item(payload, request.FILES)
                success_message = f"Added dish '{payload['en_name'].strip()}'."
            elif action == "update_item":
                raw_id = (request.POST.get("item_id") or "").strip()
                if not raw_id.isdigit():
                    raise AdminCrudError("NOT_FOUND", "Menu item ID is invalid.", status=404)
                payload = {
                    "category_id": request.POST.get("category_id"),
                    "price": request.POST.get("price"),
                    "food_type": request.POST.get("food_type"),
                    "is_available": request.POST.get("is_available") == "on",
                    "en_name": request.POST.get("en_name"),
                    "en_description": request.POST.get("en_description"),
                    "hi_name": request.POST.get("hi_name"),
                    "hi_description": request.POST.get("hi_description"),
                    "tag_ids": request.POST.getlist("tag_ids"),
                    "clear_image": request.POST.get("clear_image") == "on",
                }
                update_menu_item(int(raw_id), payload, request.FILES)
                success_message = f"Updated '{payload['en_name'].strip()}'."
            elif action == "toggle_item":
                raw_id = (request.POST.get("item_id") or "").strip()
                if not raw_id.isdigit():
                    raise AdminCrudError("NOT_FOUND", "Menu item ID is invalid.", status=404)
                toggled = toggle_menu_item_availability(int(raw_id))
                state_label = "available" if toggled.is_available else "out of stock"
                success_message = f"Marked item #{toggled.pk} as {state_label}."
            elif action == "create_addon":
                raw_id = (request.POST.get("menu_item_id") or "").strip()
                if not raw_id.isdigit():
                    raise AdminCrudError("NOT_FOUND", "Select a valid dish.", status=400)
                addon = create_menu_addon(
                    menu_item_id=int(raw_id),
                    name=request.POST.get("name", ""),
                    name_hi=request.POST.get("name_hi", ""),
                    raw_price=request.POST.get("price", ""),
                )
                success_message = f"Added paid add-on '{addon.name}' (+₹{addon.price})."
            elif action == "delete_addon":
                raw_id = (request.POST.get("addon_id") or "").strip()
                if not raw_id.isdigit():
                    raise AdminCrudError("NOT_FOUND", "Add-on ID is invalid.", status=404)
                delete_menu_addon(int(raw_id))
                success_message = "Removed add-on."
            else:
                raise AdminCrudError("UNKNOWN_ACTION", "Unsupported menu management action.", status=400)
        except AdminCrudError as exc:
            error_message = exc.message
            status_code = exc.status

    item_rows = _menu_item_rows()
    edit_item = None
    if edit_item_id and str(edit_item_id).isdigit():
        target_id = int(edit_item_id)
        edit_item = next((row for row in item_rows if row["id"] == target_id), None)

    return render(
        request,
        "dashboard/menu_manage.html",
        {
            "staff_user": request.user,
            "categories": list(Category.objects.order_by("name")),
            "tags": list(Tag.objects.select_related("section").order_by("section__name", "name")),
            "addons": list(MenuAddOn.objects.select_related("menu_item").prefetch_related("menu_item__translations").order_by("menu_item_id", "id")),
            "items": item_rows,
            "edit_item": edit_item,
            "food_type_choices": MenuItem.FoodType.choices,
            "success_message": success_message,
            "error_message": error_message,
        },
        status=status_code,
    )


@staff_role_required(StaffUser.Role.ADMIN, api=True)
@require_http_methods(["POST"])
def api_dashboard_menu_toggle_view(request, item_id: int):
    try:
        item = toggle_menu_item_availability(item_id)
    except AdminCrudError as exc:
        return json_error(exc.code, exc.message, status=exc.status)
    return json_ok({"item_id": item.pk, "is_available": item.is_available})


@staff_role_required(StaffUser.Role.ADMIN)
@require_http_methods(["GET", "POST"])
def dashboard_tables_view(request):
    status_code = 200
    success_message = ""
    error_message = ""

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        try:
            if action == "create_table":
                table = create_table_with_qr(request.POST.get("table_number", ""))
                success_message = f"Created Table {table.table_number} and generated its QR PNG."
            elif action == "regenerate_qr":
                raw_num = (request.POST.get("table_number") or "").strip()
                if not raw_num.isdigit():
                    raise AdminCrudError("INVALID_TABLE_NUMBER", "Invalid table number.", status=400)
                table = Table.objects.filter(table_number=int(raw_num)).first()
                if table is None:
                    raise AdminCrudError("NOT_FOUND", "Table not found.", status=404)
                generate_table_qr(table)
                success_message = f"Regenerated QR PNG for Table {table.table_number}."
            else:
                raise AdminCrudError("UNKNOWN_ACTION", "Unsupported table action.", status=400)
        except AdminCrudError as exc:
            error_message = exc.message
            status_code = exc.status

    tables = list(Table.objects.order_by("table_number"))
    active_sessions = {
        s.table_id: s
        for s in TableSession.objects.filter(
            table__isnull=False,
            status__in=[TableSession.Status.ACTIVE, TableSession.Status.BILL_REQUESTED],
        ).select_related("customer", "verified_by")
    }
    table_rows = [
        {
            "table": t,
            "session": active_sessions.get(t.pk),
        }
        for t in tables
    ]
    return render(
        request,
        "dashboard/tables_manage.html",
        {
            "staff_user": request.user,
            "table_rows": table_rows,
            "success_message": success_message,
            "error_message": error_message,
        },
        status=status_code,
    )


@staff_role_required(StaffUser.Role.ADMIN)
@require_http_methods(["GET", "POST"])
def dashboard_staff_view(request):
    status_code = 200
    success_message = ""
    error_message = ""

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        try:
            if action == "create_staff":
                created = create_staff_account(
                    username=request.POST.get("username", ""),
                    email=request.POST.get("email", ""),
                    role=request.POST.get("role", ""),
                    password=request.POST.get("password", ""),
                )
                success_message = f"Created {created.get_role_display()} account '{created.username}'."
            elif action == "toggle_active":
                raw_id = (request.POST.get("staff_id") or "").strip()
                if not raw_id.isdigit():
                    raise AdminCrudError("NOT_FOUND", "Invalid staff ID.", status=404)
                updated = toggle_staff_active(int(raw_id), request.user)
                label = "activated" if updated.is_active else "deactivated"
                success_message = f"Staff account '{updated.username}' {label}."
            elif action == "reset_password":
                raw_id = (request.POST.get("staff_id") or "").strip()
                if not raw_id.isdigit():
                    raise AdminCrudError("NOT_FOUND", "Invalid staff ID.", status=404)
                updated = reset_staff_password(int(raw_id), request.POST.get("new_password", ""))
                success_message = f"Updated password for '{updated.username}'."
            else:
                raise AdminCrudError("UNKNOWN_ACTION", "Unsupported staff action.", status=400)
        except AdminCrudError as exc:
            error_message = exc.message
            status_code = exc.status

    staff_list = list(StaffUser.objects.order_by("role", "username"))
    return render(
        request,
        "dashboard/staff_manage.html",
        {
            "staff_user": request.user,
            "staff_list": staff_list,
            "role_choices": StaffUser.Role.choices,
            "success_message": success_message,
            "error_message": error_message,
        },
        status=status_code,
    )


@staff_role_required(StaffUser.Role.ADMIN)
@require_http_methods(["GET", "POST"])
def dashboard_complaints_view(request):
    status_code = 200
    success_message = ""
    error_message = ""

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        try:
            if action == "create_category":
                cat = create_complaint_category(request.POST.get("name", ""))
                success_message = f"Added complaint category '{cat.name}'."
            elif action == "acknowledge_complaint":
                raw_id = (request.POST.get("complaint_id") or "").strip()
                if not raw_id.isdigit():
                    raise AdminCrudError("NOT_FOUND", "Invalid complaint ID.", status=404)
                try:
                    comp = acknowledge_complaint(int(raw_id), request.user)
                except WaiterError as exc:
                    raise AdminCrudError(exc.code, exc.message, status=exc.status) from exc
                success_message = f"Acknowledged request #{comp.pk}."
            elif action == "resolve_complaint":
                raw_id = (request.POST.get("complaint_id") or "").strip()
                if not raw_id.isdigit():
                    raise AdminCrudError("NOT_FOUND", "Invalid complaint ID.", status=404)
                try:
                    comp = resolve_complaint(
                        int(raw_id),
                        request.user,
                        request.POST.get("resolution_note", ""),
                    )
                except WaiterError as exc:
                    raise AdminCrudError(exc.code, exc.message, status=exc.status) from exc
                success_message = f"Resolved request #{comp.pk}."
            else:
                raise AdminCrudError("UNKNOWN_ACTION", "Unsupported complaint action.", status=400)
        except AdminCrudError as exc:
            error_message = exc.message
            status_code = exc.status

    categories = list(ComplaintCategory.objects.order_by("is_service_request", "name"))
    complaints = list(
        Complaint.objects.select_related(
            "category",
            "session__customer",
            "session__table",
            "acknowledged_by",
            "resolved_by",
        ).order_by("-raised_at")[:60]
    )
    return render(
        request,
        "dashboard/complaints_manage.html",
        {
            "staff_user": request.user,
            "categories": categories,
            "complaints": complaints,
            "success_message": success_message,
            "error_message": error_message,
        },
        status=status_code,
    )


@staff_role_required(StaffUser.Role.ADMIN)
@require_http_methods(["GET", "POST"])
def dashboard_operations_view(request):
    status_code = 200
    success_message = ""
    error_message = ""

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        try:
            if action == "force_close_session":
                sid = int(request.POST.get("session_id") or 0)
                force_close_session(sid, request.user)
                success_message = f"Force-closed session #{sid}."
            elif action == "cancel_order":
                oid = int(request.POST.get("order_id") or 0)
                admin_cancel_order(oid, request.POST.get("reason", ""))
                success_message = f"Cancelled Order #{oid}."
            elif action == "mark_cash_paid":
                bid = int(request.POST.get("bill_id") or 0)
                mark_cash_bill_paid(bid, request.user)
                success_message = f"Marked Bill #{bid} as Cash Paid."
            elif action == "adjust_points":
                cid = int(request.POST.get("customer_id") or 0)
                cust = admin_adjust_customer_points(cid, request.POST.get("delta", "0"))
                success_message = f"Updated {cust.name or cust.phone_number} points to {cust.loyalty_points}."
            elif action == "delete_feedback":
                fid = int(request.POST.get("feedback_id") or 0)
                admin_delete_feedback(fid)
                success_message = f"Removed review #{fid}."
            else:
                raise AdminCrudError("UNKNOWN_ACTION", "Unsupported operations action.", status=400)
        except (AdminCrudError, SessionError, PaymentError, ValueError) as exc:
            error_message = getattr(exc, "message", str(exc))
            status_code = getattr(exc, "status", 400)

    orders = list(
        Order.objects.select_related("session__table", "placed_by")
        .order_by("-created_at")[:30]
    )
    sessions = list(
        TableSession.objects.select_related("table", "customer")
        .order_by("-started_at")[:25]
    )
    bills = list(
        Bill.objects.select_related("session__table", "session__customer")
        .order_by("-generated_at")[:25]
    )
    customers = list(Customer.objects.order_by("-id")[:30])
    feedbacks = list(
        Feedback.objects.select_related("order_item__menu_item", "order_item__order__placed_by")
        .prefetch_related("order_item__menu_item__translations")
        .order_by("-created_at")[:25]
    )

    return render(
        request,
        "dashboard/operations_manage.html",
        {
            "staff_user": request.user,
            "orders": orders,
            "sessions": sessions,
            "bills": bills,
            "customers": customers,
            "feedbacks": feedbacks,
            "success_message": success_message,
            "error_message": error_message,
        },
        status=status_code,
    )
