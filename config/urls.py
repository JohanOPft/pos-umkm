from django.contrib import admin
from django.urls import path

from core.views import (AuditLoginView, AuditLogoutView, activity_log, beranda,
                        category_archive, category_create, category_edit, category_list)

urlpatterns = [
    path("admin/", admin.site.urls),
    path("masuk/", AuditLoginView.as_view(), name="login"),
    path("keluar/", AuditLogoutView.as_view(), name="logout"),
    path("pemilik/log-aktivitas/", activity_log, name="activity_log"),
    path("pemilik/kategori/", category_list, name="category_list"),
    path("pemilik/kategori/tambah/", category_create, name="category_create"),
    path("pemilik/kategori/<int:pk>/ubah/", category_edit, name="category_edit"),
    path("pemilik/kategori/<int:pk>/arsip/", category_archive, name="category_archive"),
    path("", beranda, name="beranda"),
]
