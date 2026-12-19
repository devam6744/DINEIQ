import json

from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods

from accounts.decorators import customer_required, staff_role_required
from accounts.models import StaffUser
from accounts.responses import json_error, json_ok
from menu.services.catalog import get_menu_sections, normalize_language
from orders.services.expiry import expire_stale
from orders.services.ordering import get_session_status_payload
from tables.models import Table
from tables.services.sessions import (
    SessionError,
    force_close_session,
    get_latest_trackable_session,
    get_owned_open_session,
    get_table_open_session,
    join_table_session,
    start_dinein_session,
    start_takeaway_session,
)


@customer_required()
@require_http_methods(["GET"])
def table_qr_entry_view(request, table_id):
    expire_stale()
    table = get_object_or_404(Table, pk=table_id)
    table_open = get_table_open_session(table)

    if table_open is not None:
        if table_open.customer_id == request.customer.pk:
            return redirect("/menu/")
        if str(request.session.get("joined_session_id")) == str(table_open.id):
            return redirect("/menu/")
        return render(
            request,
            "tables/join_table.html",
            {
                "table": table,
                "customer": request.customer,
                "error_message": "",
            },
        )

    return render(
        request,
        "tables/table_entry.html",
        {
            "table": table,
            "customer": request.customer,
            "existing_session": get_owned_open_session(request.customer),
        },
    )


@customer_required()
@require_http_methods(["GET"])
def takeaway_qr_entry_view(request):
    expire_stale()
    owned = get_owned_open_session(request.customer)
    if owned is not None and owned.table_id is None:
        return redirect("/menu/")

    return render(
        request,
        "tables/takeaway_entry.html",
        {
            "customer": request.customer,
            "existing_session": owned,
        },
    )


@customer_required()
@require_http_methods(["POST"])
def session_start_view(request):
    session_type = (request.POST.get("session_type") or "").strip()
    table_id = (request.POST.get("table_id") or "").strip()

    try:
        if session_type == "dine_in":
            table = get_object_or_404(Table, pk=table_id)
            start_dinein_session(request.customer, table)
            request.session.pop("joined_session_id", None)
            return redirect("/menu/")
        if session_type == "takeaway":
            start_takeaway_session(request.customer)
            request.session.pop("joined_session_id", None)
            return redirect("/menu/")
    except SessionError as exc:
        if exc.code == "TABLE_OCCUPIED":
            table = get_object_or_404(Table, pk=table_id)
            return render(
                request,
                "tables/join_table.html",
                {
                    "table": table,
                    "customer": request.customer,
                    "error_message": exc.message,
                },
            )
        return render(
            request,
            "tables/session_conflict.html",
            {
                "error_message": exc.message,
                "existing_session": get_owned_open_session(request.customer),
            },
            status=exc.status,
        )

    return render(
        request,
        "tables/session_conflict.html",
        {"error_message": "Choose Dine-In or Takeaway to start a session."},
        status=400,
    )


@customer_required()
@require_http_methods(["POST"])
def session_join_view(request):
    table_id = (request.POST.get("table_id") or "").strip()
    join_code = request.POST.get("join_code") or ""
    table = get_object_or_404(Table, pk=table_id)

    try:
        join_table_session(request, request.customer, table, join_code)
    except SessionError as exc:
        return render(
            request,
            "tables/join_table.html",
            {
                "table": table,
                "customer": request.customer,
                "error_message": exc.message,
            },
        )

    return redirect("/menu/")


@customer_required()
@require_http_methods(["GET"])
def menu_session_view(request):
    expire_stale()
    session, is_owner = get_latest_trackable_session(request, request.customer)
    if session is None:
        return render(
            request,
            "tables/session_active.html",
            {
                "customer": request.customer,
                "session": None,
                "is_owner": False,
            },
        )

    raw_lang = request.GET.get("lang")
    if raw_lang:
        lang = normalize_language(raw_lang)
        request.session["menu_lang"] = lang
    else:
        lang = normalize_language(request.session.get("menu_lang", "en"))

    sections = get_menu_sections(lang=lang)
    status_payload = get_session_status_payload(session, request.customer, is_owner, lang=lang)

    return render(
        request,
        "menu/menu.html",
        {
            "customer": request.customer,
            "session": session,
            "is_owner": is_owner,
            "lang": lang,
            "sections": sections,
            "initial_status": status_payload,
        },
    )


@staff_role_required(StaffUser.Role.WAITER, StaffUser.Role.ADMIN, api=True)
@require_http_methods(["POST"])
def api_waiter_force_close_view(request, session_id):
    reason = ""
    if request.content_type and "application/json" in request.content_type:
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return json_error("INVALID_JSON", "Invalid JSON payload.", status=400)
        reason = payload.get("reason", "") if isinstance(payload, dict) else ""
    else:
        reason = request.POST.get("reason", "")

    try:
        session = force_close_session(session_id, request.user, reason)
    except SessionError as exc:
        return json_error(exc.code, exc.message, status=exc.status)

    return json_ok(
        {
            "session_id": str(session.id),
            "status": session.status,
            "close_reason": session.close_reason,
        }
    )
