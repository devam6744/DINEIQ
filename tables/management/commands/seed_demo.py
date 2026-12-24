import secrets
import uuid
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from accounts.models import Customer, StaffUser
from complaints.models import Complaint, ComplaintCategory
from dashboard.services import refresh_bestsellers
from menu.models import Category, MenuItem, MenuItemTag, MenuItemTranslation, Tag
from orders.models import Bill, Feedback, Order, OrderItem
from recommendations.models import ItemCombination
from tables.models import Table, TableSession
from tables.qr import generate_all_qr_codes

DEMO_STAFF = [
    ("admin", StaffUser.Role.ADMIN, True),
    ("waiter1", StaffUser.Role.WAITER, False),
    ("kitchen1", StaffUser.Role.KITCHEN, False),
]

COMPLAINT_CATEGORIES = [
    ("Food Quality", False),
    ("Service", False),
    ("Billing", False),
    ("Cleanliness", False),
    ("Other", False),
    ("Call Waiter", True),
]

SEED_MENU = {
    "Starters": {
        "tags": ["Crispy", "Spicy", "Tandoor", "Chef Special"],
        "items": [
            (
                "Paneer Tikka",
                "Chargrilled cottage cheese cubes marinated in yogurt and Indian spices.",
                "पनीर टिक्का",
                "दही और भारतीय मसालों में भुना हुआ पनीर।",
                Decimal("220.00"),
                MenuItem.FoodType.VEG,
                ["Tandoor", "Chef Special"],
            ),
            (
                "Veg Crispy",
                "Crunchy fried seasonal vegetables tossed in chilli-garlic glaze.",
                "वेज क्रिस्पी",
                "चिली-गार्लिक सॉस में कुरकुरी तली हुई सब्ज़ियाँ।",
                Decimal("180.00"),
                MenuItem.FoodType.VEG,
                ["Crispy", "Spicy"],
            ),
            (
                "Hara Bhara Kabab",
                "Pan-seared spinach, green pea, and potato patties with mint chutney.",
                "हरा भरा कबाब",
                "पालक, मटर और आलू की टिक्की पुदीना चटनी के साथ।",
                Decimal("170.00"),
                MenuItem.FoodType.VEG,
                ["Crispy"],
            ),
            (
                "Chicken Tikka",
                "Smoky boneless chicken skewers roasted in a clay tandoor.",
                "चिकन टिक्का",
                "तंदूर में भुना हुआ मसालेदार बोनलेस चिकन।",
                Decimal("260.00"),
                MenuItem.FoodType.NON_VEG,
                ["Tandoor", "Spicy"],
            ),
            (
                "Egg Bhurji Toast",
                "Spiced scrambled eggs served over toasted buttered pav slices.",
                "एग भुर्जी टोस्ट",
                "मक्खन वाले पाव के साथ मसालेदार अंडा भुर्जी।",
                Decimal("140.00"),
                MenuItem.FoodType.EGG,
                ["Spicy"],
            ),
        ],
    },
    "Main Course": {
        "tags": ["Creamy", "Spicy", "Homestyle", "Chef Special"],
        "items": [
            (
                "Paneer Butter Masala",
                "Soft paneer simmered in rich tomato-cashew butter gravy.",
                "पनीर बटर मसाला",
                "टमाटर और काजू की मखमली ग्रेवी में पनीर।",
                Decimal("260.00"),
                MenuItem.FoodType.VEG,
                ["Creamy", "Chef Special"],
            ),
            (
                "Dal Tadka",
                "Yellow lentils tempered with cumin, garlic, and ghee.",
                "दाल तड़का",
                "जीरा, लहसुन और देसी घी के तड़के वाली पीली दाल।",
                Decimal("180.00"),
                MenuItem.FoodType.VEG,
                ["Homestyle"],
            ),
            (
                "Veg Kolhapuri",
                "Mixed vegetables cooked in bold roasted-coconut Kolhapuri masala.",
                "वेज कोल्हापुरी",
                "तीखे कोल्हापुरी मसाले में बनी मिक्स सब्ज़ी।",
                Decimal("210.00"),
                MenuItem.FoodType.VEG,
                ["Spicy"],
            ),
            (
                "Butter Chicken",
                "Tandoori chicken simmered in velvety spiced makhani gravy.",
                "बटर चिकन",
                "मखमली टमाटर-मक्खन ग्रेवी में तंदूरी चिकन।",
                Decimal("320.00"),
                MenuItem.FoodType.NON_VEG,
                ["Creamy", "Chef Special"],
            ),
            (
                "Egg Curry",
                "Boiled eggs in slow-cooked onion-tomato masala gravy.",
                "एग करी",
                "प्याज़-टमाटर की मसालेदार ग्रेवी में उबले अंडे।",
                Decimal("200.00"),
                MenuItem.FoodType.EGG,
                ["Homestyle", "Spicy"],
            ),
            (
                "Kadai Paneer",
                "Paneer and bell peppers tossed with crushed coriander and chilli.",
                "कड़ाई पनीर",
                "शिमला मिर्च और साबुत मसालों के साथ कड़ाई पनीर।",
                Decimal("250.00"),
                MenuItem.FoodType.VEG,
                ["Spicy"],
            ),
        ],
    },
    "Breads & Rice": {
        "tags": ["Tandoor", "Fragrant", "Classic"],
        "items": [
            (
                "Butter Naan",
                "Soft leavened tandoori flatbread brushed with melted butter.",
                "बटर नान",
                "मक्खन लगा हुआ नरम तंदूरी नान।",
                Decimal("60.00"),
                MenuItem.FoodType.VEG,
                ["Tandoor", "Classic"],
            ),
            (
                "Garlic Naan",
                "Tandoori naan topped with roasted garlic and fresh coriander.",
                "गार्लिक नान",
                "भुने लहसुन और हरे धनिये वाला तंदूरी नान।",
                Decimal("75.00"),
                MenuItem.FoodType.VEG,
                ["Tandoor"],
            ),
            (
                "Tandoori Roti",
                "Whole-wheat flatbread baked crisp in a clay oven.",
                "तंदूरी रोटी",
                "मिट्टी के तंदूर में सिकी गेहूँ की रोटी।",
                Decimal("35.00"),
                MenuItem.FoodType.VEG,
                ["Tandoor", "Classic"],
            ),
            (
                "Jeera Rice",
                "Steamed basmati rice tempered with roasted cumin seeds.",
                "जीरा राइस",
                "भुने जीरे के तड़के वाला बासमती चावल।",
                Decimal("140.00"),
                MenuItem.FoodType.VEG,
                ["Fragrant", "Classic"],
            ),
            (
                "Veg Dum Biryani",
                "Aromatic basmati rice layered with spiced vegetables and saffron.",
                "वेज दम बिरयानी",
                "मसालेदार सब्ज़ियों और केसर के साथ दम बिरयानी।",
                Decimal("240.00"),
                MenuItem.FoodType.VEG,
                ["Fragrant"],
            ),
        ],
    },
    "Beverages & Desserts": {
        "tags": ["Chilled", "Warm", "Classic"],
        "items": [
            (
                "Fresh Lime Soda",
                "Sparkling sweet-and-salted lemon refresher served chilled.",
                "फ्रेश लाइम सोडा",
                "ठंडा मीठा-नमकीन नींबू सोडा।",
                Decimal("90.00"),
                MenuItem.FoodType.VEG,
                ["Chilled", "Classic"],
            ),
            (
                "Mango Lassi",
                "Thick churned yogurt smoothie blended with ripe Alphonso mango.",
                "मैंगो लस्सी",
                "ताज़े आम और दही से बनी गाढ़ी लस्सी।",
                Decimal("120.00"),
                MenuItem.FoodType.VEG,
                ["Chilled"],
            ),
            (
                "Masala Chai",
                "Freshly brewed Assam tea infused with ginger and cardamom.",
                "मसाला चाय",
                "अदरक और इलायची वाली गरमा-गरम मसाला चाय।",
                Decimal("50.00"),
                MenuItem.FoodType.VEG,
                ["Warm", "Classic"],
            ),
            (
                "Gulab Jamun",
                "Warm khoya dumplings soaked in cardamom rose syrup (2 pcs).",
                "गुलाब जामुन",
                "इलायची और गुलाब जल की चाशनी में डूबे गरम गुलाब जामुन (2 पीस)।",
                Decimal("110.00"),
                MenuItem.FoodType.VEG,
                ["Warm", "Classic"],
            ),
        ],
    },
}


class Command(BaseCommand):
    help = "Seed DineIQ demo staff, tables, QR PNGs, multi-language menu, tags, and complaint categories."

    @transaction.atomic
    def handle(self, *args, **options):
        created_credentials = []
        for username, role, is_superuser in DEMO_STAFF:
            user = StaffUser.objects.filter(username=username).first()
            if user is None:
                password = secrets.token_urlsafe(10)
                if is_superuser:
                    StaffUser.objects.create_superuser(
                        username=username,
                        email=f"{username}@dineiq.local",
                        password=password,
                        role=role,
                    )
                else:
                    StaffUser.objects.create_user(
                        username=username,
                        email=f"{username}@dineiq.local",
                        password=password,
                        role=role,
                        is_staff=False,
                    )
                created_credentials.append((username, role, password))

        tables = []
        for number in range(1, 7):
            table, _ = Table.objects.get_or_create(table_number=number)
            tables.append(table)
        generate_all_qr_codes(tables)

        for cat_name, cat_data in SEED_MENU.items():
            category, _ = Category.objects.get_or_create(name=cat_name)
            tag_map = {}
            for tag_name in cat_data["tags"]:
                tag, _ = Tag.objects.get_or_create(name=tag_name, section=category)
                tag_map[tag_name] = tag

            for en_name, en_desc, hi_name, hi_desc, price, food_type, item_tags in cat_data["items"]:
                existing_trans = MenuItemTranslation.objects.filter(
                    language_code="en",
                    name=en_name,
                    menu_item__category=category,
                ).select_related("menu_item").first()
                if existing_trans:
                    menu_item = existing_trans.menu_item
                else:
                    menu_item = MenuItem.objects.create(
                        category=category,
                        price=price,
                        is_available=True,
                        food_type=food_type,
                    )
                MenuItemTranslation.objects.get_or_create(
                    menu_item=menu_item,
                    language_code="en",
                    defaults={"name": en_name, "description": en_desc},
                )
                MenuItemTranslation.objects.get_or_create(
                    menu_item=menu_item,
                    language_code="hi",
                    defaults={"name": hi_name, "description": hi_desc},
                )
                for tag_name in item_tags:
                    MenuItemTag.objects.get_or_create(menu_item=menu_item, tag=tag_map[tag_name])

        for name, is_service_request in COMPLAINT_CATEGORIES:
            ComplaintCategory.objects.get_or_create(
                name=name,
                defaults={"is_service_request": is_service_request},
            )

        seeded_analytics = _seed_demo_analytics()

        self.stdout.write(self.style.SUCCESS("DineIQ demo seed complete."))
        if created_credentials:
            self.stdout.write("Demo staff credentials (printed once):")
            for username, role, password in created_credentials:
                self.stdout.write(f"  {role}: username={username} password={password}")
        else:
            self.stdout.write("Demo staff accounts already existed; passwords unchanged.")
        if seeded_analytics:
            self.stdout.write("Seeded historical paid orders, bills, feedback, complaints, and bestseller tags.")
        else:
            self.stdout.write("Historical demo analytics already present; kept existing records intact.")


def _seed_demo_analytics() -> bool:
    """Populate idempotent historical paid orders/bills/ratings/complaints while leaving tables free."""
    if Bill.objects.filter(invoice_number__startswith="DIQ-SEED-").exists():
        return False

    waiter = StaffUser.objects.filter(role=StaffUser.Role.WAITER).order_by("id").first()
    kitchen = StaffUser.objects.filter(role=StaffUser.Role.KITCHEN).order_by("id").first()
    admin = StaffUser.objects.filter(role=StaffUser.Role.ADMIN).order_by("id").first()
    tables_by_num = {t.table_number: t for t in Table.objects.all()}

    items_by_name: dict[str, MenuItem] = {}
    for tr in MenuItemTranslation.objects.filter(language_code="en").select_related("menu_item"):
        items_by_name[tr.name] = tr.menu_item

    def _get_item(name: str) -> MenuItem | None:
        return items_by_name.get(name)

    customers_spec = [
        ("9810000101", "Aarav Sharma", 35),
        ("9810000102", "Priya Verma", 50),
        ("9810000103", "Rohan Kulkarni", 20),
        ("9810000104", "Neha Patel", 40),
    ]
    customers = []
    for phone, cname, pts in customers_spec:
        cust, _ = Customer.objects.get_or_create(
            phone_number=phone,
            defaults={"name": cname, "loyalty_points": pts},
        )
        customers.append(cust)

    now = timezone.now()
    # Keep today's entries safely inside today's local date bounds (min 5 min ago).
    local_now = timezone.localtime(now)
    today_early = now - timedelta(hours=min(local_now.hour, 3), minutes=min(local_now.minute, 25) + 5)
    today_recent = now - timedelta(minutes=min(local_now.minute + local_now.hour * 60, 15))

    sessions_plan = [
        {
            "invoice": "DIQ-SEED-001",
            "when": now - timedelta(days=4, hours=2),
            "table_num": 1,
            "customer": customers[0],
            "method": Bill.PaymentMethod.CASH,
            "attention": False,
            "note": "",
            "items": [("Paneer Tikka", 2, False), ("Butter Naan", 2, False), ("Fresh Lime Soda", 1, False)],
            "rating": (5, "Smoky paneer tikka and crisp naan!"),
        },
        {
            "invoice": "DIQ-SEED-002",
            "when": now - timedelta(days=3, hours=3),
            "table_num": 2,
            "customer": customers[1],
            "method": Bill.PaymentMethod.ONLINE,
            "attention": False,
            "note": "",
            "items": [("Butter Chicken", 1, False), ("Garlic Naan", 2, False), ("Mango Lassi", 1, False), ("Gulab Jamun", 1, False)],
            "rating": (5, "Best butter chicken in town."),
        },
        {
            "invoice": "DIQ-SEED-003",
            "when": now - timedelta(days=2, hours=1),
            "table_num": None,
            "customer": customers[2],
            "method": Bill.PaymentMethod.ONLINE,
            "attention": False,
            "note": "",
            "items": [("Veg Dum Biryani", 2, False), ("Paneer Butter Masala", 2, False), ("Tandoori Roti", 2, False)],
            "rating": (4, "Warm packaging for takeaway."),
        },
        {
            "invoice": "DIQ-SEED-004",
            "when": now - timedelta(days=1, hours=4),
            "table_num": 3,
            "customer": customers[3],
            "method": Bill.PaymentMethod.CASH,
            "attention": False,
            "note": "",
            "items": [("Chicken Tikka", 2, False), ("Dal Tadka", 1, False), ("Butter Naan", 3, False), ("Masala Chai", 2, False)],
            "rating": (5, "Great service and freshly brewed chai."),
        },
        {
            "invoice": "DIQ-SEED-005",
            "when": now - timedelta(days=1, hours=1),
            "table_num": 4,
            "customer": customers[0],
            "method": Bill.PaymentMethod.ONLINE,
            "attention": True,
            "note": "Seeded gateway timeout reconciled after verification.",
            "items": [("Kadai Paneer", 1, False), ("Jeera Rice", 2, False), ("Fresh Lime Soda", 2, False)],
            "rating": (4, "Good spice balance."),
        },
        {
            "invoice": "DIQ-SEED-006",
            "when": today_early,
            "table_num": 5,
            "customer": customers[1],
            "method": Bill.PaymentMethod.CASH,
            "attention": False,
            "note": "",
            "items": [
                ("Paneer Butter Masala", 2, False),
                ("Butter Naan", 2, False),
                ("Veg Crispy", 1, False),
                ("Mango Lassi", 2, False),
                ("Egg Bhurji Toast", 1, True),
            ],
            "rating": (5, "Quick lunch prep and helpful waiter."),
        },
        {
            "invoice": "DIQ-SEED-007",
            "when": today_recent,
            "table_num": None,
            "customer": customers[2],
            "method": Bill.PaymentMethod.ONLINE,
            "attention": False,
            "note": "",
            "items": [("Butter Chicken", 1, False), ("Garlic Naan", 2, False), ("Hara Bhara Kabab", 1, False), ("Gulab Jamun", 1, False)],
            "rating": (5, "Seamless QR takeaway pickup."),
        },
    ]

    seeded_sessions = []
    for entry in sessions_plan:
        table_obj = tables_by_num.get(entry["table_num"]) if entry["table_num"] else None
        sess = TableSession.objects.create(
            table=table_obj,
            customer=entry["customer"],
            status=TableSession.Status.PAID,
            verified_by=waiter if table_obj else None,
            ended_at=entry["when"],
        )
        TableSession.objects.filter(pk=sess.pk).update(started_at=entry["when"] - timedelta(minutes=35))

        ord_type = Order.OrderType.DINE_IN if table_obj else Order.OrderType.TAKEAWAY
        order = Order.objects.create(
            session=sess,
            placed_by=entry["customer"],
            order_type=ord_type,
            client_request_id=uuid.uuid4(),
            status=Order.Status.SERVED,
            accepted_by=kitchen,
            served_by=waiter,
            accepted_at=entry["when"] - timedelta(minutes=28),
            ready_at=entry["when"] - timedelta(minutes=12),
            served_at=entry["when"] - timedelta(minutes=8),
        )
        Order.objects.filter(pk=order.pk).update(created_at=entry["when"] - timedelta(minutes=30))

        subtotal = Decimal("0.00")
        active_item_ids: list[int] = []
        first_active_oi = None
        for dish_name, qty, cancelled in entry["items"]:
            mi = _get_item(dish_name)
            if mi is None:
                continue
            oi = OrderItem.objects.create(
                order=order,
                menu_item=mi,
                quantity=qty,
                price_at_order=mi.price,
                is_cancelled=cancelled,
                cancel_reason="Guest changed preference" if cancelled else "",
            )
            if not cancelled:
                subtotal += mi.price * qty
                active_item_ids.append(mi.pk)
                if first_active_oi is None:
                    first_active_oi = oi

        cgst = (subtotal * Decimal("0.025")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        sgst = (subtotal * Decimal("0.025")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        total = subtotal + cgst + sgst
        earned = int(total // Decimal("100"))

        bill = Bill.objects.create(
            session=sess,
            invoice_number=entry["invoice"],
            subtotal=subtotal,
            cgst_amount=cgst,
            sgst_amount=sgst,
            discount_amount=Decimal("0.00"),
            total_amount=total,
            points_redeemed=0,
            points_earned=earned,
            payment_method=entry["method"],
            payment_status=Bill.PaymentStatus.PAID,
            marked_paid_by=waiter if entry["method"] == Bill.PaymentMethod.CASH else None,
            gateway_order_id=f"order_seed_{entry['invoice']}" if entry["method"] == Bill.PaymentMethod.ONLINE else "",
            gateway_payment_id=f"pay_seed_{entry['invoice']}" if entry["method"] == Bill.PaymentMethod.ONLINE else None,
            needs_attention=entry["attention"],
            attention_note=entry["note"],
            paid_at=entry["when"],
        )
        Bill.objects.filter(pk=bill.pk).update(generated_at=entry["when"] - timedelta(minutes=2))

        if first_active_oi is not None:
            rating_val, comment_val = entry["rating"]
            Feedback.objects.create(
                session=sess,
                order_item=first_active_oi,
                rating=rating_val,
                comment=comment_val,
            )

        unique_ids = sorted(set(active_item_ids))
        for i, id_a in enumerate(unique_ids):
            for id_b in unique_ids[i + 1 :]:
                combo, created = ItemCombination.objects.get_or_create(
                    item_a_id=id_a,
                    item_b_id=id_b,
                    defaults={"count": 1},
                )
                if not created:
                    ItemCombination.objects.filter(pk=combo.pk).update(count=F("count") + 1)

        seeded_sessions.append((sess, entry["when"]))

    cat_service = ComplaintCategory.objects.filter(name="Service").first()
    cat_food = ComplaintCategory.objects.filter(name="Food Quality").first()
    cat_waiter = ComplaintCategory.objects.filter(name="Call Waiter", is_service_request=True).first()

    if cat_service and len(seeded_sessions) >= 6:
        c_open = Complaint.objects.create(
            session=seeded_sessions[5][0],
            category=cat_service,
            description="Requested extra tissue napkins and chutney at Table 5.",
            status=Complaint.Status.OPEN,
        )
        Complaint.objects.filter(pk=c_open.pk).update(raised_at=today_early)

    if cat_food and len(seeded_sessions) >= 4:
        c_res = Complaint.objects.create(
            session=seeded_sessions[3][0],
            category=cat_food,
            description="Paneer portion felt slightly mild on spice.",
            status=Complaint.Status.RESOLVED,
            acknowledged_by=waiter,
            acknowledged_at=seeded_sessions[3][1] - timedelta(minutes=20),
            resolved_by=admin,
            resolved_at=seeded_sessions[3][1] - timedelta(minutes=15),
            resolution_note="Served fresh mint-chilli chutney with compliments.",
        )
        Complaint.objects.filter(pk=c_res.pk).update(raised_at=seeded_sessions[3][1] - timedelta(minutes=25))

    if cat_waiter and len(seeded_sessions) >= 2:
        c_call = Complaint.objects.create(
            session=seeded_sessions[1][0],
            category=cat_waiter,
            description="Call Waiter · Table 2",
            status=Complaint.Status.RESOLVED,
            acknowledged_by=waiter,
            acknowledged_at=seeded_sessions[1][1] - timedelta(minutes=18),
            resolved_by=waiter,
            resolved_at=seeded_sessions[1][1] - timedelta(minutes=16),
            resolution_note="Water refilled.",
        )
        Complaint.objects.filter(pk=c_call.pk).update(raised_at=seeded_sessions[1][1] - timedelta(minutes=20))

    refresh_bestsellers(days=30)
    return True
