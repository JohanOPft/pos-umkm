from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView
from decimal import Decimal
import secrets
from django.shortcuts import get_object_or_404, redirect, render
from django import forms
from django.db import IntegrityError, transaction
from django.db.models import Q

from core.audit import log_activity
from core.barcodes import code39_svg
from core.models import ActivityLog, Category, PriceHistory, Product
from core.permissions import owner_required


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
    purchase_price = forms.DecimalField(label="Harga beli", min_value=Decimal("0"), max_digits=14,
                                        decimal_places=2, widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.01"}))
    selling_price = forms.DecimalField(label="Harga jual", min_value=Decimal("0"), max_digits=14,
                                       decimal_places=2, widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.01"}))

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


@login_required
def beranda(request):
    return render(request, "core/beranda.html")


class AuditLoginView(LoginView):
    template_name = "registration/login.html"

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
