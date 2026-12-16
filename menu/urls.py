from django.urls import path

from menu import views

app_name = "menu"

urlpatterns = [
    path("api/assistant/", views.api_assistant_view, name="api_assistant"),
]
