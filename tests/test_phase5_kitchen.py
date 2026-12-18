import json
import uuid
from decimal import Decimal

from django.test import TestCase


class Phase5KitchenPanelTests(TestCase):
    def setUp(self):
        from accounts.models import Customer, StaffUser
        from menu.models import Category, MenuItem, MenuItemTranslation
        from tables.models import Table
        from tables.services.sessions import start_dinein_session, start_takeaway_session

        self.admin = StaffUser.objects.create_superuser(
            username="admin_p5",
            password="AdminPass123!",
            email="admin_p5@dineiq.local",
        )
        self.kitchen = StaffUser.objects.create_user(
            username="kitchen_p5",
            password="KitchenPass123!",
            role=StaffUser.Role.KITCHEN,
        )
        self.waiter = StaffUser.objects.create_user(
            username="waiter_p5",
            password="WaiterPass123!",
            role=StaffUser.Role.WAITER,
        )

        self.c1 = Customer.objects.create(phone_number="9000000201", name="Riya")
        self.c2 = Customer.objects.create(phone_number="9000000202", name="Kabir")
        self.c3 = Customer.objects.create(phone_number="9000000203", name="Meera")

        self.table1 = Table.objects.create(table_number=1)
        self.table2 = Table.objects.create(table_number=2)

        self.unverified_session = start_dinein_session(self.c1, self.table1)
        self.verified_session = start_dinein_session(self.c2, self.table2)
        self.verified_session.verified_by = self.waiter
        self.verified_session.save(update_fields=["verified_by"])

        self.takeaway_session = start_takeaway_session(self.c3)

        self.cat = Category.objects.create(name="Starters")
        self.item_a = MenuItem.objects.create(
            category=self.cat, price=Decimal("180.00"), food_type=MenuItem.FoodType.VEG
        )
        MenuItemTranslation.objects.create(menu_item=self.item_a, language_code="en", name="Paneer Tikka")

        self.item_b = MenuItem.objects.create(
            category=self.cat, price=Decimal("90.00"), food_type=MenuItem.FoodType.VEG
        )
        MenuItemTranslation.objects.create(menu_item=self.item_b, language_code="en", name="Fresh Lime")

        self.item_c = MenuItem.objects.create(
            category=self.cat, price=Decimal("120.00"), food_type=MenuItem.FoodType.NON_VEG
        )
        MenuItemTranslation.objects.create(menu_item=self.item_c, language_code="en", name="Chicken Skewers")

    def _place_sample_order(self, session, customer, items_spec, order_type="dine_in"):
        from orders.services.ordering import place_order

        order, _ = place_order(
            session=session,
            customer=customer,
            raw_items=items_spec,
            order_type=order_type,
            client_request_id=uuid.uuid4(),
        )
        return order

    def test_t13_waiter_gets_403_on_kitchen_pages_and_apis_and_staff_login_redirects(self):
        order = self._place_sample_order(
            self.verified_session,
            self.c2,
            [{"menu_item_id": self.item_a.id, "quantity": 1}],
        )

        self.client.force_login(self.waiter)
        self.assertEqual(self.client.get("/kitchen/").status_code, 403)
        self.assertEqual(self.client.get("/api/kitchen/orders/").status_code, 403)
        self.assertEqual(self.client.post(f"/api/kitchen/orders/{order.id}/accept/").status_code, 403)
        self.assertEqual(
            self.client.post(f"/api/kitchen/menu/{self.item_a.id}/availability/").status_code,
            403,
        )

        # Kitchen login redirects directly to /kitchen/
        self.client.logout()
        login_resp = self.client.post(
            "/staff/login/",
            {"username": "kitchen_p5", "password": "KitchenPass123!"},
        )
        self.assertEqual(login_resp.status_code, 302)
        self.assertEqual(login_resp["Location"], "/kitchen/")
        self.assertEqual(self.client.get("/kitchen/").status_code, 200)

    def test_t19_unverified_dinein_hidden_from_feed_and_accept_returns_409(self):
        unverified_order = self._place_sample_order(
            self.unverified_session,
            self.c1,
            [{"menu_item_id": self.item_a.id, "quantity": 1}],
        )
        verified_order = self._place_sample_order(
            self.verified_session,
            self.c2,
            [{"menu_item_id": self.item_b.id, "quantity": 1}],
        )

        self.client.force_login(self.kitchen)
        feed = self.client.get("/api/kitchen/orders/")
        self.assertEqual(feed.status_code, 200)
        order_ids = [o["id"] for o in feed.json()["data"]["orders"]]
        self.assertNotIn(unverified_order.id, order_ids)
        self.assertIn(verified_order.id, order_ids)

        # Kitchen APIs refuse unverified dine-in orders with 409
        r_acc = self.client.post(f"/api/kitchen/orders/{unverified_order.id}/accept/")
        self.assertEqual(r_acc.status_code, 409)
        self.assertEqual(r_acc.json()["error"]["code"], "TABLE_UNVERIFIED")

        r_rej = self.client.post(
            f"/api/kitchen/orders/{unverified_order.id}/reject/",
            data=json.dumps({"reason": "Test"}),
            content_type="application/json",
        )
        self.assertEqual(r_rej.status_code, 409)

        # Once verified, order appears in feed and can be accepted
        self.unverified_session.verified_by = self.waiter
        self.unverified_session.save(update_fields=["verified_by"])
        feed2 = self.client.get("/api/kitchen/orders/")
        self.assertIn(unverified_order.id, [o["id"] for o in feed2.json()["data"]["orders"]])
        self.assertEqual(
            self.client.post(f"/api/kitchen/orders/{unverified_order.id}/accept/").status_code,
            200,
        )

    def test_t10_and_br19_second_accept_409_and_item_combination_incremented_once(self):
        from orders.models import Order
        from recommendations.models import ItemCombination

        # Order has 3 distinct items (item_a included twice with different notes)
        order = self._place_sample_order(
            self.verified_session,
            self.c2,
            [
                {"menu_item_id": self.item_a.id, "quantity": 1, "note": "Spicy"},
                {"menu_item_id": self.item_a.id, "quantity": 1, "note": "Mild"},
                {"menu_item_id": self.item_b.id, "quantity": 1},
                {"menu_item_id": self.item_c.id, "quantity": 1},
            ],
        )

        self.client.force_login(self.kitchen)
        r1 = self.client.post(f"/api/kitchen/orders/{order.id}/accept/")
        self.assertEqual(r1.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.ACCEPTED)
        self.assertEqual(order.accepted_by_id, self.kitchen.pk)
        self.assertIsNotNone(order.accepted_at)

        # Second accept returns 409 conflict
        r2 = self.client.post(f"/api/kitchen/orders/{order.id}/accept/")
        self.assertEqual(r2.status_code, 409)

        # ItemCombination incremented exactly once per unique pair (3 pairs total, count=1 each)
        combos = list(ItemCombination.objects.order_by("item_a_id", "item_b_id"))
        self.assertEqual(len(combos), 3)
        for combo in combos:
            self.assertLess(combo.item_a_id, combo.item_b_id)
            self.assertEqual(combo.count, 1)

    def test_t09_br23_unpaid_takeaway_locked_until_paid_while_dinein_parcel_allowed(self):
        from orders.models import Bill, Order
        from tables.models import TableSession

        ta_order = self._place_sample_order(
            self.takeaway_session,
            self.c3,
            [{"menu_item_id": self.item_a.id, "quantity": 1}],
            order_type="takeaway",
        )
        parcel_order = self._place_sample_order(
            self.verified_session,
            self.c2,
            [{"menu_item_id": self.item_b.id, "quantity": 1}],
            order_type="takeaway",
        )

        self.client.force_login(self.kitchen)
        self.assertEqual(self.client.post(f"/api/kitchen/orders/{ta_order.id}/accept/").status_code, 200)
        self.assertEqual(self.client.post(f"/api/kitchen/orders/{parcel_order.id}/accept/").status_code, 200)

        # Dine-in parcel can move directly to preparing without prepayment (BR-22)
        r_parcel_prep = self.client.post(f"/api/kitchen/orders/{parcel_order.id}/preparing/")
        self.assertEqual(r_parcel_prep.status_code, 200)

        # Takeaway-session order CANNOT start preparing while unpaid (T-09)
        r_ta_locked = self.client.post(f"/api/kitchen/orders/{ta_order.id}/preparing/")
        self.assertEqual(r_ta_locked.status_code, 409)
        self.assertEqual(r_ta_locked.json()["error"]["code"], "TAKEAWAY_UNPAID")

        # Mark takeaway session & bill paid -> kitchen unlocks start preparing -> ready
        TableSession.objects.filter(pk=self.takeaway_session.pk).update(status=TableSession.Status.PAID)
        Bill.objects.create(
            session=self.takeaway_session,
            invoice_number="DIQ-000901",
            subtotal=Decimal("180.00"),
            cgst_amount=Decimal("4.50"),
            sgst_amount=Decimal("4.50"),
            total_amount=Decimal("189.00"),
            payment_method=Bill.PaymentMethod.CASH,
            payment_status=Bill.PaymentStatus.PAID,
        )
        r_ta_prep = self.client.post(f"/api/kitchen/orders/{ta_order.id}/preparing/")
        self.assertEqual(r_ta_prep.status_code, 200)
        r_ta_ready = self.client.post(f"/api/kitchen/orders/{ta_order.id}/ready/")
        self.assertEqual(r_ta_ready.status_code, 200)
        ta_order.refresh_from_db()
        self.assertEqual(ta_order.status, Order.Status.READY)
        self.assertIsNotNone(ta_order.ready_at)

    def test_br17_br18_reject_reason_item_cancel_and_stock_toggle(self):
        from menu.models import MenuItem
        from orders.models import Order, OrderItem

        o1 = self._place_sample_order(
            self.verified_session,
            self.c2,
            [{"menu_item_id": self.item_a.id, "quantity": 1}],
        )
        o2 = self._place_sample_order(
            self.verified_session,
            self.c2,
            [
                {"menu_item_id": self.item_a.id, "quantity": 1},
                {"menu_item_id": self.item_b.id, "quantity": 2},
            ],
        )

        self.client.force_login(self.kitchen)

        # Reject requires non-empty reason
        self.assertEqual(
            self.client.post(
                f"/api/kitchen/orders/{o1.id}/reject/",
                data=json.dumps({"reason": "   "}),
                content_type="application/json",
            ).status_code,
            400,
        )
        r_rej = self.client.post(
            f"/api/kitchen/orders/{o1.id}/reject/",
            data=json.dumps({"reason": "Kitchen closing"}),
            content_type="application/json",
        )
        self.assertEqual(r_rej.status_code, 200)
        o1.refresh_from_db()
        self.assertEqual(o1.status, Order.Status.CANCELLED)
        self.assertEqual(o1.cancelled_by, Order.CancelledBy.KITCHEN)

        # Cancel individual items on o2: mandatory reason; cancelling all items cancels order
        self.client.post(f"/api/kitchen/orders/{o2.id}/accept/")
        oi1, oi2 = list(o2.items.order_by("id"))

        self.assertEqual(
            self.client.post(
                f"/api/kitchen/items/{oi1.id}/cancel/",
                data=json.dumps({"reason": ""}),
                content_type="application/json",
            ).status_code,
            400,
        )

        r_c1 = self.client.post(
            f"/api/kitchen/items/{oi1.id}/cancel/",
            data=json.dumps({"reason": "Out of paneer"}),
            content_type="application/json",
        )
        self.assertEqual(r_c1.status_code, 200)
        o2.refresh_from_db()
        self.assertEqual(o2.status, Order.Status.ACCEPTED)

        r_c2 = self.client.post(
            f"/api/kitchen/items/{oi2.id}/cancel/",
            data=json.dumps({"reason": "Customer requested"}),
            content_type="application/json",
        )
        self.assertEqual(r_c2.status_code, 200)
        o2.refresh_from_db()
        self.assertEqual(o2.status, Order.Status.CANCELLED)
        self.assertEqual(o2.cancelled_by, Order.CancelledBy.KITCHEN)

        # BR-18: Kitchen toggles MenuItem availability
        r_avail = self.client.post(f"/api/kitchen/menu/{self.item_a.id}/availability/")
        self.assertEqual(r_avail.status_code, 200)
        self.assertFalse(r_avail.json()["data"]["is_available"])
        self.assertFalse(MenuItem.objects.get(pk=self.item_a.id).is_available)
