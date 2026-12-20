from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime, time, timedelta
from calendar import monthrange
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
import secrets
import uuid

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.db import IntegrityError, transaction
from django.db.models import F, Q, Sum
from django.utils import timezone

from core.audit import log_activity
from core.barcodes import code39_svg
from core.models import ActivityLog, CashSession, Category, Discount, PriceHistory, Product, StockMovement, Sale, StoreProfile
from core.models import Income, Expense
from core.report_exports import _period_text, make_pdf, make_xlsx, report_export_data
from core.permissions import owner_or_cashier_required, owner_required, stock_in_required
from core.services import (InsufficientStockError, apply_stock_movement,
                           calculate_cart_discounts, close_cash_session, open_cash_session, record_cash_entry,
                           calculate_session_cash, allocate_proportional_discount,
                           verify_special_discount_pin, create_sale, void_sale)
from core.templatetags.rupiah import format_rupiah, format_rupiah_input


class RupiahDecimalField(forms.DecimalField):
    """Accept Indonesian grouping (20.000) and decimal comma (20.000,50)."""
    default_error_messages = {
        "invalid": "Masukkan nominal yang valid, misalnya 20000 atau 20.000.",
        "min_value": "Nominal tidak boleh kurang dari %(limit_value)s.",
    }

    def clean(self, value):
        if value is None or (isinstance(value, str) and not value.strip()):
            return Decimal("0") if not self.required else super().clean(value)
        raw = str(value).strip()
        if "," in raw:
            whole, fraction = raw.split(",", 1)
            if not fraction.isdigit() or not whole:
                raise forms.ValidationError(self.error_messages["invalid"], code="invalid")
            groups = whole.split(".")
            if not (groups[0].isdigit() and len(groups[0]) <= 3 and all(len(g) == 3 and g.isdigit() for g in groups[1:])):
                if len(groups) != 1 or not groups[0].isdigit():
                    raise forms.ValidationError(self.error_messages["invalid"], code="invalid")
            normalized = "".join(groups) + "." + fraction
        elif "." in raw:
            groups = raw.split(".")
            if len(groups) > 1 and len(groups[-1]) == 3 and all(g.isdigit() for g in groups) and 1 <= len(groups[0]) <= 3:
                normalized = "".join(groups)
            elif len(groups) == 2 and groups[0].isdigit() and groups[1].isdigit():
                normalized = raw
            else:
                raise forms.ValidationError(self.error_messages["invalid"], code="invalid")
        else:
            normalized = raw
        try:
            return super().clean(normalized)
        except forms.ValidationError:
            raise

User = get_user_model()
JAKARTA_TIME_ZONE = ZoneInfo("Asia/Jakarta")


class CategoryForm(forms.ModelForm):
    class Meta:
        model = Category
        fields = ("name",)
        widgets = {"name": forms.TextInput(attrs={"class": "form-control", "maxlength": 100})}

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        matches = Category.objects.filter(name_key=name.casefold())
        if self.instance.pk:
            matches = matches.exclude(pk=self.instance.pk)
        if matches.exists():
            raise forms.ValidationError("Nama kategori sudah digunakan.")
        return name


class ProductForm(forms.ModelForm):
    purchase_price = RupiahDecimalField(label="Harga beli", min_value=Decimal("0"), max_digits=14,
                                        decimal_places=2, widget=forms.TextInput(attrs={"class": "form-control", "inputmode": "decimal"}))
    selling_price = RupiahDecimalField(label="Harga jual", min_value=Decimal("0"), max_digits=14,
                                       decimal_places=2, widget=forms.TextInput(attrs={"class": "form-control", "inputmode": "decimal"}))

    class Meta:
        model = Product
        fields = ("sku", "barcode", "name", "category", "unit", "purchase_price", "selling_price", "minimum_stock")
        widgets = {
            "sku": forms.TextInput(attrs={"class": "form-control"}),
            "barcode": forms.TextInput(attrs={"class": "form-control"}),
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "category": forms.Select(attrs={"class": "form-select"}),
            "unit": forms.TextInput(attrs={"class": "form-control"}),
            "minimum_stock": forms.NumberInput(attrs={"class": "form-control", "min": "0", "step": "1"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        categories = Category.objects.filter(is_archived=False)
        if self.instance.pk and self.instance.category_id:
            categories = Category.objects.filter(
                Q(is_archived=False) | Q(pk=self.instance.category_id)
            )
        self.fields["category"].queryset = categories

    def clean_sku(self):
        sku = self.cleaned_data["sku"].strip()
        matches = Product.objects.filter(sku_key=sku.casefold())
        if self.instance.pk:
            matches = matches.exclude(pk=self.instance.pk)
        if matches.exists():
            raise forms.ValidationError("SKU sudah digunakan.")
        return sku

    def clean_barcode(self):
        barcode = (self.cleaned_data.get("barcode") or "").strip()
        if barcode:
            matches = Product.objects.filter(barcode=barcode)
            if self.instance.pk:
                matches = matches.exclude(pk=self.instance.pk)
            if matches.exists():
                raise forms.ValidationError("Barcode sudah digunakan.")
            return barcode
        return None

    def save(self, commit=True):
        product = super().save(commit=False)
        if "barcode" in self.changed_data:
            product.barcode_source = (
                Product.BarcodeSource.MANUFACTURER if product.barcode else ""
            )
        if commit:
            product.save()
            self.save_m2m()
        return product


class StockInForm(forms.Form):
    product = forms.ModelChoiceField(
        label="Produk",
        queryset=Product.objects.none(),
        widget=forms.Select(attrs={"class": "form-select", "id": "stock-in-product"}),
    )
    quantity = forms.IntegerField(
        label="Jumlah", min_value=1,
        widget=forms.NumberInput(attrs={"class": "form-control", "min": "1", "step": "1"}),
    )
    unit_purchase_price = RupiahDecimalField(
        label="Harga beli per unit", min_value=Decimal("0"), max_digits=14, decimal_places=2,
        widget=forms.TextInput(attrs={"class": "form-control", "inputmode": "decimal", "id": "stock-in-price"}),
    )
    movement_date = forms.DateField(
        label="Tanggal", initial=timezone.localdate,
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}),
    )
    description = forms.CharField(
        label="Keterangan", required=False, max_length=255,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}),
    )
    idempotency_key = forms.UUIDField(widget=forms.HiddenInput(), initial=uuid.uuid4)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["product"].queryset = Product.objects.filter(is_archived=False).order_by("name", "pk")


class StockOutForm(forms.Form):
    product = forms.ModelChoiceField(
        label="Produk", queryset=Product.objects.all(),
        widget=forms.Select(attrs={"class": "form-select", "id": "stock-out-product"}),
    )
    quantity = forms.IntegerField(
        label="Jumlah", min_value=1,
        widget=forms.NumberInput(attrs={"class": "form-control", "min": "1", "step": "1"}),
    )
    reason = forms.CharField(
        label="Alasan", max_length=255,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}),
    )
    idempotency_key = forms.UUIDField(widget=forms.HiddenInput(), initial=uuid.uuid4)


class StockAdjustmentForm(forms.Form):
    product = forms.ModelChoiceField(
        label="Produk", queryset=Product.objects.all(),
        widget=forms.Select(attrs={"class": "form-select", "id": "stock-adjustment-product"}),
    )
    actual_stock = forms.IntegerField(
        label="Stok aktual", min_value=0,
        widget=forms.NumberInput(attrs={"class": "form-control", "min": "0", "step": "1", "id": "stock-adjustment-actual"}),
    )
    reason = forms.CharField(
        label="Alasan penyesuaian", max_length=255,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}),
    )
    idempotency_key = forms.UUIDField(widget=forms.HiddenInput(), initial=uuid.uuid4)


class CashSessionOpenForm(forms.Form):
    opening_balance = RupiahDecimalField(label="Modal awal", min_value=Decimal("0"), max_digits=14, decimal_places=2,
        widget=forms.TextInput(attrs={"class": "form-control", "inputmode": "decimal"}))


class CashSessionCloseForm(forms.Form):
    physical_cash = RupiahDecimalField(label="Uang fisik", min_value=Decimal("0"), max_digits=14, decimal_places=2,
        widget=forms.TextInput(attrs={"class": "form-control", "inputmode": "decimal"}))


class CheckoutPaymentForm(forms.Form):
    cash_amount = RupiahDecimalField(label="Tunai diterima", required=False, max_digits=14, decimal_places=2,
        min_value=Decimal("0"), widget=forms.TextInput(attrs={"class": "form-control", "inputmode": "decimal"}))
    qris_amount = RupiahDecimalField(label="QRIS diterima", required=False, max_digits=14, decimal_places=2,
        min_value=Decimal("0"), widget=forms.TextInput(attrs={"class": "form-control", "inputmode": "decimal"}))
    idempotency_key = forms.UUIDField(widget=forms.HiddenInput())
    qris_confirmed = forms.BooleanField(required=False)


class SaleHistoryFilterForm(forms.Form):
    number = forms.CharField(label="Nomor transaksi", required=False,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Cari nomor"}))
    date_from = forms.DateField(label="Dari tanggal", required=False, input_formats=("%Y-%m-%d",),
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}))
    date_to = forms.DateField(label="Sampai tanggal", required=False, input_formats=("%Y-%m-%d",),
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}))
    cashier = forms.ModelChoiceField(label="Kasir", required=False, queryset=User.objects.none(),
        widget=forms.Select(attrs={"class": "form-select"}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["cashier"].queryset = User.objects.filter(sales__isnull=False).distinct().order_by("username")
        self.fields["cashier"].empty_label = "Semua kasir"

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("date_from") and cleaned.get("date_to") and cleaned["date_from"] > cleaned["date_to"]:
            self.add_error("date_to", "Tanggal akhir tidak boleh lebih awal dari tanggal awal.")
        return cleaned


class SaleVoidForm(forms.Form):
    reason = forms.CharField(label="Alasan pembatalan", max_length=255,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}))
    pin = forms.CharField(label="PIN Pemilik", max_length=32,
        widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "off"}))
    refund_method = forms.ChoiceField(label="Metode pengembalian", choices=Sale.RefundMethod.choices,
        widget=forms.Select(attrs={"class": "form-select"}))


class CashEntryForm(forms.Form):
    date = forms.DateField(label="Tanggal", initial=timezone.localdate,
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}))
    category = forms.CharField(label="Kategori", max_length=100,
        widget=forms.TextInput(attrs={"class": "form-control"}))
    amount = RupiahDecimalField(label="Nominal", min_value=Decimal("0.01"), max_digits=14, decimal_places=2,
        widget=forms.TextInput(attrs={"class": "form-control", "inputmode": "decimal"}))
    description = forms.CharField(label="Keterangan", max_length=255,
        widget=forms.TextInput(attrs={"class": "form-control"}))
    payment_method = forms.ChoiceField(label="Metode", choices=Income.PaymentMethod.choices,
        widget=forms.Select(attrs={"class": "form-select"}))


class CashReportFilterForm(forms.Form):
    date_from = forms.DateField(label="Dari tanggal", required=False, input_formats=("%Y-%m-%d",),
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}))
    date_to = forms.DateField(label="Sampai tanggal", required=False, input_formats=("%Y-%m-%d",),
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}))

    def __init__(self, *args, **kwargs):
        today = timezone.localdate()
        kwargs.setdefault("initial", {"date_from": today.replace(day=1), "date_to": today})
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("date_from") and cleaned.get("date_to") and cleaned["date_from"] > cleaned["date_to"]:
            self.add_error("date_to", "Tanggal akhir tidak boleh lebih awal dari tanggal awal.")
        return cleaned


class SalesReportFilterForm(forms.Form):
    PERIOD_CHOICES = (
        ("daily", "Harian"), ("weekly", "Mingguan"),
        ("monthly", "Bulanan"), ("custom", "Rentang tanggal"),
    )
    period = forms.ChoiceField(label="Periode", choices=PERIOD_CHOICES,
        widget=forms.Select(attrs={"class": "form-select"}), initial="daily")
    date_from = forms.DateField(label="Dari tanggal", required=False, input_formats=("%Y-%m-%d",),
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}))
    date_to = forms.DateField(label="Sampai tanggal", required=False, input_formats=("%Y-%m-%d",),
        widget=forms.DateInput(attrs={"class": "form-control", "type": "date"}))

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("period") == "custom":
            if not cleaned.get("date_from"):
                self.add_error("date_from", "Tanggal awal wajib diisi untuk rentang tanggal.")
            if not cleaned.get("date_to"):
                self.add_error("date_to", "Tanggal akhir wajib diisi untuk rentang tanggal.")
        if cleaned.get("date_from") and cleaned.get("date_to") and cleaned["date_from"] > cleaned["date_to"]:
            self.add_error("date_to", "Tanggal akhir tidak boleh lebih awal dari tanggal awal.")
        return cleaned


class StockReportFilterForm(SalesReportFilterForm):
    """Use the same Jakarta-local period choices for stock movement reports."""


class CartItemForm(forms.Form):
    product_id = forms.IntegerField(min_value=1, widget=forms.HiddenInput())
    quantity = forms.IntegerField(label="Jumlah", min_value=1,
        widget=forms.NumberInput(attrs={"class": "form-control form-control-sm", "min": "1", "step": "1"}))


class DiscountSettingForm(forms.Form):
    scope = forms.ChoiceField(label="Berlaku untuk", choices=Discount.Scope.choices,
                              widget=forms.Select(attrs={"class": "form-select", "id": "discount-scope"}))
    product = forms.ModelChoiceField(label="Produk", required=False, queryset=Product.objects.none(),
                                     widget=forms.Select(attrs={"class": "form-select", "id": "discount-product"}))
    kind = forms.ChoiceField(label="Jenis diskon", choices=Discount.Kind.choices,
                             widget=forms.Select(attrs={"class": "form-select"}))
    value = RupiahDecimalField(label="Nilai", min_value=Decimal("0"), max_digits=14, decimal_places=2,
                               widget=forms.TextInput(attrs={"class": "form-control", "inputmode": "decimal"}))
    is_active = forms.BooleanField(label="Diskon aktif", required=False, initial=True,
                                   widget=forms.CheckboxInput(attrs={"class": "form-check-input"}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["product"].queryset = Product.objects.filter(is_archived=False).order_by("name", "pk")

    def clean(self):
        cleaned = super().clean()
        scope = cleaned.get("scope")
        product = cleaned.get("product")
        if scope == Discount.Scope.PRODUCT and not product:
            self.add_error("product", "Pilih produk untuk diskon produk.")
        if scope == Discount.Scope.TRANSACTION and product:
            self.add_error("product", "Diskon transaksi tidak terkait dengan produk.")
        if cleaned.get("kind") == Discount.Kind.PERCENT and cleaned.get("value", Decimal("0")) > 100:
            self.add_error("value", "Persentase diskon maksimal 100%.")
        return cleaned


class SpecialDiscountForm(forms.Form):
    amount = RupiahDecimalField(label="Diskon khusus nominal", min_value=Decimal("0"), max_digits=14, decimal_places=2,
                                widget=forms.TextInput(attrs={"class": "form-control", "inputmode": "decimal"}))
    owner_pin = forms.CharField(label="PIN Pemilik", max_length=32, required=False,
                                widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "off"}))

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("amount", Decimal("0")) > 0 and not cleaned.get("owner_pin"):
            self.add_error("owner_pin", "PIN Pemilik wajib diisi untuk diskon khusus.")
        return cleaned


class StoreProfileForm(forms.ModelForm):
    class Meta:
        model = StoreProfile
        fields = ("name", "address", "phone")
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control"}),
            "address": forms.TextInput(attrs={"class": "form-control"}),
            "phone": forms.TextInput(attrs={"class": "form-control", "inputmode": "tel"}),
        }


@owner_required
def beranda(request):
    today = timezone.localtime(timezone.now(), JAKARTA_TIME_ZONE).date()
    report = _profit_metrics_for_period(today, today)
    sales = list(report["sales"])
    hourly_counts = [0] * 24
    for sale in sales:
        hourly_counts[timezone.localtime(sale.created_at, JAKARTA_TIME_ZONE).hour] += 1
    best_sellers = report["best_sellers"]
    return render(request, "core/beranda.html", {
        "today": today,
        "net_sales": report["net_sales"],
        "transaction_count": len(sales),
        "products_sold": sum(item["quantity"] for item in best_sellers),
        "gross_profit": report["gross_profit"],
        "operating_expenses": report["operating_expenses"],
        "best_seller": best_sellers[0] if best_sellers else None,
        "low_stock_products": _low_stock_products(),
        "chart_labels": [f"{hour:02d}:00" for hour in range(24)],
        "chart_data": hourly_counts,
    })


class AuditLoginView(LoginView):
    template_name = "registration/login.html"

    def get_success_url(self):
        if self.request.user.role == User.Role.CASHIER:
            return reverse("point_of_sale")
        return super().get_success_url()

    def form_valid(self, form):
        response = super().form_valid(form)
        log_activity(user=form.get_user(), activity="login", object_type="sesi")
        return response


class AuditLogoutView(LogoutView):
    def post(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            log_activity(user=request.user, activity="logout", object_type="sesi")
        return super().post(request, *args, **kwargs)


@owner_required
def activity_log(request):
    entries = ActivityLog.objects.select_related("user").all()[:200]
    return render(request, "core/activity_log.html", {"activity_logs": entries})


@owner_required
def discount_settings(request):
    form = DiscountSettingForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        values = form.cleaned_data
        product = values["product"] if values["scope"] == Discount.Scope.PRODUCT else None
        target_slot = f"product:{product.pk}" if product else "transaction"
        with transaction.atomic():
            discount, created = Discount.objects.select_for_update().get_or_create(
                target_slot=target_slot,
                defaults={"scope": values["scope"], "product": product, "kind": values["kind"],
                          "value": values["value"], "is_active": values["is_active"]},
            )
            if not created:
                discount.scope = values["scope"]
                discount.product = product
                discount.kind = values["kind"]
                discount.value = values["value"]
                discount.is_active = values["is_active"]
                discount.save()
            log_activity(
                user=request.user, activity="diskon.diatur", object_type="diskon", object_id=discount.pk,
                changes={"cakupan": discount.get_scope_display(), "produk": product.name if product else None,
                         "jenis": discount.get_kind_display(), "nilai": str(discount.value), "aktif": discount.is_active},
            )
        messages.success(request, "Pengaturan diskon berhasil disimpan.")
        return redirect("discount_settings")
    discounts = Discount.objects.select_related("product").all()
    return render(request, "core/discount_settings.html", {"form": form, "discounts": discounts})


@owner_required
def store_settings(request):
    profile, _ = StoreProfile.objects.get_or_create(pk=1)
    form = StoreProfileForm(request.POST or None, instance=profile)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Identitas toko berhasil disimpan.")
        return redirect("store_settings")
    return render(request, "core/store_settings.html", {"form": form})


@owner_or_cashier_required
def cash_session(request):
    session = CashSession.objects.filter(closed_at__isnull=True).first()
    if request.method == "POST" and not session:
        form = CashSessionOpenForm(request.POST)
        if form.is_valid():
            try:
                session = open_cash_session(opening_balance=form.cleaned_data["opening_balance"], user=request.user)
            except ValidationError as error:
                form.add_error(None, error.messages[0] if hasattr(error, "messages") else str(error))
            else:
                log_activity(user=request.user, activity="kasir.dibuka", object_type="sesi_kasir", object_id=session.pk,
                             changes={"modal_awal": str(session.opening_balance)})
                messages.success(request, "Sesi kasir berhasil dibuka.")
                return redirect("cash_session")
    elif request.method == "POST" and session:
        form = CashSessionCloseForm(request.POST)
        if form.is_valid():
            session = close_cash_session(session_id=session.pk, physical_cash=form.cleaned_data["physical_cash"], user=request.user)
            log_activity(user=request.user, activity="kasir.ditutup", object_type="sesi_kasir", object_id=session.pk,
                         changes={"saldo_seharusnya": str(session.expected_balance), "uang_fisik": str(session.physical_cash), "selisih": str(session.difference)})
            messages.success(request, f"Sesi ditutup. Selisih kas: Rp{format_rupiah(session.difference)}.")
            return redirect("cash_session")
    else:
        form = CashSessionCloseForm() if session else CashSessionOpenForm()
    last_closed = None if session else CashSession.objects.filter(closed_at__isnull=False).first()
    return render(request, "core/cash_session.html", {"session": session, "last_closed": last_closed, "form": form})


@owner_or_cashier_required
def point_of_sale(request):
    active_session = CashSession.objects.filter(closed_at__isnull=True).first()
    if active_session is None:
        messages.error(request, "Buka sesi kasir sebelum menggunakan halaman kasir.")
        return redirect("cash_session")

    cart_key = "keranjang_kasir"
    cart = request.session.get(cart_key, {})
    query = ""
    results = Product.objects.none()
    form = None
    special_form = None
    checkout_form = None
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "search":
            query = request.POST.get("q", "").strip()
            if query:
                exact_barcode = Product.objects.filter(barcode=query, is_archived=False).first()
                if exact_barcode:
                    cart, error = _change_cart_quantity(cart, exact_barcode.pk, 1)
                    if error:
                        messages.error(request, error)
                    else:
                        request.session[cart_key] = cart
                        request.session.modified = True
                        messages.success(request, f"{exact_barcode.name} ditambahkan ke keranjang.")
                        return redirect("point_of_sale")
                else:
                    results = Product.objects.filter(is_archived=False).filter(
                        Q(name__icontains=query) | Q(sku__icontains=query) | Q(barcode__icontains=query)
                    ).select_related("category").order_by("name", "pk")[:30]
                    if not results.exists():
                        messages.warning(request, "Produk tidak ditemukan. Periksa nama, SKU, atau barcode.")
        elif action == "add":
            try:
                product_id = int(request.POST.get("product_id", ""))
                amount = int(request.POST.get("quantity", "1"))
                if amount < 1:
                    raise ValueError
            except (TypeError, ValueError):
                messages.error(request, "Jumlah produk harus bilangan bulat positif.")
            else:
                cart, error = _change_cart_quantity(cart, product_id, amount)
                if error:
                    messages.error(request, error)
                else:
                    request.session[cart_key] = cart
                    request.session.modified = True
                    messages.success(request, "Produk ditambahkan ke keranjang.")
                    return redirect("point_of_sale")
        elif action == "update":
            form = CartItemForm(request.POST)
            if form.is_valid():
                product_id = form.cleaned_data["product_id"]
                cart, error = _change_cart_quantity(cart, product_id, form.cleaned_data["quantity"], replace=True)
                if error:
                    messages.error(request, error)
                else:
                    request.session[cart_key] = cart
                    request.session.modified = True
                    return redirect("point_of_sale")
            else:
                messages.error(request, "Jumlah harus berupa bilangan bulat positif.")
        elif action == "remove":
            product_id = str(request.POST.get("product_id", ""))
            cart.pop(product_id, None)
            request.session[cart_key] = cart
            request.session.modified = True
            return redirect("point_of_sale")
        elif action == "special_discount":
            special_form = SpecialDiscountForm(request.POST)
            if special_form.is_valid():
                amount = special_form.cleaned_data["amount"]
                if amount == 0:
                    request.session.pop("diskon_khusus", None)
                    request.session.pop("diskon_khusus_pemilik", None)
                    request.session.modified = True
                    messages.success(request, "Diskon khusus dihapus.")
                    return redirect("point_of_sale")
                if not cart:
                    messages.error(request, "Tambahkan produk sebelum memberi diskon khusus.")
                else:
                    status, approving_owner = verify_special_discount_pin(
                        login_user_id=request.user.pk, pin=special_form.cleaned_data["owner_pin"]
                    )
                    if status == "ok":
                        request.session["diskon_khusus"] = str(amount)
                        request.session["diskon_khusus_pemilik"] = approving_owner.pk
                        request.session.modified = True
                        log_activity(
                            user=approving_owner, activity="kasir.diskon_khusus.diterapkan",
                            object_type="diskon_khusus", object_id=active_session.pk,
                            changes={"nominal": str(amount), "operator": request.user.username},
                        )
                        messages.success(request, "Diskon khusus disetujui dan diterapkan.")
                        return redirect("point_of_sale")
                    if status == "locked":
                        log_activity(user=request.user, activity="kasir.diskon_khusus.akun_dikunci",
                                     object_type="diskon_khusus", object_id=request.user.pk,
                                     changes={"percobaan_gagal": 5, "durasi_kunci_menit": 15})
                        messages.error(request, "Akun dikunci 15 menit karena terlalu banyak percobaan PIN yang salah.")
                    else:
                        request.user.refresh_from_db(fields=("discount_pin_failed_attempts",))
                        log_activity(user=request.user, activity="kasir.diskon_khusus.pin_gagal",
                                     object_type="diskon_khusus", object_id=request.user.pk,
                                     changes={"percobaan_gagal": request.user.discount_pin_failed_attempts})
                        messages.error(request, "PIN Pemilik salah. Diskon khusus tidak diterapkan; keranjang tetap dapat dilanjutkan.")
            else:
                messages.error(request, "Periksa nominal diskon dan PIN Pemilik.")
        elif action == "clear_search":
            return redirect("point_of_sale")
        elif action == "checkout":
            checkout_form = CheckoutPaymentForm(request.POST)
            if checkout_form.is_valid():
              try:
                token = checkout_form.cleaned_data["idempotency_key"]
                cash = checkout_form.cleaned_data["cash_amount"]
                qris = checkout_form.cleaned_data["qris_amount"]
                special = Decimal(request.session.get("diskon_khusus", "0"))
                sale, created = create_sale(
                    cart=cart, cash_session_id=active_session.pk, cashier=request.user,
                    cash_amount=cash, qris_amount=qris, idempotency_key=token,
                    special_amount=special, qris_confirmed=checkout_form.cleaned_data["qris_confirmed"],
                )
              except (ValueError, ValidationError, InsufficientStockError) as error:
                messages.error(request, error.messages[0] if hasattr(error, "messages") else str(error))
              else:
                request.session.pop(cart_key, None)
                request.session.pop("diskon_khusus", None)
                request.session.pop("diskon_khusus_pemilik", None)
                request.session.pop("sale_idempotency_key", None)
                request.session.modified = True
                messages.success(request, f"Transaksi {sale.number} berhasil disimpan." if created else f"Transaksi {sale.number} sudah diproses.")
                return redirect("sale_receipt", sale_id=sale.pk)
    elif request.method == "GET":
        query = request.GET.get("q", "").strip()
        if query:
            results = Product.objects.filter(is_archived=False).filter(
                Q(name__icontains=query) | Q(sku__icontains=query) | Q(barcode__icontains=query)
            ).select_related("category").order_by("name", "pk")[:30]

    items = []
    current_products = Product.objects.filter(pk__in=cart.keys(), is_archived=False).select_related("category")
    valid_cart = {}
    for product in current_products:
        quantity = cart.get(str(product.pk), 0)
        if not isinstance(quantity, int) or isinstance(quantity, bool) or quantity < 1:
            continue
        if quantity > product.stock:
            messages.error(request, f"Stok {product.name} berubah. Sesuaikan jumlah keranjang dengan stok tersedia.")
            continue
        valid_cart[str(product.pk)] = quantity
        items.append({"product": product, "quantity": quantity,
                      "form": CartItemForm(initial={"product_id": product.pk, "quantity": quantity})})
    if valid_cart != cart:
        request.session[cart_key] = valid_cart
        request.session.modified = True
    if not valid_cart:
        request.session.pop("diskon_khusus", None)
        request.session.pop("diskon_khusus_pemilik", None)
    active_discounts = Discount.objects.filter(is_active=True).select_related("product")
    product_discounts = {rule.product_id: rule for rule in active_discounts if rule.scope == Discount.Scope.PRODUCT}
    transaction_discount = next((rule for rule in active_discounts if rule.scope == Discount.Scope.TRANSACTION), None)
    breakdown = calculate_cart_discounts(
        items, product_discounts, transaction_discount,
        request.session.get("diskon_khusus", Decimal("0")),
    )
    for line, calculated in zip(items, breakdown["lines"]):
        line.update({key: calculated[key] for key in ("line_subtotal", "product_discount", "line_total")})
    special_form = special_form or SpecialDiscountForm(initial={"amount": request.session.get("diskon_khusus", "")})
    approving_owner = User.objects.filter(pk=request.session.get("diskon_khusus_pemilik"), role=User.Role.OWNER).first()
    sale_key = request.session.get("sale_idempotency_key")
    if not sale_key:
        sale_key = str(uuid.uuid4())
        request.session["sale_idempotency_key"] = sale_key
    if checkout_form is None:
        checkout_form = CheckoutPaymentForm(initial={"cash_amount": format_rupiah_input(breakdown["total"]), "qris_amount": 0,
                                                     "idempotency_key": sale_key})
    elif not checkout_form.is_bound:
        checkout_form = CheckoutPaymentForm(initial={"cash_amount": format_rupiah_input(breakdown["total"]), "qris_amount": 0,
                                                     "idempotency_key": sale_key})
    return render(request, "core/point_of_sale.html", {
        "results": results, "query": query, "items": items, "subtotal": breakdown["subtotal"],
        "discount_breakdown": breakdown, "active_session": active_session,
        "form": form, "special_form": special_form, "approving_owner": approving_owner,
        "sale_idempotency_key": sale_key,
        "checkout_form": checkout_form,
    })


@owner_or_cashier_required
def sale_receipt(request, sale_id):
    sale = get_object_or_404(
        Sale.objects.select_related("cashier").prefetch_related("items", "payments"), pk=sale_id
    )
    width = request.GET.get("width", "58")
    if width not in {"58", "80"}:
        width = "58"
    received = sum((payment.amount for payment in sale.payments.all()), Decimal("0"))
    profile, _ = StoreProfile.objects.get_or_create(pk=1)
    return render(request, "core/receipt.html", {"sale": sale, "receipt_width": width, "received": received,
                                                   "store_profile": profile})


@owner_or_cashier_required
def sale_history(request):
    form = SaleHistoryFilterForm(request.GET or None)
    sales = Sale.objects.select_related("cashier", "cash_session").prefetch_related("payments").order_by("-created_at", "-pk")
    if form.is_bound and form.is_valid():
        values = form.cleaned_data
        if values["number"]:
            sales = sales.filter(number__icontains=values["number"].strip())
        if values["date_from"]:
            day_start = timezone.make_aware(datetime.combine(values["date_from"], time.min))
            sales = sales.filter(created_at__gte=day_start)
        if values["date_to"]:
            day_after_end = timezone.make_aware(datetime.combine(values["date_to"] + timedelta(days=1), time.min))
            sales = sales.filter(created_at__lt=day_after_end)
        if values["cashier"]:
            sales = sales.filter(cashier=values["cashier"])
    return render(request, "core/sale_history.html", {"form": form, "sales": sales[:200]})


@owner_or_cashier_required
def sale_detail(request, sale_id):
    sale = get_object_or_404(Sale.objects.select_related("cashier", "cash_session", "voided_by", "void_approved_by")
                             .prefetch_related("items", "payments"), pk=sale_id)
    void_form = SaleVoidForm(request.POST or None)
    if request.method == "POST":
        if void_form.is_valid():
            try:
                status, approver = void_sale(
                    sale_id=sale.pk, user=request.user, pin=void_form.cleaned_data["pin"],
                    reason=void_form.cleaned_data["reason"], refund_method=void_form.cleaned_data["refund_method"],
                )
            except ValidationError as error:
                messages.error(request, error.messages[0] if hasattr(error, "messages") else str(error))
            else:
                if status == "ok":
                    messages.success(request, f"Transaksi {sale.number} dibatalkan dengan persetujuan {approver.username}.")
                    return redirect("sale_detail", sale_id=sale.pk)
                if status == "locked":
                    log_activity(user=request.user, activity="kasir.void.pin.akun_dikunci",
                                 object_type="void", object_id=sale.pk,
                                 changes={"percobaan_gagal": 5, "durasi_kunci_menit": 15})
                    messages.error(request, "Akun dikunci 15 menit karena terlalu banyak percobaan PIN yang salah.")
                else:
                    request.user.refresh_from_db(fields=("discount_pin_failed_attempts",))
                    log_activity(user=request.user, activity="kasir.void.pin_gagal", object_type="void",
                                 object_id=sale.pk,
                                 changes={"percobaan_gagal": request.user.discount_pin_failed_attempts})
                    messages.error(request, "PIN Pemilik salah. Transaksi belum dibatalkan.")
        else:
            messages.error(request, "Periksa alasan, PIN, dan metode pengembalian.")
    sale.refresh_from_db()
    return render(request, "core/sale_detail.html", {"sale": sale, "void_form": void_form,
        "can_void": sale.status == Sale.Status.COMPLETED and sale.cash_session.is_open})


@owner_required
def cash_entry(request, entry_type):
    if entry_type not in {"income", "expense"}:
        raise Http404
    model = Income if entry_type == "income" else Expense
    form = CashEntryForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        values = form.cleaned_data
        try:
            record_cash_entry(entry_type=entry_type, entry_date=values["date"], category=values["category"],
                amount=values["amount"], description=values["description"],
                payment_method=values["payment_method"], user=request.user)
        except ValidationError as error:
            form.add_error(None, error.messages[0] if hasattr(error, "messages") else str(error))
        else:
            messages.success(request, "Pemasukan berhasil dicatat." if entry_type == "income"
                             else "Pengeluaran berhasil dicatat.")
            return redirect("income_entry" if entry_type == "income" else "expense_entry")
    entries = model.objects.select_related("user", "cash_session").order_by("-date", "-pk")[:100]
    return render(request, "core/cash_entry.html", {"form": form, "entries": entries, "entry_type": entry_type})


def _cash_report_context(request):
    form = CashReportFilterForm(request.GET or None)
    if request.GET:
        valid = form.is_valid()
        values = form.cleaned_data if valid else {}
    else:
        valid = True
        values = form.initial
    start = values.get("date_from")
    end = values.get("date_to")
    sessions = CashSession.objects.select_related("opened_by", "closed_by").order_by("opened_at", "pk")
    if start:
        sessions = sessions.filter(opened_at__gte=timezone.make_aware(datetime.combine(start, time.min)))
    if end:
        sessions = sessions.filter(opened_at__lt=timezone.make_aware(datetime.combine(end + timedelta(days=1), time.min)))
    rows = []
    totals = {key: Decimal("0.00") for key in ("cash_in", "cash_out", "net_flow", "sales_cash", "change", "refunds", "incomes", "expenses")}
    if valid:
        for session in sessions:
            summary = calculate_session_cash(session)
            for key in totals:
                totals[key] += summary[key]
            rows.append({"session": session, "summary": summary,
                "expected_balance": session.expected_balance if not session.is_open and session.expected_balance is not None
                    else summary["expected_balance"],
                "physical_cash": session.physical_cash, "difference": session.difference})
    return {"form": form, "rows": rows, "totals": totals, "valid": valid,
            "date_from": start, "date_to": end}


@owner_required
def cash_report(request):
    return render(request, "core/cash_report.html", _cash_report_context(request))


def _sales_report_context(request):
    form = SalesReportFilterForm(request.GET or None)
    if request.GET:
        valid = form.is_valid()
        values = form.cleaned_data if valid else {}
        period = values.get("period")
    else:
        valid = True
        values = {"period": "daily"}
        period = "daily"

    today = timezone.localtime(timezone.now(), JAKARTA_TIME_ZONE).date()
    start = end = None
    if valid:
        if period == "daily":
            start = end = today
        elif period == "weekly":
            start = today - timedelta(days=today.weekday())
            end = start + timedelta(days=6)
        elif period == "monthly":
            start = today.replace(day=1)
            end = today.replace(day=monthrange(today.year, today.month)[1])
        elif period == "custom":
            start, end = values.get("date_from"), values.get("date_to")

    sales = Sale.objects.select_related("cashier").prefetch_related("payments").order_by("-created_at", "-pk")
    if valid and start and end:
        start_at = timezone.make_aware(datetime.combine(start, time.min), JAKARTA_TIME_ZONE)
        day_after_end = timezone.make_aware(datetime.combine(end + timedelta(days=1), time.min), JAKARTA_TIME_ZONE)
        sales = sales.filter(created_at__gte=start_at, created_at__lt=day_after_end)
    else:
        sales = Sale.objects.none()

    rows = []
    net_sales = Decimal("0.00")
    total_discounts = Decimal("0.00")
    completed_count = 0
    void_count = 0
    for sale in sales:
        discount = sale.product_discount + sale.transaction_discount + sale.special_discount
        methods = ", ".join(dict.fromkeys(payment.get_method_display() for payment in sale.payments.all())) or "—"
        rows.append({"sale": sale, "discount": discount, "payment_methods": methods})
        if sale.status == Sale.Status.COMPLETED:
            completed_count += 1
            net_sales += sale.total
            total_discounts += discount
        else:
            void_count += 1
    return {
        "form": form, "rows": rows, "valid": valid, "period": period,
        "date_from": start, "date_to": end, "net_sales": net_sales,
        "total_discounts": total_discounts, "completed_count": completed_count, "void_count": void_count,
    }


@owner_required
def sales_report(request):
    return render(request, "core/sales_report.html", _sales_report_context(request))


def _profit_report_context(request):
    form = SalesReportFilterForm(request.GET or None)
    if request.GET:
        valid = form.is_valid()
        values = form.cleaned_data if valid else {}
        period = values.get("period")
    else:
        valid = True
        values = {"period": "daily"}
        period = "daily"

    today = timezone.localtime(timezone.now(), JAKARTA_TIME_ZONE).date()
    start = end = None
    if valid:
        if period == "daily":
            start = end = today
        elif period == "weekly":
            start = today - timedelta(days=today.weekday())
            end = start + timedelta(days=6)
        elif period == "monthly":
            start = today.replace(day=1)
            end = today.replace(day=monthrange(today.year, today.month)[1])
        elif period == "custom":
            start, end = values.get("date_from"), values.get("date_to")

    metrics = _profit_metrics_for_period(start, end) if valid and start and end else _empty_profit_metrics()
    return {
        "form": form, "valid": valid, "period": period, "date_from": start, "date_to": end,
        **{key: value for key, value in metrics.items() if key != "sales"},
    }


@owner_required
def profit_report(request):
    return render(request, "core/profit_report.html", _profit_report_context(request))


def _empty_profit_metrics():
    return {"sales": Sale.objects.none(), "net_sales": Decimal("0.00"),
            "hpp_total": Decimal("0.00"), "gross_profit": Decimal("0.00"),
            "operating_expenses": Decimal("0.00"), "net_profit": Decimal("0.00"),
            "best_sellers": []}


def _profit_metrics_for_period(start, end):
    """Shared snapshot-based profitability calculation for reports and dashboard."""
    start_at = timezone.make_aware(datetime.combine(start, time.min), JAKARTA_TIME_ZONE)
    day_after_end = timezone.make_aware(datetime.combine(end + timedelta(days=1), time.min), JAKARTA_TIME_ZONE)
    sales = list(Sale.objects.filter(status=Sale.Status.COMPLETED, created_at__gte=start_at,
        created_at__lt=day_after_end).prefetch_related("items").order_by("-created_at", "-pk"))
    operating_expenses = Expense.objects.filter(date__gte=start, date__lte=end).aggregate(
        total=Sum("amount"))["total"] or Decimal("0.00")
    net_sales = Decimal("0.00")
    hpp_total = Decimal("0.00")
    best_sellers = {}
    for sale in sales:
        items = sorted(sale.items.all(), key=lambda item: item.pk)
        transaction_allocations = allocate_proportional_discount(
            sale.transaction_discount, items, [item.line_total for item in items]
        )
        after_transaction = [item.line_total - discount
                             for item, discount in zip(items, transaction_allocations)]
        special_allocations = allocate_proportional_discount(
            sale.special_discount, items, after_transaction
        )
        net_sales += sale.total
        for item, transaction_share, special_share in zip(items, transaction_allocations, special_allocations):
            item_revenue = item.line_total - transaction_share - special_share
            item_hpp = Decimal(item.quantity) * item.average_cost_snapshot
            hpp_total += item_hpp
            product = best_sellers.setdefault(item.product_id, {
                "product_id": item.product_id, "name": item.product_name,
                "quantity": 0, "revenue": Decimal("0.00"),
                "hpp": Decimal("0.00"), "gross_profit": Decimal("0.00"),
            })
            product["quantity"] += item.quantity
            product["revenue"] += item_revenue
            product["hpp"] += item_hpp
            product["gross_profit"] += item_revenue - item_hpp

    gross_profit = net_sales - hpp_total
    net_profit = gross_profit - operating_expenses
    ranked_products = sorted(best_sellers.values(), key=lambda product: (
        -product["quantity"], -product["revenue"], product["name"].casefold(), product["product_id"]
    ))
    return {"sales": sales, "net_sales": net_sales, "hpp_total": hpp_total,
            "gross_profit": gross_profit, "operating_expenses": operating_expenses,
            "net_profit": net_profit, "best_sellers": ranked_products}


def _stock_report_context(request):
    form = StockReportFilterForm(request.GET or None)
    if request.GET:
        valid = form.is_valid()
        values = form.cleaned_data if valid else {}
        period = values.get("period")
    else:
        valid = True
        values = {"period": "daily"}
        period = "daily"

    today = timezone.localtime(timezone.now(), JAKARTA_TIME_ZONE).date()
    start = end = None
    if valid:
        if period == "daily":
            start = end = today
        elif period == "weekly":
            start = today - timedelta(days=today.weekday())
            end = start + timedelta(days=6)
        elif period == "monthly":
            start = today.replace(day=1)
            end = today.replace(day=monthrange(today.year, today.month)[1])
        elif period == "custom":
            start, end = values.get("date_from"), values.get("date_to")

    products = Product.objects.select_related("category").order_by("name", "pk")
    inventory_rows = []
    inventory_value = Decimal("0.00")
    for product in products:
        value = Decimal(product.stock) * product.average_cost
        inventory_value += value
        inventory_rows.append({"product": product, "inventory_value": value,
            "is_low": product.stock <= product.minimum_stock})

    movements = StockMovement.objects.none()
    if valid and start and end:
        movements = StockMovement.objects.filter(movement_date__gte=start, movement_date__lte=end)
        movements = movements.select_related("product", "user").order_by("-movement_date", "-created_at", "-pk")
    return {
        "form": form, "valid": valid, "period": period, "date_from": start, "date_to": end,
        "products": inventory_rows, "inventory_value": inventory_value, "movements": movements,
    }


@owner_required
def stock_report(request):
    return render(request, "core/stock_report.html", _stock_report_context(request))


@owner_required
def report_export(request, report_type, file_format):
    builders = {
        "sales": _sales_report_context,
        "profit": _profit_report_context,
        "best_sellers": _profit_report_context,
        "stock": _stock_report_context,
        "cash": _cash_report_context,
    }
    if report_type not in builders or file_format not in {"pdf", "xlsx"}:
        raise Http404("Ekspor laporan tidak ditemukan.")
    context = builders[report_type](request)
    if not context["valid"]:
        return HttpResponseBadRequest("Filter laporan tidak valid.")
    store, _ = StoreProfile.objects.get_or_create(pk=1)
    title, summary, tables = report_export_data(report_type, context)
    if report_type == "best_sellers":
        title = "Laporan Produk Terlaris"
    period = _period_text(context)
    created_at = timezone.localtime(timezone.now(), JAKARTA_TIME_ZONE)
    if file_format == "pdf":
        content = make_pdf(store=store, title=title, period=period, summary=summary,
                           tables=tables, created_at=created_at)
        content_type = "application/pdf"
    else:
        content = make_xlsx(store=store, title=title, period=period, summary=summary,
                            tables=tables, created_at=created_at)
        content_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    date_from, date_to = context.get("date_from"), context.get("date_to")
    date_suffix = f"-{date_from:%Y%m%d}-{date_to:%Y%m%d}" if date_from and date_to else ""
    response = HttpResponse(content, content_type=content_type)
    response["Content-Disposition"] = f'attachment; filename="{report_type}{date_suffix}.{file_format}"'
    return response


def _change_cart_quantity(cart, product_id, quantity, *, replace=False):
    """Apply a cart quantity change after rechecking active status and stock on the server."""
    with transaction.atomic():
        product = Product.objects.select_for_update().filter(pk=product_id, is_archived=False).first()
        if product is None:
            return cart, "Produk tidak ditemukan atau sudah diarsipkan dan tidak dapat dijual."
        current = cart.get(str(product.pk), 0)
        if not isinstance(current, int) or isinstance(current, bool) or current < 0:
            current = 0
        new_quantity = quantity if replace else current + quantity
        if new_quantity > product.stock:
            return cart, f"Stok {product.name} tidak mencukupi. Tersedia: {product.stock}."
        cart[str(product.pk)] = new_quantity
    return cart, None


@owner_required
def category_list(request):
    return render(request, "core/categories.html", {"categories": Category.objects.all()})


@owner_required
def category_create(request):
    form = CategoryForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                category = form.save()
        except IntegrityError:
            form.add_error("name", "Nama kategori sudah digunakan.")
        else:
            log_activity(user=request.user, activity="kategori.ditambahkan", object_type="kategori",
                         object_id=category.pk, changes={"nama": {"baru": category.name}})
            return redirect("category_list")
    return render(request, "core/category_form.html", {"form": form, "heading": "Tambah kategori"})


@owner_required
def category_edit(request, pk):
    category = get_object_or_404(Category, pk=pk)
    form = CategoryForm(request.POST or None, instance=category)
    if request.method == "POST" and form.is_valid():
        old_name = category.name
        try:
            with transaction.atomic():
                category = form.save()
        except IntegrityError:
            form.add_error("name", "Nama kategori sudah digunakan.")
        else:
            log_activity(user=request.user, activity="kategori.diubah", object_type="kategori",
                         object_id=category.pk,
                         changes={"nama": {"lama": old_name, "baru": category.name}})
            return redirect("category_list")
    return render(request, "core/category_form.html", {"form": form, "heading": "Ubah kategori", "category": category})


@owner_required
def category_archive(request, pk):
    category = get_object_or_404(Category, pk=pk)
    if request.method == "POST" and not category.is_archived:
        category.is_archived = True
        category.save(update_fields=("is_archived",))
        log_activity(user=request.user, activity="kategori.diarsipkan", object_type="kategori",
                     object_id=category.pk, changes={"nama": category.name, "status": "diarsipkan"})
    return redirect("category_list")


def _product_audit_data(product):
    return {
        "sku": product.sku,
        "barcode": product.barcode,
        "nama": product.name,
        "kategori": product.category.name,
        "satuan": product.unit,
        "harga_beli": str(product.purchase_price),
        "harga_jual": str(product.selling_price),
        "stok_minimum": product.minimum_stock,
    }


def _write_price_history(*, product, user, old_purchase_price=None, old_selling_price=None):
    entries = []
    for kind, old_price, new_price in (
        (PriceHistory.PriceKind.PURCHASE, old_purchase_price, product.purchase_price),
        (PriceHistory.PriceKind.SELLING, old_selling_price, product.selling_price),
    ):
        if old_price is None or old_price != new_price:
            entries.append(PriceHistory(
                product=product,
                price_kind=kind,
                user=user,
                actor_username=user.get_username(),
                old_price=old_price,
                new_price=new_price,
            ))
    if entries:
        PriceHistory.objects.bulk_create(entries)


@owner_required
def product_list(request):
    products = Product.objects.select_related("category").all()
    return render(request, "core/products.html", {"products": products})


@owner_required
def low_stock_list(request):
    products = _low_stock_products()
    return render(request, "core/low_stock.html", {"products": products})


def _low_stock_products():
    return Product.objects.filter(
        is_archived=False,
        stock__lte=F("minimum_stock"),
    ).select_related("category").order_by("stock", "name", "pk")


def _warn_if_low_stock(request, product_id):
    product = Product.objects.filter(pk=product_id, is_archived=False).only(
        "name", "stock", "minimum_stock"
    ).first()
    if product and product.stock <= product.minimum_stock:
        messages.warning(
            request,
            f"Peringatan stok menipis: {product.name}, tersisa {product.stock} "
            f"(batas minimum {product.minimum_stock}).",
        )


@owner_required
def product_create(request):
    form = ProductForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                product = form.save()
                _write_price_history(product=product, user=request.user)
        except IntegrityError:
            form.add_error(None, "SKU atau barcode sudah digunakan.")
        else:
            log_activity(user=request.user, activity="produk.ditambahkan", object_type="produk",
                         object_id=product.pk, changes={"baru": _product_audit_data(product)})
            return redirect("product_list")
    return render(request, "core/product_form.html", {"form": form, "heading": "Tambah produk"})


@owner_required
def product_edit(request, pk):
    product = get_object_or_404(Product.objects.select_related("category"), pk=pk)
    form = ProductForm(request.POST or None, instance=product)
    old_data = _product_audit_data(product)
    old_purchase_price = product.purchase_price
    old_selling_price = product.selling_price
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                product = form.save()
                _write_price_history(
                    product=product,
                    user=request.user,
                    old_purchase_price=old_purchase_price,
                    old_selling_price=old_selling_price,
                )
        except IntegrityError:
            form.add_error(None, "SKU atau barcode sudah digunakan.")
        else:
            log_activity(user=request.user, activity="produk.diubah", object_type="produk",
                         object_id=product.pk,
                         changes={"lama": old_data, "baru": _product_audit_data(product)})
            return redirect("product_list")
    return render(request, "core/product_form.html", {"form": form, "heading": "Ubah produk", "product": product})


@owner_required
def product_archive(request, pk):
    return _set_product_archive(request, pk, archived=True)


@owner_required
def product_activate(request, pk):
    return _set_product_archive(request, pk, archived=False)


def _set_product_archive(request, pk, *, archived):
    product = get_object_or_404(Product, pk=pk)
    if request.method == "POST" and product.is_archived != archived:
        product.is_archived = archived
        product.save(update_fields=("is_archived",))
        activity = "produk.diarsipkan" if archived else "produk.diaktifkan_kembali"
        status = "diarsipkan" if archived else "aktif"
        log_activity(user=request.user, activity=activity, object_type="produk",
                     object_id=product.pk, changes={"sku": product.sku, "status": status})
    return redirect("product_list")


@owner_required
def product_price_history(request, pk):
    product = get_object_or_404(Product, pk=pk)
    history = product.price_histories.select_related("user").all()
    return render(request, "core/product_price_history.html", {"product": product, "price_history": history})


@owner_required
def product_barcode_label(request, pk):
    error = ""
    if request.method == "POST":
        with transaction.atomic():
            product = get_object_or_404(Product.objects.select_for_update(), pk=pk)
            if product.barcode:
                error = "Produk sudah memiliki barcode. Barcode yang ada tidak diubah."
            else:
                for _ in range(10):
                    barcode = f"INT{secrets.token_hex(6).upper()}"
                    if Product.objects.filter(barcode=barcode).exists():
                        continue
                    try:
                        with transaction.atomic():
                            product.barcode = barcode
                            product.barcode_source = Product.BarcodeSource.INTERNAL
                            product.save(update_fields=("barcode", "barcode_source"))
                            log_activity(
                                user=request.user,
                                activity="produk.barcode_internal.dibuat",
                                object_type="produk",
                                object_id=product.pk,
                                changes={"barcode": {"baru": barcode}, "jenis": "internal"},
                            )
                    except IntegrityError:
                        product.refresh_from_db(fields=("barcode",))
                        if product.barcode:
                            error = "Produk sudah memiliki barcode. Barcode yang ada tidak diubah."
                            break
                        continue
                    break
                else:
                    error = "Barcode unik tidak berhasil dibuat. Silakan coba lagi."
        product = get_object_or_404(Product, pk=pk)
        if product.barcode and not error:
            return redirect("product_barcode_label", pk=product.pk)

    product = get_object_or_404(Product, pk=pk)
    return render(request, "core/product_barcode_label.html", {
        "product": product,
        "barcode_svg": code39_svg(product.barcode) if product.barcode else "",
        "is_internal_barcode": product.barcode_source == Product.BarcodeSource.INTERNAL,
        "error": error,
    })


@stock_in_required
def stock_in_create(request):
    form = StockInForm(request.POST or None)
    price_by_product = {
        str(product.pk): str(product.purchase_price)
        for product in Product.objects.filter(is_archived=False).only("pk", "purchase_price")
    }
    if request.method == "POST" and form.is_valid():
        values = form.cleaned_data
        submission_key = values["idempotency_key"]
        try:
            with transaction.atomic():
                duplicate = StockMovement.objects.filter(idempotency_key=submission_key).first()
                if duplicate:
                    messages.info(request, "Permintaan stok masuk ini sudah diproses.")
                    return redirect("stock_in_create")

                product = Product.objects.select_for_update().get(pk=values["product"].pk)
                old_stock = product.stock
                old_average_cost = product.average_cost
                old_purchase_price = product.purchase_price
                quantity = values["quantity"]
                unit_price = values["unit_purchase_price"]
                movement = apply_stock_movement(
                    product_id=product.pk,
                    movement_type=StockMovement.MovementType.INBOUND,
                    quantity=quantity,
                    reason=values["description"].strip() or "Stok masuk",
                    reference=f"stok-masuk:{submission_key}",
                    movement_date=values["movement_date"],
                    idempotency_key=submission_key,
                    user=request.user,
                )

                weighted_value = (
                    Decimal(old_stock) * old_average_cost + Decimal(quantity) * unit_price
                )
                new_average_cost = (weighted_value / Decimal(movement.stock_after)).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                product.refresh_from_db()
                product.purchase_price = unit_price
                product.average_cost = new_average_cost
                product.save(update_fields=("purchase_price", "average_cost"))

                if old_purchase_price != unit_price:
                    PriceHistory.objects.create(
                        product=product,
                        price_kind=PriceHistory.PriceKind.PURCHASE,
                        user=request.user,
                        actor_username=request.user.get_username(),
                        old_price=old_purchase_price,
                        new_price=unit_price,
                    )

                log_activity(
                    user=request.user,
                    activity="stok.masuk.dicatat",
                    object_type="produk",
                    object_id=product.pk,
                    changes={
                        "sku": product.sku,
                        "jumlah": quantity,
                        "stok_sebelum": movement.stock_before,
                        "stok_sesudah": movement.stock_after,
                        "harga_beli_per_unit": str(unit_price),
                        "hpp_rata_rata": str(new_average_cost),
                        "tanggal": values["movement_date"].isoformat(),
                        "referensi": movement.reference,
                    },
                )
        except IntegrityError:
            if StockMovement.objects.filter(idempotency_key=submission_key).exists():
                messages.info(request, "Permintaan stok masuk ini sudah diproses.")
                return redirect("stock_in_create")
            raise
        except (InsufficientStockError, ValidationError) as error:
            form.add_error(None, str(error))
        else:
            messages.success(
                request,
                f"Stok {product.name} berhasil ditambah. Stok sekarang {movement.stock_after}.",
            )
            _warn_if_low_stock(request, product.pk)
            return redirect("stock_in_create")

    return render(request, "core/stock_in_form.html", {
        "form": form,
        "price_by_product": price_by_product,
    })


@owner_required
def stock_out_create(request):
    form = StockOutForm(request.POST or None)
    stock_by_product = {
        str(product.pk): product.stock
        for product in Product.objects.only("pk", "stock")
    }
    if request.method == "POST" and form.is_valid():
        values = form.cleaned_data
        submission_key = values["idempotency_key"]
        try:
            with transaction.atomic():
                if StockMovement.objects.filter(idempotency_key=submission_key).exists():
                    messages.info(request, "Permintaan stok keluar ini sudah diproses.")
                    return redirect("stock_out_create")

                product = values["product"]
                quantity = values["quantity"]
                movement = apply_stock_movement(
                    product_id=product.pk,
                    movement_type=StockMovement.MovementType.OUTBOUND,
                    quantity=-quantity,
                    reason=values["reason"],
                    reference=f"stok-keluar:{submission_key}",
                    idempotency_key=submission_key,
                    user=request.user,
                )
                log_activity(
                    user=request.user,
                    activity="stok.keluar.dicatat",
                    object_type="produk",
                    object_id=product.pk,
                    changes={
                        "sku": product.sku,
                        "jumlah": quantity,
                        "stok_sebelum": movement.stock_before,
                        "stok_sesudah": movement.stock_after,
                        "alasan": values["reason"],
                        "referensi": movement.reference,
                    },
                )
        except IntegrityError:
            if StockMovement.objects.filter(idempotency_key=submission_key).exists():
                messages.info(request, "Permintaan stok keluar ini sudah diproses.")
                return redirect("stock_out_create")
            raise
        except (InsufficientStockError, ValidationError) as error:
            form.add_error(None, str(error))
        else:
            messages.success(
                request,
                f"Stok {product.name} berhasil dikeluarkan. Stok sekarang {movement.stock_after}.",
            )
            _warn_if_low_stock(request, product.pk)
            return redirect("stock_out_create")

    return render(request, "core/stock_out_form.html", {
        "form": form,
        "stock_by_product": stock_by_product,
    })


@owner_required
def stock_adjustment_create(request):
    form = StockAdjustmentForm(request.POST or None)
    stock_by_product = {
        str(product.pk): product.stock
        for product in Product.objects.only("pk", "stock")
    }
    if request.method == "POST" and form.is_valid():
        values = form.cleaned_data
        submission_key = values["idempotency_key"]
        try:
            with transaction.atomic():
                if StockMovement.objects.filter(idempotency_key=submission_key).exists():
                    messages.info(request, "Permintaan penyesuaian ini sudah diproses.")
                    return redirect("stock_adjustment_create")

                product = Product.objects.select_for_update().get(pk=values["product"].pk)
                delta = values["actual_stock"] - product.stock
                if delta == 0:
                    raise ValidationError("Stok aktual sama dengan stok sistem; tidak ada perubahan untuk dicatat.")
                movement = apply_stock_movement(
                    product_id=product.pk,
                    movement_type=StockMovement.MovementType.ADJUSTMENT,
                    quantity=delta,
                    reason=values["reason"],
                    reference=f"penyesuaian:{submission_key}",
                    idempotency_key=submission_key,
                    user=request.user,
                )
                log_activity(
                    user=request.user,
                    activity="stok.disesuaikan",
                    object_type="produk",
                    object_id=product.pk,
                    changes={
                        "sku": product.sku,
                        "stok_sistem": movement.stock_before,
                        "stok_aktual": values["actual_stock"],
                        "selisih": delta,
                        "alasan": values["reason"],
                        "referensi": movement.reference,
                    },
                )
        except IntegrityError:
            if StockMovement.objects.filter(idempotency_key=submission_key).exists():
                messages.info(request, "Permintaan penyesuaian ini sudah diproses.")
                return redirect("stock_adjustment_create")
            raise
        except (InsufficientStockError, ValidationError) as error:
            form.add_error(None, str(error))
        else:
            messages.success(
                request,
                f"Stok {product.name} disesuaikan menjadi {movement.stock_after}.",
            )
            _warn_if_low_stock(request, product.pk)
            return redirect("stock_adjustment_create")

    return render(request, "core/stock_adjustment_form.html", {
        "form": form,
        "stock_by_product": stock_by_product,
    })
