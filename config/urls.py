from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import path

from core.views import beranda

urlpatterns = [
    path("admin/", admin.site.urls),
    path("masuk/", auth_views.LoginView.as_view(template_name="registration/login.html"), name="login"),
    path("keluar/", auth_views.LogoutView.as_view(), name="logout"),
    path("", beranda, name="beranda"),
]
