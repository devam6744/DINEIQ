import re

from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from accounts.decorators import staff_role_required
from accounts.models import StaffUser
from accounts.responses import json_error, json_ok
from dashboard.services import (
    clear_bill_attention,
    get_analytics_payload,
    get_day_end_report,
    refresh_bestsellers,
)
from tables.models import Table
from tables.qr import generate_all_qr_codes, generate_table_qr, generate_takeaway_qr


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
