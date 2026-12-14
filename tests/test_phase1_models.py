import tempfile
import uuid
from decimal import Decimal
from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings


class Phase1ModelConstraintTests(TestCase):
    def test_staff_user_role_constraint_and_superuser(self):
        from accounts.models import StaffUser

        admin = StaffUser.objects.create_superuser(
            username="admin_test",
            password="StrongPass123!",
            email="admin@example.com",
        )
        self.assertEqual(admin.role, StaffUser.Role.ADMIN)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                StaffUser.objects.create_user(
                    username="bad_role_user",
                    password="StrongPass123!",
                    role="cashier",
                )

    def test_customer_unique_phone(self):
        from accounts.models import Customer

        Customer.objects.create(phone_number="9876543210", name="Aarav")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Customer.objects.create(phone_number="9876543210", name="Duplicate")

    def test_table_session_open_uniqueness_and_takeaway_null_table(self):
        from accounts.models import Customer
        from tables.models import Table, TableSession

        t1 = Table.objects.create(table_number=1)
        c1 = Customer.objects.create(phone_number="9000000001", name="Owner One")
        c2 = Customer.objects.create(phone_number="9000000002", name="Owner Two")
        c3 = Customer.objects.create(phone_number="9000000003", name="Takeaway Two")

        s1 = TableSession.objects.create(
            table=t1,
            customer=c1,
            join_code="1234",
            status=TableSession.Status.ACTIVE,
        )
        self.assertIsNotNone(s1.pk)

        # Second open session on same table must fail at DB level
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                TableSession.objects.create(
                    table=t1,
                    customer=c2,
                    join_code="5678",
                    status=TableSession.Status.ACTIVE,
                )

        # Same customer cannot own two open sessions simultaneously
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                TableSession.objects.create(
                    table=None,
                    customer=c1,
                    status=TableSession.Status.BILL_REQUESTED,
                )

        # Multiple takeaway sessions (table=None) for different customers are allowed
        tk1 = TableSession.objects.create(
            table=None,
            customer=c2,
            status=TableSession.Status.ACTIVE,
        )
        tk2 = TableSession.objects.create(
            table=None,
            customer=c3,
            status=TableSession.Status.ACTIVE,
        )
        self.assertIsNotNone(tk1.pk)
        self.assertIsNotNone(tk2.pk)

        # Invalid status rejected by CheckConstraint
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                c4 = Customer.objects.create(phone_number="9000000004", name="Bad Status")
                TableSession.objects.create(table=None, customer=c4, status="invalid")

        # Once closed, table can host a new open session
        TableSession.objects.filter(pk=s1.pk).update(status=TableSession.Status.CLOSED)
        s2 = TableSession.objects.create(
            table=t1,
            customer=c3 if False else Customer.objects.create(phone_number="9000000005", name="New Owner"),
            join_code="4321",
            status=TableSession.Status.ACTIVE,
        )
        self.assertIsNotNone(s2.pk)

    def test_menu_item_constraints_and_cross_category_tag_guard(self):
        from menu.models import Category, MenuItem, MenuItemTag, MenuItemTranslation, Tag

        starters = Category.objects.create(name="Starters")
        drinks = Category.objects.create(name="Drinks")

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                MenuItem.objects.create(
                    category=starters,
                    price=Decimal("0.00"),
                    food_type=MenuItem.FoodType.VEG,
                )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                MenuItem.objects.create(
                    category=starters,
                    price=Decimal("120.00"),
                    food_type="vegan",
                )

        paneer = MenuItem.objects.create(
            category=starters,
            price=Decimal("180.00"),
            food_type=MenuItem.FoodType.VEG,
        )
        MenuItemTranslation.objects.create(
            menu_item=paneer,
            language_code="en",
            name="Paneer Tikka",
            description="Chargrilled cottage cheese",
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                MenuItemTranslation.objects.create(
                    menu_item=paneer,
                    language_code="en",
                    name="Duplicate EN",
                )

        drink_tag = Tag.objects.create(name="Chilled", section=drinks)
        with self.assertRaises(ValidationError):
            MenuItemTag.objects.create(menu_item=paneer, tag=drink_tag)

        starter_tag = Tag.objects.create(name="Bestseller", section=starters)
        mit = MenuItemTag.objects.create(menu_item=paneer, tag=starter_tag)
        self.assertIsNotNone(mit.pk)

    def test_order_orderitem_bill_and_feedback_constraints(self):
        from accounts.models import Customer
        from menu.models import Category, MenuItem
        from orders.models import Bill, Feedback, Order, OrderItem
        from tables.models import Table, TableSession

        table = Table.objects.create(table_number=2)
        customer = Customer.objects.create(phone_number="9111111111", name="Diya")
        session = TableSession.objects.create(table=table, customer=customer, join_code="1111")
        cat = Category.objects.create(name="Mains")
        item = MenuItem.objects.create(category=cat, price=Decimal("250.00"), food_type=MenuItem.FoodType.VEG)

        req_id = uuid.uuid4()
        order = Order.objects.create(
            session=session,
            placed_by=customer,
            order_type=Order.OrderType.DINE_IN,
            client_request_id=req_id,
        )
        # Duplicate client_request_id rejected
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Order.objects.create(
                    session=session,
                    placed_by=customer,
                    order_type=Order.OrderType.DINE_IN,
                    client_request_id=req_id,
                )

        # Quantity bounds 1..20
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                OrderItem.objects.create(order=order, menu_item=item, quantity=0, price_at_order=Decimal("250.00"))
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                OrderItem.objects.create(order=order, menu_item=item, quantity=21, price_at_order=Decimal("250.00"))

        oi = OrderItem.objects.create(order=order, menu_item=item, quantity=2, price_at_order=Decimal("250.00"))

        # Rating bounds 1..5 and OneToOne per OrderItem
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Feedback.objects.create(session=session, order_item=oi, rating=6)
        Feedback.objects.create(session=session, order_item=oi, rating=5, comment="Great")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Feedback.objects.create(session=session, order_item=oi, rating=4)

        # Bill allows multiple NULL gateway_payment_id across bills, rejects duplicate non-null
        Bill.objects.create(
            session=session,
            invoice_number="DIQ-000001",
            subtotal=Decimal("500.00"),
            cgst_amount=Decimal("12.50"),
            sgst_amount=Decimal("12.50"),
            total_amount=Decimal("525.00"),
            gateway_payment_id=None,
        )
        c2 = Customer.objects.create(phone_number="9222222222", name="Rohan")
        s2 = TableSession.objects.create(table=None, customer=c2)
        b2 = Bill.objects.create(
            session=s2,
            invoice_number="DIQ-000002",
            subtotal=Decimal("100.00"),
            cgst_amount=Decimal("2.50"),
            sgst_amount=Decimal("2.50"),
            total_amount=Decimal("105.00"),
            gateway_payment_id=None,
        )
        self.assertIsNone(b2.gateway_payment_id)

    def test_item_combination_ordering_constraint_and_complaint_status(self):
        from accounts.models import Customer
        from complaints.models import Complaint, ComplaintCategory
        from menu.models import Category, MenuItem
        from recommendations.models import ItemCombination
        from tables.models import TableSession

        cat = Category.objects.create(name="Combos")
        m1 = MenuItem.objects.create(category=cat, price=Decimal("100.00"), food_type=MenuItem.FoodType.VEG)
        m2 = MenuItem.objects.create(category=cat, price=Decimal("150.00"), food_type=MenuItem.FoodType.VEG)

        # item_a_id >= item_b_id must fail CheckConstraint
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ItemCombination.objects.create(item_a=m2, item_b=m1, count=1)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                ItemCombination.objects.create(item_a=m1, item_b=m1, count=1)

        combo = ItemCombination.objects.create(item_a=m1, item_b=m2, count=3)
        self.assertEqual(combo.count, 3)

        cust = Customer.objects.create(phone_number="9333333333", name="Neha")
        sess = TableSession.objects.create(table=None, customer=cust)
        cc = ComplaintCategory.objects.create(name="Service", is_service_request=False)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Complaint.objects.create(session=sess, category=cc, status="closed")


class SeedDemoTests(TestCase):
    def test_seed_demo_runs_on_empty_db_and_is_idempotent(self):
        from accounts.models import StaffUser
        from complaints.models import ComplaintCategory
        from menu.models import Category, MenuItem, MenuItemTranslation
        from tables.models import Table

        with tempfile.TemporaryDirectory() as tmp_media:
            with override_settings(MEDIA_ROOT=Path(tmp_media)):
                call_command("seed_demo")
                self.assertEqual(StaffUser.objects.filter(role=StaffUser.Role.ADMIN).count(), 1)
                self.assertEqual(StaffUser.objects.filter(role=StaffUser.Role.WAITER).count(), 1)
                self.assertEqual(StaffUser.objects.filter(role=StaffUser.Role.KITCHEN).count(), 1)
                self.assertTrue(StaffUser.objects.get(role=StaffUser.Role.ADMIN).is_staff)
                self.assertFalse(StaffUser.objects.get(role=StaffUser.Role.WAITER).is_staff)
                self.assertFalse(StaffUser.objects.get(role=StaffUser.Role.KITCHEN).is_staff)
                self.assertEqual(Table.objects.count(), 6)
                self.assertEqual(Category.objects.count(), 4)
                self.assertGreaterEqual(MenuItem.objects.count(), 20)
                for item in MenuItem.objects.all():
                    langs = set(
                        MenuItemTranslation.objects.filter(menu_item=item).values_list("language_code", flat=True)
                    )
                    self.assertTrue({"en", "hi"}.issubset(langs))
                self.assertEqual(ComplaintCategory.objects.count(), 6)
                self.assertEqual(ComplaintCategory.objects.filter(is_service_request=True).count(), 1)
                self.assertTrue((Path(tmp_media) / "qr" / "takeaway.png").exists())
                for tbl in Table.objects.all():
                    self.assertTrue((Path(tmp_media) / "qr" / f"table_{tbl.table_number}.png").exists())

                # Second run must not duplicate rows
                item_count = MenuItem.objects.count()
                call_command("seed_demo")
                self.assertEqual(StaffUser.objects.count(), 3)
                self.assertEqual(Table.objects.count(), 6)
                self.assertEqual(Category.objects.count(), 4)
                self.assertEqual(MenuItem.objects.count(), item_count)
                self.assertEqual(ComplaintCategory.objects.count(), 6)

    def test_django_admin_access_and_no_staff_delete(self):
        from django.contrib import admin as django_admin

        from accounts.models import StaffUser

        admin_user = StaffUser.objects.create_superuser(
            username="adm_check",
            password="StrongPass123!",
            email="adm@dineiq.local",
        )
        waiter_user = StaffUser.objects.create_user(
            username="waiter_check",
            password="StrongPass123!",
            role=StaffUser.Role.WAITER,
            is_staff=False,
        )

        # Waiter cannot access /admin/
        self.client.force_login(waiter_user)
        resp = self.client.get("/admin/")
        self.assertEqual(resp.status_code, 302)

        # Admin can access /admin/ and registered changelists
        self.client.force_login(admin_user)
        for path in ("/admin/", "/admin/accounts/staffuser/", "/admin/menu/menuitem/", "/admin/tables/table/"):
            res = self.client.get(path)
            self.assertEqual(res.status_code, 200, f"Expected 200 for {path}")

        staff_admin = django_admin.site._registry[StaffUser]
        self.assertFalse(staff_admin.has_delete_permission(res.wsgi_request))

