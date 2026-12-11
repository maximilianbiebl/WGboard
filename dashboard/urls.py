from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    path("login/", auth_views.LoginView.as_view(template_name="login.html"), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("lists/personal/<str:kind>/", views.standalone_list, {"scope": "personal"}, name="personal-list"),
    path("lists/<str:kind>/", views.standalone_list, name="standalone-list"),
    path("offline/", views.offline_shell, name="offline-shell"),
    path("service-worker.js", views.service_worker, name="service-worker"),
    path("api/items/", views.items, name="api-items"),
    path("api/items/<int:item_id>/", views.item_detail, name="api-item-detail"),
    path("api/events/", views.events, name="api-events"),
]
