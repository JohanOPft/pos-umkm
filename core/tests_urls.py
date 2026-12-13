from django.http import HttpResponse
from django.urls import path

from core.permissions import owner_or_cashier_required, owner_required, stock_in_required


@owner_required
def halaman_pemilik(request):
    return HttpResponse("Area Pemilik")


@owner_or_cashier_required
def halaman_kasir_dan_pemilik(request):
    return HttpResponse("Area kasir dan pemilik")


@stock_in_required
def halaman_stok_masuk(request):
    return HttpResponse("Stok masuk")


urlpatterns = [
    path("khusus-pemilik/", halaman_pemilik),
    path("kasir-dan-pemilik/", halaman_kasir_dan_pemilik),
    path("stok-masuk/", halaman_stok_masuk),
]
