import secrets
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from accounts.models import StaffUser
from complaints.models import ComplaintCategory
from menu.models import Category, MenuItem, MenuItemTag, MenuItemTranslation, Tag
from tables.models import Table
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

        self.stdout.write(self.style.SUCCESS("DineIQ demo seed complete."))
        if created_credentials:
            self.stdout.write("Demo staff credentials (printed once):")
            for username, role, password in created_credentials:
                self.stdout.write(f"  {role}: username={username} password={password}")
        else:
            self.stdout.write("Demo staff accounts already existed; passwords unchanged.")
