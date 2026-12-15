from functools import wraps
from urllib.parse import quote

from django.http import HttpResponseForbidden
from django.shortcuts import redirect

from accounts.models import Customer
from accounts.responses import json_error


def get_authenticated_customer(request) -> Customer | None:
    """Resolve verified Customer from session, caching on request for the current cycle."""
    if hasattr(request, "_cached_customer"):
        return request._cached_customer
    customer_id = request.session.get("customer_id")
    customer = Customer.objects.filter(pk=customer_id).first() if customer_id else None
    request._cached_customer = customer
    return customer


def customer_required(require_name: bool = True, api: bool = False):
    """Ensure a verified customer (and completed name per BR-04) before continuing."""

    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            customer = get_authenticated_customer(request)
            if customer is None:
                if api:
                    return json_error("UNAUTHORIZED", "Please log in with OTP to continue.", status=401)
                next_q = quote(request.get_full_path(), safe="")
                return redirect(f"/login/?next={next_q}")

            if require_name and not customer.name.strip():
                if api:
                    return json_error("NAME_REQUIRED", "Please enter your name before ordering.", status=403)
                next_q = quote(request.get_full_path(), safe="")
                return redirect(f"/login/name/?next={next_q}")

            request.customer = customer
            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator


def staff_role_required(*allowed_roles: str, api: bool = False):
    """Restrict access to active StaffUsers matching one of allowed_roles."""

    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            user = getattr(request, "user", None)
            if not user or not user.is_authenticated or not getattr(user, "is_active", False):
                if api:
                    return json_error("UNAUTHORIZED", "Staff sign-in required.", status=401)
                next_q = quote(request.get_full_path(), safe="")
                return redirect(f"/staff/login/?next={next_q}")

            if getattr(user, "role", None) not in allowed_roles:
                if api:
                    return json_error("FORBIDDEN", "You do not have permission for this action.", status=403)
                return HttpResponseForbidden("Access denied: insufficient staff role.")

            return view_func(request, *args, **kwargs)

        return wrapper

    return decorator
