import hashlib
import hmac
import json
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import Customer, StaffUser
from menu.models import Category, MenuItem, MenuItemTranslation
from orders.models import Bill, Order, OrderItem
from orders.services.expiry import expire_stale
from tables.models import Table, TableSession

User = get_user_model()


@override_settings(
    PAYMENT_PROVIDER="mock",
    RAZORPAY_KEY_ID="rzp_test_unit",
    RAZORPAY_KEY_SECRET="secret_test_key_123",
    RAZORPAY_WEBHOOK_SECRET="whsec_test_123",
)
class Phase7BillingPaymentsTests(TestCase):
    def setUp(self):
        self.waiter = User.objects.create_user(
            username="waiter_p7",
            password="pass_word_123",
            role=StaffUser.Role.WAITER,
        )
        self.kitchen = User.objects.create_user(
            username="kitchen_p7",
            password="pass_word_123",
            role=StaffUser.Role.KITCHEN,
        )
        self.owner = Customer.objects.create(
            phone_number="9876540001", name="Owner Guest", loyalty_points=120
        )
        self.member = Customer.objects.create(
            phone_number="9876540002", name="Member Guest", loyalty_points=150
        )
        self.other = Customer.objects.create(
            phone_number="9876540003", name="Stranger", loyalty_points=0
        )
        self.table = Table.objects.create(table_number=21)

        cat = Category.objects.create(name="P7 Dishes")
        self.item180 = MenuItem.objects.create(category=cat, price="180.00", is_available=True)
        MenuItemTranslation.objects.create(menu_item=self.item180, language_code="en", name="Paneer Tikka")
        self.item90 = MenuItem.objects.create(category=cat, price="90.00", is_available=True)
        MenuItemTranslation.objects.create(menu_item=self.item90, language_code="en", name="Butter Naan")
        self.item333 = MenuItem.objects.create(category=cat, price="333.00", is_available=True)
        MenuItemTranslation.objects.create(menu_item=self.item333, language_code="en", name="Thali Combo")
        self.item_off = MenuItem.objects.create(category=cat, price="75.00", is_available=False)
        MenuItemTranslation.objects.create(menu_item=self.item_off, language_code="en", name="Sold Out Halwa")

    def _login_customer(self, customer: Customer, joined_session=None):
        sess = self.client.session
        sess["customer_id"] = customer.pk
        if joined_session is not None:
            sess["joined_session_id"] = str(joined_session.id)
        else:
            sess.pop("joined_session_id", None)
        sess.save()

    def _create_dinein_session(self, customer=None, verified=True):
        customer = customer or self.owner
        Table.objects.filter(pk=self.table.pk).update(is_active_session=True)
        return TableSession.objects.create(
            table=self.table,
            customer=customer,
            join_code="5544",
            status=TableSession.Status.ACTIVE,
            verified_by=self.waiter if verified else None,
        )

    def _add_order(self, session, placed_by, status, lines, order_type=Order.OrderType.DINE_IN, staff=None):
        order = Order.objects.create(
            session=session,
            placed_by=placed_by,
            placed_by_staff=staff,
            order_type=order_type,
            client_request_id=uuid.uuid4(),
            status=status,
            accepted_at=timezone.now() if status in (Order.Status.ACCEPTED, Order.Status.PREPARING, Order.Status.READY, Order.Status.SERVED) else None,
        )
        for item, qty, is_cancelled, note in lines:
            OrderItem.objects.create(
                order=order,
                menu_item=item,
                quantity=qty,
                price_at_order=item.price,
                is_cancelled=is_cancelled,
                note=note,
            )
        return order

    def test_t05_t06_gst_math_redemption_and_cancelled_items_excluded(self):
        session = self._create_dinein_session()
        self._add_order(
            session,
            self.owner,
            Order.Status.SERVED,
            [
                (self.item180, 2, False, ""),
                (self.item90, 1, False, ""),
                (self.item90, 2, True, "cancelled line"),
            ],
        )
        self._add_order(
            session,
            self.owner,
            Order.Status.CANCELLED,
            [(self.item333, 1, False, "")],
        )
        self._login_customer(self.owner)

        # Without redemption: 450 -> 472.50, points preview 47
        res1 = self.client.post(
            "/api/bill/request/",
            data={"redeem_points": False},
            content_type="application/json",
        )
        self.assertEqual(res1.status_code, 200)
        b1 = res1.json()["data"]["bill"]
        self.assertEqual(b1["subtotal"], "450.00")
        self.assertEqual(b1["discount_amount"], "0.00")
        self.assertEqual(b1["total_amount"], "472.50")
        self.assertEqual(b1["points_earned_preview"], 47)
        inv_num = b1["invoice_number"]
        self.assertTrue(inv_num.startswith("DIQ-"))

        # Owner cancels & re-requests WITH redemption (BR-31): keeps invoice number, total 420.00
        self.assertEqual(self.client.post("/api/bill/cancel/").status_code, 200)
        res2 = self.client.post(
            "/api/bill/request/",
            data={"redeem_points": True},
            content_type="application/json",
        )
        self.assertEqual(res2.status_code, 200)
        b2 = res2.json()["data"]["bill"]
        self.assertEqual(b2["invoice_number"], inv_num)
        self.assertEqual(b2["subtotal"], "450.00")
        self.assertEqual(b2["discount_amount"], "50.00")
        self.assertEqual(b2["taxable_amount"], "400.00")
        self.assertEqual(b2["total_amount"], "420.00")
        self.assertEqual(b2["points_earned_preview"], 42)
        self.owner.refresh_from_db()
        # BR-30: points not deducted until payment succeeds
        self.assertEqual(self.owner.loyalty_points, 120)

        # Verify ROUND_HALF_UP case: subtotal 333.00 -> total 349.66
        self.client.post("/api/bill/cancel/")
        Order.objects.filter(session=session).delete()
        self._add_order(session, self.owner, Order.Status.SERVED, [(self.item333, 1, False, "")])
        res3 = self.client.post(
            "/api/bill/request/",
            data={"redeem_points": False},
            content_type="application/json",
        )
        self.assertEqual(res3.json()["data"]["bill"]["total_amount"], "349.66")

    def test_t08_t11_bill_request_blocking_and_member_blocked(self):
        session = self._create_dinein_session()
        self._add_order(session, self.owner, Order.Status.PREPARING, [(self.item180, 1, False, "")])

        # T-11: member cannot request or redeem
        self._login_customer(self.member, joined_session=session)
        member_res = self.client.post(
            "/api/bill/request/",
            data={"redeem_points": True},
            content_type="application/json",
        )
        self.assertEqual(member_res.status_code, 403)

        # T-08: owner blocked while order is preparing
        self._login_customer(self.owner)
        prep_res = self.client.post("/api/bill/request/", data={}, content_type="application/json")
        self.assertEqual(prep_res.status_code, 409)

        # Serve order -> bill request succeeds -> further ordering blocked
        Order.objects.filter(session=session).update(status=Order.Status.SERVED)
        ok_res = self.client.post("/api/bill/request/", data={}, content_type="application/json")
        self.assertEqual(ok_res.status_code, 200)

        place_blocked = self.client.post(
            "/api/orders/",
            data={
                "items": [{"menu_item_id": self.item90.pk, "quantity": 1}],
                "order_type": "dine_in",
                "client_request_id": str(uuid.uuid4()),
            },
            content_type="application/json",
        )
        self.assertEqual(place_blocked.status_code, 409)

    def test_t07_t14_t18_mock_and_razorpay_signature_settle_idempotency(self):
        session = self._create_dinein_session()
        self._add_order(
            session,
            self.owner,
            Order.Status.SERVED,
            [(self.item180, 2, False, ""), (self.item90, 1, False, "")],
        )
        self._login_customer(self.owner)
        self.client.post("/api/bill/request/", data={"redeem_points": True}, content_type="application/json")

        # Start online payment (mock mode creates signed order)
        pay_init = self.client.post("/api/bill/pay/", data={}, content_type="application/json")
        self.assertEqual(pay_init.status_code, 200)
        init_data = pay_init.json()["data"]
        gw_order_id = init_data["gateway_order_id"]

        # T-14 & T-18: Bad signature rejected, points untouched
        bad_verify = self.client.post(
            "/api/payments/verify/",
            data={
                "razorpay_order_id": gw_order_id,
                "razorpay_payment_id": "pay_mock_bad",
                "razorpay_signature": "tampered_sig",
            },
            content_type="application/json",
        )
        self.assertEqual(bad_verify.status_code, 400)
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.loyalty_points, 120)

        # Valid HMAC signature -> settles bill once (120 - 100 redeemed + 42 earned = 62)
        gw_pay_id = "pay_mock_valid_001"
        sig = hmac.new(
            b"secret_test_key_123",
            f"{gw_order_id}|{gw_pay_id}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

        ok_verify = self.client.post(
            "/api/payments/verify/",
            data={
                "razorpay_order_id": gw_order_id,
                "razorpay_payment_id": gw_pay_id,
                "razorpay_signature": sig,
            },
            content_type="application/json",
        )
        self.assertEqual(ok_verify.status_code, 200)
        self.owner.refresh_from_db()
        self.table.refresh_from_db()
        session.refresh_from_db()
        self.assertEqual(self.owner.loyalty_points, 62)
        self.assertEqual(session.status, TableSession.Status.PAID)
        self.assertFalse(self.table.is_active_session)

        # T-07: Second settle / webhook replay never double-credits points
        from orders.services.payments import settle_bill

        bill = Bill.objects.get(session=session)
        _, already = settle_bill(bill.pk, payment_method=Bill.PaymentMethod.ONLINE, gateway_payment_id="pay_dup")
        self.assertTrue(already)
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.loyalty_points, 62)

        # Webhook replay with valid webhook signature -> safe no-op
        wh_body = json.dumps(
            {
                "event": "order.paid",
                "payload": {
                    "payment": {"entity": {"id": gw_pay_id, "order_id": gw_order_id, "amount": 42000}}
                },
            }
        ).encode("utf-8")
        wh_sig = hmac.new(b"whsec_test_123", wh_body, hashlib.sha256).hexdigest()
        wh_res = self.client.post(
            "/api/payments/webhook/",
            data=wh_body,
            content_type="application/json",
            HTTP_X_RAZORPAY_SIGNATURE=wh_sig,
        )
        self.assertEqual(wh_res.status_code, 200)
        self.owner.refresh_from_db()
        self.assertEqual(self.owner.loyalty_points, 62)

    def test_waiter_cash_mark_paid_and_assisted_bill_option_b(self):
        # Normal phone session: Waiter CANNOT request bill (Option B)
        phone_sess = self._create_dinein_session(customer=self.owner)
        self._add_order(phone_sess, self.owner, Order.Status.SERVED, [(self.item180, 1, False, "")], staff=None)
        self.client.force_login(self.waiter)
        denied = self.client.post(
            "/api/bill/request/",
            data={"session_id": str(phone_sess.id), "redeem_points": True},
            content_type="application/json",
        )
        self.assertEqual(denied.status_code, 403)

        # Assisted session: Waiter CAN request bill with redeem_points=False forced
        Order.objects.filter(session=phone_sess).update(placed_by_staff=self.waiter)
        allowed = self.client.post(
            "/api/bill/request/",
            data={"session_id": str(phone_sess.id), "redeem_points": True},
            content_type="application/json",
        )
        self.assertEqual(allowed.status_code, 200)
        bill_data = allowed.json()["data"]["bill"]
        self.assertEqual(bill_data["discount_amount"], "0.00")

        # Mark cash paid by waiter
        mark = self.client.post(f"/api/waiter/bills/{bill_data['id']}/mark-paid/")
        self.assertEqual(mark.status_code, 200)
        bill = Bill.objects.get(pk=bill_data["id"])
        self.assertEqual(bill.payment_status, Bill.PaymentStatus.PAID)
        self.assertEqual(bill.marked_paid_by_id, self.waiter.pk)

    def test_t12_t21_invoice_access_html_pdf_fallback_and_reorder(self):
        session = self._create_dinein_session(customer=self.owner)
        ord_obj = self._add_order(
            session,
            self.owner,
            Order.Status.SERVED,
            [
                (self.item180, 2, False, "Extra crisp"),
                (self.item_off, 1, False, ""),
                (self.item90, 1, True, "Cancelled item"),
            ],
        )
        self._login_customer(self.owner)
        req_res = self.client.post("/api/bill/request/", data={}, content_type="application/json")
        bill_id = req_res.json()["data"]["bill"]["id"]

        # Unpaid bill invoice blocked (409)
        self.assertEqual(self.client.get(f"/bills/{bill_id}/pdf/").status_code, 409)

        self.client.force_login(self.waiter)
        self.client.post(f"/api/waiter/bills/{bill_id}/mark-paid/")
        self.assertEqual(self.client.get(f"/bills/{bill_id}/pdf/").status_code, 200)
        self.client.logout()

        # T-12: Customer B gets 404 for Customer A's invoice and reorder
        self._login_customer(self.other)
        self.assertEqual(self.client.get(f"/bills/{bill_id}/pdf/").status_code, 404)
        self.assertEqual(self.client.get(f"/api/orders/{ord_obj.pk}/reorder/").status_code, 404)

        # Owner gets invoice (HTML fallback when WeasyPrint Pango missing, or PDF when mocked)
        self._login_customer(self.owner)
        inv_html = self.client.get(f"/bills/{bill_id}/pdf/")
        self.assertEqual(inv_html.status_code, 200)
        self.assertIn("DIQ-", inv_html.content.decode("utf-8"))

        fake_wp = MagicMock()
        fake_wp.HTML.return_value.write_pdf.return_value = b"%PDF-1.4 DineIQ"
        with patch.dict("sys.modules", {"weasyprint": fake_wp}):
            inv_pdf = self.client.get(f"/bills/{bill_id}/pdf/")
            self.assertEqual(inv_pdf.status_code, 200)
            self.assertEqual(inv_pdf["Content-Type"], "application/pdf")

        # T-21: Reorder returns available non-cancelled items with notes, skips sold out item, names skipped
        reorder_res = self.client.get(f"/api/orders/{ord_obj.pk}/reorder/")
        self.assertEqual(reorder_res.status_code, 200)
        rdata = reorder_res.json()["data"]
        self.assertEqual(len(rdata["items"]), 1)
        self.assertEqual(rdata["items"][0]["menu_item_id"], self.item180.pk)
        self.assertEqual(rdata["items"][0]["note"], "Extra crisp")
        self.assertEqual(rdata["skipped_items"], ["Sold Out Halwa"])

        # History page loads cleanly
        self.assertEqual(self.client.get("/orders/history/").status_code, 200)

    def test_t15_unpaid_takeaway_expires_after_15_min(self):
        takeaway = TableSession.objects.create(
            table=None, customer=self.owner, join_code="", status=TableSession.Status.ACTIVE
        )
        ord_obj = self._add_order(
            takeaway,
            self.owner,
            Order.Status.ACCEPTED,
            [(self.item180, 1, False, "")],
            order_type=Order.OrderType.TAKEAWAY,
        )
        Order.objects.filter(pk=ord_obj.pk).update(accepted_at=timezone.now() - timedelta(minutes=16))

        res = expire_stale()
        self.assertEqual(res["takeaway_expired"], 1)
        takeaway.refresh_from_db()
        ord_obj.refresh_from_db()
        self.assertEqual(takeaway.status, TableSession.Status.CLOSED)
        self.assertEqual(ord_obj.status, Order.Status.CANCELLED)
        self.assertEqual(ord_obj.cancelled_by, Order.CancelledBy.SYSTEM)
