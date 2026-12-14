from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from accounts.models import Customer, StaffUser

admin.site.site_header = "DineIQ Master Admin"
admin.site.site_title = "DineIQ Admin"
admin.site.index_title = "Restaurant Data & Configuration"


@admin.action(description="Deactivate selected staff users")
def deactivate_staff(modeladmin, request, queryset):
    queryset.update(is_active=False)


@admin.register(StaffUser)
class StaffUserAdmin(UserAdmin):
    list_display = ("username", "role", "is_active", "is_staff", "date_joined")
    list_filter = ("role", "is_active", "is_staff")
    search_fields = ("username", "first_name", "last_name", "email")
    actions = [deactivate_staff]

    fieldsets = UserAdmin.fieldsets + (("DineIQ Role", {"fields": ("role",)}),)
    add_fieldsets = UserAdmin.add_fieldsets + (("DineIQ Role", {"fields": ("role",)}),)

    def has_delete_permission(self, request, obj=None):
        # Blueprint 5.1: Staff accounts are deactivated, never deleted.
        return False

    def get_actions(self, request):
        actions = super().get_actions(request)
        actions.pop("delete_selected", None)
        return actions


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ("phone_number", "name", "loyalty_points", "created_at")
    search_fields = ("phone_number", "name")
    readonly_fields = ("created_at",)
