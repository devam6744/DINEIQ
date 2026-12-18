import json

from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from accounts.decorators import customer_required, staff_role_required
from accounts.models import StaffUser
from accounts.responses import json_error, json_ok
from orders.services.expiry import expire_stale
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
from tables.models import TableSession
from tables.services.sessions import get_participant_session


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
