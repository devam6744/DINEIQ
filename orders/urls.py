from django.urls import path

from orders import views

app_name = "orders"

urlpatterns = [
    path("api/orders/", views.api_place_order_view, name="api_place_order"),
    path("api/orders/<int:order_id>/cancel/", views.api_cancel_order_view, name="api_cancel_order"),
    path("api/sessions/<uuid:session_id>/status/", views.api_session_status_view, name="api_session_status"),
    path("kitchen/", views.kitchen_panel_view, name="kitchen_panel"),
    path("api/kitchen/orders/", views.api_kitchen_orders_view, name="api_kitchen_orders"),
    path("api/kitchen/orders/<int:order_id>/accept/", views.api_kitchen_accept_view, name="api_kitchen_accept"),
    path("api/kitchen/orders/<int:order_id>/reject/", views.api_kitchen_reject_view, name="api_kitchen_reject"),
    path("api/kitchen/orders/<int:order_id>/preparing/", views.api_kitchen_preparing_view, name="api_kitchen_preparing"),
    path("api/kitchen/orders/<int:order_id>/ready/", views.api_kitchen_ready_view, name="api_kitchen_ready"),
    path("api/kitchen/items/<int:item_id>/cancel/", views.api_kitchen_cancel_item_view, name="api_kitchen_cancel_item"),
    path(
        "api/kitchen/menu/<int:menu_item_id>/availability/",
        views.api_kitchen_toggle_availability_view,
        name="api_kitchen_toggle_availability",
    ),
    path("waiter/", views.waiter_panel_view, name="waiter_panel"),
    path("api/waiter/feed/", views.api_waiter_feed_view, name="api_waiter_feed"),
    path("waiter/assist/", views.waiter_assist_view, name="waiter_assist"),
    path("api/waiter/sessions/<uuid:session_id>/verify/", views.api_waiter_verify_session_view, name="api_waiter_verify"),
    path("api/waiter/sessions/<uuid:session_id>/reject/", views.api_waiter_reject_session_view, name="api_waiter_reject"),
    path("api/waiter/sessions/<uuid:session_id>/bill/", views.api_waiter_request_bill_view, name="api_waiter_request_bill"),
    path("api/waiter/orders/<int:order_id>/served/", views.api_waiter_mark_served_view, name="api_waiter_served"),
    path("api/waiter/complaints/<int:complaint_id>/acknowledge/", views.api_waiter_acknowledge_complaint_view, name="api_waiter_complaint_ack"),
    path("api/waiter/complaints/<int:complaint_id>/resolve/", views.api_waiter_resolve_complaint_view, name="api_waiter_complaint_resolve"),
    path("api/bill/request/", views.api_bill_request_view, name="api_bill_request"),
    path("api/bill/cancel/", views.api_bill_cancel_view, name="api_bill_cancel"),
    path("api/bill/pay/", views.api_bill_pay_view, name="api_bill_pay"),
    path("api/payments/verify/", views.api_payment_verify_view, name="api_payment_verify"),
    path("api/payments/mock-complete/", views.api_payment_mock_complete_view, name="api_payment_mock_complete"),
    path("api/payments/webhook/", views.api_payment_webhook_view, name="api_payment_webhook"),
    path("api/waiter/bills/<int:bill_id>/mark-paid/", views.api_waiter_mark_paid_view, name="api_waiter_mark_paid"),
    path("bills/<int:bill_id>/pdf/", views.bill_invoice_view, name="bill_invoice"),
    path("orders/history/", views.orders_history_view, name="orders_history"),
    path("api/orders/<int:order_id>/reorder/", views.api_reorder_view, name="api_reorder"),
    path("api/feedback/", views.api_submit_feedback_view, name="api_submit_feedback"),
    path("api/complaints/", views.api_raise_complaint_view, name="api_raise_complaint"),
]
