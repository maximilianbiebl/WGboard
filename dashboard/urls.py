from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    path("login/", auth_views.LoginView.as_view(template_name="login.html"), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("api/items/", views.items, name="api-items"),
    path("api/items/<int:item_id>/", views.item_detail, name="api-item-detail"),
    path("api/events/", views.events, name="api-events"),
]
