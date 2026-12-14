from django.contrib import admin

from tables.models import Table, TableSession


@admin.register(Table)
class TableAdmin(admin.ModelAdmin):
    list_display = ("table_number", "id", "is_active_session")
    list_filter = ("is_active_session",)
    search_fields = ("table_number",)
    readonly_fields = ("id", "is_active_session")


@admin.register(TableSession)
class TableSessionAdmin(admin.ModelAdmin):
    list_display = ("id", "table", "customer", "status", "join_code", "verified_by", "started_at")
    list_filter = ("status",)
    search_fields = ("customer__phone_number", "customer__name", "join_code")
    readonly_fields = ("id", "session_token", "started_at")
