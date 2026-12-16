from django.urls import path

from orders import views

app_name = "orders"

urlpatterns = [
    path("api/orders/", views.api_place_order_view, name="api_place_order"),
    path("api/orders/<int:order_id>/cancel/", views.api_cancel_order_view, name="api_cancel_order"),
    path("api/sessions/<uuid:session_id>/status/", views.api_session_status_view, name="api_session_status"),
]
