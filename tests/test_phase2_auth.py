import io
import re
from contextlib import redirect_stdout
from datetime import timedelta
from unittest.mock import patch

from django.core.cache import cache
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone


class OtpServiceTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_normalize_phone_forgiving_and_validation(self):
        from accounts.services.otp import OtpError, normalize_phone

        self.assertEqual(normalize_phone("+91 98765-43210"), "9876543210")
        self.assertEqual(normalize_phone("09876543210"), "9876543210")
        self.assertEqual(normalize_phone(" 98765 43210 "), "9876543210")

        for bad in ("", "12345", "abcdefghij", "1234567890123"):
            with self.assertRaises(OtpError):
                normalize_phone(bad)

    @override_settings(OTP_MODE="console")
    def test_t01_otp_hashed_expiry_attempt_limit_and_resend_limits(self):
        from accounts.services.otp import OtpError, OtpRateLimitError, request_otp, verify_otp

        now = timezone.now()
        with patch("accounts.services.otp.timezone.now", return_value=now):
            buf = io.StringIO()
            with redirect_stdout(buf):
                res = request_otp("9876543210")
            output = buf.getvalue()
            match = re.search(r"(\d{6})", output)
            self.assertIsNotNone(match, f"Expected 6-digit OTP in console output, got: {output}")
            otp_code = match.group(1)

            # OTP must never be exposed in return payload
            self.assertFalse(hasattr(res, "otp"))
            self.assertNotIn(otp_code, str(res.__dict__))

            # Stored OTP in cache must be hashed, not plaintext
            cached = cache.get("otp:challenge:9876543210")
            self.assertIsNotNone(cached)
            self.assertNotEqual(cached["code_hash"], otp_code)

            # Resend within 30s must be blocked
            with self.assertRaises(OtpRateLimitError) as ctx:
                request_otp("9876543210")
            self.assertEqual(ctx.exception.code, "RESEND_COOLDOWN")

        # After 31 seconds, resend succeeds (count=2)
        with patch("accounts.services.otp.timezone.now", return_value=now + timedelta(seconds=31)):
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                request_otp("9876543210")
            otp2 = re.search(r"(\d{6})", buf2.getvalue()).group(1)

        # Wrong OTP attempts: 3 wrong tries lock and invalidate the challenge
        wrong_code = "000000" if otp2 != "000000" else "999999"
        with patch("accounts.services.otp.timezone.now", return_value=now + timedelta(seconds=40)):
            with self.assertRaises(OtpError) as e1:
                verify_otp("9876543210", wrong_code)
            self.assertEqual(e1.exception.code, "OTP_INVALID")

            with self.assertRaises(OtpError) as e2:
                verify_otp("9876543210", wrong_code)
            self.assertEqual(e2.exception.code, "OTP_INVALID")

            with self.assertRaises(OtpError) as e3:
                verify_otp("9876543210", wrong_code)
            self.assertEqual(e3.exception.code, "OTP_LOCKED")

            # Even the real OTP is now rejected because challenge was invalidated
            with self.assertRaises(OtpError):
                verify_otp("9876543210", otp2)

        # Hourly rate limit: max 5 sends per hour per phone (already sent 2 -> 3,4,5 pass, 6th fails)
        for i, offset in enumerate((65, 100, 135), start=3):
            with patch("accounts.services.otp.timezone.now", return_value=now + timedelta(seconds=offset)):
                buf_n = io.StringIO()
                with redirect_stdout(buf_n):
                    request_otp("9876543210")
                last_otp = re.search(r"(\d{6})", buf_n.getvalue()).group(1)

        with patch("accounts.services.otp.timezone.now", return_value=now + timedelta(seconds=170)):
            with self.assertRaises(OtpRateLimitError) as ctx_hr:
                request_otp("9876543210")
            self.assertEqual(ctx_hr.exception.code, "HOURLY_LIMIT")

        # Expiry check: 5 minutes + 1 second after last send (at offset 135 + 301 = 436s)
        with patch("accounts.services.otp.timezone.now", return_value=now + timedelta(seconds=436)):
            with self.assertRaises(OtpError) as exp_err:
                verify_otp("9876543210", last_otp)
            self.assertEqual(exp_err.exception.code, "OTP_EXPIRED")

    @override_settings(OTP_MODE="console")
    def test_otp_valid_verification_creates_then_reuses_customer(self):
        from accounts.models import Customer
        from accounts.services.otp import request_otp, verify_otp

        buf = io.StringIO()
        with redirect_stdout(buf):
            request_otp("9123456789")
        otp_code = re.search(r"(\d{6})", buf.getvalue()).group(1)

        customer, created = verify_otp("9123456789", otp_code)
        self.assertTrue(created)
        self.assertEqual(customer.phone_number, "9123456789")
        self.assertEqual(Customer.objects.count(), 1)

        # Replay of the same OTP after successful verify must fail
        with self.assertRaises(Exception):
            verify_otp("9123456789", otp_code)

    def test_demo_otp_mode_only_when_debug_true(self):
        from accounts.services.otp import OtpError, request_otp, verify_otp

        with override_settings(DEBUG=False, OTP_MODE="demo"):
            with self.assertRaises(OtpError) as ctx:
                request_otp("9123456780")
            self.assertEqual(ctx.exception.code, "OTP_DELIVERY_UNAVAILABLE")

        with override_settings(DEBUG=True, OTP_MODE="demo"):
            buf = io.StringIO()
            with redirect_stdout(buf):
                request_otp("9123456781")
            customer, created = verify_otp("9123456781", "123456")
            self.assertTrue(created)
            self.assertEqual(customer.phone_number, "9123456781")


class AuthFlowAndDecoratorsTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_br01_public_vs_protected_routes_and_name_gate(self):
        # Public landing and login pages render 200
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/login/").status_code, 200)
        self.assertEqual(self.client.get("/staff/login/").status_code, 200)

        # Protected customer page redirects to /login/
        resp = self.client.get("/login/name/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp["Location"])

    @override_settings(OTP_MODE="console")
    def test_br02_br03_br04_customer_otp_login_flow_session_rotation_and_expiry(self):
        from accounts.models import Customer

        # Establish an initial anonymous session key
        self.client.get("/login/")
        pre_key = self.client.session.session_key

        buf = io.StringIO()
        with redirect_stdout(buf):
            resp = self.client.post("/login/", {"phone_number": "+91 98765 00001"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/login/verify/")
        otp_code = re.search(r"(\d{6})", buf.getvalue()).group(1)

        # Verify page renders without leaking OTP
        verify_page = self.client.get("/login/verify/")
        self.assertEqual(verify_page.status_code, 200)
        self.assertNotIn(otp_code, verify_page.content.decode("utf-8"))

        # Submit OTP -> first-time customer goes to /login/name/, key rotated, 30-day expiry
        resp2 = self.client.post("/login/verify/", {"otp": otp_code})
        self.assertEqual(resp2.status_code, 302)
        self.assertTrue(resp2["Location"].startswith("/login/name/"))
        self.assertNotEqual(self.client.session.session_key, pre_key)
        self.assertEqual(self.client.session.get_expiry_age(), 30 * 24 * 60 * 60)

        # Empty name rejected on /login/name/
        bad_name = self.client.post("/login/name/", {"name": "   "})
        self.assertEqual(bad_name.status_code, 200)
        self.assertFalse(Customer.objects.get(phone_number="9876500001").name)

        # Valid name saved and continues
        good_name = self.client.post("/login/name/", {"name": "Maushmi Sharma"})
        self.assertEqual(good_name.status_code, 302)
        self.assertEqual(Customer.objects.get(phone_number="9876500001").name, "Maushmi Sharma")

    def test_staff_auth_12h_expiry_inactive_blocked_and_role_decorator_403(self):
        from accounts.decorators import customer_required, staff_role_required
        from accounts.models import StaffUser

        waiter = StaffUser.objects.create_user(
            username="waiter_p2",
            password="WaiterPass123!",
            role=StaffUser.Role.WAITER,
        )
        inactive_kitchen = StaffUser.objects.create_user(
            username="kitchen_off",
            password="KitchenPass123!",
            role=StaffUser.Role.KITCHEN,
            is_active=False,
        )

        # Inactive staff cannot log in
        bad_login = self.client.post("/staff/login/", {"username": "kitchen_off", "password": "KitchenPass123!"})
        self.assertEqual(bad_login.status_code, 200)
        self.assertFalse(bad_login.wsgi_request.user.is_authenticated)

        # Valid staff login rotates role-specific session key and sets 12-hour expiry without touching customer sessionid
        from importlib import import_module
        from django.conf import settings

        self.client.get("/staff/login/")
        old_customer_key = self.client.session.session_key
        ok_login = self.client.post("/staff/login/", {"username": "waiter_p2", "password": "WaiterPass123!"})
        self.assertEqual(ok_login.status_code, 302)
        self.assertEqual(self.client.session.session_key, old_customer_key)
        self.assertIn("dineiq_waiter_sid", self.client.cookies)
        waiter_sid = self.client.cookies["dineiq_waiter_sid"].value
        waiter_store = import_module(settings.SESSION_ENGINE).SessionStore(session_key=waiter_sid)
        self.assertEqual(waiter_store.get_expiry_age(), 12 * 60 * 60)

        # Second login rotates the waiter role session key (BR-03)
        ok_login2 = self.client.post("/staff/login/", {"username": "waiter_p2", "password": "WaiterPass123!"})
        self.assertEqual(ok_login2.status_code, 302)
        self.assertNotEqual(self.client.cookies["dineiq_waiter_sid"].value, waiter_sid)

        # Wrong role gets 403 on kitchen-only decorated view/API
        @staff_role_required("kitchen", "admin", api=True)
        def dummy_kitchen_api(request):
            return HttpResponse("ok")

        rf = RequestFactory()
        req = rf.get("/api/kitchen/orders/")
        req.user = waiter
        api_resp = dummy_kitchen_api(req)
        self.assertEqual(api_resp.status_code, 403)
        self.assertIn(b'"ok": false', api_resp.content)

        # Unauthenticated API call to customer_required returns 401 JSON
        @customer_required(api=True)
        def dummy_cust_api(request):
            return HttpResponse("ok")

        req_anon = rf.get("/api/orders/")
        req_anon.session = self.client.session
        # Clear customer_id if any
        if "customer_id" in req_anon.session:
            del req_anon.session["customer_id"]
        anon_resp = dummy_cust_api(req_anon)
        self.assertEqual(anon_resp.status_code, 401)
        self.assertIn(b'"UNAUTHORIZED"', anon_resp.content)

        # Open redirect ?next=https://evil.example/ is rejected
        evil = self.client.post(
            "/staff/login/?next=https://evil.example/phish",
            {"username": "waiter_p2", "password": "WaiterPass123!"},
        )
        self.assertEqual(evil.status_code, 302)
        self.assertFalse(evil["Location"].startswith("https://evil.example"))

        # Staff logout works via POST
        out = self.client.post("/staff/logout/")
        self.assertEqual(out.status_code, 302)
        self.assertEqual(out["Location"], "/staff/login/")
