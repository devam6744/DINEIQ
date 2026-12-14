from django.contrib import admin

from menu.models import Category, MenuItem, MenuItemTag, MenuItemTranslation, Tag


class MenuItemTranslationInline(admin.TabularInline):
    model = MenuItemTranslation
    extra = 1


class MenuItemTagInline(admin.TabularInline):
    model = MenuItemTag
    extra = 1


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name",)
    search_fields = ("name",)


@admin.register(MenuItem)
class MenuItemAdmin(admin.ModelAdmin):
    list_display = ("__str__", "category", "food_type", "price", "is_available")
    list_filter = ("category", "food_type", "is_available")
    search_fields = ("translations__name", "translations__description")
    inlines = [MenuItemTranslationInline, MenuItemTagInline]


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    list_display = ("name", "section")
    list_filter = ("section",)
    search_fields = ("name", "section__name")
