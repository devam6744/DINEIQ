from django.contrib.auth import authenticate
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from accounts.decorators import customer_required, get_authenticated_customer, staff_role_required
from accounts.models import StaffUser
from accounts.services.auth import (
    get_staff_home_url,
    login_customer,
    login_staff,
    logout_customer,
    logout_staff,
    safe_next_url,
)
from accounts.services.otp import (
    OtpError,
    get_resend_cooldown_remaining,
    mask_phone,
    normalize_phone,
    request_otp,
    verify_otp,
)


def landing_view(request):
    customer = get_authenticated_customer(request)
    return render(
        request,
        "accounts/landing.html",
        {
            "customer": customer,
        },
    )


@require_http_methods(["GET", "POST"])
def customer_login_view(request):
    existing = get_authenticated_customer(request)
    raw_next = request.GET.get("next") or request.POST.get("next") or ""
    if existing is not None:
        if not existing.name.strip():
            return redirect("/login/name/")
        return redirect(safe_next_url(request, raw_next, "/"))

    phone_input = ""
    error_message = ""

    if request.method == "POST":
        phone_input = request.POST.get("phone_number", "")
        try:
            normalized = normalize_phone(phone_input)
            request_otp(normalized)
        except OtpError as exc:
            error_message = exc.message
        else:
            request.session["pending_otp_phone"] = normalized
            safe_next = safe_next_url(request, raw_next, "")
            if safe_next:
                request.session["post_login_next"] = safe_next
            return redirect("/login/verify/")

    return render(
        request,
        "accounts/login.html",
        {
            "phone_input": phone_input,
            "error_message": error_message,
            "next_url": safe_next_url(request, raw_next, ""),
        },
    )


@require_http_methods(["GET", "POST"])
def customer_verify_view(request):
    pending_phone = request.session.get("pending_otp_phone")
    if not pending_phone:
        return redirect("/login/")

    error_message = ""
    info_message = ""
    needs_new_otp = False

    if request.method == "POST":
        action = request.POST.get("action", "verify")
        if action == "resend":
            try:
                request_otp(pending_phone)
            except OtpError as exc:
                error_message = exc.message
            else:
                info_message = "A new 6-digit OTP has been sent."
        else:
            otp_input = request.POST.get("otp", "")
            try:
                customer, _created = verify_otp(pending_phone, otp_input)
            except OtpError as exc:
                error_message = exc.message
                needs_new_otp = exc.code in {"OTP_LOCKED", "OTP_EXPIRED"}
            else:
                next_url = request.session.pop("post_login_next", "")
                login_customer(request, customer)
                if not customer.name.strip():
                    if next_url:
                        request.session["post_login_next"] = next_url
                    return redirect("/login/name/")
                return redirect(safe_next_url(request, next_url, "/"))

    return render(
        request,
        "accounts/verify.html",
        {
            "masked_phone": mask_phone(pending_phone),
            "cooldown_remaining": get_resend_cooldown_remaining(pending_phone),
            "error_message": error_message,
            "info_message": info_message,
            "needs_new_otp": needs_new_otp,
        },
    )


@customer_required(require_name=False)
@require_http_methods(["GET", "POST"])
def customer_name_view(request):
    customer = request.customer
    raw_next = request.GET.get("next") or request.POST.get("next") or request.session.get("post_login_next", "")
    safe_next = safe_next_url(request, raw_next, "/")

    if customer.name.strip():
        request.session.pop("post_login_next", None)
        return redirect(safe_next)

    name_input = ""
    error_message = ""

    if request.method == "POST":
        name_input = (request.POST.get("name") or "").strip()
        if not name_input:
            error_message = "Please enter your name so our kitchen and waiter know who to serve."
        elif len(name_input) > 80:
            error_message = "Name must be 80 characters or fewer."
        else:
            customer.name = name_input
            customer.save(update_fields=["name"])
            request.session.pop("post_login_next", None)
            return redirect(safe_next)

    return render(
        request,
        "accounts/name.html",
        {
            "name_input": name_input,
            "error_message": error_message,
            "next_url": safe_next if safe_next != "/" else "",
        },
    )


@require_http_methods(["POST"])
def customer_logout_view(request):
    logout_customer(request)
    return redirect("/")


@require_http_methods(["GET", "POST"])
def staff_login_view(request):
    user = getattr(request, "user", None)
    raw_next = request.GET.get("next") or request.POST.get("next") or ""
    if user and user.is_authenticated and user.is_active and hasattr(user, "role"):
        return redirect(safe_next_url(request, raw_next, get_staff_home_url(user)))

    username_input = ""
    error_message = ""

    if request.method == "POST":
        username_input = (request.POST.get("username") or "").strip()
        password = request.POST.get("password") or ""
        staff_user = authenticate(request, username=username_input, password=password)
        if staff_user is None or not staff_user.is_active or staff_user.role not in StaffUser.Role.values:
            error_message = "Invalid username or password, or your staff account is deactivated."
        else:
            login_staff(request, staff_user)
            return redirect(safe_next_url(request, raw_next, get_staff_home_url(staff_user)))

    return render(
        request,
        "accounts/staff_login.html",
        {
            "username_input": username_input,
            "error_message": error_message,
            "next_url": safe_next_url(request, raw_next, ""),
        },
    )


@require_http_methods(["GET", "POST"])
def staff_logout_view(request):
    if request.method == "POST":
        logout_staff(request)
        return redirect("/staff/login/")
    return redirect("/staff/")


@staff_role_required(StaffUser.Role.ADMIN, StaffUser.Role.WAITER, StaffUser.Role.KITCHEN)
def staff_portal_view(request):
    return render(
        request,
        "accounts/staff_portal.html",
        {
            "staff_user": request.user,
        },
    )
