import uuid
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from accounts.models import Customer, StaffUser
from complaints.models import Complaint, ComplaintCategory
from menu.models import Category, MenuItem, MenuItemTag, MenuItemTranslation, Tag
from orders.models import Bill, Order, OrderItem
from recommendations.models import ItemCombination
from tables.models import Table, TableSession

User = get_user_model()


class Phase9AnalyticsRecommendationsTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="admin_p9", password="pass_word_123", role=StaffUser.Role.ADMIN
        )
        self.waiter = User.objects.create_user(
            username="waiter_p9", password="pass_word_123", role=StaffUser.Role.WAITER
        )
        self.kitchen = User.objects.create_user(
            username="kitchen_p9", password="pass_word_123", role=StaffUser.Role.KITCHEN
        )
        self.customer = Customer.objects.create(phone_number="9876590001", name="Guest Nine")
        self.table = Table.objects.create(table_number=41)

        self.cat_mains = Category.objects.create(name="P9 Mains")
        self.cat_drinks = Category.objects.create(name="P9 Drinks")

        self.items = []
        for idx in range(6):
            mi = MenuItem.objects.create(
                category=self.cat_mains, price=Decimal("100.00") + idx * 10, is_available=True
            )
            MenuItemTranslation.objects.create(menu_item=mi, language_code="en", name=f"Main Dish {idx+1}")
            self.items.append(mi)

        self.drink_ok = MenuItem.objects.create(category=self.cat_drinks, price="80.00", is_available=True)
        MenuItemTranslation.objects.create(menu_item=self.drink_ok, language_code="en", name="Masala Chaas")
        self.drink_off = MenuItem.objects.create(category=self.cat_drinks, price="90.00", is_available=False)
        MenuItemTranslation.objects.create(menu_item=self.drink_off, language_code="en", name="Sold Out Shake")

        self.cat_call = ComplaintCategory.objects.create(name="Call Waiter", is_service_request=True)
        self.cat_clean = ComplaintCategory.objects.create(name="Cleanliness", is_service_request=False)

    def _login_customer(self):
        sess = self.client.session
        sess["customer_id"] = self.customer.pk
        sess.save()

    def test_br20_recommendations_top3_available_excluding_cart(self):
        base = self.items[0]
        rec_top = self.items[1]
        rec_second = self.items[2]
        rec_third = self.drink_ok
        in_cart = self.items[3]

        # Seed ItemCombination ensuring item_a_id < item_b_id
        for partner, cnt in [(rec_top, 12), (rec_second, 7), (rec_third, 5), (in_cart, 99), (self.drink_off, 50)]:
            a_id, b_id = sorted([base.pk, partner.pk])
            ItemCombination.objects.create(item_a_id=a_id, item_b_id=b_id, count=cnt)

        self._login_customer()
        res = self.client.get(f"/api/recommendations/?cart_ids={base.pk},{in_cart.pk}&lang=en")
        self.assertEqual(res.status_code, 200)
        recs = res.json()["data"]["recommendations"]
        self.assertEqual(len(recs), 3)
        rec_ids = [r["id"] for r in recs]
        # Ordered by count: rec_top (12), rec_second (7), rec_third (5); excludes in_cart & unavailable drink_off
        self.assertEqual(rec_ids, [rec_top.pk, rec_second.pk, rec_third.pk])

    def test_dashboard_permissions_and_t16_br47_br49_analytics_and_day_end(self):
        # Non-admin blocked
        self.assertEqual(self.client.get("/dashboard/").status_code, 302)
        self.client.force_login(self.waiter)
        self.assertEqual(self.client.get("/dashboard/").status_code, 403)
        self.assertEqual(self.client.get("/dashboard/api/analytics/").status_code, 403)
        self.client.force_login(self.kitchen)
        self.assertEqual(self.client.get("/dashboard/").status_code, 403)

        # Create 1 PAID cash session, 1 PENDING bill, 1 unpaid closed session, 1 cancelled order, 1 Call Waiter, 1 Complaint
        now = timezone.now()
        s_paid = TableSession.objects.create(
            table=self.table, customer=self.customer, status=TableSession.Status.PAID, ended_at=now
        )
        o_paid = Order.objects.create(
            session=s_paid, placed_by=self.customer, order_type="dine_in", client_request_id=uuid.uuid4(), status=Order.Status.SERVED
        )
        OrderItem.objects.create(order=o_paid, menu_item=self.items[0], quantity=3, price_at_order="100.00")
        OrderItem.objects.create(order=o_paid, menu_item=self.items[1], quantity=2, price_at_order="110.00", is_cancelled=True, cancel_reason="Out of stock")
        Bill.objects.create(
            session=s_paid,
            invoice_number="DIQ-000101",
            subtotal=Decimal("300.00"),
            cgst_amount=Decimal("7.50"),
            sgst_amount=Decimal("7.50"),
            discount_amount=Decimal("0.00"),
            total_amount=Decimal("315.00"),
            payment_method=Bill.PaymentMethod.CASH,
            payment_status=Bill.PaymentStatus.PAID,
            marked_paid_by=self.waiter,
            paid_at=now,
        )

        # Pending online bill (must NOT be counted in revenue!) + flagged needs_attention
        c2 = Customer.objects.create(phone_number="9876590002", name="Pending Guest")
        s_pend = TableSession.objects.create(table=None, customer=c2, status=TableSession.Status.BILL_REQUESTED)
        o_pend = Order.objects.create(
            session=s_pend, placed_by=c2, order_type="takeaway", client_request_id=uuid.uuid4(), status=Order.Status.ACCEPTED
        )
        OrderItem.objects.create(order=o_pend, menu_item=self.items[2], quantity=4, price_at_order="120.00")
        Bill.objects.create(
            session=s_pend,
            invoice_number="DIQ-000102",
            subtotal=Decimal("480.00"),
            cgst_amount=Decimal("12.00"),
            sgst_amount=Decimal("12.00"),
            total_amount=Decimal("504.00"),
            payment_method=Bill.PaymentMethod.ONLINE,
            payment_status=Bill.PaymentStatus.PENDING,
            needs_attention=True,
            attention_note="Duplicate gateway callback",
        )

        # Unpaid closed session + cancelled order
        c3 = Customer.objects.create(phone_number="9876590003", name="Walkout Guest")
        s_closed = TableSession.objects.create(
            table=self.table,
            customer=c3,
            status=TableSession.Status.CLOSED,
            ended_at=now,
            closed_by=self.waiter,
            close_reason="Left without paying",
        )
        Order.objects.create(
            session=s_closed,
            placed_by=c3,
            order_type="dine_in",
            client_request_id=uuid.uuid4(),
            status=Order.Status.CANCELLED,
            cancelled_by=Order.CancelledBy.STAFF,
            cancel_reason="Left without paying",
        )

        # Complaints: 1 Call Waiter + 1 Cleanliness
        Complaint.objects.create(session=s_paid, category=self.cat_call, description="Need spoons")
        Complaint.objects.create(session=s_paid, category=self.cat_clean, description="Sticky table")

        self.client.force_login(self.admin)
        self.assertEqual(self.client.get("/dashboard/").status_code, 200)

        a_res = self.client.get("/dashboard/api/analytics/")
        self.assertEqual(a_res.status_code, 200)
        adata = a_res.json()["data"]
        # BR-47: revenue only counts PAID bill (315.00), not pending (504.00)
        self.assertEqual(adata["summary"]["total_revenue"], "315.00")
        self.assertEqual(adata["summary"]["paid_bills"], 1)
        # T-16: only 1 real complaint (Call Waiter excluded!)
        self.assertEqual(adata["summary"]["real_complaints_count"], 1)
        self.assertEqual(adata["complaints_by_category"][0]["category"], "Cleanliness")
        self.assertEqual(adata["complaints_by_category"][0]["total"], 1)
        # Item sales count non-cancelled paid items only
        top_names = {it["name"]: it["quantity"] for it in adata["top_items"]}
        self.assertEqual(top_names.get("Main Dish 1"), 3)
        self.assertNotIn("Main Dish 2", top_names)  # cancelled item excluded
        self.assertEqual(len(adata["attention_bills"]), 1)

        # BR-49 Day-End Report
        de_res = self.client.get("/dashboard/day-end/")
        self.assertEqual(de_res.status_code, 200)
        de_json = self.client.get("/dashboard/api/day-end/").json()["data"]
        self.assertEqual(de_json["cash_total"], "315.00")
        self.assertEqual(de_json["online_total"], "0.00")
        self.assertEqual(de_json["cash_by_staff"][0]["username"], "waiter_p9")
        self.assertEqual(de_json["cash_by_staff"][0]["total"], "315.00")
        self.assertEqual(len(de_json["cancellations"]), 2)  # 1 cancelled order + 1 cancelled item
        self.assertEqual(len(de_json["unpaid_closed_sessions"]), 1)
        self.assertEqual(len(de_json["attention_bills"]), 1)

    def test_br48_bestseller_refresh_replaces_old_tags_top5_per_category(self):
        # Pre-seed an old Bestseller tag on drink_ok (which has 0 sales!)
        old_tag = Tag.objects.create(name="Bestseller", section=self.cat_drinks)
        MenuItemTag.objects.create(menu_item=self.drink_ok, tag=old_tag)

        # Paid orders in last 30 days for all 6 mains with distinct quantities (item[5]..item[1] top 5, item[0] lowest)
        now = timezone.now()
        sess = TableSession.objects.create(
            table=self.table, customer=self.customer, status=TableSession.Status.PAID, ended_at=now
        )
        ord_obj = Order.objects.create(
            session=sess, placed_by=self.customer, order_type="dine_in", client_request_id=uuid.uuid4(), status=Order.Status.SERVED
        )
        for idx, qty in enumerate([1, 2, 3, 4, 5, 6]):
            OrderItem.objects.create(order=ord_obj, menu_item=self.items[idx], quantity=qty, price_at_order="100.00")
        Bill.objects.create(
            session=sess,
            invoice_number="DIQ-000199",
            subtotal=Decimal("2100.00"),
            cgst_amount=Decimal("52.50"),
            sgst_amount=Decimal("52.50"),
            total_amount=Decimal("2205.00"),
            payment_method=Bill.PaymentMethod.CASH,
            payment_status=Bill.PaymentStatus.PAID,
            marked_paid_by=self.waiter,
            paid_at=now - timedelta(days=2),
        )

        # Old paid order > 30 days ago on drink_ok must be ignored
        c_old = Customer.objects.create(phone_number="9876590009", name="Old Guest")
        sess_old = TableSession.objects.create(table=None, customer=c_old, status=TableSession.Status.PAID, ended_at=now - timedelta(days=40))
        ord_old = Order.objects.create(
            session=sess_old, placed_by=c_old, order_type="takeaway", client_request_id=uuid.uuid4(), status=Order.Status.SERVED
        )
        OrderItem.objects.create(order=ord_old, menu_item=self.drink_ok, quantity=15, price_at_order="80.00")
        Bill.objects.create(
            session=sess_old,
            invoice_number="DIQ-000198",
            subtotal=Decimal("2000.00"),
            cgst_amount=Decimal("50.00"),
            sgst_amount=Decimal("50.00"),
            total_amount=Decimal("2100.00"),
            payment_method=Bill.PaymentMethod.ONLINE,
            payment_status=Bill.PaymentStatus.PAID,
            paid_at=now - timedelta(days=40),
        )

        call_command("refresh_bestsellers")

        # Old Bestseller on drink_ok should be removed; top 5 in Mains (items[1..5]) should have Bestseller
        tagged_ids = set(
            MenuItemTag.objects.filter(tag__name="Bestseller").values_list("menu_item_id", flat=True)
        )
        self.assertEqual(tagged_ids, {m.pk for m in self.items[1:]})

        # Admin button endpoint works too
        self.client.force_login(self.admin)
        btn_res = self.client.post("/dashboard/bestsellers/refresh/")
        self.assertEqual(btn_res.status_code, 200)

    def test_qr_management_and_download(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get("/dashboard/qr/").status_code, 200)
        dl = self.client.get("/dashboard/qr/download/?target=takeaway")
        self.assertEqual(dl.status_code, 200)
        self.assertEqual(dl["Content-Type"], "image/png")
