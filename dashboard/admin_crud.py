from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from accounts.models import Customer, StaffUser
from complaints.models import ComplaintCategory
from menu.models import Category, MenuAddOn, MenuItem, MenuItemTag, MenuItemTranslation, Tag, validate_image_size_2mb
from orders.models import Feedback, Order
from tables.models import Table
from tables.qr import generate_table_qr


class AdminCrudError(Exception):
    """Domain error raised by custom Admin CRUD workflows."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _parse_positive_price(raw_price: str) -> Decimal:
    try:
        amount = Decimal(str(raw_price or "").strip()).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        raise AdminCrudError("INVALID_PRICE", "Enter a valid INR price (e.g. 220.00).", status=400)
    if amount <= Decimal("0.00"):
        raise AdminCrudError("INVALID_PRICE", "Price must be greater than ₹0.00.", status=400)
    if amount > Decimal("99999.99"):
        raise AdminCrudError("INVALID_PRICE", "Price cannot exceed ₹99,999.99.", status=400)
    return amount


def _validate_item_tags(category: Category, raw_tag_ids: list[str] | None) -> list[Tag]:
    if not raw_tag_ids:
        return []
    clean_ids: list[int] = []
    for raw in raw_tag_ids:
        raw_str = str(raw).strip()
        if not raw_str:
            continue
        if not raw_str.isdigit():
            raise AdminCrudError("INVALID_TAG", "Invalid tag selection.", status=400)
        clean_ids.append(int(raw_str))
    if not clean_ids:
        return []
    tags = list(Tag.objects.filter(pk__in=clean_ids))
    if len(tags) != len(set(clean_ids)):
        raise AdminCrudError("INVALID_TAG", "One or more selected tags no longer exist.", status=400)
    for tag in tags:
        if tag.section_id != category.pk:
            raise AdminCrudError(
                "TAG_CATEGORY_MISMATCH",
                f"Tag '{tag.name}' belongs to {tag.section.name}, not {category.name}.",
                status=400,
            )
    return tags


def create_category(name: str) -> Category:
    clean_name = (name or "").strip()
    if not clean_name:
        raise AdminCrudError("NAME_REQUIRED", "Category name is required.", status=400)
    if len(clean_name) > 80:
        raise AdminCrudError("NAME_TOO_LONG", "Category name must be 80 characters or fewer.", status=400)
    if Category.objects.filter(name__iexact=clean_name).exists():
        raise AdminCrudError("DUPLICATE_CATEGORY", f"Category '{clean_name}' already exists.", status=400)
    return Category.objects.create(name=clean_name)


def create_tag(category_id: str | int, name: str) -> Tag:
    clean_name = (name or "").strip()
    if not clean_name:
        raise AdminCrudError("NAME_REQUIRED", "Tag name is required.", status=400)
    if not str(category_id).strip().isdigit():
        raise AdminCrudError("CATEGORY_REQUIRED", "Choose a valid category for the tag.", status=400)
    category = Category.objects.filter(pk=int(category_id)).first()
    if category is None:
        raise AdminCrudError("NOT_FOUND", "Category not found.", status=404)
    if Tag.objects.filter(section=category, name__iexact=clean_name).exists():
        raise AdminCrudError("DUPLICATE_TAG", f"Tag '{clean_name}' already exists in {category.name}.", status=400)
    return Tag.objects.create(name=clean_name, section=category)


def _validate_menu_payload(data: dict, files: dict | None = None):
    raw_cat = str(data.get("category_id") or "").strip()
    if not raw_cat.isdigit():
        raise AdminCrudError("CATEGORY_REQUIRED", "Choose a menu category.", status=400)
    category = Category.objects.filter(pk=int(raw_cat)).first()
    if category is None:
        raise AdminCrudError("NOT_FOUND", "Selected category not found.", status=404)

    price = _parse_positive_price(data.get("price"))
    food_type = (data.get("food_type") or MenuItem.FoodType.VEG).strip()
    valid_food_types = {choice[0] for choice in MenuItem.FoodType.choices}
    if food_type not in valid_food_types:
        raise AdminCrudError("INVALID_FOOD_TYPE", "Choose Veg, Non-Veg, or Egg.", status=400)

    en_name = (data.get("en_name") or "").strip()
    en_desc = (data.get("en_description") or "").strip()
    hi_name = (data.get("hi_name") or "").strip()
    hi_desc = (data.get("hi_description") or "").strip()
    if not en_name:
        raise AdminCrudError("EN_NAME_REQUIRED", "English dish name is required.", status=400)

    image = files.get("image") if files else None
    if image:
        try:
            validate_image_size_2mb(image)
        except ValidationError as exc:
            raise AdminCrudError("IMAGE_TOO_LARGE", exc.messages[0], status=400) from exc

    is_available = bool(data.get("is_available"))
    tags = _validate_item_tags(category, data.get("tag_ids"))
    return category, price, food_type, is_available, en_name, en_desc, hi_name, hi_desc, image, tags


def _sync_translations_and_tags(
    item: MenuItem,
    en_name: str,
    en_desc: str,
    hi_name: str,
    hi_desc: str,
    tags: list[Tag],
) -> None:
    MenuItemTranslation.objects.update_or_create(
        menu_item=item,
        language_code="en",
        defaults={"name": en_name[:120], "description": en_desc},
    )
    if hi_name or hi_desc:
        MenuItemTranslation.objects.update_or_create(
            menu_item=item,
            language_code="hi",
            defaults={"name": (hi_name or en_name)[:120], "description": hi_desc},
        )
    else:
        MenuItemTranslation.objects.filter(menu_item=item, language_code="hi").delete()

    MenuItemTag.objects.filter(menu_item=item).delete()
    for tag in tags:
        MenuItemTag.objects.create(menu_item=item, tag=tag)


def create_menu_item(data: dict, files: dict | None = None) -> MenuItem:
    category, price, food_type, is_available, en_name, en_desc, hi_name, hi_desc, image, tags = _validate_menu_payload(
        data, files
    )
    with transaction.atomic():
        item = MenuItem.objects.create(
            category=category,
            price=price,
            is_available=is_available,
            food_type=food_type,
            image=image,
        )
        _sync_translations_and_tags(item, en_name, en_desc, hi_name, hi_desc, tags)
        return item


def update_menu_item(item_id: int, data: dict, files: dict | None = None) -> MenuItem:
    item = MenuItem.objects.filter(pk=item_id).first()
    if item is None:
        raise AdminCrudError("NOT_FOUND", "Menu item not found.", status=404)
    category, price, food_type, is_available, en_name, en_desc, hi_name, hi_desc, image, tags = _validate_menu_payload(
        data, files
    )
    with transaction.atomic():
        item.category = category
        item.price = price
        item.food_type = food_type
        item.is_available = is_available
        if image:
            item.image = image
        elif data.get("clear_image"):
            item.image = None
        item.save()
        _sync_translations_and_tags(item, en_name, en_desc, hi_name, hi_desc, tags)
        return item


def toggle_menu_item_availability(item_id: int) -> MenuItem:
    with transaction.atomic():
        item = MenuItem.objects.filter(pk=item_id).first()
        if item is None:
            raise AdminCrudError("NOT_FOUND", "Menu item not found.", status=404)
        next_state = not item.is_available
        MenuItem.objects.filter(pk=item.pk).update(is_available=next_state)
        item.refresh_from_db()
        return item


def create_table_with_qr(raw_number: str) -> Table:
    clean = str(raw_number or "").strip()
    if not clean.isdigit() or int(clean) <= 0:
        raise AdminCrudError("INVALID_TABLE_NUMBER", "Enter a positive whole table number (e.g. 7).", status=400)
    num = int(clean)
    if Table.objects.filter(table_number=num).exists():
        raise AdminCrudError("DUPLICATE_TABLE", f"Table {num} already exists.", status=400)
    with transaction.atomic():
        try:
            table = Table.objects.create(table_number=num)
        except IntegrityError as exc:
            raise AdminCrudError("DUPLICATE_TABLE", f"Table {num} already exists.", status=400) from exc
    generate_table_qr(table)
    return table


def create_staff_account(username: str, email: str, role: str, password: str) -> StaffUser:
    clean_user = (username or "").strip()
    clean_email = (email or "").strip()
    clean_role = (role or "").strip()
    raw_password = password or ""

    if not clean_user:
        raise AdminCrudError("USERNAME_REQUIRED", "Username is required.", status=400)
    if len(clean_user) > 150 or " " in clean_user:
        raise AdminCrudError("INVALID_USERNAME", "Username cannot contain spaces.", status=400)
    valid_roles = {choice[0] for choice in StaffUser.Role.choices}
    if clean_role not in valid_roles:
        raise AdminCrudError("INVALID_ROLE", "Choose Admin, Waiter, or Kitchen role.", status=400)
    if len(raw_password) < 6:
        raise AdminCrudError("WEAK_PASSWORD", "Password must be at least 6 characters.", status=400)
    if StaffUser.objects.filter(username__iexact=clean_user).exists():
        raise AdminCrudError("DUPLICATE_USERNAME", f"Staff username '{clean_user}' already exists.", status=400)

    is_admin_role = clean_role == StaffUser.Role.ADMIN
    with transaction.atomic():
        return StaffUser.objects.create_user(
            username=clean_user,
            email=clean_email or f"{clean_user}@dineiq.local",
            password=raw_password,
            role=clean_role,
            is_staff=is_admin_role,
            is_superuser=is_admin_role,
        )


def toggle_staff_active(staff_id: int, actor: StaffUser) -> StaffUser:
    with transaction.atomic():
        target = StaffUser.objects.filter(pk=staff_id).first()
        if target is None:
            raise AdminCrudError("NOT_FOUND", "Staff member not found.", status=404)
        if target.pk == actor.pk:
            raise AdminCrudError(
                "CANNOT_DEACTIVATE_SELF",
                "You cannot deactivate your own active Admin account.",
                status=400,
            )
        next_active = not target.is_active
        StaffUser.objects.filter(pk=target.pk).update(is_active=next_active)
        target.refresh_from_db()
        return target


def reset_staff_password(staff_id: int, new_password: str) -> StaffUser:
    raw_password = new_password or ""
    if len(raw_password) < 6:
        raise AdminCrudError("WEAK_PASSWORD", "New password must be at least 6 characters.", status=400)
    with transaction.atomic():
        target = StaffUser.objects.filter(pk=staff_id).first()
        if target is None:
            raise AdminCrudError("NOT_FOUND", "Staff member not found.", status=404)
        target.set_password(raw_password)
        target.save(update_fields=["password"])
        return target


def create_complaint_category(name: str) -> ComplaintCategory:
    clean_name = (name or "").strip()
    if not clean_name:
        raise AdminCrudError("NAME_REQUIRED", "Complaint category name is required.", status=400)
    if len(clean_name) > 80:
        raise AdminCrudError("NAME_TOO_LONG", "Complaint category name must be 80 characters or fewer.", status=400)
    if ComplaintCategory.objects.filter(name__iexact=clean_name).exists():
        raise AdminCrudError(
            "DUPLICATE_CATEGORY",
            f"Complaint category '{clean_name}' already exists.",
            status=400,
        )
    return ComplaintCategory.objects.create(name=clean_name, is_service_request=False)


def create_menu_addon(menu_item_id: int, name: str, name_hi: str, raw_price: str) -> MenuAddOn:
    item = MenuItem.objects.filter(pk=menu_item_id).first()
    if item is None:
        raise AdminCrudError("NOT_FOUND", "Menu item not found.", status=404)
    clean_name = (name or "").strip()[:80]
    if not clean_name:
        raise AdminCrudError("INVALID_NAME", "Add-on name is required.", status=400)
    try:
        price = Decimal(str(raw_price or "0").strip()).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        raise AdminCrudError("INVALID_PRICE", "Enter a valid add-on price (e.g. 40.00).", status=400)
    if price < Decimal("0.00") or price > Decimal("9999.99"):
        raise AdminCrudError("INVALID_PRICE", "Add-on price must be between ₹0 and ₹9999.99.", status=400)
    try:
        return MenuAddOn.objects.create(
            menu_item=item,
            name=clean_name,
            name_hi=(name_hi or "").strip()[:80],
            price=price,
            is_available=True,
        )
    except IntegrityError:
        raise AdminCrudError("DUPLICATE_ADDON", f"Add-on '{clean_name}' already exists for this dish.", status=409)


def delete_menu_addon(addon_id: int) -> None:
    deleted, _ = MenuAddOn.objects.filter(pk=addon_id).delete()
    if not deleted:
        raise AdminCrudError("NOT_FOUND", "Add-on not found.", status=404)


def admin_adjust_customer_points(customer_id: int, delta_raw: str) -> Customer:
    cust = Customer.objects.filter(pk=customer_id).first()
    if cust is None:
        raise AdminCrudError("NOT_FOUND", "Customer not found.", status=404)
    try:
        delta = int(str(delta_raw or "0").strip())
    except ValueError:
        raise AdminCrudError("INVALID_POINTS", "Enter a valid integer point adjustment.", status=400)
    new_points = max(0, cust.loyalty_points + delta)
    Customer.objects.filter(pk=cust.pk).update(loyalty_points=new_points)
    cust.refresh_from_db()
    return cust


def admin_cancel_order(order_id: int, reason: str = "") -> Order:
    clean_reason = (reason or "Cancelled by Admin").strip()[:255]
    changed = Order.objects.filter(pk=order_id).exclude(
        status__in=[Order.Status.SERVED, Order.Status.CANCELLED]
    ).update(
        status=Order.Status.CANCELLED,
        cancelled_by=Order.CancelledBy.STAFF,
        cancel_reason=clean_reason,
    )
    if not changed:
        raise AdminCrudError("STATE_CONFLICT", "Order is already served or cancelled.", status=409)
    return Order.objects.get(pk=order_id)


def admin_delete_feedback(feedback_id: int) -> None:
    deleted, _ = Feedback.objects.filter(pk=feedback_id).delete()
    if not deleted:
        raise AdminCrudError("NOT_FOUND", "Review not found.", status=404)
