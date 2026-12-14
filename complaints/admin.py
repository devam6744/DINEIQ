from django.contrib import admin

from complaints.models import Complaint, ComplaintCategory


@admin.register(ComplaintCategory)
class ComplaintCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "is_service_request")
    list_filter = ("is_service_request",)
    search_fields = ("name",)


@admin.register(Complaint)
class ComplaintAdmin(admin.ModelAdmin):
    list_display = ("category", "session", "status", "raised_at", "resolved_by")
    list_filter = ("status", "category")
    search_fields = ("description", "resolution_note")
    readonly_fields = ("raised_at", "acknowledged_at", "resolved_at")
