import uuid

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from accounts.models import Customer, StaffUser
from complaints.models import Complaint, ComplaintCategory
from menu.models import Category, MenuItem, MenuItemTranslation
from orders.models import Feedback, Order, OrderItem
from tables.models import Table, TableSession

User = get_user_model()


class Phase8FeedbackComplaintsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.waiter = User.objects.create_user(
            username="waiter_p8",
            password="pass_word_123",
            role=StaffUser.Role.WAITER,
        )
        self.owner = Customer.objects.create(phone_number="9876580001", name="Owner Eight")
        self.member = Customer.objects.create(phone_number="9876580002", name="Member Eight")
        self.stranger = Customer.objects.create(phone_number="9876580003", name="Stranger Eight")
        self.table = Table.objects.create(table_number=31)

        cat = Category.objects.create(name="P8 Starters")
        self.dish = MenuItem.objects.create(category=cat, price="150.00", is_available=True)
        MenuItemTranslation.objects.create(menu_item=self.dish, language_code="en", name="Hara Bhara Kabab")

        self.cat_call = ComplaintCategory.objects.create(name="Call Waiter", is_service_request=True)
        self.cat_food = ComplaintCategory.objects.create(name="Food Quality", is_service_request=False)

    def _login_customer(self, customer: Customer, joined_session=None):
        sess = self.client.session
        sess["customer_id"] = customer.pk
        if joined_session is not None:
            sess["joined_session_id"] = str(joined_session.id)
        else:
            sess.pop("joined_session_id", None)
        sess.save()

    def _create_session(self, table=None, status=TableSession.Status.ACTIVE):
        if table is not None:
            Table.objects.filter(pk=table.pk).update(is_active_session=status in ("active", "bill_requested"))
        return TableSession.objects.create(
            table=table,
            customer=self.owner,
            join_code="3131" if table else "",
            status=status,
            verified_by=self.waiter if table else None,
        )

    def _add_order_item(self, session, placed_by, status=Order.Status.SERVED, is_cancelled=False):
        order = Order.objects.create(
            session=session,
            placed_by=placed_by,
            order_type=Order.OrderType.DINE_IN if session.table_id else Order.OrderType.TAKEAWAY,
            client_request_id=uuid.uuid4(),
            status=status,
        )
        oi = OrderItem.objects.create(
            order=order,
            menu_item=self.dish,
            quantity=1,
            price_at_order=self.dish.price,
            is_cancelled=is_cancelled,
        )
        return order, oi

    def test_br39_feedback_rules_served_only_once_per_item_and_member_scope(self):
        session = self._create_session(table=self.table)
        _, oi_preparing = self._add_order_item(session, self.owner, status=Order.Status.PREPARING)
        _, oi_cancelled = self._add_order_item(session, self.owner, status=Order.Status.SERVED, is_cancelled=True)
        _, oi_owner = self._add_order_item(session, self.owner, status=Order.Status.SERVED)
        _, oi_member = self._add_order_item(session, self.member, status=Order.Status.SERVED)

        # Stranger gets 404 (IDOR)
        self._login_customer(self.stranger)
        r_stranger = self.client.post(
            "/api/feedback/",
            data={"order_item_id": oi_owner.pk, "rating": 5, "comment": "Nice"},
            content_type="application/json",
        )
        self.assertEqual(r_stranger.status_code, 404)

        # Member cannot rate owner's item (404/403), CAN rate own served item
        self._login_customer(self.member, joined_session=session)
        r_mem_other = self.client.post(
            "/api/feedback/",
            data={"order_item_id": oi_owner.pk, "rating": 4},
            content_type="application/json",
        )
        self.assertIn(r_mem_other.status_code, (403, 404))

        r_mem_own = self.client.post(
            "/api/feedback/",
            data={"order_item_id": oi_member.pk, "rating": 5, "comment": "Crispy!"},
            content_type="application/json",
        )
        self.assertEqual(r_mem_own.status_code, 201)

        # Duplicate rating on same OrderItem blocked with 409
        r_dup = self.client.post(
            "/api/feedback/",
            data={"order_item_id": oi_member.pk, "rating": 2},
            content_type="application/json",
        )
        self.assertEqual(r_dup.status_code, 409)

        # Owner cannot rate preparing or cancelled item (409), invalid rating (400), CAN rate member item
        self._login_customer(self.owner)
        self.assertEqual(
            self.client.post(
                "/api/feedback/",
                data={"order_item_id": oi_preparing.pk, "rating": 5},
                content_type="application/json",
            ).status_code,
            409,
        )
        self.assertEqual(
            self.client.post(
                "/api/feedback/",
                data={"order_item_id": oi_cancelled.pk, "rating": 5},
                content_type="application/json",
            ).status_code,
            409,
        )
        self.assertEqual(
            self.client.post(
                "/api/feedback/",
                data={"order_item_id": oi_owner.pk, "rating": 6},
                content_type="application/json",
            ).status_code,
            400,
        )
        r_own_ok = self.client.post(
            "/api/feedback/",
            data={"order_item_id": oi_owner.pk, "rating": 4, "comment": "Good portion"},
            content_type="application/json",
        )
        self.assertEqual(r_own_ok.status_code, 201)
        self.assertEqual(Feedback.objects.count(), 2)

    def test_br40_br41_t16_call_waiter_one_open_and_excluded_from_complaints(self):
        session = self._create_session(table=self.table)
        self._login_customer(self.member, joined_session=session)

        # Call Waiter works with empty description
        cw1 = self.client.post(
            "/api/complaints/",
            data={"category_id": self.cat_call.pk, "description": ""},
            content_type="application/json",
        )
        self.assertEqual(cw1.status_code, 201)

        # Second open Call Waiter in same session blocked (409)
        cw2 = self.client.post(
            "/api/complaints/",
            data={"category_id": self.cat_call.pk, "description": "Still waiting"},
            content_type="application/json",
        )
        self.assertEqual(cw2.status_code, 409)

        # Regular complaint requires description (400 if blank)
        bad_comp = self.client.post(
            "/api/complaints/",
            data={"category_id": self.cat_food.pk, "description": "   "},
            content_type="application/json",
        )
        self.assertEqual(bad_comp.status_code, 400)

        ok_comp = self.client.post(
            "/api/complaints/",
            data={"category_id": self.cat_food.pk, "description": "Too salty"},
            content_type="application/json",
        )
        self.assertEqual(ok_comp.status_code, 201)

        # T-16: complaint analytics helper excludes Call Waiter
        from complaints.services import get_real_complaints_queryset

        self.assertEqual(get_real_complaints_queryset().count(), 1)
        self.assertEqual(Complaint.objects.count(), 2)

        # Live session status includes complaints for customer UI (BR-43)
        st = self.client.get(f"/api/sessions/{session.id}/status/").json()["data"]
        self.assertEqual(len(st["complaints"]), 2)
        self.assertTrue(st["has_open_call_waiter"])

        # Paid dine-in session blocks new complaints (BR-40)
        TableSession.objects.filter(pk=session.pk).update(status=TableSession.Status.PAID)
        closed_comp = self.client.post(
            "/api/complaints/",
            data={"category_id": self.cat_food.pk, "description": "Late note"},
            content_type="application/json",
        )
        self.assertEqual(closed_comp.status_code, 409)

    def test_br40_paid_takeaway_allows_complaint_until_served(self):
        takeaway = self._create_session(table=None, status=TableSession.Status.PAID)
        ord_obj, _ = self._add_order_item(takeaway, self.owner, status=Order.Status.PREPARING)
        self._login_customer(self.owner)

        # Paid takeaway with preparing order CAN raise a complaint
        r_ok = self.client.post(
            "/api/complaints/",
            data={"category_id": self.cat_food.pk, "description": "Taking long"},
            content_type="application/json",
        )
        self.assertEqual(r_ok.status_code, 201)

        # Once all orders are served (picked up), new complaint is blocked
        Order.objects.filter(pk=ord_obj.pk).update(status=Order.Status.SERVED, served_at=timezone.now())
        r_done = self.client.post(
            "/api/complaints/",
            data={"category_id": self.cat_food.pk, "description": "After pickup"},
            content_type="application/json",
        )
        self.assertEqual(r_done.status_code, 409)
