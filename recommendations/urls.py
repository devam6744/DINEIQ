from django.urls import path

from recommendations import views

app_name = "recommendations"

urlpatterns = [
    path("api/recommendations/", views.api_recommendations_view, name="api_recommendations"),
]
