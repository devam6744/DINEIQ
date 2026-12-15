from django.contrib.auth import login as django_login
from django.contrib.auth import logout as django_logout
from django.utils.http import url_has_allowed_host_and_scheme

from accounts.models import Customer, StaffUser

CUSTOMER_SESSION_AGE_SECONDS = 30 * 24 * 60 * 60  # BR-03: 30 days
STAFF_SESSION_AGE_SECONDS = 12 * 60 * 60  # BR-03: 12 hours


def safe_next_url(request, candidate: str | None, fallback: str) -> str:
    """Allow only same-origin relative redirects to prevent open-redirect vulnerabilities."""
    if candidate and url_has_allowed_host_and_scheme(
        url=candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return candidate
    return fallback


def login_customer(request, customer: Customer) -> None:
    """Bind verified customer to session, rotate session key, and set 30-day expiry (BR-03)."""
    request.session.cycle_key()
    request.session["customer_id"] = customer.pk
    request.session.pop("pending_otp_phone", None)
    request.session.set_expiry(CUSTOMER_SESSION_AGE_SECONDS)


def logout_customer(request) -> None:
    """Clear customer session state without affecting unrelated cookies."""
    request.session.pop("customer_id", None)
    request.session.pop("joined_session_id", None)
    request.session.cycle_key()


def login_staff(request, user: StaffUser) -> None:
    """Authenticate StaffUser with session rotation and 12-hour expiry (BR-03)."""
    django_login(request, user)
    request.session.set_expiry(STAFF_SESSION_AGE_SECONDS)


def logout_staff(request) -> None:
    """Log out authenticated staff user."""
    django_logout(request)


def get_staff_home_url(user: StaffUser) -> str:
    """Return landing route for staff role (points to portal until role panels are built)."""
    if user.role == StaffUser.Role.KITCHEN:
        return "/staff/"
    if user.role == StaffUser.Role.WAITER:
        return "/staff/"
    if user.role == StaffUser.Role.ADMIN:
        return "/staff/"
    return "/staff/"
