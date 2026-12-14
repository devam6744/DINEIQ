from django.contrib import admin

from orders.models import Bill, Feedback, Order, OrderItem


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ("id", "session", "order_type", "status", "placed_by", "created_at")
    list_filter = ("status", "order_type", "cancelled_by")
    search_fields = ("id", "placed_by__phone_number", "placed_by__name")
    readonly_fields = ("client_request_id", "created_at", "accepted_at", "ready_at", "served_at")
    inlines = [OrderItemInline]


@admin.register(Bill)
class BillAdmin(admin.ModelAdmin):
    list_display = (
        "invoice_number",
        "session",
        "total_amount",
        "payment_method",
        "payment_status",
        "needs_attention",
        "generated_at",
    )
    list_filter = ("payment_status", "payment_method", "needs_attention")
    search_fields = ("invoice_number", "gateway_order_id", "gateway_payment_id")
    readonly_fields = ("generated_at", "paid_at")


@admin.register(Feedback)
class FeedbackAdmin(admin.ModelAdmin):
    list_display = ("order_item", "session", "rating", "created_at")
    list_filter = ("rating",)
    search_fields = ("comment",)
    readonly_fields = ("created_at",)
