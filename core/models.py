from django.contrib.auth.base_user import BaseUserManager
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import AbstractUser
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models
from django.core.exceptions import ValidationError
from django.conf import settings
from django.utils import timezone


class UserManager(BaseUserManager):
    use_in_migrations = True

    def _create_user(self, username, email=None, password=None, **extra_fields):
        if not username:
            raise ValueError("Nama pengguna wajib diisi.")
        user = self.model(username=username, email=self.normalize_email(email), **extra_fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_user(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        return self._create_user(username, email, password, **extra_fields)

    def create_superuser(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault("role", User.Role.OWNER)
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        if extra_fields.get("is_staff") is not True or extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser harus memiliki is_staff dan is_superuser.")
        return self._create_user(username, email, password, **extra_fields)


class User(AbstractUser):
    class Role(models.TextChoices):
        OWNER = "owner", "Pemilik"
        CASHIER = "cashier", "Kasir"

    role = models.CharField(max_length=10, choices=Role.choices, default=Role.OWNER)
    owner_pin_hash = models.CharField(max_length=128, blank=True)
    discount_pin_failed_attempts = models.PositiveSmallIntegerField(default=0, editable=False)
    discount_pin_window_started_at = models.DateTimeField(null=True, blank=True, editable=False)
    discount_pin_locked_until = models.DateTimeField(null=True, blank=True, editable=False)
    can_receive_stock = models.BooleanField(
        default=False,
        verbose_name="Diizinkan melakukan stok masuk",
        help_text="Digunakan untuk memberikan izin stok masuk kepada akun Kasir.",
    )
    cashier_slot = models.CharField(max_length=10, unique=True, null=True, blank=True, editable=False)

    objects = UserManager()

    def save(self, *args, **kwargs):
        # NULL unik diperbolehkan berulang di MariaDB, sedangkan nilai tetap ini
        # menjamin hanya satu akun ber-role Kasir pada tingkat basis data.
        self.cashier_slot = "kasir" if self.role == self.Role.CASHIER else None
        if self.role == self.Role.CASHIER:
            self.owner_pin_hash = ""
            self.can_receive_stock = bool(self.can_receive_stock)
        else:
            self.can_receive_stock = False
        super().save(*args, **kwargs)

    def set_owner_pin(self, pin):
        if self.role != self.Role.OWNER:
            raise ValueError("PIN hanya dapat ditetapkan untuk akun Pemilik.")
        self.owner_pin_hash = make_password(str(pin))

    def check_owner_pin(self, pin):
        return self.role == self.Role.OWNER and bool(self.owner_pin_hash) and check_password(
            str(pin), self.owner_pin_hash
        )

    @property
    def can_stock_in(self):
        return self.role == self.Role.OWNER or (
            self.role == self.Role.CASHIER and self.can_receive_stock
        )

    def __str__(self):
        return f"{self.username} ({self.get_role_display()})"


class ActivityLog(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="activity_logs",
    )
    actor_username = models.CharField(max_length=150, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    activity = models.CharField(max_length=100)
    object_type = models.CharField(max_length=100, blank=True)
    object_id = models.CharField(max_length=100, blank=True)
    changes = models.JSONField(default=dict, encoder=DjangoJSONEncoder, blank=True)

    class Meta:
        ordering = ("-created_at", "-pk")
        verbose_name = "log aktivitas"
        verbose_name_plural = "log aktivitas"

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M:%S} — {self.actor_username} — {self.activity}"


class CashSession(models.Model):
    """One daily cash drawer session; nullable unique slot enforces one open row in DB."""
    opened_at = models.DateTimeField(default=timezone.now)
    closed_at = models.DateTimeField(null=True, blank=True)
    opening_balance = models.DecimalField("Modal awal", max_digits=14, decimal_places=2)
    expected_balance = models.DecimalField("Saldo seharusnya", max_digits=14, decimal_places=2, null=True, blank=True)
    physical_cash = models.DecimalField("Uang fisik", max_digits=14, decimal_places=2, null=True, blank=True)
    difference = models.DecimalField("Selisih kas", max_digits=14, decimal_places=2, null=True, blank=True)
    opened_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="cash_sessions_opened")
    closed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="cash_sessions_closed")
    open_slot = models.CharField(max_length=8, unique=True, null=True, blank=True, editable=False)

    class Meta:
        ordering = ("-opened_at", "-pk")

    def save(self, *args, **kwargs):
        self.open_slot = "open" if self.closed_at is None else None
        super().save(*args, **kwargs)

    @property
    def is_open(self):
        return self.closed_at is None


class CashRecord(models.Model):
    class PaymentMethod(models.TextChoices):
        CASH = "cash", "Tunai"
        NON_CASH = "non_cash", "Non-tunai"

    date = models.DateField("Tanggal", default=timezone.localdate, db_index=True)
    category = models.CharField("Kategori", max_length=100)
    amount = models.DecimalField("Nominal", max_digits=14, decimal_places=2)
    description = models.CharField("Keterangan", max_length=255)
    payment_method = models.CharField("Metode", max_length=10, choices=PaymentMethod.choices)
    cash_session = models.ForeignKey(CashSession, on_delete=models.PROTECT, null=True, blank=True,
        related_name="%(class)s_records")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name="%(class)s_records")
    actor_username = models.CharField(max_length=150)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        abstract = True


class Income(CashRecord):
    class Meta:
        ordering = ("-date", "-pk")
        verbose_name = "pemasukan"
        verbose_name_plural = "pemasukan"
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="income_amount_positive"),
            models.CheckConstraint(condition=(models.Q(payment_method="cash", cash_session__isnull=False)
                | models.Q(payment_method="non_cash", cash_session__isnull=True)), name="income_session_matches_method"),
        ]


class Expense(CashRecord):
    class Meta:
        ordering = ("-date", "-pk")
        verbose_name = "pengeluaran"
        verbose_name_plural = "pengeluaran"
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="expense_amount_positive"),
            models.CheckConstraint(condition=(models.Q(payment_method="cash", cash_session__isnull=False)
                | models.Q(payment_method="non_cash", cash_session__isnull=True)), name="expense_session_matches_method"),
        ]


class Sale(models.Model):
    class Status(models.TextChoices):
        COMPLETED = "completed", "Selesai"
        VOID = "void", "Dibatalkan"

    class RefundMethod(models.TextChoices):
        CASH = "cash", "Tunai"
        QRIS = "qris", "QRIS"

    number = models.CharField(max_length=32, unique=True)
    idempotency_key = models.UUIDField(unique=True)
    cash_session = models.ForeignKey(CashSession, on_delete=models.PROTECT, related_name="sales")
    cashier = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sales")
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    subtotal = models.DecimalField(max_digits=14, decimal_places=2)
    product_discount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    transaction_discount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    special_discount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=14, decimal_places=2)
    change = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.COMPLETED, db_index=True)
    void_reason = models.CharField(max_length=255, blank=True)
    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                  related_name="sales_voided")
    void_approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                         related_name="sales_void_approved")
    refund_method = models.CharField(max_length=8, choices=RefundMethod.choices, blank=True)


class SaleItem(models.Model):
    sale = models.ForeignKey(Sale, on_delete=models.PROTECT, related_name="items")
    product = models.ForeignKey("core.Product", on_delete=models.PROTECT, related_name="sale_items")
    product_name = models.CharField(max_length=150)
    quantity = models.PositiveIntegerField()
    selling_price_snapshot = models.DecimalField(max_digits=14, decimal_places=2)
    average_cost_snapshot = models.DecimalField(max_digits=14, decimal_places=2)
    product_discount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    line_total = models.DecimalField(max_digits=14, decimal_places=2)


class Payment(models.Model):
    class Method(models.TextChoices):
        CASH = "cash", "Tunai"
        QRIS = "qris", "QRIS"

    sale = models.ForeignKey(Sale, on_delete=models.PROTECT, related_name="payments")
    method = models.CharField(max_length=8, choices=Method.choices)
    amount = models.DecimalField(max_digits=14, decimal_places=2)


class StoreProfile(models.Model):
    """Editable identity printed on receipts; the application uses row with pk=1."""
    name = models.CharField("Nama toko", max_length=150, default="POS UMKM")
    address = models.CharField("Alamat toko", max_length=255, blank=True)
    phone = models.CharField("Telepon toko", max_length=40, blank=True)

    class Meta:
        verbose_name = "identitas toko"
        verbose_name_plural = "identitas toko"


class Category(models.Model):
    name = models.CharField("Nama kategori", max_length=100)
    name_key = models.CharField(max_length=300, unique=True, editable=False)
    is_archived = models.BooleanField("Diarsipkan", default=False)

    class Meta:
        ordering = ("name", "pk")
        verbose_name = "kategori"
        verbose_name_plural = "kategori"

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.name = self.name.strip()
        self.name_key = self.name.casefold()
        super().save(*args, **kwargs)


class ProductQuerySet(models.QuerySet):
    def update(self, **kwargs):
        if "stock" in kwargs:
            raise ValidationError("Stok hanya boleh diubah melalui layanan pergerakan stok.")
        return super().update(**kwargs)

    def bulk_update(self, objs, fields, batch_size=None):
        if "stock" in fields:
            raise ValidationError("Stok hanya boleh diubah melalui layanan pergerakan stok.")
        return super().bulk_update(objs, fields, batch_size=batch_size)

    def bulk_create(self, objs, **kwargs):
        objs = list(objs)
        if any(obj.stock for obj in objs):
            raise ValidationError("Produk harus dibuat dengan stok nol; gunakan layanan pergerakan stok.")
        return super().bulk_create(objs, **kwargs)


class Product(models.Model):
    class BarcodeSource(models.TextChoices):
        MANUFACTURER = "manufacturer", "Pabrikan"
        INTERNAL = "internal", "Internal toko"

    sku = models.CharField("SKU", max_length=64, unique=True)
    sku_key = models.CharField(max_length=192, unique=True, editable=False)
    barcode = models.CharField("Barcode", max_length=100, unique=True, null=True, blank=True)
    barcode_source = models.CharField(max_length=12, choices=BarcodeSource.choices, blank=True, default="", editable=False)
    name = models.CharField("Nama produk", max_length=150)
    category = models.ForeignKey(Category, verbose_name="Kategori", on_delete=models.PROTECT,
                                 related_name="products")
    unit = models.CharField("Satuan", max_length=30, default="pcs")
    purchase_price = models.DecimalField("Harga beli", max_digits=14, decimal_places=2, default=0)
    selling_price = models.DecimalField("Harga jual", max_digits=14, decimal_places=2, default=0)
    average_cost = models.DecimalField("HPP rata-rata", max_digits=14, decimal_places=2, default=0, editable=False)
    stock = models.PositiveIntegerField("Stok", default=0, editable=False)
    minimum_stock = models.PositiveIntegerField("Stok minimum", default=0)
    is_archived = models.BooleanField("Diarsipkan", default=False)

    objects = ProductQuerySet.as_manager()

    class Meta:
        ordering = ("name", "pk")
        verbose_name = "produk"
        verbose_name_plural = "produk"
        constraints = [
            models.CheckConstraint(condition=models.Q(purchase_price__gte=0), name="product_purchase_price_nonnegative"),
            models.CheckConstraint(condition=models.Q(selling_price__gte=0), name="product_selling_price_nonnegative"),
        ]

    def __str__(self):
        return f"{self.name} ({self.sku})"

    def save(self, *args, _stock_service=False, **kwargs):
        if not _stock_service:
            if self._state.adding and self.stock:
                raise ValidationError("Produk harus dibuat dengan stok nol; gunakan layanan pergerakan stok.")
            if not self._state.adding:
                using = kwargs.get("using") or self._state.db
                original_stock = type(self)._base_manager.using(using).filter(pk=self.pk).values_list(
                    "stock", flat=True
                ).first()
                if original_stock is not None and original_stock != self.stock:
                    raise ValidationError("Stok hanya boleh diubah melalui layanan pergerakan stok.")
        self.sku = self.sku.strip()
        self.sku_key = self.sku.casefold()
        self.barcode = self.barcode.strip() or None if self.barcode is not None else None
        if not self.barcode:
            self.barcode_source = ""
        elif not self.barcode_source:
            self.barcode_source = self.BarcodeSource.MANUFACTURER
        super().save(*args, **kwargs)


class Discount(models.Model):
    class Scope(models.TextChoices):
        PRODUCT = "product", "Produk"
        TRANSACTION = "transaction", "Transaksi"

    class Kind(models.TextChoices):
        AMOUNT = "amount", "Nominal"
        PERCENT = "percent", "Persentase"

    scope = models.CharField("Berlaku untuk", max_length=12, choices=Scope.choices)
    product = models.ForeignKey(Product, on_delete=models.PROTECT, null=True, blank=True,
                                related_name="discounts", verbose_name="Produk")
    kind = models.CharField("Jenis diskon", max_length=8, choices=Kind.choices)
    value = models.DecimalField("Nilai diskon", max_digits=14, decimal_places=2)
    is_active = models.BooleanField("Aktif", default=True)
    target_slot = models.CharField(max_length=32, unique=True, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("scope", "product__name", "pk")
        constraints = [
            models.CheckConstraint(condition=models.Q(value__gte=0), name="discount_value_nonnegative"),
            models.CheckConstraint(
                condition=(~models.Q(kind="percent") | models.Q(value__lte=100)),
                name="discount_percent_at_most_100",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(scope="product", product__isnull=False)
                    | models.Q(scope="transaction", product__isnull=True)
                ),
                name="discount_scope_matches_product",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.scope == self.Scope.PRODUCT and self.product_id:
            self.target_slot = f"product:{self.product_id}"
        elif self.scope == self.Scope.TRANSACTION and self.product_id is None:
            self.target_slot = "transaction"
        else:
            raise ValidationError("Produk diskon harus sesuai dengan cakupan diskon.")
        super().save(*args, **kwargs)

    def __str__(self):
        target = self.product.name if self.product_id else "Transaksi"
        return f"{target} — {self.get_kind_display()} {self.value}"


class PriceHistory(models.Model):
    class PriceKind(models.TextChoices):
        PURCHASE = "purchase", "Harga beli"
        SELLING = "selling", "Harga jual"

    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="price_histories")
    price_kind = models.CharField("Jenis harga", max_length=10, choices=PriceKind.choices)
    changed_at = models.DateTimeField("Waktu perubahan", auto_now_add=True, db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name="price_history_entries")
    actor_username = models.CharField("Pengguna", max_length=150, blank=True)
    old_price = models.DecimalField("Harga lama", max_digits=14, decimal_places=2, null=True, blank=True)
    new_price = models.DecimalField("Harga baru", max_digits=14, decimal_places=2)

    class Meta:
        ordering = ("-changed_at", "-pk")
        verbose_name = "riwayat harga"
        verbose_name_plural = "riwayat harga"

    def __str__(self):
        return f"{self.product} — {self.get_price_kind_display()} — {self.changed_at:%Y-%m-%d %H:%M:%S}"


class ImmutableStockMovementQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError("Catatan pergerakan stok tidak dapat diubah.")

    def delete(self):
        raise ValidationError("Catatan pergerakan stok tidak dapat dihapus.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError("Catatan pergerakan stok tidak dapat diubah.")


class StockMovement(models.Model):
    class MovementType(models.TextChoices):
        OPENING = "opening", "Stok awal"
        INBOUND = "inbound", "Stok masuk"
        OUTBOUND = "outbound", "Stok keluar"
        SALE = "sale", "Penjualan"
        VOID = "void", "Pembatalan penjualan"
        ADJUSTMENT = "adjustment", "Penyesuaian"

    created_at = models.DateTimeField("Waktu", auto_now_add=True, db_index=True)
    movement_date = models.DateField("Tanggal pergerakan", default=timezone.localdate, db_index=True)
    product = models.ForeignKey(Product, verbose_name="Produk", on_delete=models.PROTECT,
                                related_name="stock_movements")
    movement_type = models.CharField("Jenis pergerakan", max_length=12, choices=MovementType.choices)
    quantity = models.IntegerField(
        "Perubahan jumlah stok",
        help_text="Selisih bertanda: positif menambah stok dan negatif mengurangi stok.",
    )
    stock_before = models.PositiveIntegerField("Stok sebelum")
    stock_after = models.PositiveIntegerField("Stok sesudah")
    reason = models.CharField("Alasan", max_length=255)
    reference = models.CharField("Referensi", max_length=100, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="Pengguna", on_delete=models.PROTECT,
                             related_name="stock_movements")
    actor_username = models.CharField("Nama pengguna", max_length=150)
    idempotency_key = models.UUIDField(null=True, blank=True, unique=True, editable=False)

    objects = ImmutableStockMovementQuerySet.as_manager()

    class Meta:
        ordering = ("-created_at", "-pk")
        verbose_name = "pergerakan stok"
        verbose_name_plural = "pergerakan stok"
        constraints = [
            models.CheckConstraint(condition=~models.Q(quantity=0), name="stock_movement_quantity_nonzero"),
            models.CheckConstraint(
                condition=models.Q(stock_after=models.F("stock_before") + models.F("quantity")),
                name="stock_movement_balance_consistent",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Catatan pergerakan stok tidak dapat diubah.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Catatan pergerakan stok tidak dapat dihapus.")

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M:%S} — {self.product} — {self.quantity:+d}"
