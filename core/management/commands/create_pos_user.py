from getpass import getpass

from django.contrib.auth.password_validation import validate_password
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError

from core.models import User


class Command(BaseCommand):
    help = "Membuat akun Pemilik atau satu akun Kasir untuk POS UMKM."

    def add_arguments(self, parser):
        parser.add_argument("role", choices=(User.Role.OWNER, User.Role.CASHIER))
        parser.add_argument("username")
        parser.add_argument(
            "--izinkan-stok-masuk",
            action="store_true",
            help="Izinkan akun Kasir melakukan stok masuk.",
        )

    def handle(self, *args, **options):
        role = options["role"]
        username = options["username"].strip()
        if not username:
            raise CommandError("Nama pengguna wajib diisi.")
        if role == User.Role.OWNER and options["izinkan_stok_masuk"]:
            raise CommandError("Opsi izin stok masuk hanya berlaku untuk akun Kasir.")

        password = getpass("Kata sandi: ")
        password_confirmation = getpass("Ulangi kata sandi: ")
        if password != password_confirmation:
            raise CommandError("Kedua kata sandi tidak sama.")

        user = User(username=username, role=role)
        try:
            validate_password(password, user)
        except Exception as error:
            raise CommandError(str(error)) from error

        if role == User.Role.OWNER:
            pin = getpass("PIN Pemilik: ")
            pin_confirmation = getpass("Ulangi PIN Pemilik: ")
            if pin != pin_confirmation:
                raise CommandError("Kedua PIN tidak sama.")
            user.set_owner_pin(pin)
        else:
            user.can_receive_stock = options["izinkan_stok_masuk"]

        user.set_password(password)
        try:
            user.save()
        except IntegrityError as error:
            if role == User.Role.CASHIER:
                raise CommandError("Akun Kasir sudah ada; sistem hanya mengizinkan satu akun Kasir.") from error
            raise CommandError("Akun tidak dapat dibuat karena nama pengguna sudah digunakan.") from error

        self.stdout.write(self.style.SUCCESS(f"Akun {user.get_role_display()} '{username}' berhasil dibuat."))
