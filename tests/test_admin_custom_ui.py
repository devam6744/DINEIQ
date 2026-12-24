import shutil
import tempfile
from decimal import Decimal
from pathlib import Path

from django.contrib.auth import authenticate
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db.models import Sum
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from accounts.models import StaffUser
from complaints.models import Complaint, ComplaintCategory
from dashboard.services import get_analytics_payload, get_day_end_report
from menu.models import Category, MenuItem, MenuItemTag, MenuItemTranslation, Tag
from orders.models import Bill, Feedback, Order
from recommendations.models import ItemCombination
from tables.models import Table, TableSession


class CustomAdminUITests(TestCase):
    def setUp(self):
        self.temp_media = tempfile.mkdtemp(prefix="dineiq_admin_ui_test_")
        self.media_override = override_settings(MEDIA_ROOT=self.temp_media, SITE_URL="https://test.dineiq.local")
        self.media_override.enable()
        self.addCleanup(self._cleanup_media)

        self.admin = StaffUser.objects.create_superuser(
            username="admin_ui",
            email="admin_ui@dineiq.local",
            password="pass_admin_ui_123",
            role=StaffUser.Role.ADMIN,
        )
        self.waiter = StaffUser.objects.create_user(
            username="waiter_ui",
            password="pass_waiter_ui_123",
            role=StaffUser.Role.WAITER,
        )
        self.kitchen = StaffUser.objects.create_user(
            username="kitchen_ui",
            password="pass_kitchen_ui_123",
            role=StaffUser.Role.KITCHEN,
        )

        self.cat_starters = Category.objects.create(name="Starters")
        self.cat_mains = Category.objects.create(name="Main Course")
        self.tag_spicy = Tag.objects.create(name="Spicy", section=self.cat_starters)
        self.tag_creamy = Tag.objects.create(name="Creamy", section=self.cat_mains)

        self.item = MenuItem.objects.create(
            category=self.cat_starters,
            price=Decimal("220.00"),
            is_available=True,
            food_type=MenuItem.FoodType.VEG,
        )
        MenuItemTranslation.objects.create(
            menu_item=self.item,
            language_code="en",
            name="Paneer Tikka",
            description="Grilled paneer",
        )
        MenuItemTranslation.objects.create(
            menu_item=self.item,
            language_code="hi",
            name="पनीर टिक्का",
            description="भुना पनीर",
        )

        self.client_admin = Client()
        self.client_admin.force_login(self.admin)

    def _cleanup_media(self):
        self.media_override.disable()
        shutil.rmtree(self.temp_media, ignore_errors=True)

    def test_permissions_and_zero_django_admin_links(self):
        urls = [
            "/dashboard/menu/",
            "/dashboard/tables/",
            "/dashboard/staff/",
            "/dashboard/complaints/",
        ]
        anon = Client()
        for url in urls:
            resp = anon.get(url)
            self.assertEqual(resp.status_code, 302)
            self.assertIn("/staff/login/", resp["Location"])

        for non_admin in (self.waiter, self.kitchen):
            c = Client()
            c.force_login(non_admin)
            for url in urls:
                resp = c.get(url)
                self.assertEqual(resp.status_code, 403, f"Expected 403 for {non_admin.role} on {url}")

        all_admin_pages = [
            "/staff/",
            "/dashboard/",
            "/dashboard/day-end/",
            "/dashboard/qr/",
            "/dashboard/menu/",
            "/dashboard/tables/",
            "/dashboard/staff/",
            "/dashboard/complaints/",
        ]
        for url in all_admin_pages:
            resp = self.client_admin.get(url)
            self.assertEqual(resp.status_code, 200, f"Expected 200 on {url}")
            html = resp.content.decode("utf-8")
            self.assertNotIn('href="/admin/', html, f"Found forbidden default Django admin link on {url}")

    def test_menu_crud_create_edit_toggle_and_validations(self):
        # Create category
        resp = self.client_admin.post(
            "/dashboard/menu/",
            {"action": "create_category", "name": "Special Combos"},
        )
        self.assertEqual(resp.status_code, 200)
        new_cat = Category.objects.filter(name="Special Combos").first()
        self.assertIsNotNone(new_cat)

        # Invalid price <= 0 rejected
        bad_price = self.client_admin.post(
            "/dashboard/menu/",
            {
                "action": "create_item",
                "category_id": self.cat_starters.pk,
                "price": "0.00",
                "food_type": "veg",
                "en_name": "Free Dish",
                "en_description": "Invalid",
                "hi_name": "मुफ्त",
                "hi_description": "गलत",
            },
        )
        self.assertEqual(bad_price.status_code, 400)
        self.assertFalse(MenuItemTranslation.objects.filter(name="Free Dish").exists())

        # Oversized image (> 2 MB) rejected
        big_img = SimpleUploadedFile("big.png", b"x" * (2 * 1024 * 1024 + 50), content_type="image/png")
        bad_img = self.client_admin.post(
            "/dashboard/menu/",
            {
                "action": "create_item",
                "category_id": self.cat_starters.pk,
                "price": "190.00",
                "food_type": "veg",
                "en_name": "Heavy Image Dish",
                "en_description": "Desc",
                "hi_name": "डिश",
                "hi_description": "विवरण",
                "image": big_img,
            },
        )
        self.assertEqual(bad_img.status_code, 400)
        self.assertFalse(MenuItemTranslation.objects.filter(name="Heavy Image Dish").exists())

        # Cross-category tag rejected cleanly
        bad_tag = self.client_admin.post(
            "/dashboard/menu/",
            {
                "action": "create_item",
                "category_id": self.cat_starters.pk,
                "price": "190.00",
                "food_type": "veg",
                "en_name": "Cross Tag Dish",
                "en_description": "Desc",
                "hi_name": "डिश",
                "hi_description": "विवरण",
                "tag_ids": [str(self.tag_creamy.pk)],
            },
        )
        self.assertEqual(bad_tag.status_code, 400)

        # Valid item create with EN + HI + valid tag
        ok_create = self.client_admin.post(
            "/dashboard/menu/",
            {
                "action": "create_item",
                "category_id": self.cat_starters.pk,
                "price": "245.50",
                "food_type": "veg",
                "is_available": "on",
                "en_name": "Malai Broccoli",
                "en_description": "Creamy tandoori broccoli.",
                "hi_name": "मलाई ब्रोकोली",
                "hi_description": "क्रीमी तंदूरी ब्रोकोली।",
                "tag_ids": [str(self.tag_spicy.pk)],
            },
        )
        self.assertEqual(ok_create.status_code, 200)
        created_trans = MenuItemTranslation.objects.filter(language_code="en", name="Malai Broccoli").select_related("menu_item").first()
        self.assertIsNotNone(created_trans)
        created_item = created_trans.menu_item
        self.assertEqual(created_item.price, Decimal("245.50"))
        self.assertTrue(created_item.is_available)
        self.assertTrue(MenuItemTag.objects.filter(menu_item=created_item, tag=self.tag_spicy).exists())

        # Edit item
        ok_edit = self.client_admin.post(
            "/dashboard/menu/",
            {
                "action": "update_item",
                "item_id": created_item.pk,
                "category_id": self.cat_starters.pk,
                "price": "260.00",
                "food_type": "egg",
                "en_name": "Malai Broccoli Special",
                "en_description": "Updated desc.",
                "hi_name": "मलाई ब्रोकोली स्पेशल",
                "hi_description": "अपडेटेड विवरण।",
            },
        )
        self.assertEqual(ok_edit.status_code, 200)
        created_item.refresh_from_db()
        self.assertEqual(created_item.price, Decimal("260.00"))
        self.assertEqual(created_item.food_type, MenuItem.FoodType.EGG)
        self.assertFalse(created_item.is_available)

        # Toggle availability via API
        toggle_resp = self.client_admin.post(f"/dashboard/api/menu/{created_item.pk}/toggle/")
        self.assertEqual(toggle_resp.status_code, 200)
        created_item.refresh_from_db()
        self.assertTrue(created_item.is_available)

    def test_tables_crud_creates_table_and_qr_and_blocks_duplicate(self):
        resp = self.client_admin.post(
            "/dashboard/tables/",
            {"action": "create_table", "table_number": "7"},
        )
        self.assertEqual(resp.status_code, 200)
        t7 = Table.objects.filter(table_number=7).first()
        self.assertIsNotNone(t7)
        self.assertTrue((Path(self.temp_media) / "qr" / "table_7.png").exists())

        dup = self.client_admin.post(
            "/dashboard/tables/",
            {"action": "create_table", "table_number": "7"},
        )
        self.assertEqual(dup.status_code, 400)
        self.assertEqual(Table.objects.filter(table_number=7).count(), 1)

    def test_staff_crud_create_toggle_active_reset_password_and_never_delete(self):
        create_resp = self.client_admin.post(
            "/dashboard/staff/",
            {
                "action": "create_staff",
                "username": "waiter2",
                "email": "waiter2@dineiq.local",
                "role": StaffUser.Role.WAITER,
                "password": "Waiter2StrongPass!",
            },
        )
        self.assertEqual(create_resp.status_code, 200)
        w2 = StaffUser.objects.filter(username="waiter2").first()
        self.assertIsNotNone(w2)
        self.assertFalse(w2.is_staff)
        self.assertTrue(w2.is_active)
        self.assertIsNotNone(authenticate(username="waiter2", password="Waiter2StrongPass!"))

        # Deactivate (never delete)
        deact = self.client_admin.post(
            "/dashboard/staff/",
            {"action": "toggle_active", "staff_id": w2.pk},
        )
        self.assertEqual(deact.status_code, 200)
        w2.refresh_from_db()
        self.assertFalse(w2.is_active)
        self.assertIsNone(authenticate(username="waiter2", password="Waiter2StrongPass!"))

        # Reactivate + reset password
        self.client_admin.post("/dashboard/staff/", {"action": "toggle_active", "staff_id": w2.pk})
        reset = self.client_admin.post(
            "/dashboard/staff/",
            {
                "action": "reset_password",
                "staff_id": w2.pk,
                "new_password": "ResetPass2026!",
            },
        )
        self.assertEqual(reset.status_code, 200)
        w2.refresh_from_db()
        self.assertTrue(w2.is_active)
        self.assertIsNotNone(authenticate(username="waiter2", password="ResetPass2026!"))

    def test_complaints_crud_add_category_and_admin_direct_resolve(self):
        cat_resp = self.client_admin.post(
            "/dashboard/complaints/",
            {"action": "create_category", "name": "Ambience"},
        )
        self.assertEqual(cat_resp.status_code, 200)
        ambience = ComplaintCategory.objects.filter(name="Ambience", is_service_request=False).first()
        self.assertIsNotNone(ambience)

        from accounts.models import Customer
        cust = Customer.objects.create(phone_number="9888877777", name="Tester")
        t1 = Table.objects.create(table_number=11)
        sess = TableSession.objects.create(customer=cust, table=t1, status=TableSession.Status.ACTIVE)
        comp = Complaint.objects.create(
            session=sess,
            category=ambience,
            description="AC is too cold near corner table.",
            status=Complaint.Status.OPEN,
        )

        # Missing resolution note rejected
        bad_resolve = self.client_admin.post(
            "/dashboard/complaints/",
            {"action": "resolve_complaint", "complaint_id": comp.pk, "resolution_note": ""},
        )
        self.assertEqual(bad_resolve.status_code, 400)

        # Valid direct resolve by Admin
        ok_resolve = self.client_admin.post(
            "/dashboard/complaints/",
            {
                "action": "resolve_complaint",
                "complaint_id": comp.pk,
                "resolution_note": "Adjusted AC vent to 24C and apologized to guest.",
            },
        )
        self.assertEqual(ok_resolve.status_code, 200)
        comp.refresh_from_db()
        self.assertEqual(comp.status, Complaint.Status.RESOLVED)
        self.assertEqual(comp.resolved_by_id, self.admin.pk)


class EnrichedSeedAnalyticsTests(TestCase):
    def setUp(self):
        self.temp_media = tempfile.mkdtemp(prefix="dineiq_seed_analytics_")
        self.media_override = override_settings(MEDIA_ROOT=self.temp_media, SITE_URL="https://test.dineiq.local")
        self.media_override.enable()
        self.addCleanup(self._cleanup_media)

    def _cleanup_media(self):
        self.media_override.disable()
        shutil.rmtree(self.temp_media, ignore_errors=True)

    def test_seed_demo_populates_accurate_historical_analytics_idempotently(self):
        call_command("seed_demo")
        call_command("seed_demo")

        # Existing SeedDemoTests counts remain strict
        self.assertEqual(StaffUser.objects.count(), 3)
        self.assertEqual(Table.objects.count(), 6)
        self.assertEqual(Category.objects.count(), 4)
        self.assertEqual(ComplaintCategory.objects.count(), 6)

        # No table left occupied for live walkthroughs
        self.assertEqual(Table.objects.filter(is_active_session=True).count(), 0)
        self.assertEqual(
            TableSession.objects.filter(status__in=[TableSession.Status.ACTIVE, TableSession.Status.BILL_REQUESTED]).count(),
            0,
        )

        # Historical paid bills + attention + recommendations + feedback + complaints exist
        paid_bills = Bill.objects.filter(payment_status=Bill.PaymentStatus.PAID)
        self.assertGreaterEqual(paid_bills.count(), 5)
        self.assertTrue(paid_bills.filter(payment_method=Bill.PaymentMethod.CASH).exists())
        self.assertTrue(paid_bills.filter(payment_method=Bill.PaymentMethod.ONLINE).exists())
        self.assertTrue(Bill.objects.filter(needs_attention=True).exists())
        self.assertTrue(ItemCombination.objects.exists())
        self.assertTrue(Feedback.objects.exists())
        self.assertTrue(MenuItemTag.objects.filter(tag__name="Bestseller").exists())

        # Analytics payload matches exact DB math
        payload = get_analytics_payload()
        expected_total = paid_bills.aggregate(s=Sum("total_amount"))["s"] or Decimal("0.00")
        self.assertEqual(Decimal(payload["summary"]["total_revenue"]), expected_total)
        cash_plus_online = Decimal(payload["summary"]["cash_revenue"]) + Decimal(payload["summary"]["online_revenue"])
        self.assertEqual(cash_plus_online, expected_total)
        self.assertGreater(len(payload["top_items"]), 0)
        self.assertGreaterEqual(payload["summary"]["attention_count"], 1)

        # Call Waiter is excluded from real_complaints_count
        real_db_complaints = Complaint.objects.filter(category__is_service_request=False).count()
        self.assertGreaterEqual(real_db_complaints, 1)
        self.assertTrue(Complaint.objects.filter(category__is_service_request=True).exists())
        self.assertEqual(payload["summary"]["real_complaints_count"], real_db_complaints)

        # Today's Day-End report matches today's paid bills in DB
        today = timezone.localdate()
        today_report = get_day_end_report(today.isoformat())
        today_paid = [b for b in paid_bills if timezone.localtime(b.paid_at).date() == today]
        today_expected = sum((b.total_amount for b in today_paid), Decimal("0.00"))
        self.assertEqual(Decimal(today_report["grand_total"]), today_expected)
        self.assertEqual(today_report["paid_bills_count"], len(today_paid))
        self.assertTrue(len(today_report["cash_by_staff"]) >= 1)
        self.assertTrue(len(today_report["cancellations"]) >= 1)
