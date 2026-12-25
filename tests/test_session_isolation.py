import re
import uuid
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings

from accounts.models import Customer, StaffUser
from menu.models import Category, MenuItem, MenuItemTranslation
from orders.models import Order, OrderItem
from tables.models import Table, TableSession

User = get_user_model()


class MultiRoleSingleBrowserIsolationTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            username="iso_admin",
            password="Password123!",
            email="admin@dineiq.local",
        )
        self.waiter = User.objects.create_user(
            username="iso_waiter",
            password="Password123!",
            role=StaffUser.Role.WAITER,
        )
        self.kitchen = User.objects.create_user(
            username="iso_kitchen",
            password="Password123!",
            role=StaffUser.Role.KITCHEN,
        )
        self.customer = Customer.objects.create(phone_number="9876543299", name="Aarav Demo")
        self.table = Table.objects.create(table_number=31)
        cat = Category.objects.create(name="Iso Starters")
        self.dish = MenuItem.objects.create(category=cat, price=Decimal("150.00"), is_available=True)
        MenuItemTranslation.objects.create(menu_item=self.dish, language_code="en", name="Paneer Roll")

    def _login_customer_in_client(self, client: Client, customer: Customer):
        sess = client.session
        sess["customer_id"] = customer.pk
        sess.save()

    @override_settings(DEBUG=True)
    def test_single_browser_holds_all_four_roles_and_bill_request_succeeds(self):
        # 1. Customer logs in & opens a served dine-in session
        self._login_customer_in_client(self.client, self.customer)
        Table.objects.filter(pk=self.table.pk).update(is_active_session=True)
        session = TableSession.objects.create(
            table=self.table,
            customer=self.customer,
            join_code="2468",
            status=TableSession.Status.ACTIVE,
            verified_by=self.waiter,
        )
        order = Order.objects.create(
            session=session,
            placed_by=self.customer,
            order_type=Order.OrderType.DINE_IN,
            client_request_id=uuid.uuid4(),
            status=Order.Status.SERVED,
        )
        OrderItem.objects.create(
            order=order,
            menu_item=self.dish,
            quantity=1,
            price_at_order=self.dish.price,
        )

        # 2. Same browser logs in as Kitchen, Waiter, and Admin sequentially
        r_k = self.client.post("/staff/login/", {"username": "iso_kitchen", "password": "Password123!"})
        self.assertEqual(r_k.status_code, 302)
        self.assertEqual(r_k["Location"], "/kitchen/")
        self.assertIn("dineiq_kitchen_sid", self.client.cookies)

        r_w = self.client.post("/staff/login/", {"username": "iso_waiter", "password": "Password123!"})
        self.assertEqual(r_w.status_code, 302)
        self.assertEqual(r_w["Location"], "/waiter/")
        self.assertIn("dineiq_waiter_sid", self.client.cookies)

        r_a = self.client.post("/staff/login/", {"username": "iso_admin", "password": "Password123!"})
        self.assertEqual(r_a.status_code, 302)
        self.assertEqual(r_a["Location"], "/dashboard/")
        self.assertIn("dineiq_admin_sid", self.client.cookies)

        # 3. All four panels stay accessible simultaneously in the same browser
        self.assertEqual(self.client.get("/menu/").status_code, 200)
        self.assertEqual(self.client.get("/api/kitchen/orders/").status_code, 200)
        self.assertEqual(self.client.get("/api/waiter/feed/").status_code, 200)
        self.assertEqual(self.client.get("/dashboard/").status_code, 200)

        # 4. Customer clicking Request Bill does NOT collide with active staff cookies
        bill_res = self.client.post(
            "/api/bill/request/",
            data={"redeem_points": False},
            content_type="application/json",
        )
        self.assertEqual(bill_res.status_code, 200, bill_res.content)
        self.assertTrue(bill_res.json()["ok"])
        self.assertEqual(bill_res.json()["data"]["bill"]["subtotal"], "150.00")

    def test_role_cookies_enforce_strict_role_boundaries(self):
        # Kitchen-only client cannot open /waiter/ or /dashboard/
        k_client = Client()
        k_client.post("/staff/login/", {"username": "iso_kitchen", "password": "Password123!"})
        self.assertEqual(k_client.get("/kitchen/").status_code, 200)
        self.assertEqual(k_client.get("/waiter/").status_code, 403)
        self.assertEqual(k_client.get("/dashboard/").status_code, 403)

        # Waiter-only client cannot open /kitchen/ or /dashboard/
        w_client = Client()
        w_client.post("/staff/login/", {"username": "iso_waiter", "password": "Password123!"})
        self.assertEqual(w_client.get("/waiter/").status_code, 200)
        self.assertEqual(w_client.get("/kitchen/").status_code, 403)
        self.assertEqual(w_client.get("/dashboard/").status_code, 403)

    def test_staff_and_customer_logouts_are_isolated(self):
        self._login_customer_in_client(self.client, self.customer)
        self.client.post("/staff/login/", {"username": "iso_kitchen", "password": "Password123!"})
        self.client.post("/staff/login/", {"username": "iso_waiter", "password": "Password123!"})

        # Waiter logout only ends waiter session; kitchen & customer remain active
        self.client.post("/staff/logout/", {"role": "waiter"})
        self.assertEqual(self.client.cookies["dineiq_waiter_sid"].value, "")
        self.assertEqual(self.client.get("/waiter/").status_code, 403)
        self.assertEqual(self.client.get("/kitchen/").status_code, 200)
        self.assertEqual(self.client.get("/menu/").status_code, 200)

        # Customer logout only ends customer session; kitchen remains active
        self.client.post("/logout/")
        self.assertEqual(self.client.get("/menu/").status_code, 302)
        self.assertEqual(self.client.get("/kitchen/").status_code, 200)

        # Kitchen logout clears last staff cookie -> /waiter/ and /kitchen/ both redirect to login
        self.client.post("/staff/logout/", {"role": "kitchen"})
        self.assertEqual(self.client.get("/waiter/").status_code, 302)
        self.assertEqual(self.client.get("/kitchen/").status_code, 302)

    def test_waiter_dedicated_assisted_bill_endpoint_and_permissions(self):
        Table.objects.filter(pk=self.table.pk).update(is_active_session=True)
        session = TableSession.objects.create(
            table=self.table,
            customer=self.customer,
            join_code="1122",
            status=TableSession.Status.ACTIVE,
            verified_by=self.waiter,
        )
        order = Order.objects.create(
            session=session,
            placed_by=self.customer,
            placed_by_staff=None,
            order_type=Order.OrderType.DINE_IN,
            client_request_id=uuid.uuid4(),
            status=Order.Status.SERVED,
        )
        OrderItem.objects.create(
            order=order,
            menu_item=self.dish,
            quantity=1,
            price_at_order=self.dish.price,
        )

        # Kitchen cannot call waiter assisted bill endpoint
        self.client.post("/staff/login/", {"username": "iso_kitchen", "password": "Password123!"})
        k_resp = self.client.post(f"/api/waiter/sessions/{session.id}/bill/")
        self.assertEqual(k_resp.status_code, 403)

        # Waiter gets 403 on normal phone session
        self.client.post("/staff/login/", {"username": "iso_waiter", "password": "Password123!"})
        w_denied = self.client.post(f"/api/waiter/sessions/{session.id}/bill/")
        self.assertEqual(w_denied.status_code, 403)

        # Assisted session -> Waiter succeeds with redeem_points=False
        Order.objects.filter(pk=order.pk).update(placed_by_staff=self.waiter)
        w_ok = self.client.post(f"/api/waiter/sessions/{session.id}/bill/")
        self.assertEqual(w_ok.status_code, 200)
        self.assertEqual(w_ok.json()["data"]["bill"]["subtotal"], "150.00")

    def test_cross_tab_csrf_token_remains_valid_after_other_role_login(self):
        csrf_client = Client(enforce_csrf_checks=True)
        self._login_customer_in_client(csrf_client, self.customer)
        Table.objects.filter(pk=self.table.pk).update(is_active_session=True)
        TableSession.objects.create(
            table=self.table,
            customer=self.customer,
            join_code="7788",
            status=TableSession.Status.ACTIVE,
            verified_by=self.waiter,
        )

        # Tab 1 loads /menu/ and captures CSRF token
        menu_resp = csrf_client.get("/menu/")
        self.assertEqual(menu_resp.status_code, 200)
        match = re.search(r'<meta name="csrf-token" content="([^"]+)"', menu_resp.content.decode("utf-8"))
        self.assertIsNotNone(match)
        tab1_csrf = match.group(1)

        # Tab 2 loads /staff/login/ and logs in as Waiter using Tab 2's CSRF token
        staff_page = csrf_client.get("/staff/login/")
        staff_csrf = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', staff_page.content.decode("utf-8")).group(1)
        login_res = csrf_client.post(
            "/staff/login/",
            {"username": "iso_waiter", "password": "Password123!", "csrfmiddlewaretoken": staff_csrf},
        )
        self.assertEqual(login_res.status_code, 302)

        # Tab 1 places order with its original tab1_csrf token -> must NOT fail with 403 CSRF
        place_res = csrf_client.post(
            "/api/orders/",
            data={
                "client_request_id": str(uuid.uuid4()),
                "order_type": "dine_in",
                "items": [{"menu_item_id": self.dish.pk, "quantity": 1}],
            },
            content_type="application/json",
            HTTP_X_CSRFTOKEN=tab1_csrf,
        )
        self.assertEqual(place_res.status_code, 201, place_res.content)
