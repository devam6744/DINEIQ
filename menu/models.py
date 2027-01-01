from django.core.exceptions import ValidationError
from django.db import models

MAX_IMAGE_BYTES = 2 * 1024 * 1024


def validate_image_size_2mb(image) -> None:
    if image and image.size > MAX_IMAGE_BYTES:
        raise ValidationError("Menu item image must be 2 MB or smaller.")


class Category(models.Model):
    """Top-level menu section with optional Hindi label."""

    name = models.CharField(max_length=80, unique=True)
    name_hi = models.CharField(max_length=80, blank=True, default="")

    class Meta:
        verbose_name_plural = "categories"
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class MenuItem(models.Model):
    """Orderable dish priced in INR with food type and availability flag."""

    class FoodType(models.TextChoices):
        VEG = "veg", "Veg"
        NON_VEG = "non_veg", "Non-Veg"
        EGG = "egg", "Egg"

    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name="items")
    price = models.DecimalField(max_digits=8, decimal_places=2)
    is_available = models.BooleanField(default=True)
    image = models.ImageField(
        upload_to="menu_items/",
        null=True,
        blank=True,
        validators=[validate_image_size_2mb],
    )
    food_type = models.CharField(max_length=10, choices=FoodType.choices, default=FoodType.VEG)

    class Meta:
        ordering = ["category__name", "id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(price__gt=0),
                name="chk_menuitem_price_gt_0",
            ),
            models.CheckConstraint(
                condition=models.Q(food_type__in=["veg", "non_veg", "egg"]),
                name="chk_menuitem_food_type",
            ),
        ]

    def get_translation(self, language_code: str = "en"):
        """Return translation for requested language, falling back to English."""
        translations = {t.language_code: t for t in self.translations.all()}
        return translations.get(language_code) or translations.get("en")

    def __str__(self) -> str:
        en_trans = self.translations.filter(language_code="en").first()
        name = en_trans.name if en_trans else f"Item #{self.pk}"
        return f"{name} (₹{self.price})"


class MenuItemTranslation(models.Model):
    """Localised name and description for a MenuItem ('en' is mandatory fallback)."""

    menu_item = models.ForeignKey(MenuItem, on_delete=models.CASCADE, related_name="translations")
    language_code = models.CharField(max_length=10)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["language_code"]
        constraints = [
            models.UniqueConstraint(
                fields=["menu_item", "language_code"],
                name="uniq_menuitem_language",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.name} [{self.language_code}]"


class Tag(models.Model):
    """Category-scoped tag (e.g. Spicy, Bestseller) attached to MenuItems."""

    name = models.CharField(max_length=60)
    section = models.ForeignKey(Category, on_delete=models.CASCADE, related_name="tags")

    class Meta:
        ordering = ["section__name", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["name", "section"],
                name="uniq_tag_name_section",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.section.name})"


class MenuItemTag(models.Model):
    """Join table linking a MenuItem to a Tag in the same Category."""

    menu_item = models.ForeignKey(MenuItem, on_delete=models.CASCADE, related_name="item_tags")
    tag = models.ForeignKey(Tag, on_delete=models.CASCADE, related_name="tagged_items")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["menu_item", "tag"],
                name="uniq_menuitem_tag",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        if self.menu_item_id and self.tag_id and self.tag.section_id != self.menu_item.category_id:
            raise ValidationError("Tag section must match the menu item's category.")

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.menu_item_id} -> {self.tag.name}"


class MenuAddOn(models.Model):
    """Optional paid add-on/extra for a MenuItem (e.g. Extra Cheese, Butter Naan)."""

    menu_item = models.ForeignKey(MenuItem, on_delete=models.CASCADE, related_name="addons")
    name = models.CharField(max_length=80)
    name_hi = models.CharField(max_length=80, blank=True, default="")
    price = models.DecimalField(max_digits=8, decimal_places=2)
    is_available = models.BooleanField(default=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(price__gte=0),
                name="chk_menuaddon_price_gte_0",
            ),
            models.UniqueConstraint(
                fields=["menu_item", "name"],
                name="uniq_menu_addon_item_name",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.name} (+₹{self.price})"
