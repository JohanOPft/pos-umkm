from django.contrib import admin
from django.urls import path

from core.views import AuditLoginView, AuditLogoutView, activity_log, beranda

urlpatterns = [
    path("admin/", admin.site.urls),
    path("masuk/", AuditLoginView.as_view(), name="login"),
    path("keluar/", AuditLogoutView.as_view(), name="logout"),
    path("pemilik/log-aktivitas/", activity_log, name="activity_log"),
    path("", beranda, name="beranda"),
]
