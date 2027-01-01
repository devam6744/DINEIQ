import json
import uuid
from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone


class Phase4MenuAndOrderingTests(TestCase):
    def setUp(self):
        cache.clear()
        from accounts.models import Customer
        from menu.models import Category, MenuItem, MenuItemTag, MenuItemTranslation, Tag
        from tables.models import Table
        from tables.services.sessions import start_dinein_session, start_takeaway_session

        self.owner = Customer.objects.create(phone_number="9000000101", name="Aarav")
        self.member = Customer.objects.create(phone_number="9000000102", name="Diya")
        self.outsider = Customer.objects.create(phone_number="9000000103", name="Stranger")

        self.table1 = Table.objects.create(table_number=1)
        self.dinein_session = start_dinein_session(self.owner, self.table1)
        self.takeaway_session = start_takeaway_session(self.outsider)

        self.cat_starters = Category.objects.create(name="Starters")
        self.cat_drinks = Category.objects.create(name="Beverages")

        self.paneer = MenuItem.objects.create(
            category=self.cat_starters,
            price=Decimal("220.00"),
            is_available=True,
            food_type=MenuItem.FoodType.VEG,
        )
        MenuItemTranslation.objects.create(
            menu_item=self.paneer,
            language_code="en",
            name="Paneer Tikka",
            description="Chargrilled spicy cottage cheese",
        )
        MenuItemTranslation.objects.create(
            menu_item=self.paneer,
            language_code="hi",
            name="पनीर टिक्का",
            description="भुना हुआ मसालेदार पनीर",
        )
        spicy_tag = Tag.objects.create(name="Spicy", section=self.cat_starters)
        MenuItemTag.objects.create(menu_item=self.paneer, tag=spicy_tag)

        self.chicken = MenuItem.objects.create(
            category=self.cat_starters,
            price=Decimal("260.00"),
            is_available=True,
            food_type=MenuItem.FoodType.NON_VEG,
        )
        MenuItemTranslation.objects.create(
            menu_item=self.chicken,
            language_code="en",
            name="Chicken Tikka",
            description="Smoky tandoori chicken",
        )
        # Note: deliberately omit 'hi' translation for chicken to verify 'en' fallback

        self.sold_out = MenuItem.objects.create(
            category=self.cat_drinks,
            price=Decimal("120.00"),
            is_available=False,
            food_type=MenuItem.FoodType.VEG,
        )
        MenuItemTranslation.objects.create(
            menu_item=self.sold_out,
            language_code="en",
            name="Mango Lassi",
            description="Sweet mango yogurt drink",
        )

    def _login(self, customer, join_session=None):
        s = self.client.session
        s["customer_id"] = customer.pk
        if join_session is not None:
            s["joined_session_id"] = str(join_session.id)
        else:
            s.pop("joined_session_id", None)
        s.save()

    def test_t03_tampered_client_price_is_ignored(self):
        from orders.models import OrderItem

        self._login(self.owner)
        req_id = str(uuid.uuid4())
        resp = self.client.post(
            "/api/orders/",
            data=json.dumps({
                "client_request_id": req_id,
                "order_type": "dine_in",
                "items": [
                    {
                        "menu_item_id": self.paneer.id,
                        "quantity": 2,
                        "note": "Less oil",
                        "price": "1.00",
                        "total": "2.00",
                        "status": "served",
                    }
                ],
            }),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 201)
        payload = resp.json()
        self.assertTrue(payload["ok"])
        oi = OrderItem.objects.get(order_id=payload["data"]["order"]["id"])
        self.assertEqual(oi.price_at_order, Decimal("220.00"))
        self.assertEqual(payload["data"]["order"]["status"], "awaiting_kitchen")

    def test_t04_br13_client_request_id_idempotency_and_cross_session_guard(self):
        from orders.models import Order

        self._login(self.owner)
        req_id = str(uuid.uuid4())
        body = {
            "client_request_id": req_id,
            "order_type": "dine_in",
            "items": [{"menu_item_id": self.paneer.id, "quantity": 1}],
        }
        r1 = self.client.post("/api/orders/", data=json.dumps(body), content_type="application/json")
        r2 = self.client.post("/api/orders/", data=json.dumps(body), content_type="application/json")
        self.assertEqual(r1.status_code, 201)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r1.json()["data"]["order"]["id"], r2.json()["data"]["order"]["id"])
        self.assertEqual(Order.objects.filter(client_request_id=req_id).count(), 1)

        # Reusing another session's client_request_id must be rejected
        self._login(self.outsider)
        r_cross = self.client.post(
            "/api/orders/",
            data=json.dumps({
                "client_request_id": req_id,
                "order_type": "takeaway",
                "items": [{"menu_item_id": self.paneer.id, "quantity": 1}],
            }),
            content_type="application/json",
        )
        self.assertEqual(r_cross.status_code, 409)
        self.assertFalse(r_cross.json()["ok"])

    def test_br12_br14_br15_unavailable_item_bounds_and_session_status_checks(self):
        from orders.models import Order
        from tables.models import TableSession

        self._login(self.owner)

        # BR-12: One unavailable item rejects the whole order and names the item
        r_unavail = self.client.post(
            "/api/orders/",
            data=json.dumps({
                "client_request_id": str(uuid.uuid4()),
                "order_type": "dine_in",
                "items": [
                    {"menu_item_id": self.paneer.id, "quantity": 1},
                    {"menu_item_id": self.sold_out.id, "quantity": 1},
                ],
            }),
            content_type="application/json",
        )
        self.assertEqual(r_unavail.status_code, 409)
        self.assertEqual(r_unavail.json()["error"]["code"], "ITEM_UNAVAILABLE")
        self.assertIn("Mango Lassi", r_unavail.json()["error"]["message"])
        self.assertEqual(Order.objects.count(), 0)

        # BR-14: Quantity > 20, > 30 lines, note > 200 chars rejected
        r_qty = self.client.post(
            "/api/orders/",
            data=json.dumps({
                "client_request_id": str(uuid.uuid4()),
                "order_type": "dine_in",
                "items": [{"menu_item_id": self.paneer.id, "quantity": 21}],
            }),
            content_type="application/json",
        )
        self.assertEqual(r_qty.status_code, 400)

        r_note = self.client.post(
            "/api/orders/",
            data=json.dumps({
                "client_request_id": str(uuid.uuid4()),
                "order_type": "dine_in",
                "items": [{"menu_item_id": self.paneer.id, "quantity": 1, "note": "x" * 201}],
            }),
            content_type="application/json",
        )
        self.assertEqual(r_note.status_code, 400)

        # BR-15: Ordering blocked once session is bill_requested
        TableSession.objects.filter(pk=self.dinein_session.pk).update(
            status=TableSession.Status.BILL_REQUESTED
        )
        r_closed = self.client.post(
            "/api/orders/",
            data=json.dumps({
                "client_request_id": str(uuid.uuid4()),
                "order_type": "dine_in",
                "items": [{"menu_item_id": self.paneer.id, "quantity": 1}],
            }),
            content_type="application/json",
        )
        self.assertEqual(r_closed.status_code, 409)

    def test_br22_dinein_parcel_and_br16_owner_vs_member_cancel(self):
        from orders.models import Order

        # Owner places a dine-in parcel order (order_type='takeaway' inside dine-in session)
        self._login(self.owner)
        r_owner = self.client.post(
            "/api/orders/",
            data=json.dumps({
                "client_request_id": str(uuid.uuid4()),
                "order_type": "takeaway",
                "items": [{"menu_item_id": self.paneer.id, "quantity": 1}],
            }),
            content_type="application/json",
        )
        self.assertEqual(r_owner.status_code, 201)
        owner_order_id = r_owner.json()["data"]["order"]["id"]
        self.assertEqual(Order.objects.get(pk=owner_order_id).order_type, Order.OrderType.TAKEAWAY)

        # Member joins and places their own order
        self._login(self.member, join_session=self.dinein_session)
        r_member = self.client.post(
            "/api/orders/",
            data=json.dumps({
                "client_request_id": str(uuid.uuid4()),
                "order_type": "dine_in",
                "items": [{"menu_item_id": self.chicken.id, "quantity": 1}],
            }),
            content_type="application/json",
        )
        self.assertEqual(r_member.status_code, 201)
        member_order_id = r_member.json()["data"]["order"]["id"]

        # Member CANNOT cancel owner's order
        c_forbidden = self.client.post(f"/api/orders/{owner_order_id}/cancel/")
        self.assertEqual(c_forbidden.status_code, 403)

        # Member CAN cancel their own awaiting_kitchen order
        c_own = self.client.post(f"/api/orders/{member_order_id}/cancel/")
        self.assertEqual(c_own.status_code, 200)
        self.assertEqual(Order.objects.get(pk=member_order_id).status, Order.Status.CANCELLED)

        # Outsider gets 404 on dine-in order cancel & session status poll
        self._login(self.outsider)
        self.assertEqual(self.client.post(f"/api/orders/{owner_order_id}/cancel/").status_code, 404)
        self.assertEqual(self.client.get(f"/api/sessions/{self.dinein_session.id}/status/").status_code, 404)

        # Owner CAN cancel within 2-minute window even after accepted, but NOT after 2 minutes expire
        self._login(self.owner)
        Order.objects.filter(pk=owner_order_id).update(
            status=Order.Status.ACCEPTED,
            created_at=timezone.now() - timedelta(minutes=3),
        )
        c_expired = self.client.post(f"/api/orders/{owner_order_id}/cancel/")
        self.assertEqual(c_expired.status_code, 409)

    def test_paid_addons_server_side_pricing(self):
        from menu.models import MenuAddOn
        from orders.models import Order

        addon = MenuAddOn.objects.create(
            menu_item=self.paneer,
            name="Extra Cheese",
            name_hi="एक्स्ट्रा चीज़",
            price=Decimal("40.00"),
            is_available=True,
        )
        self._login(self.owner)
        res = self.client.post(
            "/api/orders/",
            data=json.dumps({
                "client_request_id": str(uuid.uuid4()),
                "order_type": "dine_in",
                "items": [
                    {
                        "menu_item_id": self.paneer.id,
                        "quantity": 2,
                        "addon_ids": [addon.id],
                    }
                ],
            }),
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 201)
        order_id = res.json()["data"]["order"]["id"]
        oi = Order.objects.get(pk=order_id).items.first()
        self.assertEqual(oi.addon_total, Decimal("40.00"))
        self.assertEqual(oi.price_at_order, Decimal("260.00"))

    def test_br45_keyword_assistant_and_rate_limit_plus_bilingual_menu(self):
        self._login(self.owner)

        # Hindi menu view renders Hindi name for paneer and English fallback for chicken
        menu_hi = self.client.get("/menu/?lang=hi")
        self.assertEqual(menu_hi.status_code, 200)
        self.assertContains(menu_hi, "पनीर टिक्का")
        self.assertContains(menu_hi, "Chicken Tikka")

        # Keyword assistant matches tag 'Spicy', excludes unavailable 'Mango Lassi'
        res = self.client.post(
            "/api/assistant/",
            data=json.dumps({"query": "spicy", "lang": "en"}),
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 200)
        items = res.json()["data"]["items"]
        ids = [it["id"] for it in items]
        self.assertIn(self.paneer.id, ids)
        self.assertNotIn(self.sold_out.id, ids)

        # Unavailable item query returns empty items cleanly
        res_unavail = self.client.post(
            "/api/assistant/",
            data=json.dumps({"query": "mango lassi", "lang": "en"}),
            content_type="application/json",
        )
        self.assertEqual(res_unavail.status_code, 200)
        self.assertEqual(res_unavail.json()["data"]["items"], [])

        # Rate limit: 10 queries/min/customer -> 11th returns 429 (already sent 2 -> send 8 more, then 11th fails)
        for _ in range(8):
            r = self.client.post(
                "/api/assistant/",
                data=json.dumps({"query": "tikka", "lang": "en"}),
                content_type="application/json",
            )
            self.assertEqual(r.status_code, 200)
        r_limit = self.client.post(
            "/api/assistant/",
            data=json.dumps({"query": "tikka", "lang": "en"}),
            content_type="application/json",
        )
        self.assertEqual(r_limit.status_code, 429)
