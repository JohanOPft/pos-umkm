from django.contrib.auth.base_user import BaseUserManager
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import AbstractUser
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models
from django.conf import settings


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
