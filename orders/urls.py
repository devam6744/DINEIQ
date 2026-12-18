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
]
