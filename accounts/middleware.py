from django.utils.deprecation import MiddlewareMixin

from accounts.models import StaffUser
from accounts.services.auth import (
    apply_role_session_cookies,
    get_staff_user_for_roles,
    init_role_session_state,
)


class RoleSessionMiddleware(MiddlewareMixin):
    """
    Resolve staff `request.user` from role-scoped cookies so Customer, Kitchen,
    Waiter, and Admin can stay signed in simultaneously in one browser.

    Falls back to standard `sessionid` `request.user` when no role cookie exists
    (preserving `TestClient.force_login` compatibility).
    """

    def process_request(self, request):
        init_role_session_state(request)
        path = request.path

        if path.startswith("/kitchen/") or path.startswith("/api/kitchen/"):
            staff = get_staff_user_for_roles(
                request, StaffUser.Role.KITCHEN, StaffUser.Role.ADMIN, StaffUser.Role.WAITER
            )
            if staff is not None:
                request.user = staff
        elif path.startswith("/waiter/") or path.startswith("/api/waiter/"):
            staff = get_staff_user_for_roles(
                request, StaffUser.Role.WAITER, StaffUser.Role.ADMIN, StaffUser.Role.KITCHEN
            )
            if staff is not None:
                request.user = staff
        elif path.startswith("/dashboard/") or path.startswith("/admin/"):
            staff = get_staff_user_for_roles(
                request, StaffUser.Role.ADMIN, StaffUser.Role.WAITER, StaffUser.Role.KITCHEN
            )
            if staff is not None:
                request.user = staff
        elif path.startswith("/staff/") and path not in ("/staff/login/", "/staff/logout/"):
            staff = get_staff_user_for_roles(
                request, StaffUser.Role.ADMIN, StaffUser.Role.WAITER, StaffUser.Role.KITCHEN
            )
            if staff is not None:
                request.user = staff

    def process_response(self, request, response):
        return apply_role_session_cookies(request, response)
