from django.urls import path

from dashboard import views

app_name = "dashboard"

urlpatterns = [
    path("dashboard/", views.dashboard_home_view, name="home"),
    path("dashboard/api/analytics/", views.api_dashboard_analytics_view, name="api_analytics"),
    path("dashboard/bestsellers/refresh/", views.api_dashboard_refresh_bestsellers_view, name="refresh_bestsellers"),
    path("dashboard/api/bills/<int:bill_id>/clear-attention/", views.api_dashboard_clear_attention_view, name="clear_attention"),
    path("dashboard/day-end/", views.dashboard_day_end_view, name="day_end"),
    path("dashboard/api/day-end/", views.api_dashboard_day_end_view, name="api_day_end"),
    path("dashboard/qr/", views.dashboard_qr_view, name="qr_codes"),
    path("dashboard/qr/download/", views.dashboard_qr_download_view, name="qr_download"),
    path("dashboard/menu/", views.dashboard_menu_view, name="menu_manage"),
    path("dashboard/api/menu/<int:item_id>/toggle/", views.api_dashboard_menu_toggle_view, name="menu_toggle"),
    path("dashboard/tables/", views.dashboard_tables_view, name="tables_manage"),
    path("dashboard/staff/", views.dashboard_staff_view, name="staff_manage"),
    path("dashboard/complaints/", views.dashboard_complaints_view, name="complaints_manage"),
    path("dashboard/operations/", views.dashboard_operations_view, name="operations_manage"),
]
