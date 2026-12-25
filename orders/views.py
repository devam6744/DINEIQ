import json
import uuid

from django.shortcuts import redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from accounts.decorators import customer_required, get_authenticated_customer, staff_role_required
from accounts.models import StaffUser
from accounts.responses import json_error, json_ok
from accounts.services.auth import get_staff_user_for_roles
from complaints.services import ComplaintError, raise_complaint_or_call, serialize_session_complaint
from orders.models import Bill
from orders.services.billing import (
    BillingError,
    build_reorder_payload,
    cancel_bill_request,
    get_customer_history_payload,
    render_invoice_response,
    request_bill,
    serialize_bill,
)
from orders.services.expiry import expire_stale
from orders.services.feedback import FeedbackError, submit_item_feedback
from orders.services.payments import (
    PaymentError,
    create_online_payment_order,
    handle_webhook_event,
    mark_cash_bill_paid,
    mock_complete_checkout,
    verify_checkout_payment,
)
from orders.services.kitchen import (
    KitchenError,
    accept_order,
    cancel_order_item,
    get_kitchen_feed_payload,
    mark_ready,
    reject_order,
    start_preparing,
    toggle_menu_item_availability,
)
from orders.services.ordering import (
    OrderingError,
    cancel_customer_order,
    get_session_status_payload,
    place_order,
    serialize_order,
)
from orders.services.waiter import (
    WaiterError,
    acknowledge_complaint,
    get_waiter_feed_payload,
    mark_order_served,
    place_assisted_order,
    reject_table_session,
    resolve_complaint,
    verify_table_session,
)
from menu.services.catalog import get_menu_sections
from tables.models import Table, TableSession
from tables.services.sessions import OPEN_SESSION_STATUSES, get_latest_trackable_session, get_participant_session


@customer_required(api=True)
@require_http_methods(["POST"])
def api_place_order_view(request):
    expire_stale()
    session, is_owner = get_participant_session(request, request.customer)
    if session is None:
        return json_error(
            "NO_ACTIVE_SESSION",
            "No active session found. Scan a Table QR or start Takeaway first.",
            status=409,
        )

    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return json_error("INVALID_JSON", "Invalid JSON payload.", status=400)
    if not isinstance(payload, dict):
        return json_error("INVALID_JSON", "JSON object required.", status=400)

    lang = str(payload.get("lang") or request.session.get("menu_lang", "en"))

    try:
        order, created = place_order(
            session=session,
            customer=request.customer,
            raw_items=payload.get("items"),
            order_type=str(payload.get("order_type") or "dine_in"),
            client_request_id=payload.get("client_request_id"),
        )
    except OrderingError as exc:
        return json_error(exc.code, exc.message, status=exc.status)

    return json_ok(
        {"order": serialize_order(order, customer=request.customer, is_owner=is_owner, lang=lang)},
        status=201 if created else 200,
    )


@customer_required(api=True)
@require_http_methods(["POST"])
def api_cancel_order_view(request, order_id: int):
    session, is_owner = get_participant_session(request, request.customer)
    if session is None:
        return json_error("NOT_FOUND", "Order not found.", status=404)

    reason = ""
    if request.content_type and "application/json" in request.content_type:
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
            if isinstance(payload, dict):
                reason = str(payload.get("reason") or "")
        except (ValueError, UnicodeDecodeError):
            return json_error("INVALID_JSON", "Invalid JSON payload.", status=400)
    else:
        reason = str(request.POST.get("reason") or "")

    lang = request.session.get("menu_lang", "en")
    try:
        order = cancel_customer_order(
            order_id=order_id,
            session=session,
            customer=request.customer,
            is_owner=is_owner,
            reason=reason,
        )
    except OrderingError as exc:
        return json_error(exc.code, exc.message, status=exc.status)

    return json_ok({"order": serialize_order(order, customer=request.customer, is_owner=is_owner, lang=lang)})


@customer_required(api=True)
@require_http_methods(["GET"])
def api_session_status_view(request, session_id):
    expire_stale()
    session = (
        TableSession.objects.select_related("table", "verified_by")
        .filter(pk=session_id, customer=request.customer)
        .first()
    )
    is_owner = True
    if session is None:
        joined_id = request.session.get("joined_session_id")
        if joined_id and str(joined_id) == str(session_id):
            session = (
                TableSession.objects.select_related("table", "verified_by")
                .filter(pk=session_id)
                .first()
            )
            is_owner = False

    if session is None:
        return json_error("NOT_FOUND", "Session not found.", status=404)

    lang = request.GET.get("lang") or request.session.get("menu_lang", "en")
    return json_ok(get_session_status_payload(session, request.customer, is_owner, lang=str(lang)))


def _parse_reason(request) -> tuple[str | None, object | None]:
    if request.content_type and "application/json" in request.content_type:
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return None, json_error("INVALID_JSON", "Invalid JSON payload.", status=400)
        if not isinstance(payload, dict):
            return None, json_error("INVALID_JSON", "JSON object required.", status=400)
        return str(payload.get("reason") or ""), None
    return str(request.POST.get("reason") or ""), None


@staff_role_required(StaffUser.Role.KITCHEN, StaffUser.Role.ADMIN)
@require_http_methods(["GET"])
def kitchen_panel_view(request):
    initial_feed = get_kitchen_feed_payload()
    return render(
        request,
        "orders/kitchen_panel.html",
        {
            "staff_user": request.user,
            "initial_feed": initial_feed,
        },
    )


@staff_role_required(StaffUser.Role.KITCHEN, StaffUser.Role.ADMIN, api=True)
@require_http_methods(["GET"])
def api_kitchen_orders_view(request):
    return json_ok(get_kitchen_feed_payload())


@staff_role_required(StaffUser.Role.KITCHEN, StaffUser.Role.ADMIN, api=True)
@require_http_methods(["POST"])
def api_kitchen_accept_view(request, order_id: int):
    try:
        order = accept_order(order_id, request.user)
    except KitchenError as exc:
        return json_error(exc.code, exc.message, status=exc.status)
    return json_ok({"order_id": order.pk, "status": order.status})


@staff_role_required(StaffUser.Role.KITCHEN, StaffUser.Role.ADMIN, api=True)
@require_http_methods(["POST"])
def api_kitchen_reject_view(request, order_id: int):
    reason, err = _parse_reason(request)
    if err is not None:
        return err
    try:
        order = reject_order(order_id, request.user, reason or "")
    except KitchenError as exc:
        return json_error(exc.code, exc.message, status=exc.status)
    return json_ok({"order_id": order.pk, "status": order.status})


@staff_role_required(StaffUser.Role.KITCHEN, StaffUser.Role.ADMIN, api=True)
@require_http_methods(["POST"])
def api_kitchen_preparing_view(request, order_id: int):
    try:
        order = start_preparing(order_id, request.user)
    except KitchenError as exc:
        return json_error(exc.code, exc.message, status=exc.status)
    return json_ok({"order_id": order.pk, "status": order.status})


@staff_role_required(StaffUser.Role.KITCHEN, StaffUser.Role.ADMIN, api=True)
@require_http_methods(["POST"])
def api_kitchen_ready_view(request, order_id: int):
    try:
        order = mark_ready(order_id, request.user)
    except KitchenError as exc:
        return json_error(exc.code, exc.message, status=exc.status)
    return json_ok({"order_id": order.pk, "status": order.status})


@staff_role_required(StaffUser.Role.KITCHEN, StaffUser.Role.ADMIN, api=True)
@require_http_methods(["POST"])
def api_kitchen_cancel_item_view(request, item_id: int):
    reason, err = _parse_reason(request)
    if err is not None:
        return err
    try:
        res = cancel_order_item(item_id, request.user, reason or "")
    except KitchenError as exc:
        return json_error(exc.code, exc.message, status=exc.status)
    return json_ok(res)


@staff_role_required(StaffUser.Role.KITCHEN, StaffUser.Role.ADMIN, api=True)
@require_http_methods(["POST"])
def api_kitchen_toggle_availability_view(request, menu_item_id: int):
    try:
        res = toggle_menu_item_availability(menu_item_id)
    except KitchenError as exc:
        return json_error(exc.code, exc.message, status=exc.status)
    return json_ok(res)


@staff_role_required(StaffUser.Role.WAITER, StaffUser.Role.ADMIN)
@require_http_methods(["GET"])
def waiter_panel_view(request):
    initial_feed = get_waiter_feed_payload()
    return render(
        request,
        "orders/waiter_panel.html",
        {
            "staff_user": request.user,
            "initial_feed": initial_feed,
        },
    )


@staff_role_required(StaffUser.Role.WAITER, StaffUser.Role.ADMIN, api=True)
@require_http_methods(["GET"])
def api_waiter_feed_view(request):
    return json_ok(get_waiter_feed_payload())


@staff_role_required(StaffUser.Role.WAITER, StaffUser.Role.ADMIN, api=True)
@require_http_methods(["POST"])
def api_waiter_verify_session_view(request, session_id):
    try:
        session = verify_table_session(session_id, request.user)
    except WaiterError as exc:
        return json_error(exc.code, exc.message, status=exc.status)
    return json_ok(
        {
            "session_id": str(session.id),
            "verified_by": request.user.username,
        }
    )


@staff_role_required(StaffUser.Role.WAITER, StaffUser.Role.ADMIN, api=True)
@require_http_methods(["POST"])
def api_waiter_reject_session_view(request, session_id):
    reason, err = _parse_reason(request)
    if err is not None:
        return err
    try:
        session = reject_table_session(session_id, request.user, reason or "")
    except WaiterError as exc:
        return json_error(exc.code, exc.message, status=exc.status)
    return json_ok({"session_id": str(session.id), "status": session.status})


@staff_role_required(StaffUser.Role.WAITER, StaffUser.Role.ADMIN, api=True)
@require_http_methods(["POST"])
def api_waiter_mark_served_view(request, order_id: int):
    try:
        order = mark_order_served(order_id, request.user)
    except WaiterError as exc:
        return json_error(exc.code, exc.message, status=exc.status)
    return json_ok({"order_id": order.pk, "status": order.status})


@staff_role_required(StaffUser.Role.WAITER, StaffUser.Role.ADMIN, api=True)
@require_http_methods(["POST"])
def api_waiter_acknowledge_complaint_view(request, complaint_id: int):
    try:
        comp = acknowledge_complaint(complaint_id, request.user)
    except WaiterError as exc:
        return json_error(exc.code, exc.message, status=exc.status)
    return json_ok({"complaint_id": comp.pk, "status": comp.status})


@staff_role_required(StaffUser.Role.WAITER, StaffUser.Role.ADMIN, api=True)
@require_http_methods(["POST"])
def api_waiter_resolve_complaint_view(request, complaint_id: int):
    note = ""
    if request.content_type and "application/json" in request.content_type:
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
            if not isinstance(payload, dict):
                return json_error("INVALID_JSON", "JSON object required.", status=400)
            note = str(payload.get("resolution_note") or payload.get("reason") or "")
        except (ValueError, UnicodeDecodeError):
            return json_error("INVALID_JSON", "Invalid JSON payload.", status=400)
    else:
        note = str(request.POST.get("resolution_note") or request.POST.get("reason") or "")

    try:
        comp = resolve_complaint(complaint_id, request.user, note)
    except WaiterError as exc:
        return json_error(exc.code, exc.message, status=exc.status)
    return json_ok({"complaint_id": comp.pk, "status": comp.status})


@staff_role_required(StaffUser.Role.WAITER, StaffUser.Role.ADMIN)
@require_http_methods(["GET", "POST"])
def waiter_assist_view(request):
    if request.method == "GET":
        sections = get_menu_sections("en")
        open_sessions = {
            s.table_id: s
            for s in TableSession.objects.filter(
                table__isnull=False,
                status__in=OPEN_SESSION_STATUSES,
            ).select_related("customer")
        }
        tables_list = [
            {
                "id": str(t.id),
                "table_number": t.table_number,
                "occupied": t.pk in open_sessions,
                "customer_name": (
                    open_sessions[t.pk].customer.name or open_sessions[t.pk].customer.phone_number
                    if t.pk in open_sessions
                    else ""
                ),
                "customer_phone": (
                    open_sessions[t.pk].customer.phone_number
                    if t.pk in open_sessions
                    else ""
                ),
            }
            for t in Table.objects.order_by("table_number")
        ]
        selected_table_id = str(request.GET.get("table") or "")
        return render(
            request,
            "orders/waiter_assist.html",
            {
                "staff_user": request.user,
                "sections": sections,
                "tables": tables_list,
                "selected_table_id": selected_table_id,
            },
        )

    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return json_error("INVALID_JSON", "Invalid JSON payload.", status=400)
    if not isinstance(payload, dict):
        return json_error("INVALID_JSON", "JSON object required.", status=400)

    try:
        session, order, created = place_assisted_order(
            staff_user=request.user,
            raw_phone=str(payload.get("phone_number") or ""),
            customer_name=str(payload.get("customer_name") or ""),
            mode=str(payload.get("mode") or "dine_in"),
            table_id=payload.get("table_id"),
            raw_items=payload.get("items"),
            order_type=str(payload.get("order_type") or payload.get("mode") or "dine_in"),
            client_request_id=str(payload.get("client_request_id") or ""),
        )
    except WaiterError as exc:
        return json_error(exc.code, exc.message, status=exc.status)

    return json_ok(
        {
            "session_id": str(session.id),
            "join_code": session.join_code,
            "order": serialize_order(order, customer=session.customer, is_owner=True, lang="en"),
        },
        status=201 if created else 200,
    )


def _parse_json_object(request) -> tuple[dict | None, object | None]:
    if not (request.content_type and "application/json" in request.content_type):
        return {}, None
    try:
        payload = json.loads(request.body.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return None, json_error("INVALID_JSON", "Invalid JSON payload.", status=400)
    if not isinstance(payload, dict):
        return None, json_error("INVALID_JSON", "JSON object required.", status=400)
    return payload, None


@require_http_methods(["POST"])
def api_bill_request_view(request):
    expire_stale()
    payload, err = _parse_json_object(request)
    if err is not None:
        return err

    raw_sid = (payload.get("session_id") or "").strip()
    customer = get_authenticated_customer(request)

    # Customer bill request always takes precedence when no explicit session_id is supplied,
    # preventing collisions when Staff and Customer share one browser across tabs.
    if not raw_sid and customer is not None:
        session, is_owner = get_participant_session(request, customer)
        if session is None:
            return json_error("NO_ACTIVE_SESSION", "No open session found.", status=409)
        try:
            bill = request_bill(
                session,
                is_owner=is_owner,
                redeem_points=bool(payload.get("redeem_points")),
            )
        except BillingError as exc:
            return json_error(exc.code, exc.message, status=exc.status)
        return json_ok({"bill": serialize_bill(bill)})

    staff_user = get_staff_user_for_roles(
        request, StaffUser.Role.WAITER, StaffUser.Role.ADMIN, StaffUser.Role.KITCHEN
    )
    if staff_user is not None:
        if staff_user.role not in (StaffUser.Role.WAITER, StaffUser.Role.ADMIN):
            return json_error("FORBIDDEN", "Only table owner or waiter/admin can request a bill.", status=403)
        try:
            sid_uuid = uuid.UUID(raw_sid)
        except (ValueError, TypeError, AttributeError):
            return json_error("INVALID_SESSION_ID", "Valid session_id is required.", status=400)
        session = TableSession.objects.select_related("customer").filter(pk=sid_uuid).first()
        if session is None:
            return json_error("NOT_FOUND", "Session not found.", status=404)
        try:
            bill = request_bill(session, staff_user=staff_user, redeem_points=False)
        except BillingError as exc:
            return json_error(exc.code, exc.message, status=exc.status)
        return json_ok({"bill": serialize_bill(bill)})

    return json_error("UNAUTHORIZED", "Please log in to request the bill.", status=401)


@staff_role_required(StaffUser.Role.WAITER, StaffUser.Role.ADMIN, api=True)
@require_http_methods(["POST"])
def api_waiter_request_bill_view(request, session_id):
    expire_stale()
    session = TableSession.objects.select_related("customer").filter(pk=session_id).first()
    if session is None:
        return json_error("NOT_FOUND", "Session not found.", status=404)
    try:
        bill = request_bill(session, staff_user=request.user, redeem_points=False)
    except BillingError as exc:
        return json_error(exc.code, exc.message, status=exc.status)
    return json_ok({"bill": serialize_bill(bill)})


@customer_required(api=True)
@require_http_methods(["POST"])
def api_bill_cancel_view(request):
    session, is_owner = get_participant_session(request, request.customer)
    if session is None:
        return json_error("NO_ACTIVE_SESSION", "No open session found.", status=409)
    try:
        cancel_bill_request(session, is_owner=is_owner)
    except BillingError as exc:
        return json_error(exc.code, exc.message, status=exc.status)
    return json_ok({"session_id": str(session.id), "status": TableSession.Status.ACTIVE})


@customer_required(api=True)
@require_http_methods(["POST"])
def api_bill_pay_view(request):
    session, _is_owner = get_participant_session(request, request.customer)
    if session is None:
        return json_error("NO_ACTIVE_SESSION", "No open session found.", status=409)
    try:
        data = create_online_payment_order(session, request.customer)
    except PaymentError as exc:
        return json_error(exc.code, exc.message, status=exc.status)
    return json_ok(data)


@customer_required(api=True)
@require_http_methods(["POST"])
def api_payment_verify_view(request):
    payload, err = _parse_json_object(request)
    if err is not None:
        return err
    try:
        bill = verify_checkout_payment(
            request.customer,
            razorpay_order_id=str(payload.get("razorpay_order_id") or ""),
            razorpay_payment_id=str(payload.get("razorpay_payment_id") or ""),
            razorpay_signature=str(payload.get("razorpay_signature") or ""),
        )
    except PaymentError as exc:
        return json_error(exc.code, exc.message, status=exc.status)
    return json_ok({"bill": serialize_bill(bill)})


@customer_required(api=True)
@require_http_methods(["POST"])
def api_payment_mock_complete_view(request):
    payload, err = _parse_json_object(request)
    if err is not None:
        return err
    session, _is_owner = get_participant_session(request, request.customer)
    if session is None:
        return json_error("NO_ACTIVE_SESSION", "No open session found.", status=409)
    try:
        bill = mock_complete_checkout(session, request.customer, succeed=bool(payload.get("succeed")))
    except PaymentError as exc:
        return json_error(exc.code, exc.message, status=exc.status)
    return json_ok({"bill": serialize_bill(bill)})


@csrf_exempt
@require_http_methods(["POST"])
def api_payment_webhook_view(request):
    sig = request.META.get("HTTP_X_RAZORPAY_SIGNATURE", "")
    try:
        result = handle_webhook_event(request.body, sig)
    except PaymentError as exc:
        return json_error(exc.code, exc.message, status=exc.status)
    return json_ok(result)


@staff_role_required(StaffUser.Role.WAITER, StaffUser.Role.ADMIN, api=True)
@require_http_methods(["POST"])
def api_waiter_mark_paid_view(request, bill_id: int):
    try:
        bill = mark_cash_bill_paid(bill_id, request.user)
    except PaymentError as exc:
        return json_error(exc.code, exc.message, status=exc.status)
    return json_ok({"bill": serialize_bill(bill)})


@require_http_methods(["GET"])
def bill_invoice_view(request, bill_id: int):
    customer = None if request.GET.get("staff") == "1" else get_authenticated_customer(request)
    staff_user = (
        get_staff_user_for_roles(request, StaffUser.Role.WAITER, StaffUser.Role.ADMIN)
        if customer is None
        else None
    )
    is_staff = staff_user is not None

    if not is_staff and customer is None:
        return redirect(f"/login/?next=/bills/{bill_id}/pdf/")

    bill = (
        Bill.objects.select_related("session__table", "session__customer")
        .filter(pk=bill_id)
        .first()
    )
    if bill is None:
        return render(request, "tables/session_conflict.html", {"error_message": "Invoice not found."}, status=404)

    # T-12: another customer always receives 404
    if not is_staff and bill.session.customer_id != customer.pk:
        return render(request, "tables/session_conflict.html", {"error_message": "Invoice not found."}, status=404)

    try:
        return render_invoice_response(bill)
    except BillingError as exc:
        return render(
            request,
            "tables/session_conflict.html",
            {"error_message": exc.message},
            status=exc.status,
        )


@customer_required()
@require_http_methods(["GET"])
def orders_history_view(request):
    history = get_customer_history_payload(request.customer)
    open_session, _ = get_participant_session(request, request.customer)
    return render(
        request,
        "orders/history.html",
        {
            "customer": request.customer,
            "history": history,
            "has_open_session": open_session is not None,
        },
    )


@customer_required(api=True)
@require_http_methods(["GET"])
def api_reorder_view(request, order_id: int):
    lang = str(request.GET.get("lang") or request.session.get("menu_lang", "en"))
    try:
        data = build_reorder_payload(order_id, request.customer, lang=lang)
    except BillingError as exc:
        return json_error(exc.code, exc.message, status=exc.status)
    return json_ok(data)


@customer_required(api=True)
@require_http_methods(["POST"])
def api_submit_feedback_view(request):
    payload, err = _parse_json_object(request)
    if err is not None:
        return err
    try:
        fb = submit_item_feedback(
            request.customer,
            order_item_id=payload.get("order_item_id"),
            rating=payload.get("rating"),
            comment=str(payload.get("comment") or ""),
            joined_session_id=request.session.get("joined_session_id"),
        )
    except FeedbackError as exc:
        return json_error(exc.code, exc.message, status=exc.status)
    return json_ok(
        {
            "feedback": {
                "id": fb.pk,
                "order_item_id": fb.order_item_id,
                "rating": fb.rating,
                "comment": fb.comment,
            }
        },
        status=201,
    )


@customer_required(api=True)
@require_http_methods(["POST"])
def api_raise_complaint_view(request):
    expire_stale()
    payload, err = _parse_json_object(request)
    if err is not None:
        return err

    raw_sid = (payload.get("session_id") or "").strip()
    if raw_sid:
        try:
            sid_uuid = uuid.UUID(raw_sid)
        except (ValueError, TypeError, AttributeError):
            return json_error("INVALID_SESSION_ID", "Invalid session_id.", status=400)
        session = TableSession.objects.filter(pk=sid_uuid, customer=request.customer).first()
        if session is None and str(request.session.get("joined_session_id")) == str(sid_uuid):
            session = TableSession.objects.filter(pk=sid_uuid).first()
        if session is None:
            return json_error("NOT_FOUND", "Session not found.", status=404)
    else:
        session, _ = get_latest_trackable_session(request, request.customer)
        if session is None:
            return json_error(
                "SESSION_CLOSED",
                "Complaints require an active dining visit or pending takeaway pickup.",
                status=409,
            )

    try:
        comp = raise_complaint_or_call(
            request.customer,
            session,
            category_id=payload.get("category_id"),
            description=str(payload.get("description") or ""),
        )
    except ComplaintError as exc:
        return json_error(exc.code, exc.message, status=exc.status)

    return json_ok({"complaint": serialize_session_complaint(comp)}, status=201)
