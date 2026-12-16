import json

from django.views.decorators.http import require_http_methods

from accounts.decorators import customer_required
from accounts.responses import json_error, json_ok
from orders.services.expiry import expire_stale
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
