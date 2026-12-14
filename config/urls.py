from django.contrib import admin
from django.urls import path

from core.views import (AuditLoginView, AuditLogoutView, activity_log, beranda, cash_session, point_of_sale, sale_receipt, store_settings, sale_history, sale_detail,
                        category_archive, category_create, category_edit, category_list, discount_settings)
from core.views import (product_activate, product_archive, product_create, product_edit,
                        product_barcode_label, product_list, product_price_history)
from core.views import stock_adjustment_create, stock_in_create, stock_out_create
from core.views import low_stock_list
from core.views import cash_entry, cash_report, sales_report, profit_report, stock_report, report_export

urlpatterns = [
    path("admin/", admin.site.urls),
    path("masuk/", AuditLoginView.as_view(), name="login"),
    path("keluar/", AuditLogoutView.as_view(), name="logout"),
    path("pemilik/log-aktivitas/", activity_log, name="activity_log"),
    path("kasir/sesi/", cash_session, name="cash_session"),
    path("kasir/", point_of_sale, name="point_of_sale"),
    path("kasir/transaksi/<int:sale_id>/struk/", sale_receipt, name="sale_receipt"),
    path("kasir/riwayat/", sale_history, name="sale_history"),
    path("kasir/riwayat/<int:sale_id>/", sale_detail, name="sale_detail"),
    path("pemilik/diskon/", discount_settings, name="discount_settings"),
    path("pemilik/pengaturan-toko/", store_settings, name="store_settings"),
    path("pemilik/keuangan/pemasukan/", cash_entry, {"entry_type": "income"}, name="income_entry"),
    path("pemilik/keuangan/pengeluaran/", cash_entry, {"entry_type": "expense"}, name="expense_entry"),
    path("pemilik/keuangan/laporan-kas/", cash_report, name="cash_report"),
    path("pemilik/laporan/penjualan/", sales_report, name="sales_report"),
    path("pemilik/laporan/keuntungan/", profit_report, name="profit_report"),
    path("pemilik/laporan/stok/", stock_report, name="stock_report"),
    path("pemilik/laporan/<slug:report_type>/ekspor/<str:file_format>/", report_export, name="report_export"),
    path("pemilik/kategori/", category_list, name="category_list"),
    path("pemilik/kategori/tambah/", category_create, name="category_create"),
    path("pemilik/kategori/<int:pk>/ubah/", category_edit, name="category_edit"),
    path("pemilik/kategori/<int:pk>/arsip/", category_archive, name="category_archive"),
    path("pemilik/produk/", product_list, name="product_list"),
    path("pemilik/produk/tambah/", product_create, name="product_create"),
    path("pemilik/produk/<int:pk>/ubah/", product_edit, name="product_edit"),
    path("pemilik/produk/<int:pk>/arsip/", product_archive, name="product_archive"),
    path("pemilik/produk/<int:pk>/aktifkan/", product_activate, name="product_activate"),
    path("pemilik/produk/<int:pk>/riwayat-harga/", product_price_history, name="product_price_history"),
    path("pemilik/produk/<int:pk>/barcode/", product_barcode_label, name="product_barcode_label"),
    path("stok/masuk/", stock_in_create, name="stock_in_create"),
    path("stok/keluar/", stock_out_create, name="stock_out_create"),
    path("stok/penyesuaian/", stock_adjustment_create, name="stock_adjustment_create"),
    path("pemilik/stok-menipis/", low_stock_list, name="low_stock_list"),
    path("", beranda, name="beranda"),
]
