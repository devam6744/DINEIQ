from importlib import import_module

from django.conf import settings
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY, load_backend
from django.middleware.csrf import get_token
from django.utils.crypto import constant_time_compare
from django.utils.http import url_has_allowed_host_and_scheme

from accounts.models import Customer, StaffUser

CUSTOMER_SESSION_AGE_SECONDS = 30 * 24 * 60 * 60  # BR-03: 30 days
STAFF_SESSION_AGE_SECONDS = 12 * 60 * 60  # BR-03: 12 hours

STAFF_ROLE_COOKIE_NAMES = {
    StaffUser.Role.KITCHEN: "dineiq_kitchen_sid",
    StaffUser.Role.WAITER: "dineiq_waiter_sid",
    StaffUser.Role.ADMIN: "dineiq_admin_sid",
}


def _session_store(session_key: str | None = None):
    engine = import_module(settings.SESSION_ENGINE)
    return engine.SessionStore(session_key=session_key)


def get_role_cookie_name(role: str) -> str | None:
    return STAFF_ROLE_COOKIE_NAMES.get(role)


def init_role_session_state(request) -> None:
    if not hasattr(request, "_role_session_updates"):
        request._role_session_updates = {}
    if not hasattr(request, "_role_cookie_deletes"):
        request._role_cookie_deletes = set()


def apply_role_session_cookies(request, response):
    for cookie_name in getattr(request, "_role_cookie_deletes", ()):
        response.delete_cookie(cookie_name, path="/", samesite="Lax")

    for cookie_name, (session_key, max_age) in getattr(request, "_role_session_updates", {}).items():
        response.set_cookie(
            cookie_name,
            session_key,
            max_age=max_age,
            httponly=True,
            samesite="Lax",
            secure=getattr(settings, "SESSION_COOKIE_SECURE", not settings.DEBUG),
            path="/",
        )
    return response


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
    """Clear customer session state without affecting staff role cookies."""
    request.session.pop("customer_id", None)
    request.session.pop("joined_session_id", None)
    request.session.cycle_key()


def load_staff_user_from_cookie(request, role: str) -> StaffUser | None:
    """Resolve and validate an active StaffUser from that role's isolated session cookie."""
    cookie_name = get_role_cookie_name(role)
    if not cookie_name:
        return None
    raw_key = request.COOKIES.get(cookie_name)
    if not raw_key:
        return None

    store = _session_store(raw_key)
    user_id = store.get(SESSION_KEY)
    backend_path = store.get(BACKEND_SESSION_KEY)
    session_hash = store.get(HASH_SESSION_KEY)
    if not user_id or not backend_path:
        return None

    try:
        backend = load_backend(backend_path)
        user = backend.get_user(user_id)
    except Exception:
        return None

    if user is None or not getattr(user, "is_active", False):
        return None
    if getattr(user, "role", None) != role:
        return None
    if session_hash and not constant_time_compare(session_hash, user.get_session_auth_hash()):
        return None

    user.backend = backend_path
    return user


def get_active_staff_sessions(request) -> dict[str, StaffUser]:
    """Return active StaffUsers currently signed in across role-scoped cookies."""
    active: dict[str, StaffUser] = {}
    for role in (StaffUser.Role.ADMIN, StaffUser.Role.WAITER, StaffUser.Role.KITCHEN):
        user = load_staff_user_from_cookie(request, role)
        if user is not None:
            active[role] = user
    return active


def get_staff_user_for_roles(request, *roles: str) -> StaffUser | None:
    """Resolve the highest-priority StaffUser matching `roles` from role cookies or fallback."""
    for role in roles:
        user = load_staff_user_from_cookie(request, role)
        if user is not None:
            return user

    fallback_user = getattr(request, "user", None)
    if (
        fallback_user is not None
        and fallback_user.is_authenticated
        and getattr(fallback_user, "is_active", False)
        and getattr(fallback_user, "role", None) in roles
    ):
        return fallback_user
    return None


def login_staff(request, user: StaffUser) -> None:
    """Authenticate StaffUser into its own role-scoped cookie with rotated key & 12h expiry (BR-03)."""
    init_role_session_state(request)
    cookie_name = get_role_cookie_name(user.role)
    if not cookie_name:
        return

    old_key = request.COOKIES.get(cookie_name)
    if old_key:
        _session_store(old_key).delete()

    store = _session_store()
    store.create()
    store[SESSION_KEY] = str(user.pk)
    store[BACKEND_SESSION_KEY] = getattr(user, "backend", "django.contrib.auth.backends.ModelBackend")
    store[HASH_SESSION_KEY] = user.get_session_auth_hash()
    store.set_expiry(STAFF_SESSION_AGE_SECONDS)
    store.save()

    request._role_cookie_deletes.discard(cookie_name)
    request._role_session_updates[cookie_name] = (store.session_key, STAFF_SESSION_AGE_SECONDS)
    request.user = user

    # Ensure a CSRF cookie exists without rotating an existing browser tab's CSRF token
    if not request.META.get("CSRF_COOKIE"):
        get_token(request)


def _infer_logout_roles(request, explicit_role: str | None = None) -> list[str]:
    if explicit_role in STAFF_ROLE_COOKIE_NAMES:
        return [explicit_role]

    referer = (request.META.get("HTTP_REFERER") or "").lower()
    if "/kitchen" in referer:
        return [StaffUser.Role.KITCHEN]
    if "/waiter" in referer:
        return [StaffUser.Role.WAITER]
    if "/dashboard" in referer or "/admin" in referer:
        return [StaffUser.Role.ADMIN]

    return [role for role in STAFF_ROLE_COOKIE_NAMES if request.COOKIES.get(STAFF_ROLE_COOKIE_NAMES[role])]


def logout_staff(request, role: str | None = None) -> None:
    """Log out only the specified (or inferred) staff role without disturbing customer or other staff."""
    init_role_session_state(request)
    target_roles = _infer_logout_roles(request, explicit_role=role)

    for target_role in target_roles:
        cookie_name = STAFF_ROLE_COOKIE_NAMES[target_role]
        raw_key = request.COOKIES.get(cookie_name)
        if raw_key:
            _session_store(raw_key).delete()
        request._role_session_updates.pop(cookie_name, None)
        request._role_cookie_deletes.add(cookie_name)

    # Also clear Django auth keys from shared sessionid if set (e.g. TestClient.force_login)
    # without flushing customer_id or joined_session_id.
    if hasattr(request, "session"):
        changed = False
        for k in (SESSION_KEY, BACKEND_SESSION_KEY, HASH_SESSION_KEY):
            if k in request.session:
                request.session.pop(k, None)
                changed = True
        if changed:
            request.session.save()


def get_staff_home_url(user: StaffUser) -> str:
    """Return landing route for staff role."""
    if user.role == StaffUser.Role.KITCHEN:
        return "/kitchen/"
    if user.role == StaffUser.Role.WAITER:
        return "/waiter/"
    if user.role == StaffUser.Role.ADMIN:
        return "/dashboard/"
    return "/staff/"
