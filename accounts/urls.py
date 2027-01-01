from django.urls import path

from accounts import views

app_name = "accounts"

urlpatterns = [
    path("", views.landing_view, name="landing"),
    path("login/", views.customer_login_view, name="customer_login"),
    path("login/verify/", views.customer_verify_view, name="customer_verify"),
    path("login/name/", views.customer_name_view, name="customer_name"),
    path("api/profile/update/", views.api_customer_profile_update_view, name="api_profile_update"),
    path("logout/", views.customer_logout_view, name="customer_logout"),
    path("staff/", views.staff_portal_view, name="staff_portal"),
    path("staff/login/", views.staff_login_view, name="staff_login"),
    path("staff/logout/", views.staff_logout_view, name="staff_logout"),
    path("dev/quick-login/customer/", views.dev_quick_customer_login_view, name="dev_quick_customer"),
    path("dev/quick-login/staff/", views.dev_quick_staff_login_view, name="dev_quick_staff"),
]
