from django.urls import path

from tables import views

app_name = "tables"

urlpatterns = [
    path("menu/<uuid:table_id>/", views.table_qr_entry_view, name="table_qr_entry"),
    path("takeaway/", views.takeaway_qr_entry_view, name="takeaway_qr_entry"),
    path("session/start/", views.session_start_view, name="session_start"),
    path("session/join/", views.session_join_view, name="session_join"),
    path("menu/", views.menu_session_view, name="menu_session"),
    path(
        "api/waiter/sessions/<uuid:session_id>/close/",
        views.api_waiter_force_close_view,
        name="api_waiter_force_close",
    ),
]
