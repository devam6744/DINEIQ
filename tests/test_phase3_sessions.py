import json
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone


class Phase3SessionAndQrTests(TestCase):
    def setUp(self):
        cache.clear()
        from accounts.models import Customer, StaffUser
        from tables.models import Table

        self.table1 = Table.objects.create(table_number=1)
        self.table2 = Table.objects.create(table_number=2)
        self.owner = Customer.objects.create(phone_number="9000000010", name="Owner Guest")
        self.second_customer = Customer.objects.create(phone_number="9000000020", name="Second Guest")
        self.waiter = StaffUser.objects.create_user(
            username="waiter_p3",
            password="WaiterPass123!",
            role=StaffUser.Role.WAITER,
        )
        self.kitchen = StaffUser.objects.create_user(
            username="kitchen_p3",
            password="KitchenPass123!",
            role=StaffUser.Role.KITCHEN,
        )

    def _login_customer(self, customer):
        session = self.client.session
        session["customer_id"] = customer.pk
        session.save()

    def test_br05_qr_scan_requires_login_and_creates_no_session_anonymously(self):
        from tables.models import TableSession

        resp = self.client.get(f"/menu/{self.table1.id}/")
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp["Location"].startswith("/login/"))
        self.assertEqual(TableSession.objects.count(), 0)

        resp_ta = self.client.get("/takeaway/")
        self.assertEqual(resp_ta.status_code, 302)
        self.assertTrue(resp_ta["Location"].startswith("/login/"))
        self.assertEqual(TableSession.objects.count(), 0)

    def test_br06_br21_start_dinein_and_takeaway_sessions(self):
        from tables.models import Table, TableSession

        self._login_customer(self.owner)
        # Scanning table shows Dine-in / Takeaway choice without creating session yet
        entry = self.client.get(f"/menu/{self.table1.id}/")
        self.assertEqual(entry.status_code, 200)
        self.assertEqual(TableSession.objects.count(), 0)

        # Start dine-in session
        resp = self.client.post(
            "/session/start/",
            {"session_type": "dine_in", "table_id": str(self.table1.id)},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/menu/")

        sess = TableSession.objects.get(customer=self.owner)
        self.assertEqual(sess.table_id, self.table1.id)
        self.assertEqual(len(sess.join_code), 4)
        self.assertTrue(sess.join_code.isdigit())
        self.table1.refresh_from_db()
        self.assertTrue(self.table1.is_active_session)

        # Owner sees join code on /menu/
        menu_page = self.client.get("/menu/")
        self.assertEqual(menu_page.status_code, 200)
        self.assertContains(menu_page, sess.join_code)

        # Second customer starts takeaway session (table=None)
        client2 = self.client_class()
        s2_sess = client2.session
        s2_sess["customer_id"] = self.second_customer.pk
        s2_sess.save()

        ta_resp = client2.post("/session/start/", {"session_type": "takeaway"})
        self.assertEqual(ta_resp.status_code, 302)
        tk = TableSession.objects.get(customer=self.second_customer)
        self.assertIsNone(tk.table_id)
        self.assertEqual(tk.join_code, "")

    def test_t02_br07_br09_second_customer_needs_join_code_owner_unchanged_and_lockout(self):
        from tables.models import TableSession
        from tables.services.sessions import start_dinein_session

        sess = start_dinein_session(self.owner, self.table1)
        join_code = sess.join_code

        # Second customer scans occupied table -> prompted for join code (cannot enter without it)
        self._login_customer(self.second_customer)
        page = self.client.get(f"/menu/{self.table1.id}/")
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, join_code)

        # Direct access to /menu/ does NOT put second customer into table1's session
        no_sess_menu = self.client.get("/menu/")
        self.assertNotContains(no_sess_menu, join_code)

        # Wrong join code fails 5 times -> locked out for 10 min even with correct code
        wrong_code = "0000" if join_code != "0000" else "9999"
        now = timezone.now()
        with patch("tables.services.sessions.timezone.now", return_value=now):
            for _ in range(5):
                bad = self.client.post(
                    "/session/join/",
                    {"table_id": str(self.table1.id), "join_code": wrong_code},
                )
                self.assertEqual(bad.status_code, 200)

            # 6th try with REAL code during 10-min lockout is rejected!
            locked = self.client.post(
                "/session/join/",
                {"table_id": str(self.table1.id), "join_code": join_code},
            )
            self.assertEqual(locked.status_code, 200)
            self.assertContains(locked, "locked", status_code=200)

        # After 10 min + 1s, correct code succeeds and makes them member without changing owner
        with patch("tables.services.sessions.timezone.now", return_value=now + timedelta(minutes=10, seconds=1)):
            ok = self.client.post(
                "/session/join/",
                {"table_id": str(self.table1.id), "join_code": join_code},
            )
            self.assertEqual(ok.status_code, 302)
            self.assertEqual(ok["Location"], "/menu/")

        sess.refresh_from_db()
        self.assertEqual(sess.customer_id, self.owner.pk)

        # Member sees Table 1 session on /menu/, but MUST NOT see owner's join code (BR-06)
        member_menu = self.client.get("/menu/")
        self.assertContains(member_menu, "Table 1")
        self.assertNotContains(member_menu, join_code)

        # BR-09: Owner on a new browser/phone gets same open session automatically; member must re-enter code
        owner_phone2 = self.client_class()
        osess = owner_phone2.session
        osess["customer_id"] = self.owner.pk
        osess.save()
        owner_menu = owner_phone2.get("/menu/")
        self.assertContains(owner_menu, "Table 1")
        self.assertContains(owner_menu, join_code)

        member_phone2 = self.client_class()
        msess = member_phone2.session
        msess["customer_id"] = self.second_customer.pk
        msess.save()
        member_new_menu = member_phone2.get("/menu/")
        self.assertNotContains(member_new_menu, "Table 1")

    def test_br10_switching_tables_and_30min_idle_expiry(self):
        from menu.models import Category, MenuItem
        from orders.models import Order, OrderItem
        from orders.services.expiry import expire_stale
        from tables.models import TableSession
        from tables.services.sessions import start_dinein_session

        # Empty session on Table 1 auto-closes when owner scans & starts Table 2
        s1 = start_dinein_session(self.owner, self.table1)
        self._login_customer(self.owner)
        resp = self.client.post(
            "/session/start/",
            {"session_type": "dine_in", "table_id": str(self.table2.id)},
        )
        self.assertEqual(resp.status_code, 302)
        s1.refresh_from_db()
        self.table1.refresh_from_db()
        self.table2.refresh_from_db()
        self.assertEqual(s1.status, TableSession.Status.CLOSED)
        self.assertFalse(self.table1.is_active_session)
        self.assertTrue(self.table2.is_active_session)

        # Add a non-cancelled order to s2 (Table 2) -> switching to Table 1 is blocked with guidance
        s2 = TableSession.objects.get(customer=self.owner, status=TableSession.Status.ACTIVE)
        cat = Category.objects.create(name="Sides")
        item = MenuItem.objects.create(category=cat, price=Decimal("100.00"), food_type=MenuItem.FoodType.VEG)
        order = Order.objects.create(
            session=s2,
            placed_by=self.owner,
            order_type=Order.OrderType.DINE_IN,
            client_request_id=uuid.uuid4(),
        )
        OrderItem.objects.create(order=order, menu_item=item, quantity=1, price_at_order=Decimal("100.00"))

        conflict = self.client.post(
            "/session/start/",
            {"session_type": "dine_in", "table_id": str(self.table1.id)},
        )
        self.assertEqual(conflict.status_code, 409)
        s2.refresh_from_db()
        self.assertEqual(s2.status, TableSession.Status.ACTIVE)

        # Idle 30-min expiry closes sessions with no non-cancelled orders, keeps s2 (has order)
        s_idle = start_dinein_session(self.second_customer, self.table1)
        future = timezone.now() + timedelta(minutes=31)
        with patch("orders.services.expiry.timezone.now", return_value=future):
            expire_stale()

        s_idle.refresh_from_db()
        self.table1.refresh_from_db()
        s2.refresh_from_db()
        self.assertEqual(s_idle.status, TableSession.Status.CLOSED)
        self.assertFalse(self.table1.is_active_session)
        self.assertEqual(s2.status, TableSession.Status.ACTIVE)

    def test_t17_force_close_requires_reason_cancels_orders_frees_table_and_role_guard(self):
        from menu.models import Category, MenuItem
        from orders.models import Order, OrderItem
        from tables.models import TableSession
        from tables.services.sessions import start_dinein_session

        sess = start_dinein_session(self.owner, self.table1)
        cat = Category.objects.create(name="Snacks")
        item = MenuItem.objects.create(category=cat, price=Decimal("80.00"), food_type=MenuItem.FoodType.VEG)
        waiting_order = Order.objects.create(
            session=sess,
            placed_by=self.owner,
            order_type=Order.OrderType.DINE_IN,
            client_request_id=uuid.uuid4(),
            status=Order.Status.AWAITING_KITCHEN,
        )
        OrderItem.objects.create(order=waiting_order, menu_item=item, quantity=1, price_at_order=Decimal("80.00"))

        # Kitchen gets 403 on waiter force-close API
        self.client.force_login(self.kitchen)
        forbidden = self.client.post(
            f"/api/waiter/sessions/{sess.id}/close/",
            data=json.dumps({"reason": "Left"}),
            content_type="application/json",
        )
        self.assertEqual(forbidden.status_code, 403)

        # Waiter without reason gets 400
        self.client.force_login(self.waiter)
        no_reason = self.client.post(
            f"/api/waiter/sessions/{sess.id}/close/",
            data=json.dumps({"reason": "   "}),
            content_type="application/json",
        )
        self.assertEqual(no_reason.status_code, 400)

        # Waiter with reason closes session, cancels waiting orders, frees table
        ok = self.client.post(
            f"/api/waiter/sessions/{sess.id}/close/",
            data=json.dumps({"reason": "Customer walked out"}),
            content_type="application/json",
        )
        self.assertEqual(ok.status_code, 200)
        sess.refresh_from_db()
        waiting_order.refresh_from_db()
        self.table1.refresh_from_db()
        self.assertEqual(sess.status, TableSession.Status.CLOSED)
        self.assertEqual(sess.closed_by_id, self.waiter.pk)
        self.assertEqual(sess.close_reason, "Customer walked out")
        self.assertEqual(waiting_order.status, Order.Status.CANCELLED)
        self.assertEqual(waiting_order.cancelled_by, Order.CancelledBy.STAFF)
        self.assertFalse(self.table1.is_active_session)

        # Second close returns 409 state conflict
        again = self.client.post(
            f"/api/waiter/sessions/{sess.id}/close/",
            data=json.dumps({"reason": "Duplicate"}),
            content_type="application/json",
        )
        self.assertEqual(again.status_code, 409)

    def test_dev_quick_login_disabled_when_debug_false_and_works_when_debug_true(self):
        with override_settings(DEBUG=False):
            r = self.client.post("/dev/quick-login/customer/")
            self.assertEqual(r.status_code, 404)
            r2 = self.client.post("/dev/quick-login/staff/", {"role": "waiter"})
            self.assertEqual(r2.status_code, 404)

        with override_settings(DEBUG=True):
            r = self.client.post("/dev/quick-login/customer/")
            self.assertEqual(r.status_code, 302)
            self.assertTrue(self.client.session.get("customer_id"))

            r2 = self.client.post("/dev/quick-login/staff/", {"role": "waiter"})
            self.assertEqual(r2.status_code, 302)
            self.assertTrue(r2.wsgi_request.user.is_authenticated)
