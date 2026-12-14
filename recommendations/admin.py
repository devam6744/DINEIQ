from django.contrib import admin

from recommendations.models import ItemCombination


@admin.register(ItemCombination)
class ItemCombinationAdmin(admin.ModelAdmin):
    list_display = ("item_a", "item_b", "count")
    ordering = ("-count",)
