import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from accounts.models import Customer, StaffUser
from complaints.models import Complaint, ComplaintCategory
from menu.models import Category, MenuItem, MenuItemTranslation
from orders.models import Order, OrderItem
from tables.models import Table, TableSession

User = get_user_model()


class Phase6WaiterTests(TestCase):
    def setUp(self):
        self.waiter = User.objects.create_user(
            username="waiter_t6",
            password="pass_word_123",
            role=StaffUser.Role.WAITER,
        )
        self.waiter2 = User.objects.create_user(
            username="waiter_t6_b",
            password="pass_word_123",
            role=StaffUser.Role.WAITER,
        )
        self.kitchen = User.objects.create_user(
            username="kitchen_t6",
            password="pass_word_123",
            role=StaffUser.Role.KITCHEN,
        )
        self.admin = User.objects.create_user(
            username="admin_t6",
            password="pass_word_123",
            role=StaffUser.Role.ADMIN,
        )

        self.customer = Customer.objects.create(phone_number="9876500111", name="Rohan Verma")
        self.table1 = Table.objects.create(table_number=11)
        self.table2 = Table.objects.create(table_number=12)

        cat = Category.objects.create(name="Waiter Mains")
        self.dish = MenuItem.objects.create(category=cat, price="190.00", is_available=True)
        MenuItemTranslation.objects.create(menu_item=self.dish, language_code="en", name="Paneer Butter Masala")
        self.unavail_dish = MenuItem.objects.create(category=cat, price="110.00", is_available=False)
        MenuItemTranslation.objects.create(menu_item=self.unavail_dish, language_code="en", name="Seasonal Kulfi")

        self.service_cat = ComplaintCategory.objects.create(name="Call Waiter", is_service_request=True)
        self.issue_cat = ComplaintCategory.objects.create(name="Food Quality", is_service_request=False)

    def _login_staff(self, user):
        self.client.force_login(user)

    def _create_dinein_session_with_order(self, table, customer, verified_by=None, age_minutes=0):
        Table.objects.filter(pk=table.pk).update(is_active_session=True)
        session = TableSession.objects.create(
            table=table,
            customer=customer,
            join_code="4829",
            status=TableSession.Status.ACTIVE,
            verified_by=verified_by,
        )
        if age_minutes:
            TableSession.objects.filter(pk=session.pk).update(
                started_at=timezone.now() - timedelta(minutes=age_minutes)
            )
            session.refresh_from_db()
        order = Order.objects.create(
            session=session,
            placed_by=customer,
            order_type=Order.OrderType.DINE_IN,
            client_request_id=uuid.uuid4(),
            status=Order.Status.AWAITING_KITCHEN,
        )
        OrderItem.objects.create(
            order=order,
            menu_item=self.dish,
            quantity=2,
            price_at_order=self.dish.price,
            note="Medium spice",
        )
        return session, order

    def test_permissions_block_non_waiter_roles(self):
        # Unauthenticated redirects on HTML and returns 401 on API
        self.assertEqual(self.client.get("/waiter/").status_code, 302)
        self.assertEqual(self.client.get("/waiter/assist/").status_code, 302)
        self.assertEqual(self.client.get("/api/waiter/feed/").status_code, 401)

        # Kitchen user blocked with 403
        self._login_staff(self.kitchen)
        self.assertEqual(self.client.get("/waiter/").status_code, 403)
        self.assertEqual(self.client.get("/waiter/assist/").status_code, 403)
        self.assertEqual(self.client.get("/api/waiter/feed/").status_code, 403)

        # Admin allowed
        self._login_staff(self.admin)
        self.assertEqual(self.client.get("/waiter/").status_code, 200)
        self.assertEqual(self.client.get("/api/waiter/feed/").status_code, 200)

    def test_t19_br50_verify_table_unlocks_kitchen_and_flags_urgent(self):
        session, order = self._create_dinein_session_with_order(
            self.table1, self.customer, verified_by=None, age_minutes=4
        )

        # Before verify: hidden from kitchen, kitchen accept returns 409
        self._login_staff(self.kitchen)
        k_feed = self.client.get("/api/kitchen/orders/").json()["data"]
        self.assertFalse(any(o["id"] == order.pk for o in k_feed["orders"]))
        accept_res = self.client.post(f"/api/kitchen/orders/{order.pk}/accept/")
        self.assertEqual(accept_res.status_code, 409)

        # Waiter feed shows it top priority and urgent (>= 3 min)
        self._login_staff(self.waiter)
        w_feed = self.client.get("/api/waiter/feed/").json()["data"]
        verifs = w_feed["verifications"]
        self.assertEqual(len(verifs), 1)
        self.assertEqual(verifs[0]["session_id"], str(session.id))
        self.assertEqual(verifs[0]["join_code"], "4829")
        self.assertTrue(verifs[0]["is_urgent"])

        # Verify succeeds once; second concurrent verify fails with 409
        res1 = self.client.post(f"/api/waiter/sessions/{session.id}/verify/")
        self.assertEqual(res1.status_code, 200)
        session.refresh_from_db()
        self.assertEqual(session.verified_by_id, self.waiter.pk)

        self._login_staff(self.waiter2)
        res2 = self.client.post(f"/api/waiter/sessions/{session.id}/verify/")
        self.assertEqual(res2.status_code, 409)

        # Now kitchen sees it and can accept
        self._login_staff(self.kitchen)
        k_feed2 = self.client.get("/api/kitchen/orders/").json()["data"]
        self.assertTrue(any(o["id"] == order.pk for o in k_feed2["orders"]))
        self.assertEqual(self.client.post(f"/api/kitchen/orders/{order.pk}/accept/").status_code, 200)

    def test_t20_br51_reject_table_closes_session_cancels_orders_and_frees_table(self):
        session, order = self._create_dinein_session_with_order(self.table1, self.customer, verified_by=None)
        self._login_staff(self.waiter)

        # Missing reason rejected with 400
        bad_res = self.client.post(
            f"/api/waiter/sessions/{session.id}/reject/",
            data={"reason": "   "},
            content_type="application/json",
        )
        self.assertEqual(bad_res.status_code, 400)

        # Valid reason rejects session, cancels order, and frees table
        ok_res = self.client.post(
            f"/api/waiter/sessions/{session.id}/reject/",
            data={"reason": "No guest seated at table"},
            content_type="application/json",
        )
        self.assertEqual(ok_res.status_code, 200)

        session.refresh_from_db()
        order.refresh_from_db()
        self.table1.refresh_from_db()
        self.assertEqual(session.status, TableSession.Status.CLOSED)
        self.assertEqual(session.closed_by_id, self.waiter.pk)
        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.assertEqual(order.cancelled_by, Order.CancelledBy.STAFF)
        self.assertFalse(self.table1.is_active_session)

        # Repeating reject returns 409
        repeat_res = self.client.post(
            f"/api/waiter/sessions/{session.id}/reject/",
            data={"reason": "Duplicate"},
            content_type="application/json",
        )
        self.assertEqual(repeat_res.status_code, 409)

    def test_mark_ready_order_served_and_prevent_invalid_state(self):
        session, order = self._create_dinein_session_with_order(
            self.table1, self.customer, verified_by=self.waiter
        )
        self._login_staff(self.waiter)

        # Cannot mark awaiting_kitchen or accepted as served
        self.assertEqual(self.client.post(f"/api/waiter/orders/{order.pk}/served/").status_code, 409)

        # Move to ready
        Order.objects.filter(pk=order.pk).update(status=Order.Status.READY, ready_at=timezone.now())
        feed = self.client.get("/api/waiter/feed/").json()["data"]
        self.assertTrue(any(o["id"] == order.pk for o in feed["ready_orders"]))

        # Mark served succeeds once
        res = self.client.post(f"/api/waiter/orders/{order.pk}/served/")
        self.assertEqual(res.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.SERVED)
        self.assertEqual(order.served_by_id, self.waiter.pk)
        self.assertIsNotNone(order.served_at)

        # Double tap returns 409
        self.assertEqual(self.client.post(f"/api/waiter/orders/{order.pk}/served/").status_code, 409)

    def test_br44_waiter_assisted_order_creates_customer_verified_session_and_order(self):
        self._login_staff(self.waiter)
        req_id = str(uuid.uuid4())

        # Invalid phone rejected
        bad = self.client.post(
            "/waiter/assist/",
            data={
                "phone_number": "123",
                "customer_name": "Walkin Guest",
                "mode": "dine_in",
                "table_id": str(self.table2.id),
                "client_request_id": req_id,
                "items": [{"menu_item_id": self.dish.pk, "quantity": 2, "note": "No garlic"}],
            },
            content_type="application/json",
        )
        self.assertEqual(bad.status_code, 400)

        # Valid assisted dine-in order
        res = self.client.post(
            "/waiter/assist/",
            data={
                "phone_number": "9811122233",
                "customer_name": "Meera Nair",
                "mode": "dine_in",
                "table_id": str(self.table2.id),
                "client_request_id": req_id,
                "items": [{"menu_item_id": self.dish.pk, "quantity": 2, "note": "No garlic"}],
            },
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 201)
        guest = Customer.objects.get(phone_number="9811122233")
        self.assertEqual(guest.name, "Meera Nair")
        session = TableSession.objects.get(customer=guest, status=TableSession.Status.ACTIVE)
        self.assertEqual(session.table_id, self.table2.pk)
        self.assertEqual(session.verified_by_id, self.waiter.pk)

        order = Order.objects.get(session=session)
        self.assertEqual(order.placed_by_staff_id, self.waiter.pk)
        self.assertEqual(order.status, Order.Status.AWAITING_KITCHEN)

        # Kitchen immediately sees assisted dine-in order (BR-50)
        self._login_staff(self.kitchen)
        k_feed = self.client.get("/api/kitchen/orders/").json()["data"]
        self.assertTrue(any(o["id"] == order.pk for o in k_feed["orders"]))

    def test_br43_complaints_acknowledge_and_resolve_rules(self):
        session, _ = self._create_dinein_session_with_order(
            self.table1, self.customer, verified_by=self.waiter
        )
        call_waiter = Complaint.objects.create(
            session=session, category=self.service_cat, description="Need water"
        )
        issue = Complaint.objects.create(
            session=session, category=self.issue_cat, description="Soup was cold"
        )

        # Waiter cannot resolve complaint directly from open (section 6.3)
        self._login_staff(self.waiter)
        direct_waiter = self.client.post(
            f"/api/waiter/complaints/{issue.pk}/resolve/",
            data={"resolution_note": "Replaced bowl"},
            content_type="application/json",
        )
        self.assertEqual(direct_waiter.status_code, 409)

        # Acknowledge both
        self.assertEqual(self.client.post(f"/api/waiter/complaints/{call_waiter.pk}/acknowledge/").status_code, 200)
        self.assertEqual(self.client.post(f"/api/waiter/complaints/{issue.pk}/acknowledge/").status_code, 200)

        # Complaint requires non-empty resolution note; Call Waiter does not (BR-43)
        no_note_issue = self.client.post(
            f"/api/waiter/complaints/{issue.pk}/resolve/",
            data={"resolution_note": "  "},
            content_type="application/json",
        )
        self.assertEqual(no_note_issue.status_code, 400)

        ok_issue = self.client.post(
            f"/api/waiter/complaints/{issue.pk}/resolve/",
            data={"resolution_note": "Served hot replacement"},
            content_type="application/json",
        )
        self.assertEqual(ok_issue.status_code, 200)

        ok_call = self.client.post(
            f"/api/waiter/complaints/{call_waiter.pk}/resolve/",
            data={"resolution_note": ""},
            content_type="application/json",
        )
        self.assertEqual(ok_call.status_code, 200)

        # Admin CAN resolve directly from open (section 6.3)
        issue2 = Complaint.objects.create(
            session=session, category=self.issue_cat, description="Wrong chutney"
        )
        self._login_staff(self.admin)
        admin_direct = self.client.post(
            f"/api/waiter/complaints/{issue2.pk}/resolve/",
            data={"resolution_note": "Fresh chutney sent"},
            content_type="application/json",
        )
        self.assertEqual(admin_direct.status_code, 200)
